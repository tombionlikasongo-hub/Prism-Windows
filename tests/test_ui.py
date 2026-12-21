"""Off-screen Tk tests. No microphone or real desktop task."""
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace

from prism.actions import Actions
from prism.ui import PrismUI, EXAMPLES, WARNINGS, _badge, _position


class BadgeTests(unittest.TestCase):
    def test_examples_resolve_to_local_commands(self):
        with tempfile.TemporaryDirectory() as path:
            actions = Actions(Path(path))
            kinds = [actions.plan(command).kind for command in EXAMPLES]
            self.assertEqual(kinds, ["app", "folder", "site", "scroll", "key", "scroll"])

    def test_motion_and_meter(self):
        idle = _badge(1.25)
        self.assertEqual(idle.size, (125, 48))
        self.assertEqual(idle.getpixel((0, 0))[3], 0)
        self.assertNotEqual(idle.tobytes(), _badge(1.25, hover=1).tobytes())
        quiet = _badge(1.25, t=1, mode="listening").tobytes()
        loud = _badge(1.25, t=1, mode="listening", level=1).tobytes()
        self.assertNotEqual(quiet, loud)
        self.assertNotEqual(loud, _badge(1.25, t=1, mode="busy").tobytes())

    def test_stays_on_screen(self):
        work = (40, 60, 1440, 780)
        self.assertEqual(_position(-200, -10, (100, 38), work), (40, 60))
        self.assertEqual(_position(1500, 800, (424, 496), work), (1016, 284))


class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.root = tk.Tk()
        except tk.TclError as exc:
            raise unittest.SkipTest(f"Tk desktop unavailable: {exc}")
        cls.root.withdraw()
        cls.root.deiconify = lambda: None  # Never take focus, even when restoring after capture.
        cls.events = []
        cls.ui = PrismUI(cls.root, lambda name, value: cls.events.append((name, value)))

    @classmethod
    def tearDownClass(cls):
        cls.root.destroy()

    def setUp(self):
        self.events.clear()
        self.ui.notice = self.ui.status = ""
        self.ui.expires = 0
        for state in self.ui.state:
            self.ui.update(state, False)
        self.ui.draft.set("")
        self.open_page("command")

    def open_page(self, page):
        self.ui._show(page, focus=False)
        self.ui._begin = 0
        self.ui._draw()
        self.root.update_idletasks()

    def activate(self, name):
        x, y, w, h = self.ui.controls[name].bounds
        point = SimpleNamespace(x=self.ui._px(x+w/2), y=self.ui._px(y+h/2), x_root=0, y_root=0)
        self.ui._down(point)
        self.ui._up(point)
        self.ui._draw()

    def test_no_actions_on_launch_or_redraw(self):
        for page in ("mini", "command", "examples", "settings"):
            self.open_page(page)
        self.assertEqual(self.events, [])
        self.assertFalse(self.ui.state["wake"])
        self.assertFalse(self.ui.state["vision"])
        self.assertNotIn("vision", self.ui.controls)
        self.assertNotIn("balance", self.ui.controls)
        self.assertNotIn("owner", self.ui.controls)

    def test_text_once_and_visible_feedback(self):
        self.ui.draft.set("  打开计算器  ")
        self.ui._draw()
        self.activate("send")
        self.ui._submit()
        self.assertEqual(self.events, [("submit", "打开计算器")])
        self.assertEqual(self.ui.page, "mini")
        self.ui.update("busy", True)
        self.open_page("mini")
        self.assertIn("stop", self.ui.controls)
        self.ui.update("busy", False)
        self.ui.update("result", "已打开计算器")
        self.assertEqual(self.ui._feedback()[0], "已打开计算器")
        self.assertGreater(self.ui._target()[1], 38)

    def test_hold_releases_outside_and_stop_cancels(self):
        self.ui.update("models", True)
        self.ui._press()
        self.ui._press()
        self.ui._up(SimpleNamespace(x=800, y=800))
        self.ui._release()
        self.ui._press()
        self.ui._stop()
        self.ui._release()
        self.assertEqual([x[0] for x in self.events], ["press", "release", "press", "stop"])

    def test_local_voice_can_reconnect_after_input_failure(self):
        self.ui.update("models", True)
        self.ui.update("ready", True)
        self.open_page("settings")
        self.assertNotIn("download", self.ui.controls)
        self.ui.update("ready", False)
        self.ui._draw()
        self.activate("download")
        self.assertEqual(self.events, [("download", None)])

    def test_stop_control_and_caption(self):
        self.ui.update("listening", True)
        self.ui.update("partial", "测试文本" * 30 + "最后几个字")
        self.open_page("mini")
        self.assertTrue(self.ui._trim(self.ui.partial, 13, 309, True).endswith("最后几个字"))
        self.activate("stop")
        self.assertEqual(self.events, [("stop", None)])
        self.ui.update("listening", False)
        self.assertEqual(self.ui.partial, "")
        self.assertEqual(self.ui._target()[1], 38)

    def test_consent_and_deletion_are_not_implicit(self):
        for name in WARNINGS:
            with self.subTest(name=name):
                self.events.clear()
                for key in ("enrolled", "models", "has_key"):
                    self.ui.update(key, True)
                self.open_page("settings")
                self.activate(name)
                self.assertIn("cancel", self.ui.controls)
                self.activate("cancel")
                self.assertEqual(self.events, [])
                self.open_page("settings")
                self.activate(name)
                self.activate("approve")
                self.assertEqual(self.events, [(name, True if name in ("wake", "vision") else None)])

    def test_secret_is_masked_and_not_retained(self):
        self.open_page("settings")
        self.assertTrue(self.ui.secret.cget("show"))
        self.assertEqual(self.ui.secret.get(), "")
        self.activate("save")
        self.assertEqual(self.events, [])
        self.ui.secret.insert(0, "  test-only  ")
        self.activate("save")
        self.assertEqual(self.events, [("save_key", "test-only")])
        self.assertEqual(self.ui.secret.get(), "")
        self.ui.update("has_key", True)
        self.assertEqual(self.ui.secret.get(), "")
        self.ui.secret.insert(0, "discard")
        self.activate("settings")
        self.assertEqual(self.ui.secret.get(), "")
        self.open_page("settings")
        self.assertEqual(self.ui.secret.get(), "")
        self.ui.secret.insert(0, "unsaved")
        self.ui.hide_for_capture()
        self.ui.restore_after_capture()
        self.assertEqual(self.ui.secret.get(), "")
        self.assertEqual(len(self.events), 1)

    def test_balance_only_on_click(self):
        self.ui.update("has_key", True)
        for page in ("settings", "mini", "command"):
            self.open_page(page)
        self.assertEqual(self.events, [])
        self.activate("balance")
        self.ui.update("balance", "¥12.34")
        self.open_page("settings")
        self.assertEqual(self.ui.balance, "¥12.34")
        self.assertEqual(self.events, [("balance", None)])
        self.ui.update("vision", True)
        self.ui.update("has_key", False)
        self.ui.update("balance", "stale reply")
        self.assertEqual(self.ui.balance, "")
        self.assertFalse(self.ui.state["vision"])

    def test_examples_prefill_without_running(self):
        self.activate("examples")
        self.assertEqual(self.ui.page, "examples")
        for i, command in enumerate(EXAMPLES):
            with self.subTest(command=command):
                self.open_page("examples")
                self.activate(f"example{i}")
                self.assertEqual(self.ui.page, "command")
                self.assertEqual(self.ui.draft.get(), command)
                self.assertEqual(self.events, [])

    def test_hide_for_preview_is_idempotent(self):
        self.open_page("settings")
        self.activate("clear")
        self.ui.hide_for_capture()
        self.ui.hide_for_capture()
        self.assertIsNone(self.ui.confirm)
        self.assertTrue(self.ui.hidden)
        self.ui.restore_after_capture()
        self.assertFalse(self.ui.hidden)
        self.assertEqual(self.events, [])

    def test_keyboard_and_drag(self):
        self.open_page("mini")
        self.ui._down(SimpleNamespace(x=self.ui._px(50), y=self.ui._px(18), x_root=100, y_root=100))
        self.ui._move(SimpleNamespace(x_root=340, y_root=155))
        self.ui._up(SimpleNamespace(x=0, y=0))
        self.assertEqual(self.ui.page, "mini")
        self.ui.toggle()
        self.assertEqual(self.ui.page, "command")
        self.ui._escape(None)
        self.assertEqual(self.ui.page, "mini")
        self.assertEqual(self.events, [])


if __name__ == "__main__":
    unittest.main()
