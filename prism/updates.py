"""Opt-in update metadata check and per-user Windows startup preferences."""

from __future__ import annotations

import http.client
import json
import re
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from queue import Empty, SimpleQueue

VERSION = "0.2.0"
REPO = "tombionlikasongo-hub/Prism-Windows"
RELEASES = "https://github.com/" + REPO + "/releases/latest"
API_PATH = "/repos/" + REPO + "/releases/latest"
RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE = "PrismWindows"
LIMIT = 256 * 1024


def startup_command():
    exe = Path(sys.executable).resolve()
    args = [str(exe)]
    if not getattr(sys, "frozen", False):
        windowed = exe.with_name("pythonw.exe")
        if windowed.is_file():
            args[0] = str(windowed)
        args.append(str(Path(__file__).resolve().parent.parent / "run_prism.py"))
    return subprocess.list2cmdline(args)


def _current():
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN) as key:
            return winreg.QueryValueEx(key, VALUE)[0]
    except FileNotFoundError:
        return None


def login_enabled():
    return sys.platform == "win32" and _current() == startup_command()


def set_login(enabled):
    """Called only by the explicit startup checkbox. Never replace unrelated values."""
    import winreg

    command = startup_command()
    if _current() not in (None, command):
        raise ValueError("启动项与当前安装位置不符，请先在 Windows 中检查启动项。")
    if enabled and len(command) > 260:
        raise ValueError("启动路径太长，请将程序放在较短的固定路径中。")
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, VALUE, 0, winreg.REG_SZ, command)
        else:
            try:
                winreg.DeleteValue(key, VALUE)
            except FileNotFoundError:
                pass


def version(tag):
    if not isinstance(tag, str) or not re.fullmatch(r"v?[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}", tag):
        raise ValueError("无法验证发布版本。")
    return tuple(int(i) for i in tag.removeprefix("v").split("."))


def latest():
    """Only accept stable version numbers. No redirects, external links or downloads."""
    conn = http.client.HTTPSConnection("api.github.com", timeout=8)
    try:
        conn.request(
            "GET",
            API_PATH,
            headers={"User-Agent": "Prism-Windows/" + VERSION, "Accept": "application/vnd.github+json"},
        )
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError("无法获取发布版本。")
        payload = response.read(LIMIT + 1)
        if len(payload) > LIMIT:
            raise ValueError("响应过长。")
        obj = json.loads(payload)
        if not isinstance(obj, dict) or obj.get("draft") or obj.get("prerelease"):
            raise ValueError("仅支持正式发布。")
        tag = obj.get("tag_name")
        version(tag)
        return tag.removeprefix("v")
    finally:
        conn.close()


def check(host, done):
    """Marshal all widget work back to Tk, even if the About page has closed."""
    messages = SimpleQueue()

    def worker():
        try:
            number = latest()
            messages.put((number, version(number) > version(VERSION)))
        except (ValueError, OSError, http.client.HTTPException, RecursionError):
            messages.put((None, False))

    def poll():
        if not host.alive:
            return
        try:
            number, newer = messages.get_nowait()
        except Empty:
            host.root.after(120, poll)
            return
        done(number, newer)

    threading.Thread(target=worker, daemon=True).start()
    host.root.after(120, poll)


def check_daily(host):
    previous = getattr(host, "_update_timer", None)
    if isinstance(previous, str) and previous:
        host.root.after_cancel(previous)
        host._update_timer = None
    if not host.alive or not host.options.daily:
        return
    path = host.data / "last-update-check.txt"
    now = int(time.time())
    try:
        if path.is_file() and path.stat().st_size <= 32:
            try:
                last = int(path.read_text(encoding="ascii"))
            except ValueError:
                last = 0
            if 0 <= now - last < 86400:
                host._update_timer = host.root.after((86400 - (now - last)) * 1000, lambda: check_daily(host))
                return
        host.data.mkdir(parents=True, exist_ok=True)
        path.write_text(str(now), encoding="ascii")
    except OSError:
        return

    def announce(number, newer):
        if newer and host.options.daily:
            host.post("result", f"发现 Prism {number}，可在更多设置的关于页查看发布说明。")

    check(host, announce)
    host._update_timer = host.root.after(86400000, lambda: check_daily(host))


def open_release():
    return webbrowser.open(RELEASES, new=2)
