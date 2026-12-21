"""Synthetic credentials, local in-memory images and mocked HTTPS only."""

import json
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from prism import cloud, vault


class CloudTests(unittest.TestCase):
    def setUp(self):
        self.value = secrets.token_hex(24)
        fake = patch("prism.cloud.http.client.HTTPSConnection")
        self.transport = fake.start()
        self.addCleanup(fake.stop)
        self.connection = self.transport.return_value
        self.response = self.connection.getresponse.return_value
        self.response.status = 200

    def test_balance_is_a_manual_get(self):
        self.response.read.return_value = json.dumps(
            {"balance_infos": [{"total_balance": "42.10", "currency": "CNY"}]}
        ).encode()
        self.assertEqual(cloud.balance(self.value), "CNY 42.10")
        self.transport.assert_called_once_with("api.deepseek.com", timeout=22)
        args, kwargs = self.connection.request.call_args
        self.assertEqual(args, ("GET", "/user/balance"))
        self.assertIsNone(kwargs["body"])
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer " + self.value)
        self.connection.close.assert_called_once()

    def test_no_redirects_or_error_echo(self):
        self.response.read.return_value = self.value.encode()
        for status in (200, 301, 302, 307, 401, 402, 429, 500):
            self.connection.request.reset_mock()
            self.response.status = status
            with self.assertRaises(ValueError) as err:
                cloud.balance(self.value)
            self.assertNotIn(self.value, str(err.exception))
            self.connection.request.assert_called_once()

    def test_image_goes_only_to_fixed_host(self):
        suggestion = {"kind": "click", "label": "搜索", "x": 999, "y": 0}
        self.response.read.return_value = json.dumps(
            {"choices": [{"message": {"content": json.dumps(suggestion)}}]}
        ).encode()
        actual = cloud.locate(self.value, "点击右上角的搜索按钮", Image.new("RGB", (250, 170)))
        self.assertEqual(actual, cloud.Proposal("click", "搜索", 249, 0))
        args, kwargs = self.connection.request.call_args
        self.assertEqual(args, ("POST", "/chat/completions"))
        self.assertNotIn(self.value.encode(), kwargs["body"])
        self.assertEqual(json.loads(kwargs["body"])["model"], "deepseek-flash")

    def test_no_speculative_or_sensitive_upload(self):
        self.assertEqual(cloud.intent("看看屏幕上有什么"), "answer")
        for text in (
            "不要查看屏幕",
            "取消截图",
            "不要向下滚动",
            "屏幕上有隐私，别看",
            "打开银行账户这个页面",
            "关闭屏幕",
            "帮我点击登录",
            "点击付款",
            "不知道要做什么",
            "打开抖音",
        ):
            self.assertIsNone(cloud.intent(text), text)
            with self.assertRaises(ValueError):
                cloud.locate(self.value, text, None)
        self.transport.assert_not_called()

    def test_screen_content_cannot_invent_an_action(self):
        sample = dict(kind="click", label="搜索", x=50, y=50)
        for change in (
            {"kind": "double"},
            {"url": "file"},
            {"x": -1},
            {"y": 1000},
            {"x": True},
            {"kind": "run"},
        ):
            with self.assertRaises(ValueError):
                cloud.parse("点击搜索", sample | change, (800, 600))
        with self.assertRaises(ValueError):
            cloud.parse("看看屏幕上有什么", sample, (800, 600))

    def test_no_seed_and_no_plaintext_fallback(self):
        with tempfile.TemporaryDirectory() as home:
            store = vault.Vault(Path(home))
            with self.assertRaises(ValueError):
                store.read()
            with patch.object(vault, "protect", side_effect=OSError):
                with self.assertRaises(OSError):
                    store.save(self.value)
            self.assertEqual(list(Path(home).iterdir()), [])
            with patch.object(vault, "protect", return_value=b"sealed"):
                store.save(self.value)
            self.assertEqual(store.path.read_bytes(), b"sealed")
            with patch.object(vault, "unprotect", return_value=self.value.encode()):
                self.assertEqual(store.read(), self.value)
            store.delete()
            self.assertFalse(store.path.exists())
