import ctypes
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from prism.brand import ASSETS, Flight, Pose
from prism.motion import BADGE, CENTER, AlphaLayer, color_key, ease, heights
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
        lens = (BADGE[0]-8, CENTER*2)
        self.assertGreater(idle.getpixel(lens)[1], 140)
        self.assertLess(opened.getpixel(lens)[1], 100)
        self.assertNotEqual(opened.tobytes(), _badge(2, t=1, hover=1).tobytes())
        self.assertEqual(_badge(1, mark=True).size, (30, 30))

    def test_steering_continues_from_current_pose(self):
        f = Flight()
        f.track(1, (1, -1))
        halfway = f.pose(1.05)
        self.assertTrue(0 < halfway.x < 1)
        f.track(1.05, (-2, 3))
        self.assertEqual(halfway, f.pose(1.05))
        self.assertEqual((f.pose(1.17).x, f.pose(1.17).y), (-1, 1))
        f.track(1.17, None)
        self.assertEqual(f.pose(1.5), Pose())
        left = _badge(2, hover=1, pointer=(-1, 0))
        right = _badge(2, hover=1, pointer=(1, 0))
        self.assertNotEqual(left.tobytes(), right.tobytes())

    def test_pulse_and_reduced_motion(self):
        for expanded, count in [(False, 15), (True, 19)]:
            with patch("prism.motion.heights", wraps=heights) as sample:
                a = _badge(2, t=.2, mode="listening", reduced=True, expanded=expanded)
                b = _badge(2, t=2, mode="listening", reduced=True, level=1, expanded=expanded)
                self.assertEqual(a.tobytes(), b.tobytes())
                self.assertEqual(sample.call_args.args[0], count)
            heights_now = heights(count, .4, .9)
            self.assertGreater(max(heights_now), max(heights(count, .4, 0)))
            self.assertLess(heights_now[0], max(heights_now))

    def test_glow_falls_off_inside_transparent_margin(self):
        for phase in range(8):
            image = _badge(1.5, hover=1, phase=phase/4)
            x, y, right, bottom = image.getbbox()
            self.assertTrue(x > 0 and y > 0 and right < image.width and bottom < image.height)
            self.assertGreater(right-x, 1.5*44)
            self.assertEqual(set(color_key(image).getchannel("A").tobytes()), {0, 255})

    def test_motion_curve(self):
        points = [ease(t/100) for t in range(101)]
        self.assertEqual(points, sorted(points))
        self.assertEqual((points[0], points[-1]), (0, 1))
        self.assertGreater(points[50], .8)

    def test_alpha_surface_releases_resources_even_on_failure(self):
        image = Image.new("RGBA", (1, 1), (152, 30, 8, 128))
        buffer = ctypes.create_string_buffer(4)

        def allocate(dc, info, usage, bits, section, offset):
            ctypes.cast(bits, ctypes.POINTER(ctypes.c_void_p))[0] = ctypes.addressof(buffer)
            return 9

        user, gdi = Mock(), Mock()
        gdi.CreateDIBSection.side_effect = allocate
        gdi.CreateCompatibleDC.return_value = 42
        user.UpdateLayeredWindow.side_effect = [True, OSError("composition unavailable")]
        with patch.object(ctypes, "WinDLL", side_effect=[user, gdi], create=True):
            layer = AlphaLayer(Mock())
            layer.show(image, 10, 10)
            self.assertEqual(buffer.raw, bytes((4, 15, 76, 128)))
            with self.assertRaises(OSError):
                layer.show(image, 10, 10)
            self.assertEqual(gdi.DeleteObject.call_count, 2)
            self.assertEqual(gdi.DeleteDC.call_count, 2)
            layer.hide()
            layer.close()
            layer.close()
            user.DestroyWindow.assert_called_once()
