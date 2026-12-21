"""Offline tasks. Synthetic frames and credentials only, no real OS input."""

import os
import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch

from PIL import Image

from prism import agent, cloud
from prism.actions import Actions
from prism.agent import Runner, Step, can_plan


class AgentTests(unittest.TestCase):
    def setUp(self):
        self.data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.actions = Actions(self.data)
        self.frame = Image.new("RGB", (900, 600))
        self.ticket = Event()
        self.capture = Mock(return_value=self.frame)
        self.auth = Mock(return_value=True)
        self.key = Mock(return_value="unit-test-only")
        self.scope = Mock(return_value=True)
        self.runner = Runner(
            self.actions,
            capture=self.capture,
            authorize=self.auth,
            status=Mock(),
            cancelled=self.ticket,
            key=self.key,
            scope=self.scope,
            preferences="使用简体中文",
        )
        self.enterContext(patch.object(self.ticket, "wait", side_effect=lambda _: self.ticket.is_set()))
        self.propose = self.enterContext(patch.object(cloud, "propose"))
        self.website = self.enterContext(patch.object(cloud, "website"))
        self.launch = self.enterContext(patch.object(agent.win, "_launch"))
        self.start = self.enterContext(patch.object(os, "startfile", create=True))
        self.dns = self.enterContext(patch.object(agent.win, "_public_dns"))
        self.cursor = self.enterContext(patch.object(agent.win, "cursor_position", return_value=(3, 4)))
        self.foreground = self.enterContext(patch.object(agent.win, "_foreground", return_value=99))
        for method in ("type_text", "press_key", "click_at", "drag", "scroll_at", "_press"):
            setattr(self, method, self.enterContext(patch.object(agent.win, method)))

    def test_local_compound_without_network_or_image(self):
        self.runner.key = None
        text = "请打开抖音，再向下刷三个视频，然后切换到下一个标签页"
        self.assertTrue(can_plan(text, self.actions, False))
        self.assertIn("3 步", self.runner.run(text))
        self.start.assert_called_once_with("https://www.douyin.com/")
        self.assertEqual(self.scroll_at.call_count, 3)
        self._press.assert_called_once_with((17, 9))
        self.assertEqual([c.args[2] for c in self.auth.call_args_list], ["none"] * 3)
        self.key.assert_not_called()
        self.capture.assert_not_called()

    def test_dry_run_is_not_permission(self):
        self.runner.run("打开我的微信，然后点击这里，然后按下回车", dry_run=True)
        self.assertEqual(self.auth.call_count, 3)
        self.assertEqual(self.auth.call_args_list[1].args[0].x, 3)
        self.launch.assert_not_called()
        self.click_at.assert_not_called()
        self.press_key.assert_not_called()
        self.assertFalse(self.actions.entries())
        self.propose.return_value = cloud.Proposal("click", "搜索框", 30, 20)
        self.runner.run("搜索春天，然后点击发送", dry_run=True)
        self.propose.assert_called_once()
        self.click_at.assert_not_called()
        self.assertEqual(list(self.data.iterdir()), [])

    def test_preflight_blocks_whole_task_without_side_effects(self):
        for text in (
            "打开浏览器然后输入密码",
            "打开微信，再发送验证码",
            "点击登录",
            "把 API Key 粘贴到终端",
            "打开记事本并输入sk-12345678",
            "不要点击窗口",
            "点击这里然后打开powershell",
            "打开某个未知工具",
            "打开银行账户页面",
            "点击运行脚本",
            "点击确定并安装程序",
            "打开记事本，然后输入https://internal.lan",
            "输入cmd.exe",
            "打开文件，然后重启",
            "输入10000000001",
            "输入a@b.org",
            "打开微信然后帮我看看我家住址",
            "关闭屏幕",
        ):
            with self.subTest(text):
                self.assertFalse(can_plan(text, self.actions, True))
                with self.assertRaises(ValueError):
                    self.runner.run(text)
        self.assertFalse(can_plan("打开微信然后点击搜索栏", self.actions, False))
        self.launch.assert_not_called()
        self.capture.assert_not_called()
        self.key.assert_not_called()

    def test_negation_stops_before_frame_or_credential(self):
        for text in ("别滚动", "请别往下滚动", "别 滚 动", "取消点击", "取消发送", "打开微信，然后取消发送"):
            with self.subTest(text=text):
                self.assertFalse(can_plan(text, self.actions, True))
                with self.assertRaises(ValueError):
                    self.runner.run(text)
        self.capture.assert_not_called()
        self.key.assert_not_called()
        self.auth.assert_not_called()
        self.launch.assert_not_called()
        self.propose.assert_not_called()

    def test_manual_when_either_instruction_or_target_is_consequential(self):
        self.auth.return_value = False
        for target in (
            "签合约",
            "合約",
            "缴费",
            "交费",
            "繳費",
            "转出",
            "确认转出",
            "打赏",
            "确认打赏",
            "结清",
            "确认按钮",
            "继续按钮",
            "提交按钮",
            "提交",
            "確定按鈕",
        ):
            for command, label in ((target, "蓝色按钮"), ("蓝色按钮", target)):
                with self.subTest(command=command, label=label):
                    self.propose.return_value = cloud.Proposal("click", label, 80, 15)
                    self.runner.run("点击" + command)
                    self.assertEqual(self.auth.call_args.args[2], "manual")
        self.click_at.assert_not_called()

    def test_pointer_alone_never_allows_voice_authorization(self):
        self.auth.return_value = False
        for text in (
            "点击这里",
            "双击这里",
            "点一下这里",
            "点击鼠标位置",
            "双击鼠标位置",
            "点击鼠标所在位置",
        ):
            self.runner.run(text)
            self.assertEqual(self.auth.call_args.args[2], "manual", text)
        self.click_at.assert_not_called()
        self.propose.assert_not_called()

    def test_manual_approval_for_every_financial_and_contract_step(self):
        self.propose.return_value = cloud.Proposal("click", "签约按钮", 88, 45)
        self.runner.run("打开我的微信，然后点击签约按钮")
        self.assertEqual([c.args[2] for c in self.auth.call_args_list], ["manual", "manual"])
        self.click_at.assert_called_once_with(88, 45)
        self.auth.return_value = False
        self.propose.return_value = cloud.Proposal("click", "确认付款", 55, 10)
        self.runner.run("点击付款")
        self.assertEqual(self.auth.call_args.args[2], "manual")
        self.click_at.assert_called_once()

    def test_screen_elevation_and_ordinary_click(self):
        for task, label, risk in (
            ("点击发送", "发送按钮", "ordinary"),
            ("点击删除", "删除按钮", "ordinary"),
            ("点击下一步", "下一步", "manual"),
            ("点击蓝色图标", "蓝色图标", "ordinary"),
        ):
            self.propose.return_value = cloud.Proposal("click", label, 80, 15)
            self.runner.run(task)
            self.assertIs(self.auth.call_args.args[1], self.frame)
            self.assertEqual(self.auth.call_args.args[2], risk)
        self.propose.return_value = cloud.Proposal("click", "蓝色图标", 80, 15, risk="manual")
        self.runner.run("点击蓝色图标")
        self.assertEqual(self.auth.call_args.args[2], "manual")

    def test_visual_task_reobserves_and_does_not_replay(self):
        self.propose.side_effect = [
            cloud.Proposal("wait", "加载中"),
            cloud.Proposal("click", "搜索框", 34, 55),
            cloud.Proposal("type", "搜索词", value="蓝天"),
            cloud.Proposal("key", "提交搜索", value="enter", done=True),
        ]
        result = self.runner.run("打开抖音，然后搜索蓝天")
        self.assertIn("4 步", result)
        self.start.assert_called_once()
        self.click_at.assert_called_once_with(34, 55)
        self.type_text.assert_called_once_with("蓝天")
        self.press_key.assert_called_once_with("enter")
        self.assertEqual(self.capture.call_count, 4)
        self.assertEqual(self.propose.call_args.args[-1], "使用简体中文")
        self.assertNotIn("蓝天", str(self.runner.history))
        self.assertNotIn("蓝天", (self.data / "shortcuts.json").read_text(encoding="utf-8"))

    def test_scrolling_to_find_a_requested_click_is_not_completion(self):
        self.propose.side_effect = [
            cloud.Proposal("down", "寻找设置按钮", 20, 30),
            cloud.Proposal("click", "设置按钮", 20, 90),
        ]
        self.runner.run("点击设置按钮")
        self.scroll_at.assert_called_once_with(20, 30, -360)
        self.click_at.assert_called_once_with(20, 90)

    def test_open_search_play_first_video(self):
        text = "打开抖音，搜索人工智能，然后播放第一个视频"
        self.assertTrue(can_plan(text, self.actions, True))
        self.assertFalse(can_plan(text, self.actions, False))
        self.propose.side_effect = [
            cloud.Proposal("click", "搜索框", 50, 15),
            cloud.Proposal("type", "输入关键词", value="人工智能"),
            cloud.Proposal("key", "搜索", value="enter", done=True),
            cloud.Proposal("click", "第一个视频", 193, 200, done=True),
        ]
        self.assertIn("5 步", self.runner.run(text))
        self.start.assert_called_once_with("https://www.douyin.com/")
        self.assertEqual(
            [c.args[1] for c in self.propose.call_args_list], ["搜索人工智能"] * 3 + ["播放第一个视频"]
        )
        self.assertEqual(self.click_at.call_args_list[0].args, (50, 15))
        self.assertEqual(self.click_at.call_args_list[1].args, (193, 200))
        self.type_text.assert_called_once_with("人工智能")
        self.press_key.assert_called_once_with("enter")
        self.assertEqual([c.args[2] for c in self.auth.call_args_list], ["none"] + ["ordinary"] * 4)

    def test_checkout_actions_need_manual_approval(self):
        for text in ("加入购物车", "立即抢购", "开通会员", "确认收货", "选择订金", "自动续订", "拍下"):
            self.propose.return_value = cloud.Proposal("click", text, 1, 2)
            self.runner.run("点击" + text)
            self.assertEqual(self.auth.call_args.args[2], "manual", text)

    def test_model_cannot_gain_new_authority_from_screen_content(self):
        for task, prop in (
            ("看看屏幕上有什么", cloud.Proposal("click", "搜索", 80, 8)),
            ("搜索蓝天", cloud.Proposal("type", "搜索词", value="广告")),
            ("搜索蓝天", cloud.Proposal("type", "密码", value="蓝天")),
            ("点击搜索框", cloud.Proposal("key", "回车", value="enter")),
            ("点击搜索框", cloud.Proposal("click", "立即删除", 0, 0)),
            ("点击搜索框", cloud.Proposal("click", "付款", 0, 0)),
            ("点击搜索框", cloud.Proposal("drag", "搜索框", 0, 0, 99, 99)),
            ("点击搜索框", cloud.Proposal("click", "搜索框", 900, 0)),
            ("点击搜索框", cloud.Proposal("click", "搜索框", 1, 1, risk="blocked")),
        ):
            with self.subTest(task=task, prop=prop):
                self.propose.return_value = prop
                with self.assertRaises(ValueError):
                    self.runner.run(task)
        self.auth.assert_not_called()
        self.type_text.assert_not_called()
        self.click_at.assert_not_called()
        self.press_key.assert_not_called()

    def test_answer_is_not_an_action(self):
        self.propose.return_value = cloud.Proposal("answer", "这是一个空窗口。")
        self.assertEqual(self.runner.run("屏幕上有什么"), "这是一个空窗口。")
        self.auth.assert_not_called()

    def test_website_resolver_has_no_screen_and_learns_only_after_success(self):
        self.website.return_value = "www.notion.com"
        self.auth.return_value = False
        self.runner.run("打开 Notion 官网")
        self.start.assert_not_called()
        self.assertFalse(self.actions.entries())
        self.auth.return_value = True
        self.runner.run("打开 Notion 官网")
        self.assertEqual(self.auth.call_args.args[2], "ordinary")
        self.start.assert_called_once_with("https://www.notion.com/")
        self.dns.assert_called_once_with("www.notion.com")
        self.capture.assert_not_called()
        self.runner.key = None
        self.runner.run("打开 Notion 官网")
        self.assertEqual(self.start.call_count, 2)
        self.assertEqual(self.website.call_count, 2)

    def test_cancel_and_scope_changes_abort_before_dispatch(self):
        self.auth.side_effect = lambda *_: self.ticket.set() or True
        self.runner.run("打开我的微信")
        self.launch.assert_not_called()
        self.ticket.clear()
        self.auth.side_effect = None
        self.propose.side_effect = lambda *_: (
            setattr(self.scope, "return_value", False) or cloud.Proposal("click", "搜索", 25, 1)
        )
        self.runner.run("点击搜索栏")
        self.click_at.assert_not_called()
        self.scope.return_value = True
        self.runner.bound = True
        with self.assertRaisesRegex(ValueError, "单窗口"):
            self.runner.run("打开抖音")
        self.start.assert_not_called()

    def test_stop_after_uncertain_answer_or_changed_scope_during_dns(self):
        self.propose.return_value = cloud.Proposal("answer", "没有找到搜索框。")
        self.runner.run("搜索蓝天，然后打开计算器")
        self.launch.assert_not_called()
        self.dns.side_effect = lambda *_: setattr(self.scope, "return_value", False)
        self.runner.run("打开www.example.com")
        self.start.assert_not_called()
        self.assertFalse(self.actions.entries())

    def test_limit_time_budget_and_duplicate_jitter(self):
        self.runner.timeout = 0
        self.assertIn("超时", self.runner.run("打开抖音"))
        self.start.assert_not_called()
        self.runner.timeout = 15
        self.runner.max_steps = 1
        self.propose.return_value = cloud.Proposal("click", "搜索框", 200, 300)
        self.assertIn("上限", self.runner.run("搜索蓝天"))
        self.click_at.assert_called_once()
        self.runner.max_steps = 5
        self.propose.side_effect = [
            cloud.Proposal("click", "搜索框", 90, 80),
            cloud.Proposal("click", "重新点击", 92, 75),
        ]
        self.assertIn("重复", self.runner.run("搜索蓝天"))
        self.assertEqual(self.click_at.call_count, 2)

    def test_mcp_manual_only_geometry_and_validation(self):
        steps = [
            Step("double", "选择文档", 3, 4),
            Step("drag", "移动", 30, 40, 80, 90),
            Step("scroll", "翻页", 40, 50, value="-360"),
            Step("key", "回车", value="enter"),
            Step("type", "输入", value="你好，世界"),
        ]
        self.runner.run_steps(steps, dry_run=True)
        self.click_at.assert_not_called()
        self.type_text.assert_not_called()
        self.auth.reset_mock()
        self.runner.run_steps(steps)
        self.assertTrue(all(c.args[2] == "manual" for c in self.auth.call_args_list))
        self.assertEqual(self.auth.call_count, 5)
        self.assertEqual(self.click_at.call_count, 2)
        self.drag.assert_called_once_with(30, 40, 80, 90, self.ticket)
        self.press_key.assert_called_once_with("enter")
        self.type_text.assert_called_once_with("你好，世界")
        self.scroll_at.assert_called_once_with(40, 50, -360)
        self.key.assert_not_called()
        self.assertFalse(self.actions.entries())

    def test_reject_bad_mcp_batch_before_any_action(self):
        for bad in (
            Step("app", "程序", value="计算器"),
            Step("key", "热键", value="win+r"),
            Step("click", "点击", True, 5),
            Step("click", "点击", -1, 5),
            Step("drag", "拖动", 1, 2),
            Step("type", "输入", value="a\nb"),
            Step("type", "输入", value="cmd.exe"),
            Step("type", "输入", value="javascript:alert(1)"),
            Step("type", "密码", value="hello"),
            Step("scroll", "滚动", 1, 2, value="99999"),
            Step("type", "输入", value="ls | bash"),
        ):
            with self.assertRaises(ValueError):
                self.runner.run_steps([Step("click", "点击", 1, 2), bad])
        self.click_at.assert_not_called()
        self.capture.assert_not_called()


if __name__ == "__main__":
    unittest.main()
