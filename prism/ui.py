"""Prism's Windows dashboard. All UI calls belong on the Tk thread.

The host owns desktop and microphone access. Showing a window does not read
user files, load models or start downloads.
"""
from __future__ import annotations

import math
import sys
import time
import tkinter as tk
import tkinter.font as tkfont
from dataclasses import dataclass
from typing import Callable

from PIL import Image, ImageDraw, ImageTk

BG = "#08162c"
FIELD = "#122943"
INK = "#eef7ff"
MUTED = "#9cb6d2"
CYAN = "#6ce6ff"
MINT = "#6df4da"
DANGER = "#ff98ac"
BLUE = "#1361e3"
KEY = "#02050b"  # Win32 transparency key, not used for any controls
WIDTH = 424
HEIGHT = {"mini": 38, "command": 176, "examples": 183, "settings": 496, "detail": 412}

EXAMPLES = ("打开计算器", "打开下载文件夹", "打开抖音", "下一个视频", "下一个标签页", "向上滚动两次")

WARNINGS = {
    "wake": ("开启免按键唤醒？", "麦克风将持续工作。附近的人和播放的录音也可能唤醒 Prism 并发出指令。"),
    "vision": ("允许 DeepSeek 看屏？", "需要看屏时，Prism 会将最终指令和完整的主屏幕截图发送给 DeepSeek，可能包含个人信息并产生费用。"),
    "delete_key": ("删除本机密钥？", "看屏功能将同时关闭。重新使用 DeepSeek 时，请再输入自己的密钥。"),
    "forget": ("删除本机声纹？", "下次使用声纹筛选时，需要重新录入三段声音。"),
    "clear": ("清空本机快捷记忆？", "已记住的常用操作和网站将从这台电脑移除。"),
}
BOOL_STATES = ("listening", "busy", "enrolled", "wake", "owner", "models", "ready", "has_key", "vision")


def _clamp(x, start, end):
    return max(start, min(end, x))


def _work_area(root):
    """Place floating controls within the primary monitor's usable desktop."""
    if sys.platform == "win32":
        import ctypes
        from ctypes.wintypes import RECT

        rc = RECT()
        if ctypes.windll.user32.SystemParametersInfoW(48, 0, ctypes.byref(rc), 0):
            return rc.left, rc.top, rc.right, rc.bottom
    return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()


def _position(center, top, size, area):
    x, y, right, bottom = area
    w, h = size
    return round(_clamp(center - w / 2, x, right - w)), round(_clamp(top, y, bottom - h))


def _badge(scale, t=0.0, hover=0.0, mode="idle", level=0.0, awake=False, mark=False):
    """Draw the three moving facets and their light using oversampled pixels."""
    w, h = (32, 32) if mark else (100, 38)
    k = scale * 3
    img = Image.new("RGBA", (round(w * k), round(h * k)))
    draw = ImageDraw.Draw(img)

    def box(x, y, r, s):
        return tuple(round(p * k) for p in (x-r, y-s, x+r, y+s))

    cx, cy = w / 2, h / 2
    if not mark:
        half = 44 if mode == "listening" else 31 + 4 * hover
        draw.rounded_rectangle(box(cx, cy, half, 16), 16*k, fill=BG)
        # Keep light within the capsule. Windows transparency is color keyed.
        light = 0.24 + hover * 0.7 if mode != "listening" else 0.55 + level * 0.45
        for i in range(12):
            q = (1 - i / 12) ** 3 * light
            color = (8, round(22 + 96*q), round(44 + 157*q), 255)
            draw.rounded_rectangle(box(cx, cy, half-i, 16-i), (16-i)*k, fill=color)
    if mode == "listening":
        for j in range(-6, 7):
            a = (0.55 + 0.45 * math.sin(11*t + 1.8*j)) * (1 - abs(j)*0.075)
            height = 1.65 + (1.0 + 11*level) * a
            color = (round(128 - 12*abs(j)), round(235 - 11*abs(j)), 255)
            draw.rounded_rectangle(box(cx + j*4.7, cy, 1.45, height), 1.45*k, fill=color)
    elif mode == "busy":
        draw.ellipse(box(cx, cy, 9, 9), outline="#194575", width=round(2.3*k))
        for angle, color in ((0, CYAN), (180, "#4485ff")):
            a = angle + t * 245
            draw.arc(box(cx, cy, 9, 9), a, a + 112, fill=color, width=round(2.3*k))
    else:
        # Three tapered blades turn around a negative-space triangular core.
        radius = 1.22 if mark else 1.0
        for i, (face, edge) in enumerate((
                ("#49deff", "#bcfbff"), ("#2772ff", "#548aff"), ("#579fff", "#89d8ff"))):
            angle = i * math.tau / 3 + hover * math.sin(2*t) * 0.26
            c, s = math.cos(angle), math.sin(angle)

            def vertex(x, y):
                x *= radius
                y = (y - 3.0 * hover) * radius
                return round(k*(cx + x*c - y*s)), round(k*(cy + x*s + y*c))

            draw.polygon([vertex(*v) for v in ((0,-11), (8.7,4.5), (3.4,1.4), (-2.2,-6.8))], fill=face)
            draw.polygon([vertex(*v) for v in ((0,-11), (8.7,4.5), (1.3,-5.2))], fill=edge)
        if awake and not mark:
            draw.ellipse(box(cx + 20, cy, 2.1, 2.1), fill=MINT)
    return img.resize((round(w*scale), round(h*scale)), Image.Resampling.LANCZOS)


@dataclass
class _Control:
    bounds: tuple[float, float, float, float]
    invoke: Callable[[], None]


class PrismUI:
    """A single top-level avoids duplicate badges, focus fights and stale captions."""

    def __init__(self, root: tk.Tk, action: Callable[[str, object], None]):
        self.root = root
        self.action = action
        root.withdraw()
        root.title("Prism")
        root.configure(bg=KEY)
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        if root.tk.call("tk", "windowingsystem") == "win32":
            root.attributes("-transparentcolor", KEY)
        self.area = _work_area(root)
        left, top, right, bottom = self.area
        dpi = root.winfo_fpixels("1i") / 96
        self.scale = min(max(dpi, 1), (right-left)/WIDTH, (bottom-top)/HEIGHT["settings"])
        self.cx, self.top = (left+right)/2, top + self._px(6)
        self.fonts = {}
        self.canvas = tk.Canvas(root, bg=KEY, highlightthickness=0, bd=0, takefocus=1)
        self.canvas.pack(fill="both", expand=True)
        self.draft = tk.StringVar(master=root)
        self.entry = self._entry(self.draft, 15)
        self.secret = self._entry(None, 14)
        self.secret.configure(show="•")
        self.secret.bind("<Return>", lambda _: self._save())
        self.prompt = tk.Label(self.entry, text="输入指令…", bg=FIELD, fg=MUTED, font=self._font(14),
                               bd=0, padx=0, pady=0, cursor="xterm")
        self.prompt.bind("<ButtonPress-1>", lambda _: self.entry.focus_force())
        self.entry.bind("<FocusIn>", lambda _: self.prompt.place_forget())
        self.entry.bind("<FocusOut>", lambda _: self._request())
        self.entry.bind("<Return>", lambda _: self._submit())
        self.draft.trace_add("write", lambda *_: self._request())
        self.state = dict.fromkeys(BOOL_STATES, False)
        self.page = "command"
        self.status = "就绪"
        self.partial = self.notice = self.balance = ""
        self.notice_error = False
        self.expires = self.level = self.hover = 0.0
        self.confirm = None
        self.controls: dict[str, _Control] = {}
        self.over = self.pressed = self.focused = None
        self.drag = None
        self.holding = self.hidden = False
        self._want_focus = False
        self._scheduled = self._expiry = None
        self._size = self._target()
        self._origin = self._size
        self._begin = self._last = 0.0
        self._box = None
        self._brand = ImageTk.PhotoImage(_badge(self.scale, mark=True), master=root)
        self.canvas.bind("<Motion>", self._motion)
        self.canvas.bind("<Leave>", lambda _: self._hover(None))
        self.canvas.bind("<ButtonPress-1>", self._down)
        self.canvas.bind("<B1-Motion>", self._move)
        self.canvas.bind("<ButtonRelease-1>", self._up)
        self.canvas.bind("<Button-3>", lambda _: self._show("settings"))
        self.canvas.bind("<Return>", self._key)
        self.canvas.bind("<KeyPress-space>", self._key)
        self.canvas.bind("<KeyRelease-space>", lambda _: self._release())
        root.bind("<Tab>", self._tab)
        root.bind("<Escape>", self._escape)
        root.protocol("WM_DELETE_WINDOW", lambda: action("quit", None))
        self._draw()
        root.deiconify()

    def _px(self, x):
        return round(self.scale*x)

    def _font(self, size, bold=False):
        key = size, bold
        if key not in self.fonts:
            self.fonts[key] = tkfont.Font(root=self.root, family="Microsoft YaHei UI",
                                          size=-self._px(size), weight="bold" if bold else "normal")
        return self.fonts[key]

    def _entry(self, variable, size):
        return tk.Entry(self.root, textvariable=variable, font=self._font(size), bg=FIELD, fg=INK,
                        insertbackground=CYAN, bd=0, highlightthickness=0, relief="flat",
                        selectbackground=BLUE, exportselection=False)

    def update(self, kind: str, value: object):
        """Receive a state change on the Tk thread."""
        if kind in self.state:
            self.state[kind] = bool(value)
            if kind == "has_key":
                self.balance = ""
                if not value:
                    self.state["vision"] = False
            if kind in ("listening", "busy") and value:
                self.expires = 0
            if kind == "listening" and not value:
                self.partial, self.level = "", 0.0
        elif kind == "level":
            self.level = _clamp(float(value), 0, 1)
            return  # Meter redraws on its own clock.
        elif kind == "partial":
            self.partial = str(value)
        elif kind == "balance":
            self.balance = str(value) if self.state["has_key"] else ""
        elif kind in ("status", "result", "error"):
            if kind == "status":
                self.status = str(value)
            else:
                self.notice = str(value)
                self.notice_error = kind == "error"
                hold = 8000 if self.notice_error else 4300
                self.expires = time.monotonic() + hold/1000
                if self._expiry is not None:
                    self.root.after_cancel(self._expiry)
                self._expiry = self.root.after(hold + 10, self._expire)
        else:
            return
        self._request()

    def _expire(self):
        self._expiry = None
        self._request()

    def _feedback(self):
        if self.state["listening"]:
            if self.status.startswith("录入第"):
                return self.status, CYAN
            return self.partial or "正在听…", CYAN
        if self.notice and time.monotonic() < self.expires:
            return self.notice, DANGER if self.notice_error else MINT
        if self.state["busy"]:
            return self.status if self.status != "就绪" else "正在执行…", CYAN
        return self.status, MUTED

    def _target(self):
        if self.page == "mini":
            if self.state["busy"] or self.state["listening"] or time.monotonic() < self.expires:
                return WIDTH, 80
            return 100, 38
        return WIDTH, HEIGHT[self.page]

    def _show(self, page, *, focus=True):
        if self.hidden or self.holding:
            return
        self.confirm = self.over = self.pressed = self.focused = None
        self.page = page
        self.entry.place_forget()
        self.secret.delete(0, "end")
        self.secret.place_forget()
        self._origin, self._begin = self._size, time.monotonic()
        self._want_focus = focus and page == "command"
        self._request()

    def toggle(self):
        self._show("command" if self.page == "mini" else "mini")

    def hide_for_capture(self):
        if self.hidden:
            return
        self.hidden = True
        self._want_focus = False
        self.secret.delete(0, "end")
        self.confirm = self.drag = self.pressed = None
        self.root.withdraw()
        self.root.update_idletasks()

    def restore_after_capture(self):
        if self.hidden:
            self.hidden = False
            self._draw()
            self.root.deiconify()

    def _submit(self):
        text = self.draft.get().strip()
        if not text or self.hidden or self.state["busy"] or self.state["listening"] or self.page != "command":
            return
        self.draft.set("")
        self._show("mini", focus=False)
        self.action("submit", text)

    def _example(self, text):
        self.draft.set(text)
        self._show("command")
        self.entry.icursor("end")

    def _save(self):
        if self.confirm or self.page != "settings" or self.hidden or self.state["busy"]:
            return
        value = self.secret.get().strip()
        self.secret.delete(0, "end")
        if not value:
            self.update("error", "请先输入自己的 DeepSeek API 密钥")
            return
        self.action("save_key", value)

    def _ask(self, kind):
        self.confirm = kind
        self.focused = "cancel"
        self.secret.delete(0, "end")
        self.secret.place_forget()
        self.canvas.focus_set()
        self._request()

    def _approve(self):
        kind, self.confirm = self.confirm, None
        self.focused = None
        if kind:
            self.action(kind, True if kind in ("wake", "vision") else None)
            if kind == "wake" and self.state["wake"]:
                self._show("mini", focus=False)
        self._request()

    def _switch(self, name):
        if not self.state[name] and name in ("wake", "vision"):
            self._ask(name)
        else:
            self.action(name, not self.state[name])

    def _press(self):
        if self.holding or self.state["busy"] or self.state["listening"]:
            return
        if not self.state["models"]:
            self._show("settings")
            self.update("error", "请先下载本机语音模型")
            return
        self.holding = True
        self.action("press", None)

    def _release(self):
        if self.holding:
            self.holding = False
            self.action("release", None)

    def _stop(self):
        self.holding = False
        self.pressed = None
        self.action("stop", None)

    def _escape(self, _):
        # The host's global Esc handler cancels any active task.
        self.holding = False
        if self.confirm:
            self.confirm = self.focused = None
            self._request()
        elif self.page != "mini":
            self._show("mini")

    def _hit(self, e):
        for name, control in self.controls.items():
            x, y, w, h = control.bounds
            if x <= e.x/self.scale <= x+w and y <= e.y/self.scale <= y+h:
                return name
        return None

    def _hover(self, name):
        if name != self.over:
            self.over = name
            self.canvas.configure(cursor="hand2" if name else "")
            self._request()

    def _motion(self, e):
        self._hover(self._hit(e))

    def _down(self, e):
        self.pressed = self._hit(e)
        self.focused = None
        self.canvas.focus_set()
        if self.pressed == "hold":
            self._press()
        elif self.pressed == "badge" or (self.pressed is None and e.y < self._px(48)):
            self.drag = (e.x_root, e.y_root, self.cx, self.top)
        self._request()

    def _move(self, e):
        if self.drag is None:
            return
        x, y, cx, top = self.drag
        if abs(e.x_root-x) + abs(e.y_root-y) > self._px(4):
            self.pressed = None
            left, up, right, down = self.area
            self.cx = _clamp(cx+e.x_root-x, left+self._px(50), right-self._px(50))
            self.top = _clamp(top+e.y_root-y, up, down-self._px(38))
            self._request()

    def _up(self, e):
        name = self.pressed
        self.drag = self.pressed = None
        if self.holding:
            self._release()
        elif name and name != "hold" and name == self._hit(e):
            self.controls[name].invoke()
        self._request()

    def _key(self, e):
        if e.state & 0x0004:  # Global Ctrl+Shift+Space is owned by the host.
            return
        name = self.focused
        if name == "hold":
            if e.keysym == "space":
                self._press()
        elif name in self.controls:
            self.controls[name].invoke()

    def _tab(self, e):
        if self.holding:
            return "break"
        order = list(self.controls)
        field = self.entry if self.page == "command" else self.secret
        if field.winfo_manager():
            order.insert(0, "field")
        if order:
            current = "field" if e.widget is field else self.focused
            i = order.index(current) if current in order else -1
            self.focused = order[(i + (-1 if e.state & 1 else 1)) % len(order)]
            (field if self.focused == "field" else self.canvas).focus_set()
            self._request()
        return "break"

    # Layout uses logical pixels. Only Entry widgets need native focus and IME.
    def _pill(self, x, y, w, h, radius, color):
        a, b = x+w, y+h
        r = min(radius, w/2, h/2)
        points = [x+r, y, a-r, y, a, y, a, y+r, a, b-r, a, b, a-r, b,
                  x+r, b, x, b, x, b-r, x, y+r, x, y, x+r, y]
        self.canvas.create_polygon(*(self._px(p) for p in points), smooth=True, splinesteps=12,
                                   fill=color, outline="")

    def _trim(self, text, size, width, tail=False, bold=False):
        text = " ".join(text.split())
        font = self._font(size, bold)
        if font.measure(text) <= self._px(width):
            return text
        # Keep the final words of a live caption, the opening of a status.
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo+hi+1)//2
            sample = "…" + text[-mid:] if tail else text[:mid] + "…"
            if font.measure(sample) <= self._px(width):
                lo = mid
            else:
                hi = mid-1
        return "…" + text[-lo:] if tail and lo else text[:lo]+"…"

    def _label(self, x, y, text, size=13, color=INK, *, anchor="w", bold=False, wrap=0):
        self.canvas.create_text(self._px(x), self._px(y), anchor=anchor, text=text, fill=color,
                                font=self._font(size, bold), width=self._px(wrap))

    def _button(self, name, rect, label, invoke, *, color=INK, fill=FIELD, size=13, enabled=True):
        x, y, w, h = rect
        if enabled:
            self.controls[name] = _Control(rect, invoke)
        else:
            color = "#657f9c"
        if self.focused == name and enabled:
            self._pill(x-2, y-2, w+4, h+4, 11, CYAN)
        if self.over == name and enabled:
            fill = "#247bfa" if fill == BLUE else "#1c3e63"
        elif self.focused == name and not fill:
            fill = BG
        if fill:
            self._pill(x, y, w, h, 9, fill)
        self._label(x+w/2, y+h/2, label, size, color, anchor="center", bold=fill == BLUE)

    def _toggle(self, name, y, enabled=True):
        x = 361
        if enabled:
            self.controls[name] = _Control((x-5, y-14, 51, 28), lambda: self._switch(name))
        on = self.state[name]
        if enabled and (self.focused == name or self.over == name):
            self._pill(x-2, y-13, 46, 26, 13, CYAN)
        self._pill(x, y-11, 42, 22, 11, BLUE if on else "#2b4665")
        self._pill(x+(23 if on else 3), y-8, 16, 16, 8, INK if enabled else "#8195ad")

    def _spectrum(self, x, y, mode="idle"):
        image = _badge(self.scale, time.monotonic(), self.hover, mode, self.level, self.state["wake"])
        self._face = ImageTk.PhotoImage(image, master=self.root)
        self.canvas.create_image(self._px(x), self._px(y), image=self._face)

    def _header(self):
        self.canvas.create_image(self._px(31), self._px(26), image=self._brand)
        home = self.page == "command"
        title = {"command": "Prism", "settings": "Prism  /  设置", "examples": "Prism  /  示例"}
        self._label(54, 25, title[self.page], 17, bold=True)
        active = self.state["busy"] or self.state["listening"]
        if home and not active:
            self._label(114, 26, "唤醒已开" if self.state["wake"] else "按键模式", 11, MINT)
        if active:
            self._button("stop", (189, 11, 49, 29), "停止", self._stop, color=DANGER, fill="#402139")
        self._button("settings", (244, 11, 49, 29), "设置" if home else "返回",
                     lambda: self._show("settings" if home else "command"), color=CYAN, fill=None)
        self._button("fold", (300, 11, 49, 29), "收起", lambda: self._show("mini"), fill=None)
        self._button("quit", (356, 11, 49, 29), "退出", lambda: self.action("quit", None),
                     color=MUTED, fill=None)

    def _command(self):
        listening, busy = self.state["listening"], self.state["busy"]
        self._pill(17, 51, 390, 48, 13, FIELD)
        if listening:
            self.entry.place_forget()
            self._spectrum(69, 75, "listening")
            self._label(124, 75, self._trim(self.partial or "正在听…", 14, 270, True), 14, CYAN)
        else:
            self.entry.place(x=self._px(31), y=self._px(62), width=self._px(292), height=self._px(26))
            if not self.draft.get() and self.root.focus_get() != self.entry:
                self.prompt.place(x=0, rely=0.5, anchor="w")
            else:
                self.prompt.place_forget()
            self._button("send", (333, 58, 66, 34), "发送", self._submit,
                         fill=BLUE if self.draft.get().strip() else "#1c3857",
                         enabled=not busy and bool(self.draft.get().strip()))
        self._button("hold", (17, 108, 94, 32), "松开发送" if self.holding else "按住说话",
                     self._press, color=CYAN, enabled=not busy and (not listening or self.holding))
        self._label(122, 124, "Ctrl + Shift + Space", 11, MUTED)
        self._button("examples", (234, 108, 56, 32), "示例", lambda: self._show("examples"),
                     enabled=not busy and not listening, color=CYAN, fill=None, size=12)
        if self.state["has_key"]:
            self._button("balance", (291, 108, 116, 32), self._trim(self.balance or "查询余额", 12, 108),
                         lambda: self.action("balance", None), color=MINT, fill=None, size=12,
                         enabled=not busy and not listening)
        else:
            self._button("connect", (291, 108, 116, 32), "配置 DeepSeek",
                         lambda: self._show("settings"), color=CYAN, fill=None, size=12)
        line, color = self._feedback()
        if listening and not self.status.startswith("录入第"):
            line = "松开按键发送，按 Esc 取消" if self.holding else "按 Esc 取消"
        elif not listening and line == "就绪" and not busy:
            line = "输入指令后按 Enter 发送" if self.state["models"] else "可以直接输入指令。在设置里下载语音模型即可说话。"
        details = self.notice and not busy and not listening
        self._label(21, 157, self._trim(line, 12, 286 if details else 382), 12, color)
        if details:
            self._button("detail", (324, 145, 80, 24), "上次结果", lambda: self._show("detail"),
                         color=CYAN, fill=None, size=12)

    def _examples(self):
        self._label(21, 65, "本机指令", 14, bold=True)
        self._label(404, 65, "点击填入，按 Enter 执行", 12, MUTED, anchor="e")
        for i, command in enumerate(EXAMPLES):
            row, column = divmod(i, 3)
            self._button(f"example{i}", (20 + 131*column, 88 + 43*row, 122, 34), command,
                         lambda text=command: self._example(text), size=12, color=CYAN,
                         enabled=not self.state["busy"] and not self.state["listening"])

    def _settings(self):
        models = self.state["models"]
        enrolled = self.state["enrolled"]
        saved = self.state["has_key"]
        free = not self.state["busy"] and not self.state["listening"]
        self._label(21, 65, "DeepSeek", 14, bold=True)
        self._label(109, 65, "已配置" if saved else "可选 · 未配置", 12, MINT if saved else MUTED)
        self._button("balance", (232, 51, 172, 28), self._trim(self.balance or "查询余额", 12, 166),
                     lambda: self.action("balance", None), fill=None, color=MINT, size=12, enabled=saved and free)
        self._pill(19, 85, 244, 36, 9, FIELD)
        self._label(31, 103, "密钥", 12, MUTED)
        self.secret.place(x=self._px(66), y=self._px(91), width=self._px(185), height=self._px(24))
        self._button("save", (271, 85, 64, 36), "保存", self._save, fill=BLUE, enabled=free)
        self._button("delete_key", (343, 85, 61, 36), "删除", lambda: self._ask("delete_key"),
                     enabled=saved and free, color=DANGER)
        self._label(21, 147, "允许模型看屏", 13, bold=True)
        self._label(21, 168, "执行时发送最终指令和完整的主屏幕截图给 DeepSeek", 11, MUTED)
        self._toggle("vision", 151, saved and free)
        self._pill(20, 190, 384, 1, 0, FIELD)
        self._label(21, 216, "本机语音", 14, bold=True)
        self._label(21, 237, "Whisper 识别 · 你好，棱镜 · 本机声纹", 12, MUTED)
        ready = self.state["ready"]
        model_label = ("已就绪" if ready else "重试连接") if models else "下载模型"
        self._button("download", (303, 206, 101, 34), model_label,
                     lambda: self.action("download", None), enabled=not ready, color=CYAN)
        self._label(21, 271, "免按键唤醒", 13, bold=True)
        self._label(21, 291, "开启后麦克风持续工作，附近的人或录音也可能触发", 11, MUTED)
        self._toggle("wake", 276, models or self.state["wake"])
        self._label(21, 325, "仅限本人唤醒", 13, bold=True)
        sample = "已录入声纹" if enrolled else "分三次朗读，每句点一次录入"
        if self.status.startswith("录入第") and self.state["listening"]:
            sample = "例句 · 你好，棱镜，帮我打开计算器。"
        self._label(21, 351, sample, 11, MUTED)
        self._toggle("owner", 326, (models and enrolled) or self.state["owner"])
        self._button("enroll", (196, 315, 76, 30), "录入声纹",
                     lambda: self.action("enroll", None), enabled=models and not enrolled and not self.state["busy"] and not self.state["listening"],
                     color=CYAN, size=12)
        self._button("forget", (280, 315, 60, 30), "删除", lambda: self._ask("forget"),
                     enabled=enrolled, color=DANGER, size=12)
        self._pill(20, 370, 384, 1, 0, FIELD)
        self._label(21, 396, "本机快捷记忆", 13, bold=True)
        self._label(21, 417, "常用操作和网站", 12, MUTED)
        self._button("clear", (304, 390, 100, 33), "清空记忆", lambda: self._ask("clear"), color=DANGER)
        self._pill(18, 438, 388, 43, 11, FIELD)
        line, color = self._feedback()
        if line == "就绪":
            line = "Ctrl + Shift + P 展开或收起  ·  Esc 停止任务"
        self._label(31, 459, self._trim(line, 12, 360), 12, color)

    def _detail(self):
        self._label(22, 29, "操作提示" if self.notice_error else "上次结果", 17,
                    DANGER if self.notice_error else MINT, bold=True)
        self._button("return", (337, 13, 65, 32), "返回", lambda: self._show("command"))
        text = " ".join(self.notice.split())
        self._label(22, 64, text[:360], 14, wrap=380, anchor="nw")
        self._button("fold", (21, 360, 382, 34), "收起", lambda: self._show("mini"), fill=BLUE)

    def _warning(self):
        title, detail = WARNINGS[self.confirm]
        self._label(28, 150, title, 19, bold=True)
        self._label(28, 213, detail, 14, MUTED, wrap=365)
        self._button("cancel", (28, 298, 175, 40), "取消", lambda: self._show("settings"))
        enabling = self.confirm in ("wake", "vision")
        self._button("approve", (216, 298, 176, 40), "确定开启" if enabling else "确定删除",
                     self._approve, fill=BLUE if enabling else "#9c3458")

    def _mini(self, w, h):
        listening, busy = self.state["listening"], self.state["busy"]
        mode = "listening" if listening else "busy" if busy else "idle"
        self._spectrum(w/2, 19, mode)
        self.controls["badge"] = _Control((w/2-49, 0, 98, 38), self.toggle)
        if h > 38:
            line, color = self._feedback()
            words = self._trim(line, 13, 309, listening)
            self._pill(12, 41, 400, 35, 16, BG)
            self._label(27, 58, words, 13, color)
            if listening or busy:
                self._button("stop", (347, 45, 57, 27), "停止", self._stop, color=DANGER, fill="#402139", size=12)
            elif words != line:
                self._button("detail", (347, 45, 57, 27), "完整", lambda: self._show("detail"),
                             color=CYAN, fill=None, size=12)
            else:
                self._button("dismiss", (347, 45, 57, 27), "收起", self._expire_now, color=MUTED, fill=None, size=12)

    def _expire_now(self):
        self.expires = 0
        self._request()

    def _request(self, delay=0):
        if self._scheduled is None and not self.hidden:
            self._scheduled = self.root.after(delay, self._draw)

    def _draw(self):
        if self._scheduled is not None:
            self.root.after_cancel(self._scheduled)
            self._scheduled = None
        if self.hidden:
            return
        now = time.monotonic()
        target = self._target()
        p = min(1.0, (now-self._begin)/0.195) if self._begin else 1.0
        if p < 1:
            s = p*p*(3-2*p)
            self._size = tuple(a + (b-a)*s for a, b in zip(self._origin, target))
        else:
            self._begin = 0
            self._size = target
        w, h = self._size
        pixels = self._px(w), self._px(h)
        x, y = _position(self.cx, self.top, pixels, self.area)
        box = f"{pixels[0]}x{pixels[1]}+{x}+{y}"
        if self._box != box:
            self.root.geometry(box)
            self._box = box
        self.canvas.delete("all")
        self.controls.clear()
        hover = 1.0 if self.over == "badge" else 0.0
        self.hover += (hover-self.hover) * min(1, 22*(now-self._last))
        self._last = now
        if p < 1:
            self._pill(0, 0, w, h, 20, BG)
            self.canvas.create_image(self._px(w/2), self._px(min(h/2, 28)), image=self._brand)
        elif self.page == "mini":
            self._mini(w, h)
        else:
            self._pill(0, 0, w, h, 20, BG)
            if self.confirm:
                self._warning()
            elif self.page == "detail":
                self._detail()
            else:
                self._header()
                if self.page == "command":
                    self._command()
                elif self.page == "examples":
                    self._examples()
                else:
                    self._settings()
                if self._want_focus:
                    self._want_focus = False
                    self.entry.focus_force()
        if p < 1:
            self._request(15)
        elif self.page == "mini" and (hover or self.hover > 0.005 or self.state["busy"]):
            self._request(30)
        elif self.state["listening"] and self.page != "settings":
            self._request(30)
