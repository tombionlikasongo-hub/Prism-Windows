"""A pointer flight and single-use consent controls. Tk main thread only."""

from __future__ import annotations

import ctypes
import math
import os
import time
import tkinter as tk

from PIL import ImageDraw, ImageTk

from .brand import artwork

BG = "#091933"
INK = "#eef7ff"
CYAN = "#64e4ff"
KEY = "#010308"


def curve(start, end, t):
    ax, ay = start
    bx, by = end
    t = min(1, max(0, t))
    e = 4 * t**3 if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2
    lift = min(115, math.dist(start, end) * 0.19)
    return ax + (bx - ax) * e, max(18, ay + (by - ay) * e - 4 * lift * e * (1 - e))


def fly(root, step, done, reduced=False, guide=False, speed="正常", number=1):
    """A click-through guide. It is removed before rechecking the target image."""
    if step.x is None or step.y is None:
        done()
        return None
    width, height = root.winfo_screenwidth(), root.winfo_screenheight()
    start = (width // 2, 26)
    end = (step.x, step.y)
    window = tk.Toplevel(root)
    window.withdraw()
    window.overrideredirect(True)
    window.attributes("-topmost", True)
    window.configure(bg=KEY)
    if os.name == "nt":
        window.attributes("-transparentcolor", KEY)
    window.geometry(f"{width}x{height}+0+0")
    canvas = tk.Canvas(window, bg=KEY, highlightthickness=0)
    canvas.pack(fill="both", expand=True)
    logo = ImageTk.PhotoImage(artwork("glyph").resize((27, 27)), master=window)
    window.update_idletasks()
    if os.name == "nt":
        u = ctypes.windll.user32
        u.GetParent.restype = ctypes.c_void_p
        hwnd = ctypes.c_void_p(u.GetParent(ctypes.c_void_p(window.winfo_id())))
        if hwnd:
            u.SetWindowLongW(hwnd, -20, u.GetWindowLongW(hwnd, -20) | 0x08000000 | 0x20 | 0x80)
    window.deiconify()
    began = time.monotonic()
    travel = 0 if reduced else min(0.38, 0.1 + math.dist(start, end) / 7400)
    travel *= {"慢": 1.8, "正常": 1, "快": 0.6}.get(speed, 1)
    duration = travel + (1.65 if guide else 0.13)

    def tick():
        if not window.winfo_exists():
            return
        elapsed = time.monotonic() - began
        canvas.delete("all")
        if elapsed >= duration:
            window.destroy()
            done()
            return
        t = min(1, elapsed / travel) if travel else 1
        x, y = curve(start, end, t)
        if t < 1:
            for j in range(9, 0, -1):
                px, py = curve(start, end, t - j * 0.027)
                r = (10 - j) / 2
                canvas.create_oval(
                    px - r,
                    py - r,
                    px + r,
                    py + r,
                    outline="",
                    fill=f"#{26:02x}{218 - 13 * j:02x}ff",
                )
            canvas.create_image(x, y, image=logo)
        else:
            x, y = end
            r = 18 if reduced else 16 + 4 * math.sin(10 * (elapsed - travel))
            canvas.create_oval(x - r, y - r, x + r, y + r, outline=CYAN, width=3)
            canvas.create_oval(x - 3, y - 3, x + 3, y + 3, fill="#ffffff", outline="")
            if step.x2 is not None and step.y2 is not None:
                canvas.create_line(x, y, step.x2, step.y2, arrow="last", fill=CYAN, width=3)
            tx = (x + 29) if x + 50 < width else x - 29
            ty = y - 24 if y > 45 else y + 24
            canvas.create_oval(tx - 11, ty - 11, tx + 11, ty + 11, fill="#166ee8", outline=CYAN)
            canvas.create_text(
                tx, ty, text=str(number), fill=INK, font=("Microsoft YaHei UI", -12, "bold")
            )
            if guide:
                canvas.create_rectangle(x - 32, y - 25, x + 32, y + 25, outline=CYAN, width=1)
                px = max(143, min(width - 143, x))
                py = y - 55 if y > 100 else y + 55
                canvas.create_rectangle(px - 139, py - 18, px + 139, py + 18, fill=BG, outline="")
                canvas.create_line(
                    px,
                    py + (18 if y > py else -18),
                    x,
                    y + (20 if y < py else -20),
                    arrow="last",
                    fill=CYAN,
                    width=2,
                )
                canvas.create_text(
                    px,
                    py,
                    text=step.label[:17],
                    font=("Microsoft YaHei UI", 11),
                    fill=INK,
                )
        window.after(17 if not reduced else 100, tick)

    window.after(1, tick)
    return window


class Approval:
    def __init__(self, root, title, summary, preview, manual, seconds, callback, can_listen=False):
        self.callback = callback
        self.manual = manual
        self.listening = False
        self.level = 0
        self.resolved = False
        self.window = w = tk.Toplevel(root)
        w.withdraw()
        w.title("Prism · " + title)
        w.attributes("-topmost", True)
        w.resizable(False, False)
        w.configure(bg=BG, padx=22, pady=18)

        def label(text, size, color):
            line = tk.Label(
                w,
                text=text,
                bg=BG,
                fg=color,
                wraplength=420,
                justify="left",
                font=("Microsoft YaHei UI", size),
            )
            line.pack(pady=4, anchor="w")
            return line

        label(title, 15, INK)
        # Show the complete task and disclosure while keeping buttons on-screen.
        if len(summary) <= 115 and summary.count("\n") <= 2:
            label(summary, 11, "#c7deff")
        else:
            body = tk.Frame(w, bg=BG)
            body.pack(fill="x", pady=5)
            bar = tk.Scrollbar(body)
            bar.pack(side="right", fill="y")
            full = tk.Text(
                body,
                width=40,
                height=5,
                wrap="char",
                bg=BG,
                fg="#c7deff",
                relief="flat",
                font=("Microsoft YaHei UI", -15),
                yscrollcommand=bar.set,
            )
            full.insert("end", summary)
            full.configure(state="disabled")
            full.pack(side="left", expand=True, fill="x")
            bar.configure(command=full.yview)
        if preview is not None:
            crop = preview.copy()
            d = ImageDraw.Draw(crop)
            x, y = crop.width // 2, crop.height // 2
            for c, n in (("white", 5), ("#e63052", 3)):
                d.ellipse((x - 12, y - 12, x + 12, y + 12), outline=c, width=n)
            self.photo = ImageTk.PhotoImage(crop, master=w)
            tk.Label(w, image=self.photo, bg=BG, bd=0).pack(pady=8)
        label(
            "只允许眼前这一步。请亲自核对对象、金额及条款。"
            if manual
            else "如实际涉及资金或签约，请取消并改用明确的指令。",
            10,
            "#ffc883",
        )
        self.meter = tk.Canvas(w, width=418, height=47, bg=BG, highlightthickness=0)
        self.meter.pack(fill="x", pady=4)
        row = tk.Frame(w, bg=BG)
        row.pack(fill="x")
        for label, ok in (("取消", False), ("仅允许这一步", True)):
            button = tk.Label(
                row,
                text=label,
                font=("Microsoft YaHei UI", 11, "bold"),
                width=17,
                pady=9,
                bg="#195ed6" if ok else "#172e4d",
                fg=INK,
                cursor="hand2",
                takefocus=False,
            )
            button.pack(side="right" if ok else "left")
            button.bind("<ButtonPress-1>", lambda event, b=button: setattr(self, "pressed", b))

            def release(event, b=button, answer=ok):
                if (
                    getattr(self, "pressed", None) == b
                    and 0 <= event.x < b.winfo_width()
                    and 0 <= event.y < b.winfo_height()
                ):
                    self.finish(answer)
                self.pressed = None

            button.bind("<ButtonRelease-1>", release)
        w.protocol("WM_DELETE_WINDOW", lambda: self.finish(False))
        w.bind("<Escape>", lambda _: self.finish(False))
        w.update_idletasks()
        x = max(0, (root.winfo_screenwidth() - w.winfo_reqwidth()) // 2)
        y = max(0, (root.winfo_screenheight() - w.winfo_reqheight()) // 2)
        w.geometry(f"+{x}+{y}")
        self.seconds = seconds
        self.until = time.monotonic() + seconds
        self.listening = can_listen and not manual
        w.deiconify()
        w.lift()
        self.tick()

    def tick(self):
        if self.resolved or not self.window.winfo_exists():
            return
        left = self.until - time.monotonic()
        if left <= 0:
            self.finish(False)
            return
        c = self.meter
        c.delete("all")
        c.create_oval(3, 5, 39, 41, width=3, outline="#244569")
        c.create_arc(
            3,
            5,
            39,
            41,
            start=90,
            extent=359 * left / self.seconds,
            style=tk.ARC,
            width=3,
            outline=CYAN,
        )
        c.create_text(21, 23, text=str(math.ceil(left)), fill=INK)
        if self.listening:
            for i, q in enumerate([0.18, 0.54, 0.85, 1, 0.6, 0.45, 0.2]):
                x = 60 + 6 * i
                h = 2 + 11 * q * self.level
                c.create_line(x, 23 - h, x, 23 + h, width=3, fill=CYAN, capstyle=tk.ROUND)
        c.create_text(
            110 if self.listening else 55,
            23,
            anchor="w",
            font=("Microsoft YaHei UI", 10),
            fill=CYAN,
            text="正在听，请说「执行」或「取消」" if self.listening else "请手动点击确认，超时自动取消",
        )
        self.window.after(35 if self.listening else 100, self.tick)

    def heard(self, yes):
        if self.manual or not self.listening:
            return
        if yes is None:
            self.listening = False
        else:
            self.finish(yes)

    def finish(self, yes):
        if self.resolved:
            return
        self.resolved = True
        self.window.destroy()
        self.callback(bool(yes and time.monotonic() < self.until))

    def destroy(self):
        self.resolved = True
        if self.window.winfo_exists():
            self.window.destroy()


class Progress:
    """Non-activating task capsule. The worker waits for removal before grabbing a frame."""

    def __init__(self, root, label, stop, reduced=False):
        from .ui import _badge

        w = self.window = tk.Toplevel(root)
        w.withdraw()
        w.overrideredirect(True)
        w.attributes("-topmost", True)
        w.configure(bg=KEY)
        if os.name == "nt":
            w.attributes("-transparentcolor", KEY)
        scale = max(1, min(2.5, root.winfo_fpixels("1i") / 96))
        width, height = round(360 * scale), round(52 * scale)
        c = tk.Canvas(w, width=width, height=height, highlightthickness=0, bg=KEY)
        c.pack()
        w.geometry(f"{width}x{height}+{max(0, (root.winfo_screenwidth() - width) // 2)}+7")
        c.create_line(
            height / 2,
            height / 2,
            width - height / 2,
            height / 2,
            fill=BG,
            width=height - 2,
            capstyle="round",
        )
        c.create_text(
            82 * scale,
            height / 2,
            text=label[:15],
            fill=INK,
            font=("Microsoft YaHei UI", -round(13 * scale)),
            anchor="w",
        )
        c.create_text(
            width - 35 * scale,
            height / 2,
            text="停止",
            fill="#ff91a5",
            font=("Microsoft YaHei UI", -round(13 * scale), "bold"),
        )
        c.bind("<Button-1>", lambda e: stop() if e.x >= width - 64 * scale else None)
        w.update_idletasks()
        if os.name == "nt":
            u = ctypes.windll.user32
            u.GetParent.restype = ctypes.c_void_p
            hwnd = ctypes.c_void_p(u.GetParent(ctypes.c_void_p(w.winfo_id())))
            if hwnd:
                u.SetWindowLongW(hwnd, -20, u.GetWindowLongW(hwnd, -20) | 0x08000000 | 0x80)
        mark = c.create_image(42 * scale, height / 2)
        start = time.monotonic()

        def tick():
            image = _badge(0.84 * scale, t=time.monotonic() - start, mode="busy", reduced=reduced)
            self.face = ImageTk.PhotoImage(image, master=w)
            c.itemconfig(mark, image=self.face)
            if not reduced:
                w.after(34, tick)

        tick()
        w.deiconify()

    def destroy(self):
        self.window.destroy()
