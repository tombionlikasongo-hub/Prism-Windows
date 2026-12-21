"""Windows preferences, history and session-only device controls."""

from __future__ import annotations

import json
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from . import about, core, desktop, preferences, provider_ui
from .ui import _work_area
from .voice import list_inputs

BG = "#091428"
PANE = "#101f37"
ROW = "#19314f"
BLUE = "#1863db"
TEXT = "#eef7ff"
MUTE = "#9cb5cf"
AQUA = "#69e6ff"
WARN = "#ffb9ac"
MODES = {"drive": "直接控制", "dry-run": "仅预演", "guide": "指引", "background": "后台（仅打开）"}


class Advanced:
    def __init__(self, host):
        self.host = host
        self.win = w = tk.Toplevel(host.root)
        w.withdraw()
        w.title("Prism   /   更多设置")
        w.configure(bg=BG)
        w.protocol("WM_DELETE_WINDOW", self.close)
        w.bind("<Escape>", lambda _: self.close())
        left, top, right, bottom = _work_area(w)
        ww, wh = right - left, bottom - top
        dpi = max(1.0, w.winfo_fpixels("1i") / 96)
        self.units = max(0.8, min(dpi, (ww - 24) / 760, (wh - 64) / 530))
        self.font = ("Microsoft YaHei UI", -round(14 * self.units))
        width = min(ww - 24, round(806 * self.units))
        height = min(wh - round(64 * dpi), round(650 * self.units))
        w.minsize(min(width, round(710 * self.units)), min(height, round(405 * self.units)))
        self._closed = False
        self._timer = None
        self.status = tk.StringVar(master=w, value="设置更改后，请点击保存。")
        o = host.options
        self.vars = {
            k: tk.StringVar(master=w, value=str(v))
            if type(v) != bool
            else tk.BooleanVar(master=w, value=v)
            for k, v in vars(o).items()
        }
        footer = tk.Frame(w, bg=BG, padx=15, pady=12)
        footer.pack(fill="x", side="bottom")
        self.button(footer, "保存并返回", self.save, BLUE).pack(side="right")
        self.button(footer, "关闭", self.close).pack(side="right", padx=9)
        self.label(footer, "", AQUA, textvariable=self.status, wraplength=round(380 * self.units)).pack(
            side="left", anchor="w"
        )
        nav = tk.Frame(w, bg=BG, padx=12, pady=12)
        nav.pack(side="left", fill="y")
        self.label(nav, "  PRISM", AQUA, size=14, bold=True).pack(anchor="w", pady=(2, 18))
        viewport = tk.Frame(w, bg=PANE)
        viewport.pack(side="left", fill="both", expand=True, pady=(12, 0), padx=(0, 12))
        self.scroller = tk.Canvas(viewport, bg=PANE, bd=0, highlightthickness=0)
        sb = ttk.Scrollbar(viewport, command=self.scroller.yview)
        sb.pack(side="right", fill="y")
        self.scroller.configure(yscrollcommand=sb.set, yscrollincrement=12)
        self.scroller.pack(fill="both", expand=True)
        self.content = tk.Frame(self.scroller, bg=PANE, padx=16, pady=14)
        self._page_id = self.scroller.create_window(0, 0, anchor="nw", window=self.content)
        self.scroller.bind("<Configure>", self._resize)
        self.content.bind("<Configure>", self._region)
        w.bind("<MouseWheel>", self._wheel)
        w.bind("<FocusIn>", self._reveal, add="+")
        self.nav = {}
        self.pages = {}
        self.pulse = None
        self.selected = None
        self._voices = []
        self.modevar = tk.StringVar(master=w, value=MODES[o.mode])
        self.turn = tk.StringVar(master=w, value="关闭")
        self.external = tk.BooleanVar(master=w, value=False)
        self.bare = tk.StringVar(master=w, value="裸板 · BOOT")
        self.enable = tk.BooleanVar(master=w, value=False)
        self.port = tk.StringVar(master=w)
        self.window = tk.StringVar(master=w)
        self.device = tk.StringVar(master=w)
        self.voice = tk.StringVar(master=w)
        self.mcp = tk.BooleanVar(master=w, value=host.bridge.active)
        sections = [
            ("执行与隐私", self.privacy),
            ("语音与唤醒", self.voice_settings),
            ("控制与动效", self.controls),
            ("本机记忆", self.memory),
            ("任务记录", self.history),
            ("Prism Core", self.hardware),
            ("MCP 接入", self.integration),
            ("模型与服务", lambda p: provider_ui.build(self, p)),
            ("关于与更新", lambda p: about.build(self, p)),
        ]
        for title, fn in sections:
            b = self.button(nav, title, lambda t=title: self.show(t), BG)
            b.configure(pady=max(1, round(self.units * 3)))
            b.pack(fill="x", pady=1)
            self.nav[title] = b
            page = tk.Frame(self.content, bg=PANE)
            self.pages[title] = page
            self.label(page, title, TEXT, 16, True).pack(anchor="w", pady=(0, 10))
            fn(page)
        self.show("执行与隐私")
        w.geometry(
            f"{width}x{height}+{left + (ww - width) // 2}+{top + max(0, (wh - height - round(42 * dpi)) // 2)}"
        )
        w.deiconify()
        w.lift()
        self.refresh()

    def _resize(self, e):
        self.scroller.itemconfigure(self._page_id, width=e.width)
        available = max(120, e.width - 36)
        for page in self.pages.values():
            for widget in page.winfo_children():
                if isinstance(widget, (tk.Label, tk.Checkbutton)):
                    widget.configure(
                        wraplength=available - (36 if isinstance(widget, tk.Checkbutton) else 0)
                    )

    def _region(self, e):
        self.scroller.configure(scrollregion=(0, 0, e.width, e.height + 10))

    def _wheel(self, e):
        if isinstance(e.widget, (tk.Listbox, tk.Text, ttk.Combobox)):
            return
        self.scroller.yview_scroll(-3 if e.delta > 0 else 3, "units")

    def _reveal(self, e):
        if not str(e.widget).startswith(str(self.content) + "."):
            return
        y = e.widget.winfo_rooty() - self.scroller.winfo_rooty()
        extra = y + e.widget.winfo_height() - self.scroller.winfo_height()
        if y < 0 or extra > 0:
            self.scroller.yview_scroll(y // 12 - 1 if y < 0 else extra // 12 + 1, "units")

    def label(self, parent, text, fg=TEXT, size=10, bold=False, **kw):
        kw.setdefault("wraplength", round(540 * getattr(self, "units", 1.0)))
        return tk.Label(
            parent,
            text=text,
            fg=fg,
            bg=parent["bg"],
            anchor="w",
            justify="left",
            font=("Microsoft YaHei UI", -round(size * 1.36 * self.units), "bold" if bold else "normal"),
            **kw,
        )

    def note(self, p, text, color=MUTE):
        self.label(p, text, color, 9).pack(anchor="w", fill="x", pady=(1, 8))

    def row(self, p):
        r = tk.Frame(p, bg=p["bg"])
        r.pack(fill="x", pady=4)
        return r

    def button(self, p, title, cmd, bg=ROW):
        return tk.Button(
            p,
            text=title,
            font=self.font,
            command=cmd,
            bg=bg,
            fg=TEXT,
            relief="flat",
            bd=0,
            highlightthickness=0,
            cursor="hand2",
            activebackground=BLUE,
            activeforeground=TEXT,
            padx=12,
            pady=6,
        )

    def check(self, p, text, var, cmd=None):
        if type(var) == str:
            var = self.vars[var]
        b = tk.Checkbutton(
            p,
            text=text,
            font=self.font,
            wraplength=round(480 * self.units),
            justify="left",
            variable=var,
            command=cmd,
            anchor="w",
            bg=p["bg"],
            fg=TEXT,
            selectcolor=ROW,
            activebackground=PANE,
            activeforeground=AQUA,
            highlightthickness=0,
        )
        b.pack(fill="x", pady=3)
        return b

    def combo(self, p, title, var, items):
        r = self.row(p)
        self.label(r, title, width=13).pack(side="left")
        box = ttk.Combobox(r, textvariable=var, values=list(items), state="readonly", font=self.font)
        # Scrolling through settings should never change a permission or device.
        box.bind(
            "<MouseWheel>",
            lambda event: self.scroller.yview_scroll(-3 if event.delta > 0 else 3, "units") or "break",
        )
        box.pack(side="left", expand=True, fill="x")
        return box

    def entry(self, p, title, name):
        r = self.row(p)
        self.label(r, title, width=13).pack(side="left")
        tk.Entry(
            r,
            font=self.font,
            textvariable=self.vars[name],
            bg=ROW,
            fg=TEXT,
            insertbackground=AQUA,
            bd=6,
            relief="flat",
            exportselection=False,
        ).pack(side="left", fill="x", expand=True)

    def show(self, title):
        for k, p in self.pages.items():
            p.pack_forget()
            self.nav[k].configure(bg=ROW if k == title else BG, fg=AQUA if k == title else TEXT)
        self.pages[title].pack(fill="both", expand=True)
        self.scroller.yview_moveto(0)
        self.current = title
        if title == "语音与唤醒" and not self._voices:
            self._voices = ["系统默认"]

            def worker():
                try:
                    self._voices.extend(preferences.voices())
                except (OSError, KeyError):
                    pass

            threading.Thread(target=worker, daemon=True).start()

    def privacy(self, p):
        self.combo(p, "操作模式", self.modevar, MODES.values())
        self.note(p, "预演只展示计划。指引会标出位置，由你操作。后台只派发打开请求。")
        self.windows = {"整个主屏幕": None, **desktop.windows()}
        prior = self.host.target
        if prior and prior not in self.windows.values():
            self.windows["已失效，请重选窗口"] = prior
        self.window.set(next(k for k, v in self.windows.items() if v == prior))
        self.combo(p, "本次共享范围", self.window, self.windows)
        self.note(
            p,
            "指定窗口后，只能在该前台窗口内操作。窗口关闭或失去焦点就停止。重新打开应用后需重新选择。",
            AQUA,
        )
        self.check(p, "普通确认框自动收音，听到「执行」或「取消」后响应", "confirm_voice")
        self.note(p, "录音或旁人也可能触发。启用本人声纹后改为手动。资金和签约操作必须逐步点击。", WARN)
        self.combo(p, "普通确认秒数", self.vars["countdown"], map(str, range(3, 31)))
        self.combo(p, "指针偏移容差", self.vars["tolerance"], ["4", "12", "32"])
        self.note(p, "容差单位为像素。任务期间鼠标明显移动会取消待执行的手势。")
        self.check(p, "展开浮窗时自动刷新余额，间隔至少 60 秒", "automatic_balance")
        self.note(p, "保存个人密钥后生效。此选项不会打开看屏，也不会在空闲时定时查询。")

    def voice_settings(self, p):
        self.check(p, "免按键唤醒仅试听，显示转写但不执行指令", "practice")
        self.note(p, "仅试听不影响按键说话。启用免按键或声纹请返回上一层设置。")
        self.check(p, "优先使用已安装的 Whisper Turbo", "turbo")
        self.turbo_label = self.label(p, "", AQUA, 9)
        self.turbo_label.pack(anchor="w")
        self.button(p, "下载并校验本地 Turbo 模型", lambda: self.host.action("turbo")).pack(
            anchor="w", pady=6
        )
        self.note(p, "从 GitHub 下载约 564 MB，安装时请预留 1.7 GB。未安装时使用随包提供的 Base。")
        self.combo(p, "识别语言", self.vars["language"], ("zh", "en", "auto"))
        self.note(p, "zh 为中文，en 为英文，auto 自动判断。唤醒和确认始终使用中文。")
        self.check(p, "将完整指令音频交给独立的本机 Whisper 服务", "service")
        self.note(
            p, "仅在你已配置并信任 127.0.0.1:8178 的本机服务时启用。服务不可用时回退到内置模型。", WARN
        )
        items = list_inputs()
        self.devices = {"系统默认": -1, **{f"{i}  {name}": i for i, name in items}}
        selected = self.host.options.device
        if selected not in self.devices.values():
            self.devices[f"{selected}  暂不可用，请重新选择"] = selected
        self.device.set(next(k for k, v in self.devices.items() if v == selected))
        self.combo(p, "麦克风", self.device, self.devices)
        self.check(p, "任务结束后朗读结果，默认使用 Windows 本机声音", "speak")
        self.voice.set(self.host.options.voice_name or "系统默认")
        self.voices_box = self.combo(p, "声音", self.voice, ["系统默认"])
        self.combo(p, "语速", self.vars["rate"], map(str, range(-5, 6)))
        self.note(p, "播报期间暂停唤醒，避免扬声器触发下一条指令。按 Esc 可中止播报。")

        from .narrator import VOICES

        self.check(p, "改用 OpenAI 云端朗读，使用单独保存的 OpenAI 密钥", "openai_tts")
        self.note(
            p,
            "开启后会把过滤后的结果文字发给 OpenAI，可能含个人信息并产生费用。合成声音由 AI 生成。",
            WARN,
        )
        self.combo(p, "云端声音", self.vars["remote_voice"], VOICES)

        def preview():
            from dataclasses import replace

            try:
                temp = replace(
                    self.host.options,
                    speak=True,
                    rate=int(self.vars["rate"].get()),
                    openai_tts=self.vars["openai_tts"].get(),
                    remote_voice=self.vars["remote_voice"].get(),
                    voice_name="" if self.voice.get() == "系统默认" else self.voice.get(),
                )
                self.host._speak("你好，我是棱镜。准备好为你打开网页。", temp)
            except ValueError:
                self.status.set("请确认朗读设置。")

        row = self.row(p)
        self.button(row, "试听回复", preview).pack(side="left")
        self.button(row, "停止试听", self.host._quiet).pack(side="right")

    def controls(self, p):
        self.check(p, "启动时收起为顶部迷你窗口", "compact")
        self.check(p, "空闲时让迷你窗口跟随鼠标", "follow")
        self.combo(p, "操作速度", self.vars["pace"], ["稳妥", "正常", "快"])
        self.combo(p, "指针速度", self.vars["flight_speed"], ["慢", "正常", "快"])
        self.check(p, "操作时显示目标光环、箭头和步骤编号", "marks")
        self.note(p, "指引模式始终标出目标。操作前移除标注，不会叠加到下一次看屏。")

        for name, key in [("按住说话", "talk"), ("展开或收起", "panel"), ("紧急停止", "stop")]:
            self.entry(p, name, key)
        self.note(
            p,
            "用 + 连接组合键，例如 Ctrl+Shift+Space。至少包含 Ctrl、Alt 或 Win，可加 Shift，最后一键可用字母、数字、Space 或 F1–F24。",
        )
        self.note(
            p, "Esc 取消当前任务。连按两次 Esc 或按紧急停止键，会同时关闭唤醒、设备控制和外部连接。", AQUA
        )
        self.check(p, "减少动态效果", "reduced")
        self.note(p, "关闭悬停环绕、飞行动画并简化音轨。")

        def reset():
            for k in ("talk", "panel", "stop"):
                self.vars[k].set(getattr(preferences.Options(), k))

        self.button(p, "恢复默认快捷键", reset).pack(anchor="w", pady=15)

    def listbox(self, p, rows):
        r = self.row(p)
        sb = ttk.Scrollbar(r)
        sb.pack(side="right", fill="y")
        box = tk.Listbox(
            r,
            font=self.font,
            height=rows,
            bg=BG,
            fg=TEXT,
            activestyle="none",
            selectbackground=BLUE,
            highlightthickness=0,
            bd=6,
            relief="flat",
            exportselection=False,
            yscrollcommand=sb.set,
        )
        sb.config(command=box.yview)
        box.pack(fill="x", expand=True)
        return box

    def memory(self, p):
        self.check(p, "将已完成的网站和常用操作记在本机，优先本地执行", "remember")
        self.memory_list = self.listbox(p, 6)
        self.reload_memory()
        r = self.row(p)
        self.button(r, "删除选中项", self.forget).pack(side="left")
        self.button(r, "清空记忆", lambda: self.clear(False)).pack(side="right")
        self.check(p, "允许将下方偏好附加到看屏请求", "use_notes")
        self.notes = tk.Text(
            p,
            font=self.font,
            height=4,
            wrap="word",
            bg=BG,
            fg=TEXT,
            insertbackground=AQUA,
            bd=8,
            relief="flat",
        )
        self.notes.insert("1.0", self.host.options.notes)
        self.notes.pack(fill="x", pady=4)
        self.note(p, "最多 360 字，使用当前 Windows 用户加密保存。不要写入密钥、证件号码或账户信息。")

        self.app_notes = preferences.checked_notes(self.host.options.app_notes)
        self.label(p, "应用专属指令", AQUA).pack(anchor="w", pady=6)
        apps = set(self.app_notes)
        for item in self.windows.values():
            if item:
                try:
                    name = desktop.process(item[1]).lower()
                    if name.endswith(".exe"):
                        apps.add(name)
                except (OSError, AttributeError):
                    pass
        self.app_name = tk.StringVar(master=self.win, value=next(iter(sorted(apps)), ""))
        box = self.combo(p, "前台应用", self.app_name, sorted(apps))
        self.app_text = tk.Text(
            p,
            font=self.font,
            height=3,
            wrap="word",
            bg=BG,
            fg=TEXT,
            insertbackground=AQUA,
            bd=8,
            relief="flat",
        )
        self.app_text.pack(fill="x")

        def select(event=None):
            self.app_text.delete("1.0", "end")
            self.app_text.insert("1.0", self.app_notes.get(self.app_name.get(), ""))

        box.bind("<<ComboboxSelected>>", select)
        select()
        buttons = self.row(p)
        self.button(buttons, "保留此条", self.keep_rule).pack(side="left")
        self.button(buttons, "移除此条", lambda: self.keep_rule(True)).pack(side="right")
        self.note(p, "仅在允许附加偏好且该程序位于前台时发送。修改后点保留此条，再保存并返回。")

    def keep_rule(self, remove=False):
        name = self.app_name.get()
        if not name:
            return
        values = self.app_notes.copy()
        if remove:
            values.pop(name, None)
            self.app_text.delete("1.0", "end")
        else:
            values[name] = self.app_text.get("1.0", "end").strip()
        try:
            raw = json.dumps(values, ensure_ascii=False)
            self.app_notes = preferences.checked_notes(raw)
            self.vars["app_notes"].set(raw)
            self.status.set("已更新应用偏好，请保存并返回。")
        except ValueError as error:
            self.status.set(str(error))

    def reload_memory(self):
        self.entries = self.host.actions.entries()
        self.memory_list.delete(0, "end")
        for kind, target in self.entries:
            self.memory_list.insert("end", f"  {kind}    {target}")

    def forget(self):
        sel = self.memory_list.curselection()
        if not sel:
            return
        try:
            self.host.actions.forget(*self.entries[sel[0]])
        except (OSError, ValueError):
            self.status.set("删除失败，请检查文件权限。")
        self.reload_memory()

    def history(self, p):
        self.check(p, "加密保留最近 100 条任务记录", "keep_history")
        self.note(p, "记录在本机，不保存录音或截图。回放只展示曾经的步骤，不会重新提交请求。")
        self.log = self.listbox(p, 8)
        self.details = self.label(p, "选择任务查看步骤与耗时。", AQUA, 9)
        self.details.pack(fill="x", pady=8)
        for row in self.host.history.items:
            self.log.insert("end", f"  {row['time']}    {row['outcome']}    {row['title'][:32]}")
        self.log.bind("<<ListboxSelect>>", lambda _: self.explain())
        row = self.row(p)
        self.button(row, "仅预演回放", self.replay).pack(side="left")
        self.button(row, "清空记录", lambda: self.clear(True)).pack(side="right")

    def explain(self):
        sel = self.log.curselection()
        if sel:
            row = self.host.history.items[sel[0]]
            self.details.configure(text=f"{row.get('ms', 0)} 毫秒    " + "  →  ".join(row["steps"])[:126])

    def replay(self):
        sel = self.log.curselection()
        if not sel:
            return
        steps = self.host.history.items[sel[0]]["steps"]
        self.selected = iter(enumerate(steps, 1))
        self.next_step()

    def next_step(self):
        if self.pulse:
            self.win.after_cancel(self.pulse)
        index, step = next(self.selected, (0, ""))
        self.details.configure(text=f"预演    {index} / {step}" if index else "回放完成，没有操作桌面。")
        self.pulse = self.win.after(920, self.next_step) if index else None

    def clear(self, log):
        if not messagebox.askyesno(
            "Prism", "确认清空任务记录？" if log else "确认清空快捷记忆？", parent=self.win
        ):
            return
        try:
            if log:
                self.host.history.clear()
                self.log.delete(0, "end")
                self.details.configure(text="")
                if self.pulse:
                    self.win.after_cancel(self.pulse)
            else:
                self.host.actions.clear()
                self.reload_memory()
        except OSError:
            self.status.set("无法清除，请检查目录权限。")

    def hardware(self, p):
        self.note(p, "ESP32-S3 N16R8   /   Core R1    ·    请连接原生 USB 口。", AQUA)
        self.device_kind = self.combo(p, "配置", self.bare, ["裸板 · BOOT", "完整机芯"])
        self.ports = self.combo(p, "设备", self.port, [])
        self.refresh_ports()
        self.bare.trace_add("write", lambda *_: self._device_state())
        row = self.row(p)
        self.scan = self.button(row, "刷新串口", self.refresh_ports)
        self.scan.pack(side="left")
        self.plug = self.button(row, "连接", self.connect)
        self.plug.pack(side="left", padx=8)
        self.external_box = self.check(p, "完整机芯使用 Core 麦克风（INMP441）", self.external)
        self.turn_box = self.combo(p, "旋钮", self.turn, ["关闭", "滚动页面", "系统音量"])
        self.enabled_box = self.check(
            p, "本次连接允许硬件控制 Prism", self.enable, lambda: self.host.core.enable(self.enable.get())
        )
        self.hardware_text = self.label(p, "", AQUA)
        self.hardware_text.pack(anchor="w", pady=6)
        self.note(
            p,
            "连接后先验机，默认不执行指令。设备控制开关立即生效，关闭设置后再按住说话，松开提交，双击停止。设备不能批准确认框。",
        )
        r = self.row(p)
        self.lights = []
        for label, code in (("执行灯", "BUSY"), ("等待灯", "ASK"), ("完成反馈", "DONE")):
            button = self.button(
                r,
                label,
                lambda state=code: setattr(self.host.core, "indication", (state, time.monotonic() + 1.5)),
            )
            button.pack(side="left", padx=3)
            self.lights.append(button)

    def refresh_ports(self):
        try:
            values = core.ports()
        except (ImportError, OSError, ValueError):
            values = []
        self.ports.configure(values=values)
        if self.port.get() not in values:
            self.port.set(values[0] if len(values) == 1 else "")
        if hasattr(self, "plug"):
            self._device_state()
            self.status.set(
                "选择串口后点击连接。" if values else "未检测到开发板，请检查 USB 连接后刷新。"
            )

    def connect(self):
        try:
            if self.host.core.session:
                self.host.disconnect()
            elif not self.port.get():
                self.status.set("请先选择设备串口。")
                return
            else:
                self.host.core.connect(
                    self.port.get(), self.bare.get().startswith("裸"), self.external.get(), self.turn.get()
                )
            self._device_state()
        except (OSError, ValueError):
            self.status.set("无法连接，请检查连接和串口占用。")

    def integration(self, p):
        self.check(p, "本次会话允许 MCP 客户端连接", self.mcp, self.toggle_mcp)
        self.note(
            p,
            "启用后，当前 Windows 用户的本机进程可以通过命名管道请求操作。每次取图、任务和控制都需手动同意。双击 Esc 或退出关闭连接。",
            WARN,
        )
        self.label(p, "MCP 客户端配置", AQUA).pack(anchor="w", pady=(10, 6))
        command = (
            Path(sys.executable).with_name("Prism-MCP.exe")
            if getattr(sys, "frozen", False)
            else Path(sys.executable)
        )
        cfg = {
            "command": str(command),
            "args": []
            if getattr(sys, "frozen", False)
            else [str(Path(__file__).resolve().parent.parent / "run_mcp.py")],
        }
        box = tk.Text(p, font=self.font, height=10, bg=BG, fg=TEXT, wrap="char", relief="flat", bd=10)
        box.insert("1.0", json.dumps({"mcpServers": {"prism": cfg}}, ensure_ascii=False, indent=2))
        box.configure(state="disabled")
        box.pack(fill="x")
        self.note(p, "配置中只有启动程序和参数。可选中复制，不需要粘贴任何 API 密钥。")

    def toggle_mcp(self):
        try:
            if self.mcp.get():
                self.host.bridge.start()
            else:
                self.host.close_bridge()
        except (OSError, ValueError, RuntimeError):
            self.mcp.set(self.host.bridge.active)
            self.status.set("连接状态未能更改，请检查本机权限。")
        else:
            self.status.set("MCP 已在本次会话开启。" if self.mcp.get() else "MCP 已关闭。")

    def refresh(self):
        if not self.win.winfo_exists():
            return
        self.mcp.set(self.host.bridge.active)
        self.turbo_label.configure(text=self.host.turbo_status)
        if self._voices and tuple(self.voices_box.cget("values")) != tuple(self._voices):
            self.voices_box.configure(values=tuple(self._voices))
        self._device_state()
        self._timer = self.win.after(240, self.refresh)

    def _device_state(self):
        dial = self.host.core
        s = dial.session
        self.plug.configure(text="断开" if s else "连接")
        if s:
            expected = "裸板 · BOOT" if s.bare else "完整机芯"
            if self.bare.get() != expected:
                self.bare.set(expected)
            self.external.set(s.external)
            self.turn.set(s.turn)
        bare = self.bare.get().startswith("裸")
        if bare:
            self.external.set(False)
            self.turn.set("关闭")
        self.scan.configure(state="disabled" if s else "normal")
        for b in (self.device_kind, self.ports):
            b.configure(state="disabled" if s else "readonly")
        self.turn_box.configure(state="disabled" if s or bare else "readonly")
        self.external_box.configure(state="disabled" if s or bare else "normal")
        for b in self.lights:
            b.configure(state="normal" if s and s.connected and not s.enabled else "disabled")
        self.enabled_box.configure(state="normal" if s and s.connected and not s.held else "disabled")
        self.enable.set(bool(s and s.enabled))
        self.hardware_text.configure(text=(s.message + f"    输入电平 {s.peak}%") if s else dial.problem)

    def save(self):
        try:
            data = {
                name: type(old)(self.vars[name].get()) for name, old in vars(self.host.options).items()
            }
            data.update(
                mode=next(k for k, v in MODES.items() if v == self.modevar.get()),
                device=self.devices.get(self.device.get(), -1),
                notes=self.notes.get("1.0", "end").strip(),
                voice_name="" if self.voice.get() == "系统默认" else self.voice.get(),
            )
            opts = preferences.Options(**data).checked()
            target = self.windows[self.window.get()]
            self.host.configure(opts, target)
        except (ValueError, KeyError, OSError) as error:
            self.status.set(
                str(error)[:90] if isinstance(error, ValueError) else "保存失败，请检查本机权限。"
            )
            return
        self.close()

    def close(self):
        if self._closed:
            return
        self._closed = True
        for timer in (self.pulse, self._timer):
            if timer:
                self.win.after_cancel(timer)
        self.host._quiet()
        self.win.destroy()
        self.host.advanced = None
        self.host.ui.restore_after_capture()
        self.host.ui._show("mini", focus=False)
        self.host._restart()
