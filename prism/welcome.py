"""Six-step Windows introduction. The preview never dispatches a real action."""

from __future__ import annotations

import math
import time
import tkinter as tk
from dataclasses import replace

from PIL import ImageTk

from .ui import BG, BLUE, CYAN, FIELD, INK, MINT, _badge, _work_area

STEPS = (
    (
        "欢迎使用 Prism",
        "将鼠标移到顶部的棱镜上，三片棱镜会向外展开。点击输入指令，拖动调整位置。也可以按 {panel} 展开或收起。",
    ),
    (
        "先从本机指令开始",
        "打开计算器、打开网站、切换标签页等常用指令可以在本机解析。输入框下方的「示例」只会填入指令，按发送后才会执行。",
    ),
    (
        "决定共享哪些内容",
        "看屏默认关闭。可在设置中填写自己的模型密钥。开启后，最终指令和共享区域截图会发给选定的模型服务，可能产生费用。可在更多设置中指定单个窗口。",
    ),
    (
        "用声音下达指令",
        "按住 {talk} 说话，松开提交。可选的「你好，棱镜」唤醒会持续使用麦克风，附近的人或录音也可能触发。可先用仅试听模式练习。",
    ),
    (
        "随时掌握控制权",
        "可选直接控制、仅预演、指引或后台打开。按 Esc 取消当前任务，按 {stop} 紧急停止。涉及金钱或签约时必须手动确认。",
    ),
    (
        "模拟一次打开网站",
        "点击「预演示例」，看看 Prism 会怎样处理「打开抖音」。这里使用内置示例，不打开浏览器、不录音，也不发送请求。",
    ),
)
DEMO = ("收到示例指令 · 打开抖音", "本机匹配 · www.douyin.com", "预演结束 · 实际未打开网页")


def start(host, force=False):
    active = getattr(host, "welcome", None)
    if active:
        active.win.lift()
        return active
    if not force and (
        host.options.welcomed or host.job or host.advanced or host.held or host.ui.state["listening"]
    ):
        return None
    host.welcome = Guide(host)
    return host.welcome


class Guide:
    def __init__(self, host):
        self.host = host
        self.closed = False
        self.timer = None
        self.step = 0
        self.demo_at = None
        self.restore = not host.ui.hidden
        parent = host.advanced.win if host.advanced else host.root
        self.win = w = tk.Toplevel(parent)
        w.withdraw()
        w.title("Prism   /   快速上手")
        w.configure(bg=BG)
        if host.advanced:
            w.transient(parent)
        left, top, right, bottom = _work_area(w)
        dpi = max(1, w.winfo_fpixels("1i") / 96)
        self.scale = min(dpi, (right - left - 20) / 566, (bottom - top - 58 * dpi) / 420)
        px = self.px
        width, height = px(566), px(420)
        w.geometry(
            f"{width}x{height}+{(left + right - width) // 2}+{top + max(0, (bottom - top - height - px(36)) // 2)}"
        )
        w.resizable(False, False)
        w.protocol("WM_DELETE_WINDOW", self.finish)
        w.bind("<Destroy>", self._destroyed, add="+")
        w.bind("<Escape>", lambda _: self.finish())
        w.bind("<Left>", lambda _: self.go(-1))
        w.bind("<Right>", lambda _: self.go(1))
        self.canvas = tk.Canvas(w, bg=BG, bd=0, highlightthickness=0)
        self.canvas.place(x=0, y=0, width=width, height=height)

        def button(title, cmd, x, y, width, fill=FIELD):
            b = tk.Button(
                w,
                text=title,
                command=cmd,
                bg=fill,
                fg=INK,
                activebackground=BLUE,
                activeforeground=INK,
                font=self.font(14),
                cursor="hand2",
                bd=0,
                relief="flat",
                highlightthickness=0,
                padx=0,
                pady=0,
            )
            b.place(x=px(x), y=px(y), width=px(width), height=px(36))
            return b

        self.skip = button("跳过", self.finish, 456, 15, 76, BG)
        self.back = button("上一步", lambda: self.go(-1), 34, 356, 96)
        self.forward = button("下一步", lambda: self.go(1), 403, 356, 129, BLUE)
        self.preview = button("预演示例", self.preview_demo, 225, 356, 116)
        self.go(0)
        if self.restore:
            host.ui.hide_for_capture()
        w.deiconify()
        w.lift()
        if w.winfo_viewable():
            w.grab_set()

    def _destroyed(self, event):
        # A parent window can also close the guide, for example on app exit.
        if event.widget == self.win and self.host.welcome is self:
            self.host.welcome = None
            self.closed = True
            if self.timer is not None:
                self.win.after_cancel(self.timer)

    def px(self, value):
        return round(self.scale * value)

    def font(self, size, bold=False):
        return ("Microsoft YaHei UI", -self.px(size), "bold" if bold else "normal")

    def go(self, direction):
        if self.step + direction >= len(STEPS):
            self.finish()
            return
        self.step = max(0, self.step + direction)
        self.demo_at = None
        self.began = time.monotonic()
        c = self.canvas
        px = self.px
        c.delete("all")
        title, text = STEPS[self.step]
        c.create_text(
            px(34),
            px(33),
            anchor="w",
            text=f"Prism    /    0{self.step + 1}  ·  06",
            font=self.font(15, True),
            fill=CYAN,
        )
        for i in range(6):
            c.create_line(
                px(34 + i * 84),
                px(62),
                px(107 + i * 84),
                px(62),
                fill=CYAN if i <= self.step else FIELD,
                width=max(2, px(3)),
                capstyle="round",
            )
        self.mark = c.create_image(px(283), px(119))
        c.create_text(px(34), px(193), anchor="w", text=title, font=self.font(25, True), fill=INK)
        c.create_text(
            px(34),
            px(222),
            anchor="nw",
            text=text.format(**vars(self.host.options)),
            font=self.font(15),
            fill="#b7cee5",
            width=px(494),
            justify="left",
        )
        self.hint = c.create_text(px(34), px(327), anchor="w", font=self.font(13), fill=MINT)
        last = self.step == len(STEPS) - 1
        self.back.configure(state="normal" if self.step else "disabled")
        self.forward.configure(text="完成" if last else "下一步")
        self.skip.configure(text="结束" if last else "跳过")
        if last:
            self.preview.place(x=px(225), y=px(356), width=px(116), height=px(36))
        else:
            self.preview.place_forget()
        self.tick()

    def preview_demo(self):
        if self.step == 5:
            self.demo_at = time.monotonic()
            self.tick()

    def tick(self):
        if self.timer is not None:
            self.win.after_cancel(self.timer)
        self.timer = None
        now = time.monotonic()
        elapsed = now - self.began
        reduced = self.host.options.reduced
        mode = "listening" if self.step == 3 else "idle"
        again = False
        if self.demo_at is not None:
            index = min(2, int((now - self.demo_at) / 0.95))
            self.canvas.itemconfigure(self.hint, text=DEMO[index])
            again = index < 2
            if again:
                mode = "busy"
        pull = min(1, elapsed * 2.6) if self.step == 0 else 0
        image = _badge(
            self.scale * 1.85,
            t=elapsed,
            hover=pull,
            mode=mode,
            level=0.5 + 0.4 * math.sin(4 * elapsed),
            status=MINT,
            reduced=reduced,
        )
        self.face = ImageTk.PhotoImage(image, master=self.win)
        self.canvas.itemconfigure(self.mark, image=self.face)
        if again or (not reduced and self.step in (0, 3)):
            self.timer = self.win.after(160 if reduced else 36, self.tick)

    def finish(self):
        if self.closed:
            return
        self.closed = True
        if self.timer is not None:
            self.win.after_cancel(self.timer)
        host = self.host
        if not host.options.welcomed:
            opts = replace(host.options, welcomed=True)
            try:
                opts.save(host.data)
                host.options = opts
                if host.advanced:
                    host.advanced.vars["welcomed"].set(True)
            except (OSError, ValueError):
                host.post("error", "引导状态未保存，下次启动可能再次显示。")
        host.welcome = None
        self.win.destroy()
        if self.restore:
            host.ui.restore_after_capture()
            if not host.wake and host.has_models and not host.ui.state.get("ready"):
                host._restart()
