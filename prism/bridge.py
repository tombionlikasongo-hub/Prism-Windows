"""UTF-8 stdio MCP endpoint. A short-lived Windows pipe connects to the GUI."""

from __future__ import annotations

import json
from multiprocessing.connection import Client, Listener
import os
from pathlib import Path
import secrets
import sys
import threading

from .preferences import protected_read, protected_write


def endpoint():
    return Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "PrismWindows" / "mcp.dat"


def call_gui(tool, params):
    try:
        record = protected_read(endpoint())
        address = record["pipe"]
        if not address.startswith(PIPE_PREFIX):
            raise ValueError()
        with Client(address, family="AF_PIPE", authkey=bytes.fromhex(record["key"])) as conn:
            conn.send_bytes(json.dumps({"tool": tool, "params": params}).encode())
            if not conn.poll(60):
                raise TimeoutError()
            return json.loads(conn.recv_bytes(5_000_000))
    except Exception:
        raise RuntimeError("请在 Prism 的更多设置中启用本次会话的 MCP 连接。") from None


PIPE_PREFIX = r"\\.\pipe\Prism-Windows-"


class Bridge:
    """No TCP port. Each connection exchanges JSON only, never pickle objects."""

    def __init__(self, dispatch):
        self.dispatch = dispatch
        self.active = False
        self.listener = None

    def start(self):
        if self.active:
            return
        key = secrets.token_bytes(32)
        address = PIPE_PREFIX + secrets.token_hex(18)
        listener = Listener(address, family="AF_PIPE", authkey=key)
        try:
            protected_write(endpoint(), {"pipe": address, "key": key.hex()})
        except Exception:
            listener.close()
            raise
        self.listener = listener
        self.active = True
        threading.Thread(target=self._serve, args=(listener,), daemon=True).start()

    def close(self):
        self.active = False
        listener, self.listener = self.listener, None
        if listener:
            try:
                endpoint().unlink(missing_ok=True)
            finally:
                listener.close()

    def _serve(self, listener):
        while listener is self.listener:
            try:
                with listener.accept() as conn:
                    if not conn.poll(4):
                        continue
                    msg = json.loads(conn.recv_bytes(65536))
                    if self.listener is not listener:
                        break
                    name, params = msg["tool"], msg["params"]
                    if not valid(name, params):
                        continue
                    done = threading.Event()
                    response = {}
                    self.dispatch((listener, name, params, response, done))
                    if not done.wait(50):
                        done.set()
                        continue
                    if listener is self.listener:
                        conn.send_bytes(json.dumps(response).encode())
            except Exception:
                if listener is not self.listener:
                    break


MODES = ["dry-run", "guide", "background", "drive"]
TEXT = {"type": "string", "minLength": 1, "maxLength": 280}
MODE = {"type": "string", "enum": MODES}
TOOLS = {
    "freefall_observe": ("Request one current screenshot after approval in Prism.", {}, []),
    "freefall_run_task": (
        "Submit a natural language task. Poll its task_id for status.",
        {"text": TEXT, "mode": MODE},
        ["text"],
    ),
    "freefall_task_status": (
        "Return one task from this MCP session.",
        {"id": {"type": "integer", "minimum": 1}},
        ["id"],
    ),
    "freefall_tasks": ("List this session's task receipts, without local history.", {}, []),
    "freefall_act": (
        'Run up to 12 commands, e.g. click 200 300, double 100 200, drag 20 30 200 300, scroll 200 300 -360, press tab, type "text". Each requires physical approval.',
        {"lines": {"type": "array", "items": TEXT, "maxItems": 12, "minItems": 1}},
        ["lines"],
    ),
    "freefall_point": (
        "Locate a visual target. Requires enabled vision and approval.",
        {"instruction": TEXT},
        ["instruction"],
    ),
    "freefall_decide": (
        "Ask questions about the screen without taking desktop actions.",
        {"questions": {"type": "array", "items": {"type": "object"}, "minItems": 1, "maxItems": 8}},
        ["questions"],
    ),
    "freefall_stop": ("Cancel the running task.", {}, []),
    "freefall_set_mode": ("Request a mode for MCP, subject to local consent.", {"mode": MODE}, ["mode"]),
}


def valid(name, args):
    if not isinstance(name, str) or name not in TOOLS or not isinstance(args, dict):
        return False
    _, props, required = TOOLS[name]
    if set(args) - props.keys() or not set(required) <= args.keys():
        return False
    for k, v in args.items():
        if k == "id" and (type(v) is not int or v <= 0):
            return False
        if k == "mode" and v not in MODES:
            return False
        if k in ("text", "instruction") and (type(v) != str or not 1 <= len(v) <= 280 or not v.isprintable()):
            return False
        if k == "lines" and (
            type(v) != list
            or not 1 <= len(v) <= 12
            or any(type(t) != str or not 1 <= len(t) <= 280 or not t.isprintable() for t in v)
        ):
            return False
        if k == "questions" and (
            type(v) != list
            or not 1 <= len(v) <= 8
            or any(type(t) != dict for t in v)
            or len(json.dumps(v, ensure_ascii=False)) > 240
        ):
            return False
    return True


def protocol(message, transport=call_gui):
    if not isinstance(message, dict):
        return None
    if "id" not in message:
        return None
    if (
        message.get("jsonrpc") != "2.0"
        or type(message["id"]) not in (int, str)
        or not isinstance(message.get("method"), str)
    ):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
    envelope = {"jsonrpc": "2.0", "id": message["id"]}
    method = message.get("method")
    params = message.get("params", {})
    if not isinstance(params, dict):
        return envelope | {"error": {"code": -32602, "message": "Invalid params"}}
    if method == "initialize":
        version = params.get("protocolVersion")
        if version not in ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"):
            version = "2025-06-18"
        result = {
            "protocolVersion": version,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "Prism", "version": "0.2.0"},
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {
            "tools": [
                {
                    "name": name,
                    "description": desc,
                    "inputSchema": {
                        "type": "object",
                        "properties": props,
                        "required": required,
                        "additionalProperties": False,
                    },
                }
                for name, (desc, props, required) in TOOLS.items()
            ]
        }
    elif method == "tools/call":
        name, args = params.get("name"), params.get("arguments", {})
        if not valid(name, args):
            return envelope | {"error": {"code": -32602, "message": "Unknown tool or invalid arguments"}}
        try:
            answer = transport(name, args)
        except Exception:
            answer = {"error": "连接不可用或已取消，请检查 Prism 的 MCP 设置。"}
        if not isinstance(answer, dict):
            answer = {"error": "无效的本机响应。"}
        jpeg = answer.pop("jpeg", None)
        result = {
            "isError": "error" in answer,
            "content": [{"type": "text", "text": json.dumps(answer, ensure_ascii=False)}],
        }
        if jpeg:
            result["content"].append({"type": "image", "mimeType": "image/jpeg", "data": jpeg})
    else:
        return envelope | {"error": {"code": -32601, "message": "Method not found"}}
    return envelope | {"result": result}


def main():
    while True:
        raw = sys.stdin.buffer.readline(65537)
        if not raw or len(raw) > 65536:
            return
        try:
            answer = protocol(json.loads(raw))
        except (ValueError, RecursionError):
            answer = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        if answer is not None:
            sys.stdout.buffer.write(json.dumps(answer, ensure_ascii=False).encode() + b"\n")
            sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
