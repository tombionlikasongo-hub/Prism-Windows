"""Windows session, hotkeys, and one-shot target checks. No keyboard hooks."""

from __future__ import annotations

import os
import ctypes as C
from ctypes import wintypes as W
import threading
import time
from PIL import ImageGrab, ImageChops, ImageStat


def prepare():
    if os.name != "nt":
        raise SystemExit("Prism Windows 需要 Windows 10 或 11。")
    try:
        C.windll.user32.SetProcessDpiAwarenessContext(C.c_void_p(-4))
    except AttributeError:
        C.windll.user32.SetProcessDPIAware()
    kernel = C.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [C.c_void_p, W.BOOL, W.LPCWSTR]
    kernel.CreateMutexW.restype = W.HANDLE
    h = kernel.CreateMutexW(None, False, r"Local\PrismWindows.1")
    if not h or C.get_last_error() == 183:
        C.windll.user32.MessageBoxW(None, "Prism 已在运行。按 Ctrl + Shift + P 打开面板。", "Prism", 64)
        raise SystemExit(0)
    return h


def unlocked():
    u = C.windll.user32
    u.OpenInputDesktop.restype = W.HANDLE
    u.CloseDesktop.argtypes = [W.HANDLE]
    u.GetUserObjectInformationW.argtypes = [W.HANDLE, C.c_int, C.c_void_p, W.DWORD, C.POINTER(W.DWORD)]
    hd = u.OpenInputDesktop(0, False, 0x0001)
    if not hd:
        return False
    try:
        name, length = C.create_unicode_buffer(256), W.DWORD()
        return bool(
            u.GetUserObjectInformationW(hd, 2, name, C.sizeof(name), C.byref(length))
            and name.value.lower() == "default"
        )
    finally:
        u.CloseDesktop(hd)


def foreground():
    u = C.windll.user32
    u.GetForegroundWindow.restype = W.HWND
    u.GetWindowThreadProcessId.argtypes = [W.HWND, C.POINTER(W.DWORD)]
    handle = u.GetForegroundWindow()
    pid = W.DWORD()
    u.GetWindowThreadProcessId(handle, C.byref(pid))
    if not handle or not pid.value or pid.value == os.getpid():
        return None
    return handle, pid.value


def capture():
    if not unlocked():
        raise ValueError("桌面不可用。")
    return ImageGrab.grab(all_screens=False).convert("RGB")


def preview(x, y):
    """Only a small primary-display crop is retained in memory."""
    if not unlocked():
        raise ValueError("桌面不可用。")
    metric = C.windll.user32.GetSystemMetrics
    if not (0 <= x < metric(0) and 0 <= y < metric(1)):
        raise ValueError("目标不在主屏幕。")
    return ImageGrab.grab(bbox=(x - 135, y - 63, x + 135, y + 63), all_screens=False).convert("RGB")


def unchanged(old, new):
    if old.size != new.size:
        return False
    diff = ImageChops.difference(old, new).convert("L")
    return ImageStat.Stat(diff).mean[0] < 2.0 and ImageStat.Stat(diff.crop((113, 41, 157, 85))).mean[0] < 1.2


class Hotkeys:
    """Register only two shortcuts. Poll release of a held hotkey and Escape."""

    def __init__(self, dispatch):
        self.quit = threading.Event()
        self.dispatch = dispatch
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def _loop(self):
        u = C.windll.user32
        registered = []
        for ident, vk in [(1, 0x20), (2, 0x50)]:
            if u.RegisterHotKey(None, ident, 0x4006, vk):
                registered.append(ident)
            else:
                self.dispatch("hotkey_error", ident)
        msg = W.MSG()
        holding = esc = locked = False
        next_check = 0.0
        try:
            while not self.quit.wait(0.025):
                if time.monotonic() >= next_check:
                    next_check = time.monotonic() + 1
                    was_locked, locked = locked, not unlocked()
                    if was_locked and not locked:
                        self.dispatch("unlock", None)
                    if locked and not was_locked:
                        self.dispatch("lock", None)
                        holding = False
                while u.PeekMessageW(C.byref(msg), None, 0x312, 0x312, 1):
                    if locked:
                        continue
                    if msg.wParam == 1 and not holding:
                        holding = True
                        self.dispatch("press", None)
                    if msg.wParam == 2:
                        self.dispatch("toggle", None)
                if holding and not (u.GetAsyncKeyState(0x20) & 0x8000):
                    holding = False
                    self.dispatch("release", None)
                pressed = bool(u.GetAsyncKeyState(0x1B) & 0x8000)
                if pressed and not esc and not locked:
                    self.dispatch("escape", None)
                esc = pressed
        finally:
            for ident in registered:
                u.UnregisterHotKey(None, ident)
