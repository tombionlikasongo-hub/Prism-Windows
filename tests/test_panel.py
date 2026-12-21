"""Exercise advanced preferences without displaying UI or contacting any device."""

import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from prism.panel import Advanced
from prism.preferences import Options


class PanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.root = tk.Tk()
        except tk.TclError as exc:
            raise unittest.SkipTest(str(exc))
        cls.root.withdraw()

    @classmethod
    def tearDownClass(cls):
        cls.root.destroy()

    def setUp(self):
        for target, value in [
            ("tkinter.Toplevel.deiconify", None),
            ("tkinter.Toplevel.lift", None),
            ("prism.updates.login_enabled", False),
            ("prism.panel.desktop.process", "example.exe"),
            ("prism.panel.desktop.windows", {"测试窗口": (7, 8)}),
            ("prism.panel.core.ports", ["COM4"]),
            ("prism.panel.list_inputs", [(3, "模拟输入")]),
            ("prism.panel.preferences.voices", ["模拟声音"]),
            ("prism.panel._work_area", (0, 0, 800, 560)),
            ("tkinter.Toplevel.winfo_fpixels", 144),
        ]:
            self.enterContext(patch(target, return_value=value))
        self.enterContext(
            patch(
                "prism.panel.threading.Thread",
                side_effect=lambda target, daemon: SimpleNamespace(start=target),
            )
        )
        host = self.host = Mock()
        import tempfile
        from pathlib import Path
        host.data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        host.root = self.root
        host.options = Options()
        host.turbo_status = "模拟"
        host.bridge.active = False
        host.core.session = None
        host.core.problem = "未连接"
        host.target = None
        host.actions.entries.return_value = [("site", "example.com")]
        host.history.items = [{"time": "10:12", "outcome": "完成", "title": "测试任务", "steps": ["预演"]}]
        self.panel = Advanced(host)
        self.addCleanup(self.panel.close)
        self.root.update_idletasks()

    def test_navigation_and_scroll(self):
        a = self.panel
        self.assertEqual(len(a.nav), 9)
        for title, button in a.nav.items():
            button.invoke()
            self.root.update_idletasks()
            self.assertEqual(title, a.current)
            self.assertEqual([p for p in a.pages.values() if p.winfo_manager()], [a.pages[title]])
        a._resize(SimpleNamespace(width=518))
        a._region(SimpleNamespace(width=518, height=950))
        self.assertEqual(float(a.scroller.itemcget(a._page_id, "width")), 518)
        self.assertIn("960", str(a.scroller.cget("scrollregion")))
        self.host.bridge.start.assert_not_called()
        self.host.core.connect.assert_not_called()

    def test_preference_validation_and_window_scope(self):
        a = self.panel
        a.vars["talk"].set(a.vars["panel"].get())
        a.save()
        self.assertIn("重复", a.status.get())
        self.host.configure.assert_not_called()
        a.vars["talk"].set("Alt+K")
        a.vars["reduced"].set(True)
        a.vars["automatic_balance"].set(False)
        a.window.set("测试窗口")
        a.device.set("3  模拟输入")
        a.modevar.set("仅预演")
        a.notes.insert("1.0", "偏好简短说明")
        a.save()
        options, target = self.host.configure.call_args.args
        self.assertEqual((target, options.device, options.mode), ((7, 8), 3, "dry-run"))
        self.assertTrue(options.reduced)
        self.assertFalse(options.automatic_balance)
        self.assertEqual(options.talk, "Alt+K")
        self.assertEqual(options.notes, "偏好简短说明")
        self.host._restart.assert_called_once()

    def test_privacy_rejects_sensitive_notes_and_preserves_explicit_input(self):
        a = self.panel
        a.notes.insert("1.0", "测试密码")
        a.save()
        self.host.configure.assert_not_called()
        self.assertIn("敏感", a.status.get())
        self.host.options.device = 9
        with patch("prism.panel.list_inputs", return_value=[]):
            other = Advanced(self.host)
            self.addCleanup(other.close)
            self.assertEqual(other.devices[other.device.get()], 9)

    def test_high_density_and_small_work_areas(self):
        for width, height, dpi in ((800, 540, 96), (1366, 720, 144), (2560, 1376, 192)):
            with (
                self.subTest(width=width, dpi=dpi),
                patch("prism.panel._work_area", return_value=(0, 0, width, height)),
                patch("tkinter.Toplevel.winfo_fpixels", return_value=dpi),
                patch("tkinter.Toplevel.geometry") as geo,
            ):
                panel = Advanced(self.host)
                try:
                    w, h = map(int, geo.call_args.args[0].split("+")[0].split("x"))
                    self.assertLessEqual(w, width - 20)
                    self.assertLessEqual(h, height - 40)
                    self.root.update_idletasks()
                    self.assertLessEqual(panel.nav["MCP 接入"].master.winfo_reqheight(), h - 48)
                finally:
                    panel.close()

    def test_mcp_explicit_and_session_only(self):
        a = self.panel
        a.show("MCP 接入")
        self.host.bridge.start.assert_not_called()
        button = next(w for w in a.pages[a.current].winfo_children() if isinstance(w, tk.Checkbutton))
        button.invoke()
        self.host.bridge.start.assert_called_once()
        button.invoke()
        self.host.close_bridge.assert_called_once()
        self.host.bridge.start.side_effect = OSError()
        button.invoke()
        self.assertFalse(a.mcp.get())

    def test_hardware_gates(self):
        a = self.panel
        a.show("Prism Core")
        self.assertEqual(a.enabled_box.cget("state"), "disabled")
        self.assertEqual(a.external_box.cget("state"), "disabled")
        a.bare.set("完整机芯")
        a.external_box.invoke()
        a.connect()
        self.host.core.connect.assert_called_once_with("COM4", False, True, "关闭")
        session = SimpleNamespace(
            bare=False,
            external=True,
            turn="关闭",
            connected=True,
            held=False,
            enabled=False,
            peak=46,
            message="已连接",
        )
        self.host.core.session = session
        a._device_state()
        self.assertIn("46%", a.hardware_text.cget("text"))
        self.host.core.enable.assert_not_called()
        a.enabled_box.invoke()
        self.host.core.enable.assert_called_once_with(True)
        session.held = True
        a._device_state()
        self.assertEqual(a.enabled_box.cget("state"), "disabled")

    def test_replay_and_deletion(self):
        a = self.panel
        a.log.selection_set(0)
        a.replay()
        self.assertIn("预演", a.details.cget("text"))
        self.host.action.assert_not_called()
        with patch("prism.panel.messagebox.askyesno", return_value=False):
            a.clear(True)
        self.host.history.clear.assert_not_called()
        a.memory_list.selection_set(0)
        a.forget()
        self.host.actions.forget.assert_called_once_with("site", "example.com")
