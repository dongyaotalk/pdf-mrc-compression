"""Compare 1-bit masks for an explicitly selected dark-on-light text region."""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import PIL
from PIL import Image, ImageFilter


def otsu(gray):
    hist = np.bincount(gray.ravel(), minlength=256).astype(float)
    n = hist.cumsum()
    s = (hist * np.arange(256)).cumsum()
    valid = (n > 0) & (n < n[-1])
    if not valid.any():
        return 128
    score = np.zeros(256)
    score[valid] = (s[-1]*n[valid] - s[valid]*n[-1])**2 / (n[valid]*(n[-1]-n[valid]))
    return int(score.argmax()) + 1  # exclusive threshold


def box_mean(x, r):
    for axis in (0, 1):
        pad = [(0, 0), (0, 0)]
        pad[axis] = (r+1, r)
        sums = np.pad(x, pad, mode='edge').cumsum(axis, dtype=np.float64)
        width = 2*r+1
        x = ((sums[width:] - sums[:-width]) if axis == 0 else
             (sums[:, width:] - sums[:, :-width])) / width
    return x.astype(np.float32)


def wolf(gray, window, k):
    # Use one global contrast reference across the selected region.
    x = gray.astype(np.float32)
    r = window//2
    mean = box_mean(x, r)
    std = np.sqrt(np.maximum(0, box_mean(x*x, r) - mean*mean))
    peak = std.max()
    if not peak:
        return gray < 128
    return x < mean - k*(1-std/peak)*(mean-x.min())


def enhance(gray, step, gain):
    # Five horizontal samples. Compare against adjacent parallel rows.
    ink = 255-gray.astype(np.float32)
    h, w = ink.shape
    r = step*2
    padded = np.pad(ink, ((0, 0), (r, r)), mode='edge')
    avg = sum(padded[:, i:i+w] for i in range(0, 2*r+1, step))/5
    rows = np.pad(avg, ((r, r), (0, 0)), mode='edge')
    ridge = np.maximum(0, avg - np.maximum(rows[:h], rows[2*r:]))
    return np.clip(np.rint(gray-gain*np.minimum(ink, ridge)), 0, 255).astype('uint8')


def smooth_boundary(black):
    """One pass on near-majority edge pixels with one contiguous neighbor run."""
    h, w = black.shape
    padded = np.pad(black, 1, mode='edge')
    neighbors = [padded[y:y+h, x:x+w] for y, x in
                 [(0, 0), (0, 1), (0, 2), (1, 2), (2, 2), (2, 1), (2, 0), (1, 0)]]
    count = np.zeros_like(black, dtype=np.uint8)
    changes = np.zeros_like(count)
    for i, pixels in enumerate(neighbors):
        count += pixels
        changes += pixels != neighbors[i-1]
    return np.where((changes == 2) & ((count == 3) | (count == 5)), count == 5, black)


def mask(image, *, method, scale=1, threshold=None, window=None, k=None,
         gamma=1.0, blur=0.0, sharp=0, horizontal=0.0, smooth_edges=False):
    if type(smooth_edges) is not bool:
        raise ValueError("smooth_edges must be boolean")
    if image.mode != 'L' or type(scale) is not int or not 1 <= scale <= 4:
        raise ValueError('Expected grayscale and integer scale 1..4')
    if image.width*image.height*scale**2 > 20_000_000:
        raise ValueError('Select a smaller text region or reduce scale')
    for value, low, high in [(gamma, .2, 5), (blur, 0, 5), (horizontal, 0, 3)]:
        if type(value) not in (int, float) or not low <= value <= high:
            raise ValueError('Invalid gamma, blur or horizontal gain')
    if type(sharp) is not int or not 0 <= sharp <= 300:
        raise ValueError('sharp must be integer 0..300')
    if method not in ('fixed', 'otsu', 'wolf'):
        raise ValueError('Unknown threshold method')
    if method == 'fixed':
        if type(threshold) is not int or not 1 <= threshold <= 255:
            raise ValueError('fixed requires threshold 1..255')
    elif threshold is not None:
        raise ValueError('threshold only applies to fixed')
    if method == 'wolf':
        if type(window) is not int or not 3 <= window <= 501 or window % 2 == 0:
            raise ValueError('wolf requires odd output window 3..501')
        k = .5 if k is None else k
        if type(k) not in (int, float) or not 0 <= k <= 1:
            raise ValueError('k must be in 0..1')
    elif window is not None or k is not None:
        raise ValueError('window and k only apply to wolf')
    if scale > 1:
        image = image.resize((image.width*scale, image.height*scale), Image.Resampling.BICUBIC)
    if gamma != 1:
        image = image.point([round(255*(i/255)**gamma) for i in range(256)])
    if blur:
        image = image.filter(ImageFilter.GaussianBlur(blur))
    if sharp:
        image = image.filter(ImageFilter.UnsharpMask(radius=scale, percent=sharp, threshold=3))
    gray = np.asarray(image)
    if horizontal:
        gray = enhance(gray, scale, horizontal)
    if method == 'otsu':
        threshold = otsu(gray)
    black = wolf(gray, window, k) if method == 'wolf' else gray < threshold
    if smooth_edges:
        black = smooth_boundary(black)
    return Image.fromarray(~black), threshold


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path)
    parser.add_argument('output', type=Path, help='New directory')
    parser.add_argument('--box', nargs=4, type=int, required=True)
    parser.add_argument('--plan', type=Path, required=True)
    parser.add_argument('--detail', nargs=4, type=int, help='Absolute source box for comparison')
    args = parser.parse_args()
    plan = json.loads(args.plan.read_text(encoding='utf-8'))
    if not isinstance(plan, list) or not 1 <= len(plan) <= 12 or not all(isinstance(p, dict) for p in plan):
        parser.error('Expected 1..12 parameter objects')
    x, y, right, bottom = args.box
    with Image.open(args.input) as src:
        if src.mode not in ('L', 'RGB') or src.getexif().get(274, 1) != 1 or 'transparency' in src.info:
            parser.error('Supply oriented opaque grayscale or color-managed sRGB')
        if not (0 <= x < right <= src.width and 0 <= y < bottom <= src.height):
            parser.error('Invalid input box')
        region = src.crop(args.box).convert('L')
    if args.detail:
        left, top, end, base = args.detail
        if not (x <= left < end <= right and y <= top < base <= bottom):
            parser.error('Detail must lie within the input box')
        scales = [p.get('scale', 1) for p in plan]
        if any(type(s) is not int or not 1 <= s <= 4 for s in scales):
            parser.error('Invalid scale')
        zoom = max(scales)
        width, height = (end-left)*zoom, (base-top)*zoom
        if not 1 <= zoom <= 4 or width*height*(len(plan)+1) > 20_000_000:
            parser.error('Check scale or select a smaller detail')
        comparison = Image.new('L', (width, height*(len(plan)+1)), 255)

        def paste_detail(image, scale, index):
            crop = image.crop(((left-x)*scale, (top-y)*scale, (end-x)*scale, (base-y)*scale))
            comparison.paste(crop.resize((width, height), Image.Resampling.NEAREST), (0, index*height))

        paste_detail(region, 1, 0)
    results = []
    args.output.mkdir(parents=True, exist_ok=False)
    region.save(args.output/'source.png')
    for i, options in enumerate(plan, 1):
        result, threshold = mask(region, **options)
        name = f'{i:02}.png'
        result.save(args.output/name)
        if args.detail:
            paste_detail(result, options.get('scale', 1), i)
        results.append(dict(file=name, size=result.size, threshold=threshold,
                            black=result.histogram()[0]))
    if args.detail:
        comparison.save(args.output/'comparison.png')
    report = dict(box=args.box, detail=args.detail, source_sha256=hashlib.sha256(region.tobytes()).hexdigest(),
                  pillow=PIL.__version__, numpy=np.__version__, plan=plan, results=results)
    (args.output/'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
