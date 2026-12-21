"""Tk owns state. Workers hold revocable per-task tickets, never UI objects."""

from __future__ import annotations

from dataclasses import replace
import json
import os
import queue
import sys
import threading
import time
from pathlib import Path

from . import agent, cloud, desktop, models, overlay, preferences, providers, updates, welcome
from .actions import Actions, cursor_position, scroll_at
from .bridge import Bridge
from .core import Core
from .panel import Advanced
from .tasks import Task, LAUNCH, parse_lines
from .ui import PrismUI
from .vault import Vault
from .voice import VoiceEngine, CORE_MAX_SECONDS


def local_dir():
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "PrismWindows"


def packaged_models():
    return (
        Path(sys.executable).parent
        if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parent.parent
    ) / "models"


def worker(fn):
    threading.Thread(target=fn, daemon=True).start()


class Controller:
    def __init__(self, root):
        self.root = root
        self.events = queue.SimpleQueue()
        self.data = local_dir()
        self.options = preferences.Options.read(self.data)
        self.history = preferences.History(self.data)
        self.hud = self.hud_timer = None
        self.target = None
        self.welcome = None
        self.vision = False
        self.vault = Vault(self.data)
        self.path = self.data / "models"
        self.actions = Actions(self.data)
        self.actions.set_enabled(self.options.remember)
        self.job = self.popup = self.draft = self.flying = self.advanced = self.task = None
        self.voice_epoch = self.key_epoch = 0
        self.wake = self.owner = self.has_models = self.downloading = False
        self.turbo_busy = False
        self.turbo_status = "正在检查本机语音模型"
        self.last_balance = float("-inf")
        self.balance_query = None
        self.alive = True
        self.held = self.core_held = self.external = False
        self.narration = None
        self.mcp_mode = "dry-run"
        self.mcp_tasks = {}
        self.mcp_number = 0
        self.reply = None
        self.ui = PrismUI(root, self.action, compact=self.options.compact)
        self.core = Core(lambda s, k, v: self.events.put(("core", s, (k, v))))
        self.bridge = Bridge(lambda message: self.events.put(("mcp", None, message)))
        self.voice = VoiceEngine(self.path, self._voice_event)
        self.voice_settings()
        self.post("enrolled", self.voice.enrolled)
        self.post("has_key", self.vault.path.is_file())
        self.hotkeys = desktop.Hotkeys(lambda k, v: self.events.put(("hot", k, v)), self.options)
        self.root.after(500, lambda: welcome.start(self))
        self.root.after(2400, lambda: updates.check_daily(self))
        self._models(False)
        self.root.after(18, self._pump)

    def post(self, kind, value):
        self.ui.update(kind, value)
        if kind == "level" or kind == "listening" and value:
            self.core.indicator("LISTEN", float(value) if kind == "level" else 0)
        elif kind == "listening" and not value and not self.job:
            self.core.indicator("IDLE")
        elif kind == "result":
            self.core.indicator("DONE")
        elif kind == "error":
            self.core.indicator("ERROR")

    def _voice_event(self, kind, value):
        self.events.put((self.voice_epoch, kind, value))

    def voice_settings(self):
        o = self.options
        self.voice.set_turbo(o.turbo)
        self.voice.set_language(o.language)
        self.voice.set_service(o.service)
        self.post("provider", providers.name(o.provider))
        self.post("follow", o.follow)
        self.voice.set_device(None if o.device < 0 else o.device)
        self.post("shortcuts", o.talk.replace("+", " + "))
        self.post("reduced", o.reduced)

    def configure(self, opts, target):
        if self.job:
            raise ValueError("请先停止当前任务。")
        if target and target not in desktop.windows().values():
            raise ValueError("所选窗口已关闭，请重新选择。")
        opts.save(self.data)
        old = self.options
        self.options = opts
        if opts.daily and not old.daily:
            self.root.after(300, lambda: updates.check_daily(self))
        changed_scope = self.target != target
        self.target = target
        self.actions.set_enabled(opts.remember)
        self.voice_settings()
        if (old.talk, old.panel, old.stop) != (opts.talk, opts.panel, opts.stop):
            self.hotkeys.change(opts)
        if old.practice and not opts.practice:
            self.wake = False
            self.post("wake", False)
        if (
            old.use_notes != opts.use_notes
            or old.notes != opts.notes
            or old.app_notes != opts.app_notes
            or changed_scope
            or (old.provider, old.model) != (opts.provider, opts.model)
        ):
            self.vision = False
            self.post("vision", False)
        self.post(
            "result",
            "已保存设置 · " + ("当前仅共享指定窗口" if target else "当前范围为主屏幕"),
        )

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
                            lambda msg: self.events.put(("ui", "status", msg)),
                            bundled=None if download else path,
                        )
                    else:
                        self.events.put(("model", False, "可输入文字，语音模型可从设置下载"))
                        return
                self.events.put(("model", True, "本地语音已就绪"))
            except Exception:
                self.events.put(("model", False, "无法准备模型，请在设置里重试下载。"))

        worker(load)

    def _turbo(self):
        if not self.has_models or self.turbo_busy:
            return
        self.turbo_busy = True
        self.turbo_status = "正在检查 Turbo 模型…"

        def install():
            try:
                models.install_turbo(self.path, lambda msg: self.events.put(("turbo", None, msg)))
                self.events.put(("turbo", True, "Turbo 已校验，可优先使用"))
            except Exception:
                self.events.put(("turbo", False, "下载或校验失败，基础模型仍可用。"))

        worker(install)

    def _pump(self):
        try:
            for _ in range(150):
                if not self.alive or self.events.empty():
                    break
                origin, kind, value = self.events.get()
                if origin == "hot":
                    self.action(kind, value)
                elif origin == "model":
                    self.has_models, self.downloading = bool(kind), False
                    self.post("models", self.has_models)
                    self.post("status", value)
                    if self.has_models:
                        self.turbo_status = "Base 已就绪 · 可选安装 Turbo"
                        if not self.advanced:
                            self._restart()
                    else:
                        self.turbo_status = "请先安装基础模型"
                elif origin == "turbo":
                    self.turbo_status = str(value)
                    if kind is not None:
                        self.turbo_busy = False
                        if kind and not (self.advanced or self.job or self.ui.state["listening"]):
                            self._restart()
                elif origin == "ui":
                    self.post(kind, value)
                elif origin == "core":
                    if kind == self.core.serial:
                        self._hardware(*value)
                elif origin == "mcp":
                    self._mcp(*value)
                elif origin == "speech":
                    if kind is self.narration:
                        self._quiet()
                elif origin == "balance":
                    if self.balance_query is kind:
                        self.balance_query = None
                        if value:
                            self.post("balance", value)
                elif isinstance(origin, threading.Event):
                    if origin is self.job and not origin.is_set():
                        self._job_event(origin, kind, value)
                elif origin == self.voice_epoch:
                    self._voice(kind, value)
        except Exception:
            self.stop()
            self.post("error", "操作已停止，请检查设置后重试。")
        finally:
            if self.alive:
                self.root.after(18, self._pump)

    def _voice(self, kind, value):
        if kind == "confirm_level":
            if self.popup:
                self.popup.level = value
            return
        if self.job or self.advanced or self.external:
            return
        if self.welcome and kind not in ("ready", "turbo_active", "enrolled", "error"):
            return
        if kind == "turbo_active":
            if not self.turbo_busy:
                self.turbo_status = "当前使用 Whisper Turbo" if value else "当前使用 Whisper Base"
        elif kind == "command_source":
            self.held = value == "manual"
        elif kind == "command":
            was_held = self.held
            self.held = False
            if self.ui.confirm or self.ui.page == "settings":
                self.post("error", "请先收起设置，再说一遍。")
            elif self.options.practice and self.wake and not was_held:
                self.post("result", "仅试听 · " + value)
            else:
                self.submit(value, "按键" if was_held else "唤醒")
        else:
            if kind == "partial" and value and not preferences.sensitive(value):
                self.draft = (value, time.monotonic(), self.actions.plan(value))
            if kind == "error" and self.wake and not self.ui.state.get("ready"):
                self.wake = False
                self.post("wake", False)
            if (
                kind == "error"
                or kind == "status"
                and str(value).startswith(
                    ("等待", "未收到", "音频中断", "声纹已", "语音太短", "收音超时")
                )
            ):
                self.held = False
            self.post(kind, value)

    def _invalidate(self):
        self.voice.cancel()
        self.voice_epoch += 1
        self.draft = None
        self.held = False
        for k, v in [("level", 0.0), ("listening", False), ("partial", "")]:
            self.post(k, v)

    def _restart(self):
        self._invalidate()
        if self.has_models and not self.advanced:
            self.voice.start(self.wake, self.owner)

    def _quiet(self):
        if self.narration:
            self.narration.set()
            self.narration = None
            if not self.job and not self.external:
                self.voice.set_busy(False)

    def _speak(self, text, settings=None):
        from . import narrator

        selected = settings or self.options
        self._quiet()
        self.voice.set_busy(True)
        stop = self.narration = threading.Event()

        def read():
            try:
                narrator.speak(self.data, text, selected, stop)
            except Exception:
                pass
            finally:
                self.events.put(("speech", stop, None))

        worker(read)

    def action(self, kind, value=None):
        try:
            self._action(kind, value)
        except (ValueError, OSError) as exc:
            self.post(
                "error",
                str(exc)[:130]
                if isinstance(exc, ValueError)
                else "Windows 操作失败，请检查设备或本机权限。",
            )

    def _action(self, kind, value):
        if kind in ("quit", "lock", "emergency"):
            self.wake = self.vision = False
            self.post("wake", False)
            self.post("vision", False)
            self.stop()
            self.voice.stop()
            self.balance_query = None
            self.post("balance", "")
            self.close_bridge()
            self.disconnect()
            if kind == "quit":
                self.alive = False
                self.hotkeys.quit.set()
                self.root.destroy()
            elif kind == "emergency":
                self._restart()
                self.post("result", "已紧急停止，唤醒、看屏和外部控制均已关闭。")
            return
        if kind in ("escape", "stop"):
            if kind == "escape" and not (
                self.job or self.ui.state["listening"] or self.draft or self.external or self.narration
            ):
                self._invalidate()
                return
            self.stop()
            return
        if kind == "unlock":
            self._restart()
            return
        if kind == "hotkey_error":
            if value:
                self.options = replace(self.options, talk=value.talk, panel=value.panel, stop=value.stop)
                self.options.save(self.data)
                self.post("shortcuts", value.talk.replace("+", " + "))
            self.post("error", "快捷键已被占用，请检查更多设置。")
            return
        if self.welcome:
            return
        if self.advanced:
            if kind == "turbo":
                self._turbo()
            elif kind == "toggle":
                self.advanced.win.lift()
            return
        if kind == "panel_opened":
            self._auto_balance()
            return
        if kind == "toggle" and not self.ui.hidden:
            self.ui.toggle()
            return
        if self.job or self.external:
            return
        if kind == "advanced":
            self._quiet()
            self._invalidate()
            self.voice.stop()
            self.ui.hide_for_capture()
            try:
                self.advanced = Advanced(self)
            except Exception:
                self.ui.restore_after_capture()
                self._restart()
                self.post("error", "无法打开更多设置。")
            return
        if kind == "submit":
            self.submit(value)
        elif kind in ("wake", "owner", "enroll", "press", "release"):
            self._quiet()
            if not self.has_models:
                self.post("error", "请先在设置里准备语音模型。")
                return
            if kind == "release":
                self.voice.release()
            elif kind == "press":
                self._invalidate()
                self.held = True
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
            self.balance_query = None
            self.last_balance = float("-inf")
            self.key_epoch += 1
            self.vision = False
            self.post("vision", False)
            self.post("balance", "")
            self.post("has_key", kind == "save_key")
            self.post("result", "已在本机加密保存" if kind == "save_key" else "已删除本机密钥")
        elif kind == "vision":
            if value and not providers.ready(self.data, self.options.provider):
                if self.options.provider == "chatgpt":
                    self.post("error", "请先安装可验证签名的官方 codex.exe 并登录 ChatGPT。")
                else:
                    self.post(
                        "error", f"请先保存自己的 {providers.name(self.options.provider)} API 密钥。"
                    )
                return
            self.vision = bool(value)
            self.post("vision", self.vision)
        elif kind == "balance":
            if self.balance_query:
                return
            self.last_balance = time.monotonic()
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
            else:
                self._models(True)

    def _auto_balance(self):
        if (
            self.job
            or self.balance_query
            or self.options.provider != "deepseek"
            or not self.options.automatic_balance
            or not self.vault.path.is_file()
            or time.monotonic() - self.last_balance < 60
        ):
            return
        self.last_balance = time.monotonic()
        query = self.balance_query = object()

        def check():
            try:
                value = cloud.balance(self.vault.read()) if self.balance_query is query else ""
            except Exception:
                value = ""
            self.events.put(("balance", query, value))

        worker(check)

    def _begin(self, status):
        self._quiet()
        self._invalidate()
        self.job = threading.Event()
        self.voice.set_busy(True)
        self.post("busy", True)
        self.post("status", status)
        self.core.indicator("BUSY")
        return self.job

    def _hide_progress(self):
        if self.hud_timer is not None:
            self.root.after_cancel(self.hud_timer)
            self.hud_timer = None
        if self.hud:
            self.hud.destroy()
            self.hud = None
            self.root.update_idletasks()

    def _schedule_progress(self, ticket, label):
        self._hide_progress()

        def show():
            self.hud_timer = None
            if (
                ticket is self.job
                and not ticket.is_set()
                and self.ui.hidden
                and not self.popup
                and not self.flying
            ):
                self.hud = overlay.Progress(self.root, label, self.stop, self.options.reduced)

        # Skip paint if the local step has already finished.
        self.hud_timer = self.root.after(140, show)

    def _job_event(self, ticket, kind, value):
        if kind == "progress":
            self.post("stage", value)
        elif kind == "show_progress":
            self._schedule_progress(ticket, value)
        elif kind == "hide_progress":
            _, result, done = value
            painted = bool(self.hud)
            self._hide_progress()
            result.append(True)
            if painted:
                self.root.after(55, done.set)
            else:
                done.set()
        elif kind == "approval":
            self._hide_progress()
            (title, summary, crop, manual), result, done = value
            self.core.indicator("LOCK" if manual else "ASK")

            def resolved(ok):
                self.popup = None
                self.voice.cancel()
                self.core.indicator("BUSY")
                result.append(ok)
                done.set()

            listen = not manual and self.options.confirm_voice and self.has_models and not self.owner
            seconds = 25 if manual else self.options.countdown
            self.popup = prompt = overlay.Approval(
                self.root, title, summary, crop, manual, seconds, resolved, listen
            )
            if listen:

                def answer(ok):
                    self.events.put((ticket, "heard", (prompt, ok)))

                prompt.listening = self.voice.confirm(answer, seconds=seconds)
        elif kind == "heard":
            prompt, yes = value
            if prompt is self.popup:
                prompt.heard(yes)
        elif kind == "flight":
            (step, guide), result, done = value

            def landed():
                self.flying = None
                result.append(True)
                done.set()

            self.flying = overlay.fly(
                self.root,
                step,
                landed,
                self.options.reduced,
                guide,
                self.options.flight_speed,
                len(self.task.steps) if self.task else 1,
            )
        elif kind == "pcm":
            self.finish(ticket, "status", "就绪")
            if value:
                self.submit(value, "Core")
            else:
                self.post("error", "未听清机芯语音，已取消。")
        else:
            self.finish(ticket, kind, value)

    def stop(self):
        self._quiet()
        self._invalidate()
        self.external = self.core_held = False
        if self.job:
            self.job.set()
            self.finish(self.job, "status", "已停止")
        else:
            self.voice.set_busy(False)
            self.post("status", "已停止")
        self.core.indicator("STOP")

    def finish(self, ticket, kind, message):
        if self.job is not ticket:
            return
        self._hide_progress()
        for view in (self.popup, self.flying):
            if view is not None:
                view.destroy()
        self.popup = self.flying = self.job = None
        task, self.task = self.task, None
        if task:
            stopped = ticket.is_set() or str(message).startswith(
                (
                    "已停止",
                    "已拒绝",
                    "已取消",
                    "已达",
                    "已阻止",
                    "活动窗口",
                    "任务已超时",
                )
            )
            outcome = (
                "已取消"
                if stopped
                else "未完成"
                if kind == "error"
                else "已预演"
                if task.preview
                else "已完成"
            )
            if task.task_id:
                record = self.mcp_tasks[task.task_id]
                record.update(
                    state="stopped" if stopped else "error" if kind == "error" else "done",
                    result=str(message)[:500] if not isinstance(message, dict) else "已取图",
                )
            if self.reply:
                result, done = self.reply
                if not done.is_set():
                    if kind == "result" and not stopped:
                        result.update(
                            message if isinstance(message, dict) else {"answer": str(message)[:1600]}
                        )
                    else:
                        result["error"] = "未获允许或请求已取消。"
                    done.set()
                self.reply = None
            if isinstance(message, dict):
                message = "已向 MCP 客户端返回本次截图。"
            if self.options.keep_history and task.source != "mcp":
                try:
                    self.history.add(
                        task.text,
                        task.mode,
                        task.steps,
                        outcome,
                        time.monotonic() - task.begin,
                    )
                except (ValueError, OSError):
                    pass
        self.ui.restore_after_capture()
        self.post("busy", False)
        self.post("stage", "")
        self.post("status", "等待「你好，棱镜」" if self.wake else "就绪")
        self._invalidate()
        self.post(kind, message)
        self.voice.set_busy(False)
        if (
            kind == "result"
            and task
            and task.source != "mcp"
            and self.options.speak
            and not ticket.is_set()
        ):
            self._speak(message)

    def _work(self, ticket, kind, fn):
        def run():
            try:
                if not ticket.is_set():
                    self.events.put((ticket, kind, fn()))
            except ValueError as exc:
                self.events.put((ticket, "error", str(exc)[:160]))
            except Exception:
                self.events.put((ticket, "error", "操作未完成，请检查目标窗口和设备。"))

        worker(run)

    def submit(self, text, source="文字", mode=None, request=None):
        if (
            self.job
            or self.external
            or self.advanced
            or self.welcome
            or not desktop.unlocked()
            or not isinstance(text, str)
            or not text.strip()
        ):
            return None
        text = text.strip()
        if request is None and not agent.can_plan(text, self.actions, self.vision):
            self.post("error", "无法安全解析整条指令。请明确目标，或按需在设置中启用看屏。")
            return None
        draft = self.draft
        plan = (
            draft[2]
            if draft and text == draft[0] and time.monotonic() - draft[1] < 3
            else self.actions.plan(text)
        )
        ticket = self._begin("正在处理")
        self.task = task = Task(self, ticket, text, mode or self.options.mode, source, request)
        instant = plan and plan.kind in LAUNCH and source != "mcp" and not self.target
        if instant:
            self._work(ticket, "result", task.run)
        else:
            self.ui.hide_for_capture()
            self.root.after(120, lambda: self._target(ticket, plan, text))
        return task

    def _target(self, ticket, plan, text):
        if self.job is ticket and not ticket.is_set() and self.task:
            self.task.show_progress("正在处理")
            self._work(ticket, "result", self.task.run)

    def disconnect(self):
        if self.core_held or self.external:
            self.stop()
        self.core.disconnect()

    def _hardware(self, kind, value):
        if kind in ("stop", "cancel", "disconnect"):
            if kind == "stop" or self.core_held or self.external:
                self.stop()
            return
        if (
            self.job
            or self.advanced
            or self.welcome
            or self.ui.confirm
            or self.ui.page == "settings"
            or not self.core.session
            or not self.core.session.enabled
            or not desktop.unlocked()
        ):
            if self.core_held and kind in ("audio", "release"):
                self.stop()
            return
        if kind == "start":
            if not self.has_models or self.ui.state["listening"]:
                return
            self._quiet()
            self.core_held = True
            if value:
                self._invalidate()
                self.external = True
                self.voice.set_busy(True)
                self.post("listening", True)
                self.post("status", "正在使用 Core 麦克风")
            else:
                self.action("press")
        elif kind == "level" and self.external:
            self.post("level", value)
        elif kind == "audio" and self.core_held and self.external:
            self.core_held = self.external = False
            if len(value) > 32000 * CORE_MAX_SECONDS:
                self.stop()
                self.post("error", f"请在 {CORE_MAX_SECONDS} 秒内说完，已取消过长音频。")
                return
            ticket = self._begin("机芯语音识别中")
            self._work(ticket, "pcm", lambda: self.voice.transcribe_pcm(value))
        elif kind == "release" and self.core_held:
            self.core_held = False
            self.action("release")
        elif kind == "touch":
            if self.ui.page == "mini":
                self.ui.toggle()
        elif kind == "turn":
            turn, direction = value
            if turn == "系统音量":
                desktop.volume(direction)
            elif (
                turn == "滚动页面" and self.options.mode == "drive" and desktop.safe_context(self.target)
            ):
                pt = cursor_position()
                if desktop.contains_path(self.target, *pt):
                    scroll_at(*pt, -120 * direction)

    def close_bridge(self):
        if self.task and self.task.source == "mcp":
            self.stop()
        self.bridge.close()
        self.mcp_tasks.clear()
        self.mcp_mode = "dry-run"

    def _mcp(self, listener, name, args, response, done):
        if done.is_set():
            return
        waiting = False
        try:
            if not self.bridge.active or listener is not self.bridge.listener or not desktop.unlocked():
                raise ValueError("连接已关闭。")
            op = name.removeprefix("freefall_")
            if op == "stop":
                self.stop()
                response.update(stopped=True)
                return
            if op == "tasks":
                response["tasks"] = list(self.mcp_tasks.values())[-32:]
                return
            if op == "task_status":
                response.update(self.mcp_tasks.get(args["id"], {"error": "任务不存在。"}))
                return
            if (
                self.job
                or self.advanced
                or self.welcome
                or self.ui.confirm
                or self.ui.page == "settings"
                or self.ui.state["listening"]
            ):
                raise ValueError("请先结束当前操作并收起设置。")
            mode = args.get("mode") or self.mcp_mode
            if mode != self.options.mode and mode not in ("guide", "dry-run"):
                raise ValueError("只有本机用户能在更多设置里授予控制模式。")
            if op == "set_mode":
                self.mcp_mode = mode
                response["mode"] = mode
                return
            request = None
            if op == "observe":
                text = "请求一张当前范围截图"
                request = ("observe", None)
            elif op == "decide":
                if not self.vision:
                    raise ValueError("请先启用看屏。")
                text = "看看屏幕，回答以下问题，不执行操作 " + json.dumps(
                    args["questions"], ensure_ascii=False
                )
                mode = "guide"
                request = ("decide", None)
            elif op == "act":
                request = ("steps", parse_lines(args["lines"]))
                text = f"客户端申请 {len(request[1])} 步操作，每步单独确认。"
            elif op == "point":
                if not self.vision:
                    raise ValueError("请先启用看屏。")
                mode = "guide"
                text = "点击" + args["instruction"]
            elif op == "run_task":
                text = args["text"]
            else:
                raise ValueError("未知请求。")
            task = self.submit(text, "mcp", mode, request)
            if not task:
                raise ValueError("指令被拒绝，请检查模式和任务。")
            self.mcp_number += 1
            task.task_id = self.mcp_number
            if len(self.mcp_tasks) >= 32:
                self.mcp_tasks.pop(next(iter(self.mcp_tasks)))
            self.mcp_tasks[self.mcp_number] = {
                "task_id": self.mcp_number,
                "state": "waiting",
                "mode": mode,
            }
            if op in ("observe", "decide"):
                self.reply = (response, done)
                waiting = True
            else:
                response.update(self.mcp_tasks[self.mcp_number])
        except Exception:
            response["error"] = "请求未执行。请检查连接、窗口、指令及本机授权。"
        finally:
            if not waiting:
                done.set()
