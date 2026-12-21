"""No visible windows, real device, saved preferences or account."""

import tkinter as tk
import unittest
from unittest.mock import Mock, patch

from prism import welcome
from prism.preferences import Options


class GuideTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as e:
            raise unittest.SkipTest(str(e))
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        for name in ("deiconify", "lift", "grab_set"):
            self.enterContext(patch.object(tk.Toplevel, name))
        self.write = self.enterContext(patch.object(Options, "save"))
        h = self.host = Mock()
        h.root = self.root
        h.options = Options()
        h.job = h.advanced = h.welcome = None
        h.held = False
        h.ui.state = {"listening": False}
        h.ui.hidden = False

    def test_six_steps_demo_is_local(self):
        host = self.host
        guide = welcome.start(host)
        self.assertIs(guide, welcome.start(host))
        for n in range(5):
            self.assertEqual(guide.step, n)
            guide.forward.invoke()
        self.assertEqual(guide.step, 5)
        guide.preview.invoke()
        guide.demo_at -= 3
        guide.tick()
        self.assertIn("未打开", guide.canvas.itemcget(guide.hint, "text"))
        host.action.assert_not_called()
        host.submit.assert_not_called()
        host.voice.press.assert_not_called()
        guide.back.invoke()
        self.assertEqual(guide.step, 4)
        guide.forward.invoke()
        guide.forward.invoke()
        self.assertTrue(host.options.welcomed)
        self.assertFalse(host.options.daily)
        self.write.assert_called_once()
        self.assertIsNone(welcome.start(host))

    def test_skip_and_reopen(self):
        h = self.host
        guide = welcome.start(h)
        guide.skip.invoke()
        self.assertTrue(h.options.welcomed)
        h.options.reduced = True
        h.ui.hidden = True
        h.advanced = Mock(win=self.root)
        guide = welcome.start(h, force=True)
        self.assertIsNone(guide.timer)
        guide.finish()
        self.write.assert_called_once()
        h.ui.restore_after_capture.assert_called_once()

    def test_no_interrupting_active_recording(self):
        self.host.ui.state["listening"] = True
        self.assertIsNone(welcome.start(self.host))
