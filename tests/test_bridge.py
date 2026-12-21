"""MCP framing and consent boundaries. No desktop, network or live profile."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import nullcontext
from multiprocessing import AuthenticationError
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from prism import bridge


def request(method, params=None):
    return {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}


def command(name, args):
    return request("tools/call", {"name": name, "arguments": args})


class ProtocolTests(unittest.TestCase):
    def test_initialize_ping_and_list_are_local(self):
        transport = Mock()
        response = bridge.protocol(request("initialize", {"protocolVersion": "2025-06-18"}), transport)
        self.assertEqual(response["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(response["result"]["serverInfo"]["name"], "Prism")
        self.assertIn("tools", response["result"]["capabilities"])
        self.assertEqual(bridge.protocol(request("ping"), transport)["result"], {})
        self.assertIsNone(bridge.protocol({"jsonrpc": "2.0", "method": "notifications/initialized"}, transport))
        tools = bridge.protocol(request("tools/list"), transport)["result"]["tools"]
        expected = {"freefall_" + part for part in (
            "observe", "run_task", "task_status", "tasks", "act", "point", "decide", "stop", "set_mode"
        )}
        self.assertEqual({tool["name"] for tool in tools}, expected)
        self.assertTrue(all(tool["inputSchema"]["additionalProperties"] is False for tool in tools))
        transport.assert_not_called()

    def test_fake_gui_task_and_screenshot(self):
        gui = Mock(side_effect=[{"task_id": 3}, {"width": 4, "jpeg": "AQID"}])
        params = {"text": "打开计算器", "mode": "dry-run"}
        answer = bridge.protocol(command("freefall_run_task", params), gui)["result"]
        gui.assert_called_once_with("freefall_run_task", params)
        self.assertFalse(answer["isError"])
        self.assertEqual(json.loads(answer["content"][0]["text"]), {"task_id": 3})
        content = bridge.protocol(command("freefall_observe", {}), gui)["result"]["content"]
        self.assertEqual(content[1], {"type": "image", "mimeType": "image/jpeg", "data": "AQID"})
        self.assertNotIn("jpeg", json.loads(content[0]["text"]))

    def test_unknown_tools_extra_parameters_and_invalid_types_stay_local(self):
        gui = Mock()
        for name, params in [
            ("freefall_approve", {}), ("freefall_observe", {"auto_approve": True}),
            ("freefall_run_task", {}), ("freefall_run_task", {"text": "a\nb"}),
            ("freefall_run_task", {"text": "a" * 281}), ("freefall_run_task", {"text": ""}),
            ("freefall_run_task", {"text": "打开", "mode": "unknown"}),
            ("freefall_task_status", {"id": 0}), ("freefall_task_status", {"id": True}),
            ("freefall_act", {"lines": []}), ("freefall_act", {"lines": ["press tab"] * 13}),
            ("freefall_act", {"lines": ["press tab\npress enter"]}), ("freefall_act", {"lines": [1]}),
            ("freefall_decide", {"questions": [1]}), ("freefall_decide", {"questions": [{}] * 9}),
            ("freefall_set_mode", {"mode": False}), ("freefall_stop", {"id": 1}),
            ([], {}), ("freefall_tasks", []),
        ]:
            with self.subTest(tool=name):
                response = bridge.protocol(command(name, params), gui)
                self.assertEqual(response["error"]["code"], -32602)
        self.assertEqual(bridge.protocol(request("unknown"), gui)["error"]["code"], -32601)
        gui.assert_not_called()

    def test_invalid_jsonrpc_envelopes_never_reach_transport(self):
        gui = Mock(return_value={"ok": True})
        base = command("freefall_stop", {})
        missing_version = dict(base)
        del missing_version["jsonrpc"]
        cases = [missing_version, base | {"jsonrpc": "1.0"}, base | {"jsonrpc": 2}]
        cases += [base | {"id": bad} for bad in [False, True, None, [], {}, 1.5]]
        for message in cases:
            with self.subTest(message=message):
                answer = bridge.protocol(message, gui)
                gui.assert_not_called()
                if answer is not None:
                    self.assertEqual(answer["error"]["code"], -32600)
        for valid in ("request-1", 0):
            answer = bridge.protocol(base | {"id": valid}, gui)
            self.assertEqual(answer["id"], valid)
            self.assertFalse(answer["result"]["isError"])

    def test_invalid_gui_reply_is_a_tool_error(self):
        for content in (None, [], "bad reply"):
            with self.subTest(reply=content):
                gui = Mock(return_value=content)
                response = bridge.protocol(command("freefall_tasks", {}), gui)
                self.assertTrue(response["result"]["isError"])

    def test_absent_or_stopped_gui_does_not_leak_an_exception(self):
        gui = Mock(side_effect=RuntimeError("synthetic-private-detail"))
        result = bridge.protocol(command("freefall_tasks", {}), gui)["result"]
        self.assertTrue(result["isError"])
        self.assertNotIn("synthetic-private-detail", json.dumps(result))

    def test_stdio_preserves_unicode_and_recovers_from_malformed_json(self):
        ping = request("ping") | {"id": "测试"}
        data = b"{invalid\n" + json.dumps(ping, ensure_ascii=False).encode() + b"\n"
        out = io.BytesIO()
        with (patch.object(sys, "stdin", Mock(buffer=io.BytesIO(data))),
              patch.object(sys, "stdout", Mock(buffer=out))):
            bridge.main()
        rows = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual(rows[0]["error"]["code"], -32700)
        self.assertEqual(rows[1], {"jsonrpc": "2.0", "id": "测试", "result": {}})


class PipeTests(unittest.TestCase):
    def test_missing_bad_or_unreadable_record_never_connects(self):
        with (patch.object(bridge, "endpoint", return_value=Path("unused")),
              patch.object(bridge, "protected_read",
                           side_effect=[FileNotFoundError(), {}, {"pipe": "not-local", "key": "00"}]),
              patch.object(bridge, "Client") as connect):
            for _ in range(3):
                with self.assertRaises(RuntimeError):
                    bridge.call_gui("freefall_tasks", {})
            connect.assert_not_called()

    def test_pipe_authentication_failure_and_timeout_stay_closed(self):
        conn = Mock()
        conn.poll.return_value = False
        record = {"pipe": bridge.PIPE_PREFIX + "a" * 36, "key": "00" * 32}
        with (patch.object(bridge, "endpoint", return_value=Path("unused")),
              patch.object(bridge, "protected_read", return_value=record),
              patch.object(bridge, "Client", side_effect=[AuthenticationError(), nullcontext(conn)]) as connect):
            for _ in range(2):
                with self.assertRaises(RuntimeError):
                    bridge.call_gui("freefall_tasks", {})
        self.assertEqual(connect.call_count, 2)
        self.assertEqual(connect.call_args.kwargs["family"], "AF_PIPE")
        self.assertEqual(connect.call_args.kwargs["authkey"], bytes(32))
        conn.recv_bytes.assert_not_called()

    def test_failed_record_write_closes_listener(self):
        service = bridge.Bridge(Mock())
        with (patch.object(bridge, "endpoint", return_value=Path("unused")),
              patch.object(bridge, "protected_write", side_effect=OSError()),
              patch.object(bridge, "Listener") as listener, self.assertRaises(OSError)):
            service.start()
        listener.return_value.close.assert_called_once()
        self.assertFalse(service.active)
        self.assertIsNone(service.listener)

    def test_server_revalidates_messages_and_discards_reply_after_close(self):
        dispatch = Mock()
        service = bridge.Bridge(dispatch)
        listener = service.listener = Mock()
        service.active = True
        bad, good = Mock(), Mock()
        bad.recv_bytes.return_value = b'{"tool":"freefall_act","params":{"lines":[]}}'
        good.recv_bytes.return_value = b'{"tool":"freefall_tasks","params":{}}'
        connections = iter([AuthenticationError(), nullcontext(bad), nullcontext(good)])

        def accept():
            item = next(connections, None)
            if item is None:
                service.listener = None
                raise OSError()
            if isinstance(item, Exception):
                raise item
            return item

        def answer(envelope):
            _listener, _name, _args, reply, done = envelope
            reply.update({"ok": True})
            service.listener = None
            done.set()

        listener.accept.side_effect = accept
        dispatch.side_effect = answer
        service._serve(listener)
        dispatch.assert_called_once()
        self.assertEqual(dispatch.call_args.args[0][:3], (listener, "freefall_tasks", {}))
        bad.send_bytes.assert_not_called()
        good.send_bytes.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "Windows AF_PIPE and DPAPI")
    def test_local_pipe_roundtrip_with_temporary_dpapi_record(self):
        # Isolate native pipe waits behind a hard subprocess timeout.
        code = (
            "import sys; sys.path.insert(0,sys.argv[1]); "
            "from tests.test_bridge import _windows_roundtrip; _windows_roundtrip()"
        )
        subprocess.run(
            [sys.executable, "-I", "-B", "-c", code, str(Path(__file__).resolve().parents[1])],
            check=True, timeout=20,
        )


def _windows_roundtrip():
    check = unittest.TestCase()
    calls = []

    def dispatch(envelope):
        _listener, name, args, reply, done = envelope
        calls.append((name, args))
        reply.update({"ok": True, "message": "测试"})
        done.set()

    with TemporaryDirectory() as folder:
        target = Path(folder) / "temporary.dat"
        with patch.object(bridge, "endpoint", return_value=target):
            service = bridge.Bridge(dispatch)
            try:
                service.start()
                record = bridge.protected_read(target)
                check.assertTrue(record["pipe"].startswith(bridge.PIPE_PREFIX))
                check.assertNotIn(record["key"].encode(), target.read_bytes())
                result = bridge.call_gui("freefall_tasks", {})
                check.assertEqual(result, {"ok": True, "message": "测试"})
                check.assertEqual(calls, [("freefall_tasks", {})])
            finally:
                service.close()
            check.assertFalse(target.exists())
            with check.assertRaises(RuntimeError):
                bridge.call_gui("freefall_tasks", {})
