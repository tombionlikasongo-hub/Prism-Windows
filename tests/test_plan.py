"""Scripted JSON-RPC transport only. No executable, account or model is used."""

import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from prism import cloud, plan, providers


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.frame = "data:image/jpeg;base64,AA=="
        self.data = {
            "messages": [
                {"content": "stay safe"},
                {
                    "content": [
                        {"type": "text", "text": "private prompt"},
                        {"type": "image_url", "image_url": {"url": self.frame}},
                    ]
                },
            ]
        }
        self.started = {
            "modelProvider": "openai",
            "thread": {"modelProvider": "openai", "ephemeral": True, "id": "t"},
            "sandbox": {"type": "readOnly", "networkAccess": False},
            "isolatedDynamicTools": True,
            "cwd": str(self.root),
            "approvalPolicy": "on-request",
        }
        self.account = {"account": {"type": "chatgpt"}}
        self.config = {"config": {"model_provider": "openai"}}
        self.completed = [
            {"id": 5, "result": {"turn": {"id": "u"}}},
            {
                "method": "item/completed",
                "params": {
                    "threadId": "t",
                    "turnId": "u",
                    "item": {"type": "agentMessage", "text": '{"kind":"answer","label":"ok"}'},
                },
            },
            {
                "method": "turn/completed",
                "params": {"threadId": "t", "turn": {"id": "u", "status": "completed"}},
            },
        ]

    def run_session(self):
        packets = [
            {"id": i, "result": r} for i, r in enumerate([{}, self.account, self.config, self.started], 1)
        ]
        self.pipe = SimpleNamespace(
            stdin=io.BytesIO(),
            stdout=io.BytesIO(b"".join(json.dumps(p).encode() + b"\n" for p in packets + self.completed)),
        )
        return plan.Protocol(self.pipe).run(self.root, "", self.data)

    def test_server_confirmation_before_task(self):
        self.assertIn("ok", self.run_session()["choices"][0]["message"]["content"])
        lines = self.pipe.stdin.getvalue().decode().splitlines()
        self.assertNotIn("private prompt", "".join(lines[:-1]))
        self.assertNotIn(self.frame, "".join(lines[:-1]))
        self.assertIn(self.frame, lines[-1])
        params = json.loads(lines[-2])["params"]
        self.assertTrue(params["isolatedDynamicTools"] and params["ephemeral"])
        self.assertEqual(params["dynamicTools"], [])
        self.assertEqual(params["modelProvider"], "openai")

    def test_no_prompt_when_isolation_or_provider_not_verified(self):
        for change in [
            {"isolatedDynamicTools": False},
            {"isolatedDynamicTools": None},
            {"modelProvider": "local"},
            {"sandbox": {"type": "dangerFullAccess"}},
            {"thread": {"modelProvider": "openai", "ephemeral": False, "id": "t"}},
        ]:
            original = self.started.copy()
            self.started.update(change)
            with self.assertRaises(ValueError):
                self.run_session()
            self.assertNotIn(b"private prompt", self.pipe.stdin.getvalue())
            self.started = original

    def test_reject_external_endpoints_and_api_auth(self):
        for key in ("openai_base_url", "chatgpt_base_url"):
            self.config = {"config": {key: "https://other.invalid"}}
            with self.assertRaises(ValueError):
                self.run_session()
            self.assertNotIn(b"thread/start", self.pipe.stdin.getvalue())
        self.account = {"account": {"type": "apiKey"}}
        with self.assertRaises(ValueError):
            self.run_session()
        self.assertNotIn(b"config/read", self.pipe.stdin.getvalue())

    def test_no_prompt_with_web_search_or_forced_api_login(self):
        for config in ({"web_search": "live"}, {"forced_login_method": "api"}):
            self.config = {"config": config}
            with self.assertRaises(ValueError):
                self.run_session()
            self.assertNotIn(b"private prompt", self.pipe.stdin.getvalue())

    def test_tool_requests_rejected(self):
        self.completed.insert(1, {"method": "item/commandExecution/requestApproval", "id": 72, "params": {}})
        with self.assertRaises(ValueError):
            self.run_session()
        self.assertIn(b"not permitted", self.pipe.stdin.getvalue())

    def test_no_key_environment_and_no_exec(self):
        binary = self.root / "codex.exe"
        with (
            patch.dict(os.environ, {"SystemRoot": "C:/Windows", "OPENAI_API_KEY": "fake-value"}),
            patch.object(plan, "executable", return_value=binary),
            patch.object(plan.subprocess, "Popen") as popen,
            patch.object(plan, "Protocol") as protocol,
            patch.object(providers, "_secret") as secret,
        ):
            protocol.return_value.run.return_value = {
                "choices": [{"message": {"content": '{"kind":"answer","label":"ok"}'}}]
            }
            session = providers.session(self.root, "chatgpt")
            self.assertEqual(cloud.propose(session(), "看看屏幕", Image.new("RGB", (5, 5)), []).label, "ok")
            args = popen.call_args.args[0]
            self.assertEqual(args[1:3], ["app-server", "--stdio"])
            self.assertNotIn("exec", args)
            kwargs = popen.call_args.kwargs
            self.assertFalse(kwargs["shell"])
            self.assertNotIn("OPENAI_API_KEY", kwargs["env"])
            self.assertFalse(kwargs["cwd"].exists())
            secret.assert_not_called()
