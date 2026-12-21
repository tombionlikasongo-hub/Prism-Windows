"""Controller integration tests with local fixtures, no system input or saved secrets."""

from pathlib import Path
import os
import secrets
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from prism import controller as host
from prism.vault import Vault


class ControllerTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.data = Path(folder)
        ui = Mock(page="command", confirm=None, hidden=False)
        ui.state = {"listening": False, "ready": True}
        ui.update.side_effect = lambda k, v: ui.state.update({k: v})
        self.enterContext(patch.object(host, "local_dir", return_value=self.data))
        self.enterContext(patch.object(host, "PrismUI", return_value=ui))
        self.enterContext(patch.object(host.desktop, "Hotkeys"))
        self.enterContext(patch.object(host.desktop, "unlocked", return_value=True))
        self.enterContext(patch.object(host.Controller, "_models"))
        self.net = self.enterContext(patch.object(host.cloud, "_request"))
        self.screen = self.enterContext(patch.object(host.desktop, "capture"))
        self.app = host.Controller(Mock())
        self.ui = ui
        self.app.actions.execute = Mock(return_value="ok")
        self.app._work = Mock()

    def test_credential_and_balance_are_user_controlled(self):
        self.assertFalse(self.ui.state["has_key"])
        self.app.action("vision", True)
        self.assertFalse(self.app.vision)
        with patch("prism.vault.protect", return_value=b"sealed"):
            self.app.action("save_key", secrets.token_hex(20))
        self.assertTrue(self.ui.state["has_key"])
        self.assertFalse(self.app.vision)
        self.app.action("vision", True)
        self.assertTrue(self.app.vision)
        self.app.action("toggle")
        self.app._work.assert_not_called()
        self.net.assert_not_called()
        self.app.action("balance")
        self.assertEqual(self.app._work.call_args.args[1], "balance")
        self.app.stop()
        self.app.action("delete_key")
        self.assertFalse(self.app.vision or self.ui.state["has_key"])
        self.assertFalse(self.app.vault.path.exists())
        self.assertEqual(self.ui.state["balance"], "")

    def test_local_first_and_single_dispatch(self):
        self.app.vision = True
        self.app._voice_event("partial", "打开抖音")
        self.app._pump()
        self.app._work.assert_not_called()
        self.app._voice_event("command", "打开抖音")
        self.app._voice_event("command", "打开抖音")
        self.app._pump()
        self.app._work.assert_called_once()
        ticket, kind, fn = self.app._work.call_args.args
        self.app.finish(ticket, kind, fn())
        self.app.actions.execute.assert_called_once()
        self.assertIsNone(self.app.job)
        self.net.assert_not_called()
        self.screen.assert_not_called()

    def test_escape_discards_pending_command(self):
        self.app._voice_event("listening", False)
        self.app.events.put(("hot", "escape", None))
        self.app._voice_event("command", "打开抖音")
        self.app._pump()
        self.app._work.assert_not_called()

    def test_voiceprint_delete_feedback(self):
        self.ui.state["enrolled"] = True
        self.app.action("forget")
        self.app._pump()
        self.assertFalse(self.ui.state["enrolled"])
        self.ui.state["enrolled"] = True
        with patch.object(Path, "unlink", side_effect=PermissionError):
            self.app.action("forget")
        self.app._pump()
        self.assertTrue(self.ui.state["enrolled"])
        self.assertIn("删除", self.ui.state["error"])

    def test_explicit_vision_only_and_lock_cancels(self):
        self.app.submit("看看屏幕上有什么")
        self.assertIsNone(self.app.job)
        self.app.vision = True
        for text in (
            "付款",
            "转账",
            "不要截图",
            "帮我关闭屏幕",
            "打开个人账户页面",
            "打开某个未知工具",
        ):
            self.app.submit(text)
            self.assertIsNone(self.app.job, text)
        self.app.submit("看看屏幕上有什么")
        ticket = self.app.job
        self.assertIsNotNone(ticket)
        self.app.action("lock")
        self.assertFalse(self.app.wake or self.app.vision)
        self.assertTrue(ticket.is_set())
        self.app._target(ticket, None, "看看屏幕上有什么")
        self.app._work.assert_not_called()
        self.screen.assert_not_called()
        self.net.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI")
    def test_native_protection_on_disk(self):
        user = Vault(self.data)
        value = secrets.token_hex(32)
        user.save(value)
        self.assertNotIn(value.encode(), user.path.read_bytes())
        self.assertEqual(value, user.read())
        user.delete()
        self.assertFalse(user.path.exists())

    def test_ordinary_and_manual_confirmations_never_share_audio(self):
        from threading import Event

        app = self.app
        app.has_models = app.options.confirm_voice = True
        ticket = app._begin("测试")
        with (
            patch.object(host.overlay, "Approval") as approval,
            patch.object(app.voice, "confirm", return_value=True) as listen,
        ):
            done = Event()
            result = []
            app._job_event(ticket, "approval", (("测试", "点击签约按钮", None, True), result, done))
            listen.assert_not_called()
            self.assertFalse(approval.call_args.args[-1])
            self.assertFalse(done.is_set())
            approval.call_args.args[-2](False)
            self.assertEqual(result, [False])
            app._job_event(ticket, "approval", (("测试", "点击搜索", None, False), [], Event()))
            listen.assert_called_once()
            callback = listen.call_args.args[0]
            app.stop()
            callback(True)
            app._pump()
            approval.return_value.heard.assert_not_called()
            self.app.actions.execute.assert_not_called()

    def test_credential_scope_never_expands_implicitly(self):
        old = self.app
        old.target = (123, 4)
        old.vision = True
        with patch.object(host.preferences.Options, "save"):
            old.configure(old.options, None)
            self.assertFalse(old.vision)
            old.vision = True
            old.configure(host.replace(old.options, provider="ollama"), None)
            self.assertFalse(old.vision)
            self.assertIn("Ollama", self.ui.state["provider"])

    def test_balance_scoped_and_throttled(self):
        app = self.app
        self.app.vault.path.touch()
        with (
            patch.object(host, "worker", side_effect=lambda fn: fn()),
            patch.object(app.vault, "read", return_value=None),
            patch.object(host.cloud, "balance", return_value="本次余额") as call,
        ):
            app._auto_balance()
            app._pump()
            app._auto_balance()
            call.assert_called_once()
            self.assertEqual(self.ui.state["balance"], "本次余额")
            app.last_balance -= 61
            app.options.provider = "ollama"
            app._auto_balance()
            call.assert_called_once()
            app.options.provider = "deepseek"
            app._auto_balance()
            app.action("delete_key")
            app._pump()
            self.assertEqual(self.ui.state["balance"], "")

    def test_point_is_guide_only_and_never_inherits_drive(self):
        from threading import Event

        app = self.app
        self.enterContext(patch("prism.bridge.endpoint", return_value=self.data / "mcp.dat"))
        listener = Mock()
        app.bridge.listener = listener
        app.bridge.active = True
        app.mcp_mode = "drive"

        def point():
            data = {}
            done = Event()
            app._mcp(listener, "freefall_point", {"instruction": "搜索按钮"}, data, done)
            self.assertTrue(done.is_set())
            return data

        self.assertIn("error", point())
        self.assertIsNone(app.job)
        app.vision = True
        self.assertEqual(point()["mode"], "guide")
        self.assertTrue(app.task.preview)
        app.close_bridge()
        self.assertFalse(app.job)
        self.assertFalse(app.mcp_tasks)
        app.actions.execute.assert_not_called()

    def test_core_release_during_settings_uncorks_device(self):
        app = self.app
        self.ui.page = "settings"
        app.external = app.core_held = True
        with patch.object(app.voice, "set_busy") as state:
            app._hardware("audio", b"")
            self.assertFalse(app.external or app.core_held)
            state.assert_called_with(False)
            app._work.assert_not_called()

    def test_practice_blocks_wake_but_not_held_shortcut(self):
        app = self.app
        app.options.practice = app.wake = True
        with patch.object(app, "submit") as send:
            app.held = True
            app._voice("status", "语音太短，已取消")
            app._voice("status", "等待「你好，棱镜」")
            app._voice("command_source", "wake")
            app._voice("command", "打开抖音")
            send.assert_not_called()
            app.held = True
            app._voice("status", "正在听指令")
            app._voice("command", "打开抖音")
            send.assert_called_once_with("打开抖音", "按键")

    def test_reject_known_foreign_prefixes_before_save_or_balance(self):
        for prefix in ("sk-or-", "sk-ant-", "sk-proj-", "AIza"):
            candidate = prefix + secrets.token_hex(16)
            with self.assertRaises(ValueError):
                self.app.vault.save(candidate)
            self.app.vault.path.write_bytes(b"sample")
            with patch("prism.vault.unprotect", return_value=candidate.encode()):
                with self.assertRaises(ValueError):
                    self.app.vault.read()
            self.app.vault.path.unlink()
        self.net.assert_not_called()
