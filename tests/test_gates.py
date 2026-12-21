"""Isolated cross-module checks, using fake screens and temporary encrypted data only."""

import json
from pathlib import Path
from queue import SimpleQueue
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PIL import Image
from prism import agent, desktop, overlay, preferences, tasks


class Guards(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("prism.vault.protect", side_effect=lambda raw: raw[::-1]))
        self.enterContext(patch("prism.vault.unprotect", side_effect=lambda raw: raw[::-1]))
        self.host = SimpleNamespace(
            events=SimpleQueue(),
            actions=Mock(),
            vault=Mock(),
            vision=False,
            options=preferences.Options(),
            target=None,
        )
        self.task = tasks.Task(self.host, Event(), "选择搜索", "drive", "按键")
        self.enterContext(patch.object(desktop, "unlocked", return_value=True))
        self.enterContext(patch.object(desktop, "safe_context", return_value=True))

    def test_local_profile_and_activity_privacy(self):
        opts = self.host.options
        opts.notes = "简短回答"
        opts.save(self.path)
        self.assertEqual(opts, preferences.Options.read(self.path))
        (self.path / "settings.dat").write_bytes(b"corrupt")
        safe = preferences.Options.read(self.path)
        self.assertFalse(safe.automatic_balance)
        self.assertEqual(safe.mode, "dry-run")
        logs = preferences.History(self.path)
        for value in ("填写 示例内容", "type testword", "搜一下个人昵称"):
            logs.add(value, "drive", ["输入文字"], "已完成", 1)
        self.assertTrue(all("已隐藏" in row["title"] for row in preferences.History(self.path).items))
        logs.clear()
        self.assertFalse(logs.path.exists())

    def test_only_current_app_notes_and_never_mcp(self):
        opts = self.host.options
        opts.notes = "简短回答"
        opts.app_notes = json.dumps({"example.exe": "示范偏好", "other.exe": "不应附加"})
        self.assertFalse(self.task.current_notes())
        opts.use_notes = True
        self.task.frame_identity = ((1, 5), 6, (0, 0, 200, 100))
        with (
            patch.object(desktop, "fingerprint_matches", return_value=True) as current,
            patch.object(desktop, "process", return_value="Example.exe"),
        ):
            self.assertEqual(self.task.current_notes(), "简短回答\n示范偏好")
            current.return_value = False
            self.assertEqual(self.task.current_notes(), "简短回答")
            self.task.source = "mcp"
            self.assertFalse(self.task.current_notes())

    def test_bound_window_never_falls_back_to_full_desktop(self):
        screen = Mock()
        screen.user32.GetSystemMetrics.side_effect = [500, 400] * 2
        with (
            patch.object(desktop.C, "windll", screen, create=True),
            patch.object(desktop, "foreground", return_value=(12, 13)),
            patch.object(desktop, "bounds", return_value=(15, 15, 45, 45)),
            patch.object(
                desktop, "_print_window", return_value=Image.new("RGB", (30, 30), "blue")
            ) as render,
            patch.object(desktop, "capture") as grab,
        ):
            a = desktop.window_capture((12, 13))
            self.assertEqual(a.getbbox(), (15, 15, 45, 45))
            render.side_effect = OSError()
            with self.assertRaises(OSError):
                desktop.window_capture((12, 13))
            grab.assert_not_called()

    def test_change_after_consent_stops_click(self):
        task = self.task
        task.options.reduced = True
        task.frame_identity = object()
        before = Image.new("RGB", (512, 512), "white")
        step = agent.Step("click", "点击签合约", 220, 200)
        task.ui_request = Mock(return_value=True)
        with (
            patch.object(tasks, "cursor_position", return_value=(12, 4)),
            patch.object(desktop, "fingerprint_matches", return_value=True),
            patch.object(desktop, "window_capture", return_value=Image.new("RGB", (512, 512), "black")),
        ):
            with self.assertRaisesRegex(ValueError, "画面已变化"):
                task.authorize(step, before, "manual")
            self.assertTrue(task.ui_request.call_args.args[1][-1])
            task.ticket.set()
            self.assertFalse(task.authorize(step, before, "manual"))
            task.ui_request.assert_called_once()

    def test_approval_one_shot_and_deadline(self):
        prompt = overlay.Approval.__new__(overlay.Approval)
        prompt.manual = prompt.listening = True
        prompt.callback = Mock()
        prompt.resolved = False
        prompt.window = Mock()
        prompt.until = 0
        prompt.heard(True)
        prompt.callback.assert_not_called()
        prompt.finish(True)
        prompt.finish(True)
        prompt.callback.assert_called_once_with(False)

    def test_guide_never_dispatches_and_background_cannot_click(self):
        self.task.mode = "background"
        with self.assertRaisesRegex(ValueError, "后台"):
            self.task.authorize(agent.Step("click", "点击搜索", 50, 30), None, "ordinary")

    def test_duplicate_hotkeys_rejected(self):
        self.assertEqual(desktop.parse_combo("Ctrl+Shift+Space"), (6, 32))
        with self.assertRaises(ValueError):
            preferences.Options(panel="Shift+Ctrl+Space").checked()
        with self.assertRaises(ValueError):
            preferences.Options(app_notes=json.dumps({"demo.exe": "密码"})).checked()

    def test_mcp_discloses_destination_before_long_external_text(self):
        self.host.vision = True
        self.host.vault.path = self.path / "unused"
        long = "点击" + "示例" * 135
        task = tasks.Task(self.host, Event(), long, "drive", "mcp")
        task.ui_request = Mock(return_value=False)
        with self.assertRaisesRegex(ValueError, "拒绝"):
            task.run()
        _, message, _, manual = task.ui_request.call_args.args[1]
        self.assertTrue(manual)
        self.assertIn("DeepSeek", message[:45])
        self.assertTrue(message.endswith(long))

    def test_mcp_all_steps_independently_checked(self):
        lines = [
            "click 15 20",
            "double 23 15",
            "drag 30 40 100 160",
            "scroll 15 300 -360",
            "press tab",
            'type "普通文字"',
        ]
        steps = tasks.parse_lines(lines)
        self.assertEqual(
            [item.kind for item in steps], ["click", "double", "drag", "scroll", "key", "type"]
        )
        for invalid in ['type "密钥"', "press win+r", "click -1 32", "launch program", "scroll 1 1 9999"]:
            with self.assertRaises(ValueError):
                tasks.parse_lines([invalid])

    def test_progress_removed_before_screen_capture(self):
        task = self.task
        task.show_progress("查看画面")
        calls = []
        task.ui_request = lambda *args: calls.append(args[0]) or True
        with (
            patch.object(desktop, "focus_identity", return_value=((1, 5), 8, (0, 0, 100, 100))),
            patch.object(tasks, "cursor_position", return_value=(12, 4)),
            patch.object(desktop, "window_capture", side_effect=lambda t: calls.append("capture")),
        ):
            task.capture()
        self.assertEqual(calls, ["hide_progress", "capture"])
        self.assertTrue(task.progress_visible)
