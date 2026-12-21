"""Prism's Windows dashboard. All UI calls belong on the Tk thread.

The host owns desktop and microphone access. Showing a window does not read
user files, load models or start downloads.
"""
from __future__ import annotations

import sys
import time
import tkinter as tk
import tkinter.font as tkfont
from collections.abc import Callable
from dataclasses import dataclass

from PIL import Image, ImageTk

from .brand import ASSETS, Flight, Pose, artwork
from .motion import BADGE, CENTER, AlphaLayer, color_key, ease, surface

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
HEIGHT = {"mini": BADGE[1], "command": 176, "examples": 183, "settings": 496, "detail": 412}

EXAMPLES = ("打开计算器", "打开下载文件夹", "打开抖音", "下一个视频", "下一个标签页", "向上滚动两次")

WARNINGS = {
    "wake": ("开启免按键唤醒？", "麦克风将持续工作。附近的人和播放的录音也可能唤醒 Prism 并发出指令。"),
    "vision": ("允许 DeepSeek 看屏？", "将按需向 DeepSeek 发送指令、可选偏好和所选窗口或整个主屏幕的截图。多步任务可能多次取图和计费。"),
    "delete_key": ("删除本机密钥？", "看屏功能将同时关闭。重新使用 DeepSeek 时，请再输入自己的密钥。"),
    "forget": ("删除本机声纹？", "下次使用声纹筛选时，需要重新录入三段声音。"),
    "clear": ("清空本机快捷记忆？", "已记住的常用操作和网站将从这台电脑移除。"),
}
BOOL_STATES = ("listening", "busy", "enrolled", "wake", "owner", "models", "ready", "has_key", "vision", "reduced")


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


def _badge(scale, t=0.0, hover=0.0, mode="idle", level=0.0, awake=False, mark=False, phase=None,
           *, pointer=(0, 0), status=None, expanded=False, reduced=False):
    """Compose a single badge, including the transparent margin for the light."""
    if mark:
        side = round(30*scale)
        return artwork("glyph").resize((side, side), Image.Resampling.LANCZOS)
    if mode == "busy" and not hover:
        hover, phase = .20, 3.2*t
    angle = phase if phase is not None else 1.53*t*hover
    return surface(scale, (94, 40) if expanded else BADGE, Pose(hover, angle, *pointer),
                   status=status or (MINT if awake else None), listening=mode == "listening",
                   expanded=expanded, elapsed=t, level=level, reduced=reduced)


@dataclass
class _Control:
    bounds: tuple[float, float, float, float]
    invoke: Callable[[], None]


class PrismUI:
    """A single top-level avoids duplicate badges, focus fights and stale captions."""

    def __init__(self, root: tk.Tk, action: Callable[[str, object], None], *, compact=False):
        self.root = root
        self.action = action
        self._win32 = root.tk.call("tk", "windowingsystem") == "win32"
        self._layer = None
        self._software_only = not self._win32
        root.withdraw()
        root.title("Prism")
        self.flight = Flight()
        self._pose = self._opening = Pose()
        self._progress = self._from = 0.0 if compact else 1.0
        self._heard_at = self._busy_at = 0.0
        self._clock = time.monotonic()
        self.shortcuts = "Ctrl + Shift + Space"
        self.stage = ""
        if self._win32:
            self.app_icon = tk.PhotoImage(master=root, file=str(ASSETS/"prism.png"))
            root.iconphoto(True, self.app_icon)
        root.configure(bg=KEY)
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        if self._win32:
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
        self.provider = "DeepSeek"
        self.follow = False
        self.page = "mini" if compact else "command"
        self.status = "就绪"
        self.partial = self.notice = self.balance = ""
        self.notice_error = False
        self.expires = self.level = 0.0
        self.confirm = None
        self.controls: dict[str, _Control] = {}
        self.over = self.pressed = self.focused = None
        self.drag = None
        self.holding = self.hidden = False
        self._want_focus = False
        self._scheduled = self._expiry = None
        self._size = self._target()
        self._origin = self._size
        self._begin = 0.0
        self._box = None
        self._panel_cache = None
        self._rendered_panel = None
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
        root.bind("<Destroy>", self._destroy, add="+")
        root.protocol("WM_DELETE_WINDOW", lambda: action("quit", None))
        self._draw()
        root.deiconify()
        if compact:
            self._request(20)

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
            changed = self.state[kind] != bool(value)
            self.state[kind] = bool(value)
            if changed and kind in ("listening", "reduced", "busy"):
                self.flight = Flight()
                self._pose = Pose()
                if kind == "listening":
                    self._heard_at = time.monotonic()
                elif kind == "busy":
                    self._busy_at = time.monotonic()
                if kind == "reduced" or self.state["listening"]:
                    self._begin = 0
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
        elif kind == "provider":
            self.provider = str(value)
        elif kind == "follow":
            if self.follow and not value:
                self.cx, self.top = (self.area[0]+self.area[2])/2, self.area[1]+self._px(6)
            self.follow = bool(value)
        elif kind == "shortcuts":
            self.shortcuts = str(value)
        elif kind == "stage":
            self.stage = str(value)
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
        if self.stage:
            return self.stage, CYAN
        if self.state["busy"]:
            return self.status if self.status != "就绪" else "正在执行…", CYAN
        return self.status, MUTED

    def _target(self):
        if self.page == "mini":
            if self.state["busy"] or self.state["listening"] or self.stage or time.monotonic() < self.expires:
                return WIDTH, 114
            return BADGE
        return WIDTH, HEIGHT[self.page]

    def _show(self, page, *, focus=True):
        if self.hidden or self.holding:
            return
        opening = self.page == "mini" and page != "mini"
        if opening and not self._begin:
            self._opening = self._pose
        elif not self._begin:
            self._opening = Pose()
        self._from = self._progress
        self.flight = Flight()
        self.confirm = self.over = self.pressed = self.focused = None
        self.page = page
        self.entry.place_forget()
        self.secret.delete(0, "end")
        self.secret.place_forget()
        # The shell has its own bounds, independent of the caption below it.
        self._origin = BADGE if self._progress == 0 else self._size
        self._begin = time.monotonic() if not self.state["reduced"] and not self.state["listening"] else 0
        self._want_focus = focus and page == "command"
        self._request()
        if opening and focus and page in ("command", "settings"):
            self.action("panel_opened", None)

    def toggle(self):
        self._show("command" if self.page == "mini" else "mini")

    def hide_for_capture(self):
        if self.hidden:
            return
        self.hidden = True
        if self._layer:
            self._layer.hide()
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
            self._request()

    def _destroy(self, event):
        if event.widget == self.root and self._layer:
            self._layer.close()
            self._layer = None

    def _submit(self):
        text = self.draft.get().strip()
        if not text or self.hidden or self.state["busy"] or self.state["listening"] or self.page != "command":
            return
        self.draft.set("")
        self._show("mini", focus=False)
        self.action("submit", text)

    def _advanced(self):
        self.secret.delete(0, "end")
        self.action("advanced", None)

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
            if self.over == "badge":
                self.flight.track(time.monotonic(), None)
            self.over = name
            self.canvas.configure(cursor="hand2" if name else "")
            self._request()

    def _motion(self, e):
        name = self._hit(e)
        if name == "badge" and not self.state["reduced"] and not self.state["listening"]:
            self.flight.track(time.monotonic(), ((e.x/self.scale-self._size[0]/2)/22, (e.y/self.scale-CENTER)/13))
        self._hover(name)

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
            self.cx = _clamp(cx+e.x_root-x, left+self._px(BADGE[0]/2), right-self._px(BADGE[0]/2))
            self.top = _clamp(top+e.y_root-y, up, down-self._px(BADGE[1]))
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
        if e.state & 0x0004:  # Modified shortcuts are owned by the host.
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

    def _status_dot(self):
        if self.state["listening"]:
            return "#62dcff"
        if self.state["busy"] or self.stage:
            return "#ffbd6c"
        if self.notice_error and self._clock < self.expires:
            return DANGER
        if self.state["ready"] or self.state["wake"]:
            return MINT
        return MUTED

    def _spectrum(self, x, y, mode="idle", expanded=False):
        started = self._heard_at if mode == "listening" else self._busy_at
        pose = self._pose
        image = _badge(self.scale, max(0, self._clock-started), pose.pull, mode, self.level,
                       phase=pose.angle, pointer=(pose.x, pose.y), status=self._status_dot(),
                       expanded=expanded, reduced=self.state["reduced"])
        if self._win32 and not expanded:
            if self._composite(image, self._left+self._px(x-BADGE[0]/2), self._top):
                # This inset canvas backing receives pointer input. Only the
                # alpha surface draws the mark, light, or microphone bars.
                width = 56 if mode == "listening" else 40
                dy = 4.6*pose.pull
                h = 22-6*pose.pull
                self._pill(x-width/2, CENTER+dy-h/2, width, h, h/2, BG)
                return
            image = color_key(image)
        self._face = ImageTk.PhotoImage(image, master=self.root)
        self.canvas.create_image(self._px(x), self._px(y), image=self._face)

    def _composite(self, image, x, y):
        if self._software_only or not self.root.winfo_viewable():
            return False
        try:
            if self._layer is None:
                self._layer = AlphaLayer(self.root)
            self._layer.show(image, x, y)
            return True
        except (OSError, AttributeError, ValueError):
            if self._layer:
                self._layer.close()
                self._layer = None
            self._software_only = True
            return False

    def _panel(self, w, h, progress):
        key = (w, h, self._status_dot(), progress)
        if self._panel_cache != key or progress < 1:
            image = surface(self.scale, (w, h), self._opening, progress=progress, status=self._status_dot())
            if self._win32 and progress < 1:
                if progress < .34 and self._composite(image, self._left, self._top):
                    return
                image = color_key(image)
            self._rendered_panel = ImageTk.PhotoImage(image, master=self.root)
            self._panel_cache = key
        self.canvas.create_image(0, 0, anchor="nw", image=self._rendered_panel)

    def _caption(self, text, size, width):
        """Prefer the newest words, keeping both lines within measured bounds."""
        text = " ".join(text.split())
        font = self._font(size)
        if font.measure(text) <= self._px(width):
            return text
        last = self._trim(text, size, width, True)[1:]
        if not last:
            return "…"
        first = self._trim(text[:-len(last)], size, width, True)
        return first.rstrip()+"\n"+last.lstrip()

    def _header(self):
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
            self._spectrum(69, 75, "listening", expanded=True)
            self._label(124, 75, self._caption(self.partial or "正在听…", 14, 270), 14, CYAN)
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
        self._label(122, 124, self._trim(self.shortcuts, 11, 112), 11, MUTED)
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
        self._label(21, 168, f"按需发送指令及所选范围画面给 {self.provider}", 11, MUTED)
        self._toggle("vision", 151, (saved or self.provider != "DeepSeek") and free)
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
        self._button("clear", (196, 390, 94, 33), "清空记忆", lambda: self._ask("clear"), color=DANGER)
        self._button("advanced", (304, 390, 100, 33), "更多设置", self._advanced, color=CYAN, enabled=free)
        self._pill(18, 438, 388, 43, 11, FIELD)
        line, color = self._feedback()
        if line == "就绪":
            line = f"按住 {self.shortcuts} 说话  ·  Esc 停止任务"
        self._label(31, 459, self._trim(line, 12, 360), 12, color)

    def _detail(self):
        self._label(55, 29, "操作提示" if self.notice_error else "上次结果", 17,
                    DANGER if self.notice_error else MINT, bold=True)
        self._button("return", (337, 13, 65, 32), "返回", lambda: self._show("command"))
        text = " ".join(self.notice.split())
        self._label(22, 64, text[:360], 14, wrap=380, anchor="nw")
        self._button("fold", (21, 360, 382, 34), "收起", lambda: self._show("mini"), fill=BLUE)

    def _warning(self):
        title, detail = WARNINGS[self.confirm]
        if self.confirm == "vision":
            title = title.replace("DeepSeek",self.provider)
            detail = detail.replace("DeepSeek",self.provider)
        self._label(28, 150, title, 19, bold=True)
        self._label(28, 213, detail, 14, MUTED, wrap=365)
        self._button("cancel", (28, 298, 175, 40), "取消", lambda: self._show("settings"))
        enabling = self.confirm in ("wake", "vision")
        self._button("approve", (216, 298, 176, 40), "确定开启" if enabling else "确定删除",
                     self._approve, fill=BLUE if enabling else "#9c3458")

    def _mini(self, w, h):
        listening, busy = self.state["listening"], self.state["busy"]
        mode = "listening" if listening else "busy" if busy else "idle"
        self._spectrum(w/2, BADGE[1]/2, mode)
        self.controls["badge"] = _Control((w/2-49, 0, 98, BADGE[1]-6), self.toggle)
        if h <= BADGE[1]:
            return
        line, color = self._feedback()
        words = self._caption(line, 14, 309) if listening else self._trim(line, 13, 309)
        height = 57 if "\n" in words else 36
        cy = 54+height/2
        self._pill(12, 54, 400, height, 16, BG)
        self._label(27, cy, words, 14 if listening else 13, color)
        rect = (347, cy-13.5, 57, 27)
        if listening or busy:
            self._button("stop", rect, "停止", self._stop, color=DANGER, fill="#402139", size=12)
        elif self.stage:
            self._button("open", rect, "展开", self.toggle, color=CYAN, fill=None, size=12)
        elif words != line:
            self._button("detail", rect, "完整", lambda: self._show("detail"), color=CYAN, fill=None, size=12)
        else:
            self._button("dismiss", rect, "收起", self._expire_now, color=MUTED, fill=None, size=12)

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
        now = self._clock = time.monotonic()
        target = self._target()
        closing = self.page == "mini"
        duration = .18 if closing else .21
        p = ease((now-self._begin)/duration) if self._begin else 1.0
        if p < 1:
            end = BADGE if closing else target
            self._size = tuple(a+(b-a)*p for a, b in zip(self._origin, end))
            self._progress = self._from + (int(not closing)-self._from)*p
        else:
            self._begin = 0
            self._size = target
            self._progress = int(not closing)
        w, h = self._size
        pixels = self._px(w), self._px(h)
        tracking = (self.follow and closing and p >= 1 and not self.flight.inside and not self.drag
                    and not self.state["busy"] and not self.state["listening"] and now>=self.expires)
        if tracking:
            px,py=self.root.winfo_pointerxy()
            if self.area[0]<=px<self.area[2] and self.area[1]<=py<self.area[3]:
                if abs(px-self.cx)>self._px(68) or abs(py-self.top-self._px(25))>self._px(52):
                    gain=1 if self.state["reduced"] else .27
                    self.cx += (px+self._px(84)-self.cx)*gain
                    self.top += (py-self._px(66)-self.top)*gain
        x, y = _position(self.cx, self.top, pixels, self.area)
        self._left, self._top = x, y
        box = f"{pixels[0]}x{pixels[1]}+{x}+{y}"
        if self._box != box:
            self.root.geometry(box)
            self._box = box
        self.canvas.delete("all")
        self.controls.clear()
        if self._layer and self._progress >= .34:
            self._layer.hide()
        if p < 1:
            # The mark rides the expanding surface. Reveal only the field shape,
            # never a bitmap of private command, balance or credential text.
            f = self._progress
            self._panel(w, h, f)
            field = max(0, (f-.34)/.66)
            if field and (closing or self.page == "command"):
                inset = 17+33*(1-f)
                self._pill(inset, 20+31*f, w-2*inset, 48*field, 13, FIELD)
        elif closing:
            self._pose = self.flight.pose(now)
            self._mini(w, h)
        else:
            self._panel(w, h, 1)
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
        if tracking:
            self._request(36)
        if not self.state["reduced"]:
            if p < 1:
                self._request(12)
            elif self.page == "mini" and (self.flight.inside or self._pose.pull > 0 or self.state["busy"]):
                self._request(16)
            elif self.state["listening"] and self.page in ("command", "mini"):
                self._request(22)
