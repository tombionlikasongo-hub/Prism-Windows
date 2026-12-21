"""Optional Codex app-server client. Never invoke 'exec' or inspect auth files."""

from __future__ import annotations

import ctypes as c
import json
import os
import queue
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path

ERROR = "未能验证 ChatGPT 登录与工具隔离。请检查官方 Codex CLI 版本和登录状态。"


def _signed(path):
    """Verify the file's Authenticode chain, then inspect the verified signer."""
    if os.name != "nt":
        return False
    ptr, num = c.c_void_p, c.c_uint32

    class File(c.Structure):
        _fields_ = [("size", num), ("path", c.c_wchar_p), ("handle", ptr), ("subject", ptr)]

    class Trust(c.Structure):
        _fields_ = [
            ("size", num),
            ("policy", ptr),
            ("sip", ptr),
            ("ui", num),
            ("revocation", num),
            ("choice", num),
            ("file", ptr),
            ("action", num),
            ("state", ptr),
            ("url", ptr),
            ("flags", num),
            ("context", num),
            ("settings", ptr),
        ]

    class Cert(c.Structure):
        _fields_ = [("size", num), ("context", ptr)]

    api = c.WinDLL("wintrust")
    guid = (c.c_ubyte * 16).from_buffer_copy(uuid.UUID("00aac56b-cd44-11d0-8cc2-00c04fc295ee").bytes_le)
    file = File(c.sizeof(File), str(path), None, None)
    state = Trust(c.sizeof(Trust), None, None, 2, 0, 1, c.addressof(file), 1, None, None, 0x1000, 0, None)
    args = ptr(-1), c.byref(guid), c.byref(state)
    try:
        if api.WinVerifyTrust(*args) != 0 or not state.state:
            return False
        data = api.WTHelperProvDataFromStateData
        data.restype = ptr
        signer = api.WTHelperGetProvSignerFromChain
        signer.restype = ptr
        cert = api.WTHelperGetProvCertFromChain
        cert.restype = c.POINTER(Cert)
        info = data(ptr(state.state))
        signature = info and signer(ptr(info), 0, 0, 0)
        leaf = signature and cert(ptr(signature), 0)
        if not leaf or not leaf.contents.context:
            return False
        result = c.create_unicode_buffer(256)
        if not c.WinDLL("crypt32").CertGetNameStringW(
            ptr(leaf.contents.context), 4, 0, None, result, len(result)
        ):
            return False
        return result.value.casefold() in {
            "openai",
            "openai, llc",
            "openai, l.l.c.",
            "openai opco, llc",
            "openai inc.",
            "openai, inc.",
        }
    finally:
        state.action = 2
        api.WinVerifyTrust(*args)


def executable():
    if os.name != "nt":
        return None
    home = Path.home()
    npm = home / "AppData/Roaming/npm/node_modules/@openai/codex"
    vendor = Path("vendor/x86_64-pc-windows-msvc/codex/codex.exe")
    for path in (
        home / ".local/bin/codex.exe",
        home / ".cargo/bin/codex.exe",
        npm / vendor,
        npm / "node_modules/@openai/codex-win32-x64" / vendor,
        Path("C:/Program Files/OpenAI/Codex/codex.exe"),
    ):
        if (
            path.is_file()
            and not path.is_symlink()
            and path.resolve().name.lower() == "codex.exe"
            and _signed(path)
        ):
            return path.resolve()
    return None


def _read(stream, messages):
    try:
        while True:
            line = stream.readline(4_194_305)
            if not line or len(line) > 4_194_304:
                break
            messages.put_nowait(json.loads(line))
    except (OSError, ValueError, RecursionError, queue.Full):
        pass
    finally:
        try:
            messages.put_nowait(None)
        except queue.Full:
            pass


class Protocol:
    def __init__(self, process):
        self.process = process
        self.messages = queue.Queue(maxsize=128)
        self.deadline = time.monotonic() + 55
        self.seq = 0
        self.text = ""
        self.thread = None
        self.completed = None
        threading.Thread(target=_read, args=(process.stdout, self.messages), daemon=True).start()

    def send(self, obj):
        self.process.stdin.write(json.dumps(obj, ensure_ascii=False).encode("utf-8") + b"\n")
        self.process.stdin.flush()

    def call(self, method, params):
        self.seq += 1
        self.send({"method": method, "params": params, "id": self.seq})
        while True:
            msg = self.receive()
            if msg.get("id") == self.seq:
                result = msg.get("result")
                if not isinstance(result, dict) or "error" in msg:
                    raise ValueError(ERROR)
                return result

    def receive(self):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise ValueError(ERROR)
        msg = self.messages.get(timeout=remaining)
        if not isinstance(msg, dict):
            raise ValueError(ERROR)
        method = msg.get("method")
        if method and "id" in msg:
            self.send(
                {"id": msg["id"], "error": {"code": -32601, "message": "Tool requests are not permitted"}}
            )
            raise ValueError(ERROR)
        p = msg.get("params", {})
        # Initialization may announce the current account before account/read.
        # Once verified, a change invalidates the session.
        if method == "error" or (method == "account/updated" and self.seq >= 3):
            raise ValueError(ERROR)
        if method in ("item/started", "item/completed", "turn/completed"):
            if not self.thread or p.get("threadId") != self.thread:
                raise ValueError(ERROR)
            if method == "turn/completed":
                self.completed = p["turn"]
            else:
                item = p["item"]
                if item["type"] not in ("agentMessage", "reasoning", "userMessage"):
                    raise ValueError(ERROR)
                if method == "item/completed" and item["type"] == "agentMessage":
                    self.text = item["text"]
        return msg

    def run(self, cwd, model, data):
        self.call(
            "initialize",
            {
                "clientInfo": {"name": "prism_windows", "version": "1.0"},
                "capabilities": {"experimentalApi": True, "explicitGatewayOauth": True},
            },
        )
        self.send({"method": "initialized"})
        account = self.call("account/read", {"refreshToken": False})
        if (account.get("account") or {}).get("type") != "chatgpt":
            raise ValueError(ERROR)
        config = self.call("config/read", {"includeLayers": False, "cwd": str(cwd)})["config"]
        if (
            config.get("model_provider") not in (None, "openai")
            or config.get("web_search") not in (None, "disabled")
            or config.get("forced_login_method") not in (None, "chatgpt")
            or config.get("openai_base_url")
            or config.get("chatgpt_base_url") not in (None, "https://chatgpt.com/backend-api")
            or config.get("model_providers", {}).get("openai")
        ):
            raise ValueError(ERROR)
        start = {
            "cwd": str(cwd),
            "ephemeral": True,
            "modelProvider": "openai",
            "allowProviderModelFallback": False,
            "approvalPolicy": "on-request",
            "sandbox": "read-only",
            "isolatedDynamicTools": True,
            "dynamicTools": [],
            "environments": [],
            "selectedCapabilityRoots": [],
            "config": {"web_search": "disabled"},
        }
        if model:
            start["model"] = model
        result = self.call("thread/start", start)
        thread = result["thread"]
        if (
            result.get("isolatedDynamicTools") is not True
            or not isinstance(thread.get("id"), str)
            or not thread["id"]
            or result["modelProvider"] != "openai"
            or thread["modelProvider"] != "openai"
            or thread.get("ephemeral") is not True
            or result["sandbox"]["type"] != "readOnly"
            or result["sandbox"].get("networkAccess")
            or result["approvalPolicy"] != "on-request"
            or Path(result["cwd"]) != cwd
            or (model and result.get("model") != model)
        ):
            raise ValueError(ERROR)
        self.thread = thread["id"]
        instruction, user = data["messages"]
        items = [{"type": "text", "text": instruction["content"]}]
        for part in user["content"]:
            if part["type"] == "text":
                items.append({"type": "text", "text": part["text"]})
            else:
                uri = part["image_url"]["url"]
                if not uri.startswith("data:image/jpeg;base64,"):
                    raise ValueError(ERROR)
                # Keep image bytes off disk, off the command line and out of logs.
                items.append({"type": "image", "url": uri})
        turn = self.call("turn/start", {"threadId": self.thread, "input": items, "environments": []})["turn"][
            "id"
        ]
        while not self.completed:
            self.receive()
        if self.completed.get("id") != turn or self.completed.get("status") != "completed" or not self.text:
            raise ValueError(ERROR)
        return {"choices": [{"message": {"content": self.text}}]}


def complete(model, data):
    binary = executable()
    if not binary:
        raise ValueError("未找到通过签名验证的官方 codex.exe。")
    with tempfile.TemporaryDirectory(prefix="prism-plan-") as temp:
        cwd = Path(temp).resolve()
        system = os.environ["SystemRoot"]
        env = {
            "SystemRoot": system,
            "WINDIR": system,
            "USERPROFILE": str(Path.home()),
            "TEMP": temp,
            "TMP": temp,
            "PATH": str(Path(system) / "System32"),
        }
        args = [
            str(binary),
            "app-server",
            "--stdio",
            "--strict-config",
            "--log-dir",
            temp,
            "-c",
            'model_provider="openai"',
            "-c",
            'web_search="disabled"',
        ]
        for feature in (
            "shell_tool",
            "unified_exec",
            "apps",
            "plugins",
            "hooks",
            "browser_use",
            "computer_use",
            "image_generation",
            "multi_agent",
            "multi_agent_v2",
        ):
            args.extend(["--disable", feature])
        try:
            with subprocess.Popen(
                args,
                env=env,
                cwd=cwd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                shell=False,
                creationflags=0x08000000,
            ) as process:
                try:
                    return Protocol(process).run(cwd, model, data)
                finally:
                    process.kill()
        except (OSError, ValueError, KeyError, TypeError, AttributeError, queue.Empty):
            raise ValueError(ERROR) from None
