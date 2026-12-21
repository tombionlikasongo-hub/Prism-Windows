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
            "点击签约按钮",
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
