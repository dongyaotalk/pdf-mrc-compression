import json
import sys
import tempfile
from unittest.mock import patch
import unittest
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import tune_text as tune


class TextMaskTests(unittest.TestCase):
    def test_weak_stroke_and_gap(self):
        src = Image.new('L', (36, 21), 253)
        for x in range(4, 31):
            src.putpixel((x, 7), 229)
            src.putpixel((x, 14), 120)
        old, _ = tune.mask(src, method='fixed', threshold=222)
        new, _ = tune.mask(src, method='fixed', threshold=217, scale=3, horizontal=.85)
        self.assertEqual(old.getpixel((16, 7)), 255)
        self.assertEqual(new.mode, '1')
        self.assertEqual(new.size, (108, 63))
        for x in range(18, 84):
            self.assertEqual(new.getpixel((x, 22)), 0)
            self.assertEqual(new.getpixel((x, 32)), 255)

    def test_threshold_polarity(self):
        src = Image.new('L', (9, 9), 220)
        src.putpixel((4, 4), 40)
        for opts in [dict(method='fixed', threshold=220), dict(method='otsu'),
                     dict(method='wolf', window=5)]:
            result, _ = tune.mask(src, **opts)
            self.assertEqual(result.histogram()[0], 1)
            self.assertEqual(result.getpixel((4, 4)), 0)

    def test_uniform_and_no_wrap(self):
        for val in (0, 255):
            src = Image.new('L', (5, 6), val)
            for opts in [dict(method='otsu'), dict(method='wolf', window=9)]:
                self.assertEqual(tune.mask(src, **opts)[0].getpixel((0, 0)), val)
        src = Image.new('L', (9, 9), 255)
        src.putpixel((0, 3), 0)
        src.putpixel((8, 3), 240)
        self.assertEqual(tune.enhance(tune.np.asarray(src), 1, 1)[3, 8], 231)

    def test_light_song_and_smoothing(self):
        path = Path(__file__).resolve().parents[1] / 'references/light-song.json'
        opts, = json.loads(path.read_text(encoding='utf-8'))
        src = Image.new('L', (40, 25), 253)
        for x in range(5, 35):
            src.putpixel((x, 12), 218)
        result, _ = tune.mask(src, **opts)
        self.assertEqual(result.size, (120, 75))
        self.assertTrue(all(result.getpixel((x, 37)) == 0 for x in range(20, 100)))
        # Solid edge with one protrusion, a single-pixel line and isolated dot.
        bits = tune.np.zeros((14, 14), dtype=bool)
        bits[:4, :] = True
        bits[4, 6] = bits[11, 6] = True
        bits[8, 2:12] = True
        smoothed = tune.smooth_boundary(bits)
        bits[4, 6] = False
        self.assertTrue(tune.np.array_equal(smoothed, bits))
        with self.assertRaises(ValueError):
            tune.mask(src, method='otsu', smooth_edges='false')

    def test_cli_comparison_and_output_protection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src, plan, out = root/'input.png', root/'plan.json', root/'out'
            Image.new('L', (40, 40), 255).save(src)
            plan.write_text('[{"method":"otsu"},{"method":"wolf","scale":2,"window":5}]',
                            encoding='utf-8')
            args = ['tune_text', str(src), str(out), '--plan', str(plan),
                    '--box', '5', '5', '35', '35', '--detail', '10', '15', '25', '25']
            with patch.object(sys, 'argv', args):
                tune.main()
                with self.assertRaises(FileExistsError):
                    tune.main()
            with Image.open(out/'comparison.png') as image:
                self.assertEqual(image.size, (30, 60))
            with Image.open(out/'02.png') as image:
                self.assertEqual((image.mode, image.size), ('1', (60, 60)))
            report = json.loads((out/'report.json').read_text(encoding='utf-8'))
            self.assertEqual(report['results'][1]['black'], 0)
            self.assertEqual(report['box'], [5, 5, 35, 35])

    def test_invalid_options(self):
        src = Image.new('L', (5, 5), 240)
        for opts in [dict(method='wolf', window=10), dict(method='otsu', threshold=200),
                     dict(method='fixed'), dict(method='otsu', scale=True),
                     dict(method='wolf', window=5, k=float('nan'))]:
            with self.assertRaises(ValueError):
                tune.mask(src, **opts)
