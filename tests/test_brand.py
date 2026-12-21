import unittest

from PIL import Image

from prism.brand import ASSETS, Flight
from prism.ui import _badge


class BrandTests(unittest.TestCase):
    def test_exe_and_readme_share_the_same_artwork(self):
        with Image.open(ASSETS / "prism.ico") as icon, Image.open(ASSETS / "prism.png") as png:
            self.assertEqual(icon.ico.sizes(), {(n, n) for n in (16, 32, 64, 128, 256)})
            self.assertEqual(icon.convert("RGBA").tobytes(), png.convert("RGBA").tobytes())

    def test_hover_and_interrupted_return(self):
        f = Flight()
        self.assertEqual(f.sample(4, True), (0, 0))
        mid = f.sample(4.2, True)
        self.assertEqual(mid, f.sample(4.2, False))
        self.assertAlmostEqual(f.sample(4.52, False)[0], 0.0)
        f.sample(5, True)
        self.assertAlmostEqual(f.sample(5.38, True)[0], 1.0)

    def test_three_pieces_move_and_the_center_blooms(self):
        idle = _badge(2)
        opened = _badge(2, hover=1)
        self.assertGreater(idle.getpixel((100, 38))[1], 140)
        self.assertLess(opened.getpixel((100, 38))[1], 100)
        self.assertNotEqual(opened.tobytes(), _badge(2, t=1, hover=1).tobytes())
        self.assertEqual(_badge(1, mark=True).size, (30, 30))
