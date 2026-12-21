"""Windows session, hotkeys, and one-shot target checks. No keyboard hooks."""

from __future__ import annotations

import os
import ctypes as C
from ctypes import wintypes as W
import threading
import time
from PIL import Image, ImageGrab, ImageChops, ImageStat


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
        C.windll.user32.MessageBoxW(None, "Prism 已在运行。请用已设置的快捷键展开面板。", "Prism", 64)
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


def parse_combo(text):
    mods = {"ctrl": 2, "shift": 4, "alt": 1, "win": 8}
    keys = {"space": 32, **{f"f{i}": 111 + i for i in range(1, 25)}}
    values = [s.strip().lower() for s in text.split("+")]
    last = values.pop()
    if len(last) == 1 and last.isascii() and last.isalnum():
        key = ord(last.upper())
    elif last in keys:
        key = keys[last]
    else:
        raise ValueError("快捷键请使用字母、数字、Space 或 F1–F24。")
    if (
        not values
        or len(values) != len(set(values))
        or any(x not in mods for x in values)
        or values == ["shift"]
    ):
        raise ValueError("请搭配 Ctrl、Alt 或 Win，修饰键不能重复。")
    return sum(mods[x] for x in values), key


class Hotkeys:
    """Registration and rollback are owned by the same Win32 message thread."""

    def __init__(self, dispatch, options=None):
        self.quit = threading.Event()
        self.dispatch = dispatch
        self.options = options
        self.pending = None
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    @staticmethod
    def _bindings(opts):
        if not opts:
            return [(6, 32), (6, 80), (6, 88)]
        return [parse_combo(s) for s in (opts.talk, opts.panel, opts.stop)]

    def change(self, options):
        self.pending = options

    def _loop(self):
        u = C.windll.user32
        registered = []

        def remove():
            for i in registered:
                u.UnregisterHotKey(None, i)
            registered.clear()

        def install(config):
            remove()
            bindings = self._bindings(config)
            for i, (mods, key) in enumerate(bindings, 1):
                if u.RegisterHotKey(None, i, mods | 0x4000, key):
                    registered.append(i)
            return bindings[0][1]

        hold_key = install(self.options)
        if len(registered) != 3:
            self.dispatch("hotkey_error", None)
        msg = W.MSG()
        holding = esc = locked = False
        check = previous = last_esc = 0.0
        try:
            while not self.quit.wait(0.022):
                now = time.monotonic()
                if previous and now - previous > 6:
                    self.dispatch("lock", None)
                    holding = False
                    locked = True
                    check = 0.0
                previous = now
                if now >= check:
                    check = now + 0.45
                    before, locked = locked, not unlocked()
                    if locked and not before:
                        self.dispatch("lock", None)
                        holding = False
                    elif before and not locked:
                        self.dispatch("unlock", None)
                if self.pending is not None and not holding:
                    opt = self.pending
                    self.pending = None
                    hold_key = install(opt)
                    if len(registered) != 3:
                        hold_key = install(self.options)
                        self.dispatch("hotkey_error", self.options)
                    else:
                        self.options = opt
                while u.PeekMessageW(C.byref(msg), None, 0x312, 0x312, 1):
                    if locked:
                        continue
                    if msg.wParam == 1 and not holding:
                        holding = True
                        self.dispatch("press", None)
                    elif msg.wParam == 2:
                        self.dispatch("toggle", None)
                    elif msg.wParam == 3:
                        self.dispatch("emergency", None)
                if holding and not u.GetAsyncKeyState(hold_key) & 0x8000:
                    holding = False
                    self.dispatch("release", None)
                pressed = bool(u.GetAsyncKeyState(0x1B) & 0x8000)
                if pressed and not esc and not locked:
                    self.dispatch("emergency" if now - last_esc < 0.6 else "escape", None)
                    last_esc = now
                esc = pressed
        finally:
            remove()


def _pid(hwnd):
    value = W.DWORD()
    C.windll.user32.GetWindowThreadProcessId(C.c_void_p(hwnd), C.byref(value))
    return value.value


def process(pid):
    k = C.windll.kernel32
    k.OpenProcess.restype = W.HANDLE
    h = k.OpenProcess(0x1000, 0, pid)
    if not h:
        return ""
    try:
        n = W.DWORD(32768)
        name = C.create_unicode_buffer(n.value)
        if k.QueryFullProcessImageNameW(C.c_void_p(h), 0, name, C.byref(n)):
            return os.path.basename(name.value)
        return ""
    finally:
        k.CloseHandle(C.c_void_p(h))


def windows():
    if os.name != "nt":
        return {}
    u = C.windll.user32
    options = {}

    @C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    def visit(hwnd, _):
        h = C.c_void_p(hwnd)
        if u.IsWindowVisible(h) and not u.IsIconic(h) and u.GetWindowTextLengthW(h) > 0:
            pid = _pid(hwnd)
            if pid and pid != os.getpid():
                name = process(pid)
                if name and name.lower() not in ("shellexperiencehost.exe", "textinputhost.exe"):
                    buf = C.create_unicode_buffer(55)
                    u.GetWindowTextW(h, buf, 55)
                    options[f"{name}  ·  {buf.value}  [{hwnd}]"] = (hwnd, pid)
        return True

    u.EnumWindows(visit, 0)
    return options


def bounds(hwnd):
    rect = W.RECT()
    if not C.windll.user32.GetWindowRect(C.c_void_p(hwnd), C.byref(rect)):
        raise ValueError("所选窗口已失效。")
    return rect.left, rect.top, rect.right, rect.bottom


def _root_at(x, y):
    u = C.windll.user32
    u.WindowFromPoint.argtypes = [W.POINT]
    u.WindowFromPoint.restype = W.HWND
    u.GetAncestor.argtypes = [W.HWND, W.UINT]
    u.GetAncestor.restype = W.HWND
    return u.GetAncestor(u.WindowFromPoint(W.POINT(x, y)), 2)


def contains_path(target, x, y, x2=None, y2=None):
    if target is None:
        return True
    if x is None or y is None:
        return False
    hwnd, pid = target
    if _pid(hwnd) != pid:
        return False
    if x2 is None or y2 is None:
        return _root_at(x, y) == hwnd
    n = max(abs(x2 - x), abs(y2 - y), 1)
    if n > 32768:
        return False
    return all(
        _root_at(round(x + (x2 - x) * i / n), round(y + (y2 - y) * i / n)) == hwnd for i in range(n + 1)
    )


def window_capture(target):
    """Render one HWND into its own bitmap. Never crop the entire desktop as a fallback."""
    if not target:
        return capture()
    if not unlocked() or foreground() != target:
        raise ValueError("单窗口模式要求已选窗口在前台。")
    hwnd, pid = target
    x, y, right, bottom = bounds(hwnd)
    u = C.windll.user32
    width, height = u.GetSystemMetrics(0), u.GetSystemMetrics(1)
    if not (-32 <= x < width and -32 <= y < height and right <= width + 32 and bottom <= height + 32):
        raise ValueError("请将所选窗口移入主屏幕。")
    shot = _print_window(hwnd, right - x, bottom - y)
    if (
        not shot.getbbox()
        or shot.size != (right - x, bottom - y)
        or foreground() != target
        or bounds(hwnd) != (x, y, right, bottom)
    ):
        raise ValueError("无法单独捕获该窗口。请检查窗口大小和可见性。")
    frame = Image.new("RGB", (width, height))
    frame.paste(shot, (x, y))
    return frame


class GuiInfo(C.Structure):
    _fields_ = (
        [("cbSize", W.DWORD), ("flags", W.DWORD)]
        + [(n, W.HWND) for n in ("active", "focus", "capture", "menu", "move", "caret")]
        + [("rect", W.RECT)]
    )


def safe_context(target=None):
    if not unlocked():
        return False
    front = foreground()
    if not front or target and front != target:
        return False
    hwnd, pid = front
    name = process(pid).lower()
    if name in (
        "",
        "cmd.exe",
        "powershell.exe",
        "pwsh.exe",
        "windowsterminal.exe",
        "conhost.exe",
        "regedit.exe",
        "consent.exe",
        "credentialuibroker.exe",
        "logonui.exe",
        "taskmgr.exe",
        "mmc.exe",
        "mintty.exe",
        "wt.exe",
        "wezterm-gui.exe",
        "keepass.exe",
        "1password.exe",
        "bitwarden.exe",
        "keepassxc.exe",
        "wscript.exe",
        "mshta.exe",
        "python.exe",
        "powershell_ise.exe",
    ):
        return False
    u = C.windll.user32
    buf = C.create_unicode_buffer(256)
    u.GetClassNameW(C.c_void_p(hwnd), buf, len(buf))
    if buf.value in ("ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS"):
        return False
    if buf.value == "#32770":
        u.GetWindowTextW(C.c_void_p(hwnd), buf, len(buf))
        if buf.value.strip().lower() in ("run", "运行", "windows security", "windows 安全中心"):
            return False
    info = GuiInfo()
    info.cbSize = C.sizeof(info)
    if not u.GetGUIThreadInfo(0, C.byref(info)):
        return False
    if info.focus:
        focus = C.c_void_p(info.focus)
        u.GetClassNameW(focus, buf, len(buf))
        if "edit" in buf.value.lower() and u.GetWindowLongW(focus, -16) & 0x20:
            return False
    return True


def volume(direction):
    code = 0xAF if direction > 0 else 0xAE
    C.windll.user32.keybd_event(code, 0, 0, 0)
    C.windll.user32.keybd_event(code, 0, 2, 0)


def _print_window(hwnd, width, height):
    """PW_RENDERFULLCONTENT asks only the selected window to paint into a private DIB."""
    if min(width, height) < 1 or width * height > 50_000_000:
        raise ValueError("窗口大小异常。")
    import struct

    g, u = C.windll.gdi32, C.windll.user32
    ptr = C.c_void_p
    g.CreateCompatibleDC.restype = ptr
    g.CreateDIBSection.restype = ptr
    g.SelectObject.restype = ptr
    dc = ptr(g.CreateCompatibleDC(None))
    if not dc:
        raise OSError()
    bitmap = previous = None
    try:
        info = C.create_string_buffer(
            struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
        )
        pixels = ptr()
        bitmap = ptr(g.CreateDIBSection(dc, info, 0, C.byref(pixels), None, 0))
        if not bitmap or not pixels:
            raise OSError()
        previous = ptr(g.SelectObject(dc, bitmap))
        if not previous or not u.PrintWindow(ptr(hwnd), dc, 2):
            raise ValueError("该窗口不允许独立取图。")
        g.GdiFlush()
        return Image.frombytes("RGB", (width, height), C.string_at(pixels, width * height * 4), "raw", "BGRX")
    finally:
        if previous:
            g.SelectObject(dc, previous)
        if bitmap:
            g.DeleteObject(bitmap)
        g.DeleteDC(dc)


def focus_identity():
    front = foreground()
    if not front:
        return None
    gui = GuiInfo()
    gui.cbSize = C.sizeof(gui)
    if not C.windll.user32.GetGUIThreadInfo(0, C.byref(gui)):
        return None
    return front, gui.focus, bounds(front[0])


def fingerprint_matches(identity):
    return bool(identity and identity == focus_identity())
