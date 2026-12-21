"""Tk owns UI state. Each worker owns exactly one revocable ticket."""

from __future__ import annotations

import os
import queue
import re
import sys
import threading
import time
import tkinter as tk
from pathlib import Path

from . import cloud, desktop, models
from .vault import Vault
from .actions import Actions, click_at, cursor_position, scroll_at
from .ui import PrismUI
from .voice import VoiceEngine

RESTRICTED = re.compile(
    r"sk-[a-z0-9_-]{12,}|api[ _-]?key|提交|发送|发布|付款|支付|转[账帐]|转款|签字|签名|签[约署]|签合同|合同|汇款|收款|充[值錢钱]|下单|"
    r"购买|交易|提现|结算|银行卡|信用卡|密码|验证码|密钥|口令|删除|卸载|安装|"
    r"付款|轉帳|簽署|簽約|合約|密碼|驗證碼|刪除|[a-z]+://[^ /]*@|"
    r"(?<![a-z])(?:pay(?:ment)?|transfer|purchase|buy|order|checkout|wire|sign(?:ature)?|contract|"
    r"password|passcode|otp|delete|install|send|submit|publish)(?![a-z])",
    re.I,
)
NO_AUTOMATION = "这类操作请在目标应用中亲自核对并完成。"


def restricted(text):
    return bool(RESTRICTED.search(text) or RESTRICTED.search(re.sub(r"\s+", "", text)))


def local_dir():
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "PrismWindows"


def packaged_models():
    return (
        Path(sys.executable).parent
        if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parent.parent
    ) / "models"


def confirmation(root, proposal, image, reply):
    """A fresh physical mouse button click, no voice or default Enter approval."""
    from PIL import ImageTk, ImageDraw

    popup = tk.Toplevel(root)
    popup.withdraw()
    popup.title("Prism · 确认一次操作")
    popup.configure(bg="#0B1426", padx=22, pady=16)
    popup.resizable(False, False)
    popup.attributes("-topmost", True)
    desc = {"click": "单击", "double": "双击", "up": "向上滚动", "down": "向下滚动"}[proposal.kind]

    def label(text, colour, size):
        tk.Label(
            popup,
            text=text,
            bg="#0B1426",
            fg=colour,
            wraplength=425,
            justify="left",
            font=("Microsoft YaHei UI", size),
        ).pack(pady=5, anchor="w")

    label(f"确认{desc}标记处？", "#EEF7FF", 15)
    label("目标提示  " + proposal.label, "#BBD9FF", 11)
    crop = image.copy()
    draw = ImageDraw.Draw(crop)
    draw.ellipse((123, 51, 147, 75), outline="white", width=4)
    draw.ellipse((123, 51, 147, 75), outline="#E02B48", width=2)
    photo = ImageTk.PhotoImage(crop, master=popup)
    popup.preview = photo
    tk.Label(popup, image=photo, bd=0).pack(pady=8)
    label("请核对红圈内的实际内容。涉及资金或签约请取消并自行操作。20 秒后自动取消。", "#F8C68D", 10)
    bar = tk.Frame(popup, bg="#0B1426")
    bar.pack(fill="x", pady=6)

    def finish(yes=False):
        if not popup.winfo_exists():
            return
        popup.after_cancel(timeout)
        popup.destroy()
        reply(yes)

    for word, yes in [("取消", False), ("仅允许本次", True)]:
        btn = tk.Button(
            bar,
            text=word,
            width=13,
            takefocus=False,
            font=("Microsoft YaHei UI", 11),
            command=lambda v=yes: finish(v),
        )
        btn.pack(side="right" if yes else "left", padx=4)
    popup.protocol("WM_DELETE_WINDOW", finish)
    popup.bind("<Escape>", lambda _: finish())
    timeout = popup.after(20_000, finish)
    popup.update_idletasks()
    w, h = popup.winfo_reqwidth(), popup.winfo_reqheight()
    popup.geometry(
        f"+{max(0, (root.winfo_screenwidth() - w) // 2)}+{max(0, (root.winfo_screenheight() - h) // 2)}"
    )
    popup.deiconify()
    popup.lift()
    return popup


class Controller:
    def __init__(self, root):
        self.root = root
        self.events = queue.SimpleQueue()
        self.data = local_dir()
        self.vision = False
        self.vault = Vault(self.data)
        self.path = self.data / "models"
        self.actions = Actions(self.data)
        self.job = self.popup = self.draft = None
        self.voice_epoch = 0
        self.wake = self.owner = self.has_models = self.downloading = False
        self.alive = True
        self.ui = PrismUI(root, self.action)
        self.voice = VoiceEngine(self.path, self._voice_event)
        self.post("enrolled", self.voice.enrolled)
        self.post("has_key", self.vault.path.is_file())
        self.hotkeys = desktop.Hotkeys(lambda k, v: self.events.put(("hot", k, v)))
        self._models(False)
        self.root.after(20, self._pump)

    def post(self, kind, value):
        self.ui.update(kind, value)

    def _voice_event(self, kind, value):
        self.events.put((self.voice_epoch, kind, value))

    def _models(self, download):
        if self.downloading:
            return
        self.downloading = True
        self.post("status", "正在校验本机模型")

        def load():
            try:
                path = packaged_models()
                if not models.ready(self.path):
                    if download or path.is_dir():
                        models.install(
                            self.path,
                            lambda text: self.events.put(("ui", "status", text)),
                            bundled=None if download else path,
                        )
                    else:
                        self.events.put(("model", False, "可输入文字，语音模型可从设置下载"))
                        return
                self.events.put(("model", True, "本地语音已启用"))
            except Exception:
                self.events.put(("model", False, "无法准备模型，请在设置里重试下载。"))

        threading.Thread(target=load, daemon=True).start()

    def _pump(self):
        try:
            for _ in range(100):
                if not self.alive or self.events.empty():
                    return
                origin, kind, value = self.events.get()
                if origin == "hot":
                    self.action(kind, value)
                elif origin == "model":
                    self.has_models, self.downloading = bool(kind), False
                    self.post("models", self.has_models)
                    self.post("status", value)
                    if self.has_models:
                        self._restart()
                elif origin == "ui":
                    self.post(kind, value)
                elif isinstance(origin, threading.Event):
                    if origin is not self.job or origin.is_set():
                        continue
                    if kind == "pending":
                        self.post("status", "正在看屏，按 Esc 取消")
                        self.ui.restore_after_capture()
                    elif kind == "confirm":
                        if self.ui.hidden:
                            self._ask(origin, *value)
                        else:
                            self.ui.hide_for_capture()
                            self.root.after(
                                165,
                                lambda t=origin, args=value: self._ask(t, *args) if self.job is t else None,
                            )
                    else:
                        self.finish(origin, kind, value)
                elif origin == self.voice_epoch and self.job is None:
                    if kind == "command":
                        if not self.ui.confirm and self.ui.page != "settings":
                            self.submit(value)
                        elif not self.ui.confirm:
                            self.post("error","请先收起设置，再说一遍指令。")
                    else:
                        if kind == "partial" and value and not restricted(value):
                            self.draft = (value, time.monotonic(), self.actions.plan(value))
                        if kind == "error" and self.wake and not self.ui.state.get("ready", False):
                            self.wake = False
                            self.post("wake", False)
                        self.post(kind, value)
        except Exception:
            self.stop()
            self.post("error", "操作已停止，请重试。")
        finally:
            if self.alive:
                self.root.after(20, self._pump)

    def _invalidate(self):
        self.voice.cancel()
        self.voice_epoch += 1
        self.draft = None
        for k, v in [("listening", False), ("partial", ""), ("level", 0.0)]:
            self.post(k, v)

    def _restart(self):
        self._invalidate()
        if self.has_models:
            self.voice.start(self.wake, self.owner)

    def action(self, kind, value=None):
        try:
            self._action(kind, value)
        except (ValueError, OSError) as exc:
            self.post(
                "error", str(exc) if isinstance(exc, ValueError) else "Windows 无法完成此操作，请检查设置。"
            )

    def _action(self, kind, value):
        if kind == "quit":
            self.alive = False
            self.hotkeys.quit.set()
            self.stop()
            self.voice.stop()
            self.root.destroy()
            return
        if kind in ("stop", "lock", "escape"):
            if kind == "escape" and not (self.job or self.ui.state["listening"] or self.draft):
                self._invalidate()
                return
            self.stop()
            if kind == "lock":
                self.wake = False
                self.post("wake", False)
                self.vision = False
                self.post("vision", False)
                self.voice.stop()
            return
        if kind == "unlock":
            self._restart()
            return
        if kind == "hotkey_error":
            self.post("error", "快捷键被占用，请用浮窗按钮。")
            return
        if kind == "toggle" and not self.ui.hidden:
            self.ui.toggle()
            return
        if self.job:
            return
        if kind == "submit":
            self.submit(value)
        elif kind in ("wake", "owner", "enroll", "press", "release"):
            if not self.has_models:
                self.post("error", "请先在设置里准备语音模型。")
                return
            if kind == "release":
                self.voice.release()
            elif kind == "press":
                self._invalidate()
                if not self.ui.state.get("ready"):
                    self.voice.start(self.wake, self.owner)
                self.voice.press()
            elif kind == "enroll":
                self._invalidate()
                self.voice.enroll()
            elif kind == "owner" and value and not self.voice.enrolled:
                self.post("error", "需要先录入三句声纹。")
            else:
                if kind == "owner" and self.wake and not value:
                    self.wake = False
                    self.post("wake", False)
                setattr(self, kind, bool(value))
                self.post(kind, bool(value))
                self._restart()
        elif kind in ("delete_key", "save_key"):
            if kind == "save_key":
                self.vault.save(value)
            else:
                self.vault.delete()
            self.vision = False
            self.post("vision", False)
            self.post("balance", "")
            self.post("has_key", kind == "save_key")
            self.post("result", "已在本机加密保存" if kind == "save_key" else "已删除本机密钥")
        elif kind == "vision":
            if value and not self.vault.path.is_file():
                self.post("error", "请先保存自己的 DeepSeek API 密钥。")
                return
            self.vision = bool(value)
            self.post("vision", self.vision)
        elif kind == "balance":
            ticket = self._begin("查询余额")
            self._work(ticket, "balance", lambda: cloud.balance(self.vault.read()))
        elif kind == "forget":
            self._invalidate()
            self.wake = self.owner = False
            self.post("wake", False)
            self.post("owner", False)
            self.voice.forget()
            if self.has_models:
                self.voice.start(False, False)
        elif kind == "clear":
            self.draft = None
            self.actions.clear()
            self.post("result", "已清空快捷记忆")
        elif kind == "download":
            if self.has_models:
                self._restart()
                self.post("status", "已重新连接本机语音")
            else:
                self._models(True)

    def _begin(self, status):
        self._invalidate()
        self.job = threading.Event()
        self.voice.set_busy(True)
        for k, v in [("listening", False), ("partial", ""), ("busy", True), ("status", status)]:
            self.post(k, v)
        return self.job

    def stop(self):
        self._invalidate()
        if self.job:
            self.job.set()
            self.finish(self.job, "status", "已停止")
        else:
            self.post("status", "已停止")

    def finish(self, ticket, kind, message):
        if self.job is not ticket:
            return
        if self.popup is not None and self.popup.winfo_exists():
            self.popup.destroy()
        self.popup = self.job = None
        self.ui.restore_after_capture()
        self.post("busy", False)
        self.post("status", "等待「你好，棱镜」" if self.wake else "就绪")
        self.post(kind, message)
        self._invalidate()
        self.voice.set_busy(False)

    def _work(self, ticket, kind, fn):
        def run():
            try:
                if not ticket.is_set():
                    self.events.put((ticket, kind, fn()))
            except ValueError as e:
                self.events.put((ticket, "error", str(e)[:140]))
            except Exception:
                self.events.put((ticket, "error", "操作未完成，请检查目标应用。"))

        threading.Thread(target=run, daemon=True).start()

    def submit(self, text):
        if self.job or not desktop.unlocked() or not isinstance(text, str) or not text.strip():
            return
        text = text.strip()
        if len(text) > 280 or not text.isprintable() or restricted(text):
            self.post("error", NO_AUTOMATION)
            return
        draft = self.draft
        plan = (
            draft[2]
            if draft and text == draft[0] and time.monotonic() - draft[1] < 3
            else self.actions.plan(text)
        )
        if plan and plan.kind == "blocked":
            self.post("error", plan.label)
            return
        if plan is None and not (self.vision and cloud.intent(text)):
            self.post("error", "未匹配到本地指令。试试“打开记事本”或“向下滚动”。")
            return
        direct = plan and plan.kind not in ("key", "scroll", "click")
        ticket = self._begin("正在处理")
        if direct:
            self._work(ticket, "result", lambda: self.actions.execute(plan, ticket))
            return
        self.ui.hide_for_capture()
        self.root.after(165, lambda: self._target(ticket, plan, text))

    def _target(self, ticket, plan, text):
        if self.job is not ticket or ticket.is_set():
            return
        front = desktop.foreground()
        if not front or not desktop.unlocked():
            self.finish(ticket, "error", "请先切换到目标窗口。")
            return
        if plan and plan.kind in ("scroll", "key"):

            def local():
                if desktop.foreground() != front:
                    raise ValueError("窗口已经切换，操作取消。")
                return self.actions.execute(plan, ticket)

            self._work(ticket, "result", local)
            return

        def target():
            if plan:
                x, y = cursor_position()
                proposal = cloud.Proposal("double" if plan.count == 2 else "click", "鼠标位置", x, y)
                preview = desktop.preview(x, y)
            else:
                if not self.vision or ticket.is_set() or not cloud.intent(text):
                    raise ValueError("未启用看屏。")
                key = self.vault.read()
                image = desktop.capture()
                if ticket.is_set() or desktop.foreground() != front or not desktop.unlocked():
                    raise ValueError("窗口已切换。")
                self.events.put((ticket, "pending", None))
                proposal = cloud.locate(key, text, image)
                x, y = proposal.x, proposal.y
                preview = image.crop((x - 135, y - 63, x + 135, y + 63))
            return front, preview, proposal

        self._work(ticket, "confirm", target)

    def _ask(self, ticket, front, image, proposal):
        if proposal.kind == "answer":
            self.finish(ticket, "result", proposal.label)
            return
        if restricted(proposal.label):
            self.finish(ticket, "error", NO_AUTOMATION)
            return
        x, y = proposal.x, proposal.y
        if desktop.foreground() != front:
            self.finish(ticket, "error", "前台窗口已变化，已取消。")
            return

        def reply(yes):
            if self.job is not ticket:
                return
            if not yes:
                self.finish(ticket, "status", "已取消")
            else:
                self.root.after(210, lambda: self._work(ticket, "result", perform))

        def perform():
            if desktop.foreground() != front or not desktop.unchanged(image, desktop.preview(x, y)):
                raise ValueError("目标区域变化，已取消。")
            if ticket.is_set() or desktop.foreground() != front:
                raise ValueError("目标窗口变化，已取消。")
            if proposal.kind in ("up", "down"):
                scroll_at(x, y, 360 if proposal.kind == "up" else -360)
            else:
                click_at(x, y)
            if proposal.kind == "double" and not ticket.is_set() and desktop.foreground() == front:
                click_at(x, y)
            return "已发送本次操作"

        self.popup = confirmation(self.root, proposal, image, reply)
