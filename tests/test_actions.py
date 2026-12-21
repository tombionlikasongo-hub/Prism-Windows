"""Simulated Windows targets. Never start programs, touch the live desktop, or use DNS."""

from __future__ import annotations

import ctypes
import json
import os
import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import call, patch

from prism import actions as a


class ActionsTests(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name).resolve()
        self.private = self.root / "prism"
        self.engine = a.Actions(self.private)
        self.cancelled = Event()

    def plan(self, text, kind, target=None, count=1):
        p = self.engine.plan(text)
        self.assertIsNotNone(p, text)
        self.assertEqual(p.kind, kind, text)
        if target is not None:
            self.assertEqual(p.target, target, text)
        self.assertEqual(p.count, count)
        self.assertTrue(p.label)
        return p

    def test_spoken_launch_and_folders(self):
        for text, app in [
            ("打开我的微信", "微信"),
            ("请帮我打开一下我的计算器。", "计算器"),
            ("打开企业微信", "企业微信"),
            ("打开我的腾讯会议", "腾讯会议"),
            ("打開飛書", "飞书"),
            ("切换到 QQ", "QQ"),
            ("打开谷歌浏览器", "Chrome"),
            ("启动 Microsoft Edge", "Edge"),
            ("打开我的浏览器", "浏览器"),
            ("open WeChat", "微信"),
            ("打开记事本", "记事本"),
            ("打开设置", "设置"),
        ]:
            self.plan(text, "app", app)
        for text, name in [
            ("打开我的下载文件夹", "下载"),
            ("打开我的文稿", "文档"),
            ("打开桌面", "桌面"),
            ("打开我的桌面文件夹", "桌面"),
            ("打开图片文件夹", "图片"),
            ("打开视频文件夹", "视频"),
        ]:
            self.plan(text, "folder", name)
        self.assertFalse(self.private.exists())

    def test_no_remote_effects_until_commit(self):
        with (
            patch.object(a.socket, "getaddrinfo", return_value=[(2, 1, 6, "", ("1.1.1.1", 443))]) as dns,
            patch.object(os, "startfile", create=True) as start,
        ):
            self.plan("打开我的浏览器，然后打开抖音", "site", "www.douyin.com")
            self.plan("打开油管", "site", "www.youtube.com")
            self.plan("打开 YouTube", "site", "www.youtube.com")
            self.plan("打开GitHub", "site", "github.com")
            p = self.plan("打开 https://www.python.org/", "site", "www.python.org")
            self.assertFalse(self.private.exists())
            dns.assert_not_called()
            start.assert_not_called()
            self.engine.execute(p, self.cancelled)
            dns.assert_called_once()
            start.assert_called_once_with("https://www.python.org/")

    def test_reject_malformed_links_paths_and_executables(self):
        for suffix in [
            "https://127.0.0.1",
            "https://[::1]/",
            "https://local",
            "https://host.internal/",
            "192.168.0.1",
            "localhost.lan",
            "https://foo.123/",
            "http://www.python.org",
            "http://user:password@local",
            "javascript:example()",
            "https://evil.zip",
            "https://site.com/path",
            "https://site.com:9000",
            "https://site.com/?q=abc",
            "https://site.com./",
            "https://evil%2fsite.com",
            "https://site.com#hash",
            "https://host.localtest.me",
            "https://127.0.0.1.nip.io",
            "https://xn--h-bga.com",
            "file:///etc",
            r"C:\Temp\test.bat",
            r"\\unc\public\file.txt",
            "foo.ps1",
            "foo.exe",
            "x.bat",
            "y.msi",
            "桌面上的工具.exe",
            "桌面上的报告.pdf.lnk",
            "桌面上的工具.cmd.pdf",
            "桌面上的工作簿.xlsm",
            "桌面上的../报告.pdf",
            "桌面上的文件夹",
            "桌面上的伪装.url",
        ]:
            with self.subTest(suffix=suffix):
                self.plan("打开" + suffix, "blocked")

    def test_dns_local_and_cancel_during_resolution(self):
        p = self.plan("打开www.python.org", "site")
        with patch.object(os, "startfile", create=True) as start:
            for ip in ("127.0.0.1", "fe80::1", "::ffff:192.168.1.2", "10.0.0.8", "224.1.2.3"):
                with patch.object(a.socket, "getaddrinfo", return_value=[(0, 0, 0, "", (ip, 443))]):
                    with self.assertRaises(ValueError):
                        self.engine.execute(p, self.cancelled)
            with patch.object(a, "_public_dns", side_effect=lambda host: self.cancelled.set()):
                self.engine.execute(p, self.cancelled)
            start.assert_not_called()
        self.assertFalse(self.private.exists())

    def test_sensitive_compound_and_targeted_asks_are_not_shortcuts(self):
        for text in [
            "打开我的微信然后发送消息",
            "打开微信，转账100元",
            "点击确认付款",
            "打开合同并签字",
            "打开桌面上的支付说明.pdf",
            "打开密码管理器",
            "打开桌面我的个人信息.pdf",
            "打开桌面的账单.xlsx",
            "打开个人资料",
            "请打开我的微信再帮我转发给别人",
            "打开抖音然后搜索关键词",
            "打开系统设置并关闭防火墙",
            "点击文件传输助手",
            "打开桌面上的计划.pdf并删除",
            "切换到微信取消",
            "打开下载文件夹里的报告.pdf",
            "打开微信里的年会这个Word文档",
            "打开未知软件",
            "打开浏览器然后登录账号",
            "点击这里并点击那里",
            "打开我的微信。算了",
        ]:
            self.assertIsNone(self.engine.plan(text), text)

    def test_remember_only_successful_typed_targets(self):
        with patch.object(a, "_launch") as launch, patch.object(os, "startfile", create=True) as start:
            p = self.plan("请帮我打开我的谷歌浏览器", "app")
            self.engine.execute(p, self.cancelled)
            launch.assert_called_once_with("Chrome")
            self.engine.execute(self.plan("打开抖音", "site"), self.cancelled)
            start.assert_called_once_with("https://www.douyin.com/")
            self.engine = a.Actions(self.private)
            self.plan("打开我的浏览器", "app", "Chrome")
            self.plan("打开上次的网站", "site", "www.douyin.com")
            launch.side_effect = OSError("test")
            with self.assertRaises(OSError):
                self.engine.execute(self.plan("打开 Edge", "app"), self.cancelled)
            self.plan("打开我的浏览器", "app", "Chrome")
        saved = json.loads((self.private / "shortcuts.json").read_text(encoding="utf-8"))
        self.assertEqual(saved, [["site", "www.douyin.com"], ["app", "Chrome"]])
        self.engine.clear()
        self.engine = a.Actions(self.private)
        self.plan("打开浏览器", "app", "浏览器")
        self.plan("打开上次的网站", "blocked")

    def test_local_website_alias_index_and_selective_forget(self):
        with patch.object(a, "_public_dns"), patch.object(os, "startfile", create=True):
            self.engine.execute(
                self.plan("打开www.example.com", "site"), self.cancelled, site_alias="示范站点"
            )
        file = self.private / "shortcuts.json"
        stored = file.read_text(encoding="utf-8")
        self.assertNotIn("示范站点", stored)
        self.assertNotIn("打开", stored)
        self.engine = a.Actions(self.private)
        self.plan("打开示范站点官网", "site", "www.example.com")
        self.engine.set_enabled(False)
        self.assertIsNone(self.engine.plan("打开示范站点"))
        with patch.object(a, "_launch"):
            self.engine.execute(self.plan("打开微信", "app"), self.cancelled)
        self.assertEqual(file.read_text(encoding="utf-8"), stored)
        self.engine.set_enabled(True)
        alias = next(e for e in self.engine.entries() if e[0] == "alias")
        self.engine.forget(*alias)
        self.assertIsNone(self.engine.plan("打开示范站点"))
        self.plan("打开上次的网站", "site", "www.example.com")
        self.engine.forget("site", "www.example.com")
        self.assertFalse(file.exists())

    def test_application_recall_never_stores_an_utterance(self):
        with patch.object(a, "_launch"):
            self.engine.execute(self.plan("请帮我打开我的微信", "app"), self.cancelled)
        self.plan("打开上次的应用", "app", "微信")
        self.assertEqual(self.engine.entries(), [("app", "微信")])
        self.engine.forget("app", "微信")
        self.plan("打开上次的应用", "blocked")

    def test_unicode_batch_without_clipboard(self):
        with patch.object(a, "_send") as send:
            a.type_text("中文🙂")
            events = send.call_args.args[0]
            self.assertEqual([e.payload.ki.dwFlags for e in events], [4, 6] * 4)
            units = b"".join(e.payload.ki.wScan.to_bytes(2, "little") for e in events[::2])
            self.assertEqual(units.decode("utf-16-le"), "中文🙂")
            with self.assertRaises(ValueError):
                a.type_text("two\nlines")
            with self.assertRaises(ValueError):
                a.press_key("win+r")
            send.assert_called_once()

    def test_do_not_replay_forged_targets(self):
        self.private.mkdir()
        fake = [["click", "100 200"], ["app", "cmd"], ["site", "file://bad"], ["key", "delete"]]
        (self.private / "shortcuts.json").write_text(json.dumps(fake), encoding="utf-8")
        self.engine = a.Actions(self.private)
        self.plan("打开上次的网站", "blocked")
        with patch.object(a, "_launch") as launch, patch.object(os, "startfile", create=True) as start:
            for kind, forged in fake:
                with self.assertRaises(ValueError):
                    self.engine.execute(a.Plan(kind, "fake", forged), self.cancelled)
            launch.assert_not_called()
            start.assert_not_called()

    def test_clear_during_action_never_revives_entry(self):
        with patch.object(a, "_launch", side_effect=lambda _: self.engine.clear()):
            self.engine.execute(self.plan("打开我的微信", "app"), self.cancelled)
        self.assertFalse((self.private / "shortcuts.json").exists())

    def test_documents_filtered_and_never_persisted(self):
        doc = self.root / "计划.docx"
        doc.touch()
        (self.root / "计划.pdf").touch()
        (self.root / "计划.png").touch()
        with (
            patch.object(a, "_folder", return_value=self.root),
            patch.object(os, "startfile", create=True) as start,
        ):
            for text in ("打开我桌面上的计划这个Word文档", "打开我的计划这个 Word 文档", "打开我的计划.docx"):
                self.engine.execute(self.plan(text, "document"), self.cancelled)
            self.assertEqual(start.call_args_list, [call(str(doc))] * 3)
            with self.assertRaisesRegex(ValueError, "多个"):
                self.engine.execute(self.plan("打开我的桌面上的计划", "document"), self.cancelled)
            self.assertFalse(self.private.exists())
            with self.assertRaises(ValueError):
                self.engine.execute(self.plan("打开我桌面上的计划这个Excel表格", "document"), self.cancelled)

    def test_hidden_links_and_dates(self):
        for bad in (".计划.pdf", "计划.bat.pdf", "计划.msi.pdf"):
            (self.root / bad).touch()
        (self.root / "2025计划.pdf").touch()
        with self.assertRaises(ValueError):
            a._desktop(self.root, "2026计划.pdf")
        with self.assertRaises(ValueError):
            a._desktop(self.root, "计划.pdf")
        with self.assertRaises(ValueError):
            a._desktop(self.root, "../计划.pdf")
        folder = self.root / "私人"
        folder.mkdir()
        (folder / "计划.pdf").touch()
        try:
            (self.root / "计划.pdf").symlink_to(folder / "计划.pdf")
        except OSError:
            return  # Windows may require Developer Mode to make test symlinks.
        with self.assertRaises(ValueError):
            a._desktop(self.root, "计划.pdf")

    def test_pointer_click_requires_ui_confirmation(self):
        for phrase, n in (("点击这里", 1), ("双击鼠标位置", 2)):
            with self.assertRaisesRegex(ValueError, "确认"):
                self.engine.execute(self.plan(phrase, "click", count=n), self.cancelled)

    def test_pages_tabs_and_scroll(self):
        with patch.object(a, "_press") as press:
            for s in ("下一个标签页", "上一个标签页", "向下翻一页", "向上翻一页"):
                self.engine.execute(self.plan(s, "key"), self.cancelled)
            self.assertEqual(
                press.call_args_list, [call((17, 9)), call((17, 16, 9)), call((34,)), call((33,))]
            )
        for s in ("下滑视频", "向下滚动", "下一个视频"):
            self.plan(s, "scroll", "-360")
        self.plan("向上滚一点", "scroll", "120")
        self.plan("向下翻页", "key", "向下翻一页")
        self.plan("上一页", "key", "向上翻一页")
        self.plan("切换到前一个标签页", "key", "上一个标签页")
        self.plan("切换到下一个视频", "scroll", "-360")
        self.plan("往下滑动三次", "scroll", "-360", 3)
        self.plan("向下刷21个视频", "blocked")
        self.plan("刷零条视频", "blocked")
        self.plan("向下刷10个视频", "scroll", "-360", 10)
        self.plan("刷十条视频", "scroll", "-360", 10)

    def test_video_count_and_cancel(self):
        with (
            patch.object(a, "_foreground", return_value=13),
            patch.object(a, "cursor_position", return_value=(1, 2)),
            patch.object(self.cancelled, "wait", return_value=False),
            patch.object(a, "scroll_at") as scroll,
        ):
            p = self.plan("向下刷10个视频", "scroll", "-360", 10)
            self.engine.execute(p, self.cancelled)
            self.assertEqual(scroll.call_args_list, [call(1, 2, -360)] * 10)
            self.plan("再滚一次", "scroll", "-360", 1)
            scroll.reset_mock()
            scroll.side_effect = lambda *_: self.cancelled.set()
            self.engine.execute(p, self.cancelled)
            scroll.assert_called_once()
            self.engine.execute(p, self.cancelled)
            scroll.assert_called_once()

    def test_do_not_follow_window_change(self):
        with (
            patch.object(a, "_foreground", side_effect=[1, 1, 2]),
            patch.object(a, "cursor_position", return_value=(1, 2)),
            patch.object(self.cancelled, "wait", return_value=False),
            patch.object(a, "scroll_at") as scroll,
        ):
            self.engine.execute(self.plan("向下刷五个视频", "scroll", count=5), self.cancelled)
            scroll.assert_called_once()
            self.assertFalse(self.private.exists())

    def test_app_activation_uses_one_trusted_path(self):
        app = self.root / "Tencent" / "Weixin" / "Weixin.exe"
        app.parent.mkdir(parents=True)
        app.touch()
        with (
            patch.object(a, "_windows"),
            patch.object(a, "_folder", return_value=self.root),
            patch.object(a, "_registered", return_value=()),
            patch.object(a, "_activate", return_value=True) as activate,
            patch.object(os, "startfile", create=True) as launch,
        ):
            a._launch("微信")
            activate.assert_called_once_with(app.resolve())
            launch.assert_not_called()
            activate.return_value = False
            a._launch("微信")
            launch.assert_called_once_with(str(app.resolve()))

    def test_registry_cannot_redirect_to_untrusted_directory(self):
        folder = self.root / "ProgramFiles"
        folder.mkdir()
        outside = self.root / "Weixin.exe"
        outside.touch()
        wrong = folder / "Different.exe"
        wrong.touch()
        with (
            patch.object(a, "_windows"),
            patch.object(a, "_folder", return_value=folder),
            patch.object(a, "_registered", return_value=(outside, wrong)),
        ):
            with self.assertRaises(ValueError):
                a._application("微信")
        custom = folder / "custom" / "Weixin.exe"
        custom.parent.mkdir()
        custom.touch()
        with (
            patch.object(a, "_windows"),
            patch.object(a, "_folder", return_value=folder),
            patch.object(a, "_registered", return_value=(custom,)),
        ):
            self.assertEqual(a._application("微信"), custom.resolve())

    @unittest.skipUnless(os.name == "nt", "Win32 only")
    def test_windows_resolution_and_query_without_actions(self):
        self.assertTrue(a._application("计算器").is_file())
        for name in a._PROGRAM_FOLDERS:
            self.assertTrue(a._folder(name).is_absolute())
        self.assertEqual(ctypes.sizeof(a._Input), 40)

    def test_win64_input_layout(self):
        if ctypes.sizeof(ctypes.c_void_p) == 8:
            self.assertEqual(ctypes.sizeof(a._Input), 40)
            self.assertEqual(ctypes.sizeof(a._Keyboard), 24)
            self.assertEqual(ctypes.sizeof(a._Mouse), 32)
        with patch.object(a, "_position") as position, patch.object(a, "_send") as send:
            a.click_at(-20, 300)
            position.assert_called_once_with(-20, 300)
            events = send.call_args.args[0]
            self.assertEqual([(e.type, e.payload.mi.dwFlags) for e in events], [(0, 2), (0, 4)])
            a.scroll_at(350, 20, -360)
            wheel = send.call_args.args[0][0]
            self.assertEqual(wheel.payload.mi.dwFlags, 0x800)
            self.assertEqual(ctypes.c_int32(wheel.payload.mi.mouseData).value, -360)
            a._press((17, 16, 9))
            self.assertEqual(
                [(e.payload.ki.wVk, e.payload.ki.dwFlags) for e in send.call_args.args[0]],
                [(17, 0), (16, 0), (9, 0), (9, 2), (16, 2), (17, 2)],
            )


if __name__ == "__main__":
    unittest.main()
