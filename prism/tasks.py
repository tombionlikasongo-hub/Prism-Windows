"""Synchronous task boundary. UI events are correlated with one revocable ticket."""

from __future__ import annotations

import base64
import io
import json
import math
import threading
import time

from PIL import ImageChops, ImageStat

from . import agent, desktop, providers, preferences
from .actions import cursor_position

LAUNCH = {"app", "site", "folder", "document"}
WORDS = {
    "app": "启动应用",
    "folder": "打开目录",
    "document": "打开文档",
    "site": "访问网站",
    "key": "按键",
    "type": "输入文字",
    "click": "点击",
    "double": "双击",
    "drag": "拖拽",
    "up": "向上滚动",
    "down": "向下滚动",
    "scroll": "滚动",
}


def parse_lines(lines):
    steps = []
    for raw in lines:
        kind, _, rest = raw.strip().partition(" ")
        if kind == "type":
            value = json.loads(rest)
            if not isinstance(value, str):
                raise ValueError("文本必须是 JSON 字符串。")
            step = agent.Step("type", "输入文字", value=value)
        elif kind == "press":
            step = agent.Step("key", "按键", value=rest.strip().lower())
        elif kind in ("click", "double", "drag", "scroll"):
            parts = rest.split()
            if len(parts) != {"click": 2, "double": 2, "drag": 4, "scroll": 3}[kind]:
                raise ValueError("操作参数不正确。")
            value = parts.pop() if kind == "scroll" else ""
            step = agent.Step(kind, WORDS[kind], *map(int, parts), value=value)
        else:
            raise ValueError("不支持的操作。")
        agent._validate(step)
        steps.append(step)
    return steps


class Task:
    def __init__(self, host, ticket, text, mode, source, request=None):
        self.ui = host.events
        self.actions = host.actions
        self.vault = host.vault
        self.vision = host.vision
        self.options = host.options
        self.target = host.target
        self.ticket = ticket
        self.text = text
        self.mode = mode
        self.source = source
        self.request = request
        self.steps = []
        self.frame_identity = None
        self.frame_pointer = None
        self.begin = time.monotonic()
        self.progress_visible = False
        self.label = "正在处理"
        self.started = False
        self.preview = mode in ("dry-run", "guide")
        self.task_id = None

    def show_progress(self, value):
        self.progress_visible = True
        self.ui.put((self.ticket, "show_progress", value))

    def hide_progress(self):
        if self.progress_visible:
            if not self.ui_request("hide_progress", None, 3):
                raise ValueError("已取消")
            self.progress_visible = False

    def status(self, value):
        self.label = value
        if value == "正在查找公开主页":
            self.show_progress(value)
        self.ui.put((self.ticket, "progress", value))

    def ui_request(self, action, payload, timeout=40):
        done = threading.Event()
        result = []
        self.ui.put((self.ticket, action, (payload, result, done)))
        end = time.monotonic() + timeout
        while not self.ticket.is_set() and time.monotonic() < end:
            if done.wait(0.05):
                return not self.ticket.is_set() and bool(result and result[0])
        raise ValueError("已取消或确认超时。")

    def within(self):
        if self.ticket.is_set() or not desktop.unlocked():
            return False
        if self.target and not desktop.safe_context(self.target):
            return False
        return True

    def capture(self):
        self.hide_progress()
        if not self.within() or not desktop.safe_context(self.target):
            raise ValueError("当前窗口不允许操作。")
        self.frame_identity = desktop.focus_identity()
        self.frame_pointer = cursor_position()
        frame = desktop.window_capture(self.target)
        if not desktop.fingerprint_matches(self.frame_identity) or not self.within():
            raise ValueError("窗口或焦点已变化，已取消取图。")
        self.show_progress(self.label)
        return frame

    @staticmethod
    def patch(frame, x, y):
        return frame.crop((x - 135, y - 63, x + 135, y + 63))

    def authorize(self, step, frame, risk):
        self.hide_progress()
        if risk == "blocked" or not self.within():
            return False
        if self.mode == "background" and step.kind not in LAUNCH:
            raise ValueError("后台模式只允许打开应用、网站和文件。")
        identity = self.frame_identity if frame is not None else None
        opening = step.kind in LAUNCH
        if not opening:
            if not desktop.safe_context(self.target):
                return False
            if frame is not None and not desktop.fingerprint_matches(identity):
                return False
            identity = identity or desktop.focus_identity()
            if not identity:
                return False
        if self.source == "mcp":
            risk = "manual"
        if step.kind == "key" and step.value == "enter":
            risk = "manual"
        if step.kind == "type":
            description = "输入文字 · " + step.value
        elif step.kind == "key":
            description = "按键 · " + step.value
        elif step.kind == "drag":
            description = f"{step.label}   ({step.x}, {step.y}) → ({step.x2}, {step.y2})"
        else:
            description = step.label
        summary = WORDS[step.kind]
        if step.kind in ("app", "folder", "site") and not step.label.startswith("核对"):
            summary = step.label[:55]
        if step.count > 1:
            summary += f" × {step.count}"
        self.steps.append(summary)
        if self.preview:
            self.status(("指引" if self.mode == "guide" else "预演") + " · " + description)
            if step.x is not None:
                self.ui_request("flight", (step, True))
            return True
        pointer = None
        if not opening and step.kind in (
            "click",
            "double",
            "drag",
            "scroll",
            "up",
            "down",
        ):
            pointer = cursor_position()
            if (
                self.frame_pointer
                and frame is not None
                and math.dist(self.frame_pointer, pointer) > self.options.tolerance
            ):
                raise ValueError("鼠标已移动，已取消本步。")
            x, y = (step.x, step.y) if step.x is not None else pointer
            if not desktop.contains_path(self.target, x, y, step.x2, step.y2):
                return False
            if step.x is not None and not self.options.reduced and self.options.marks:
                if not self.ui_request("flight", (step, False)):
                    return False
                if math.dist(pointer, cursor_position()) > self.options.tolerance:
                    return False
        if risk != "none":
            crop = self.patch(frame, step.x, step.y) if frame is not None and step.x is not None else None
            # Include the original instruction, even if the suggested label looks harmless.
            message = (
                description
                if step.kind == "type" or self.text == description
                else f"{self.text[:135]}\n本步   {description[:112]}"
            )
            if not self.ui_request("approval", ("确认本次操作", message, crop, risk == "manual")):
                return False
            if self.ticket.wait(0.16):
                return False
        if opening:
            self.show_progress(self.label)
            return self.within() and self.target is None
        if not desktop.safe_context(self.target) or not desktop.fingerprint_matches(identity):
            return False
        if step.x is not None and not desktop.contains_path(self.target, step.x, step.y, step.x2, step.y2):
            return False
        if (
            step.kind == "scroll"
            and step.x is None
            and not desktop.contains_path(self.target, *cursor_position())
        ):
            return False
        if frame is not None:
            latest = desktop.window_capture(self.target)
            if latest.size != frame.size:
                return False
            if step.x is not None:
                for x, y in [(step.x, step.y), (step.x2, step.y2)]:
                    if x is not None and not desktop.unchanged(
                        self.patch(frame, x, y), self.patch(latest, x, y)
                    ):
                        raise ValueError("目标位置的画面已变化，请重新下达指令。")
            else:
                diff = ImageChops.difference(frame, latest).convert("L")
                if ImageStat.Stat(diff).mean[0] > 2.5:
                    raise ValueError("画面已变化，已取消输入。")
        if not desktop.fingerprint_matches(identity):
            return False
        return self.within()

    def current_notes(self):
        if not self.options.use_notes or self.source == "mcp":
            return ""
        rules = preferences.checked_notes(self.options.app_notes)
        extra = ""
        if rules and self.frame_identity and desktop.fingerprint_matches(self.frame_identity):
            name = desktop.process(self.frame_identity[0][1]).lower()
            extra = rules.get(name, "")
        return "\n".join(filter(None, (self.options.notes, extra)))

    def run(self):
        client = (
            providers.session(self.vault.path.parent, self.options.provider, self.options.model)
            if self.vision
            else None
        )
        self.started = True
        if self.source == "mcp":
            prompt = self.text
            if self.request and self.request[0] == "observe":
                prompt = "将当前所选范围的一张截图交给已连接的 MCP 客户端。"
            elif self.vision:
                prompt = (
                    f"如需看屏，将发送指令和必要画面给 {providers.name(self.options.provider)}。\n"
                    + self.text
                )
            if not self.ui_request("approval", ("MCP · 本机请求", prompt, None, True)):
                raise ValueError("已拒绝外部请求。")
            if self.ticket.wait(0.18):
                raise ValueError("已取消。")
        if self.request and self.request[0] == "observe":
            image = self.capture()
            if image.width * image.height > 20_000_000:
                raise ValueError("屏幕过大。")
            buf = io.BytesIO()
            image.save(buf, "JPEG", quality=72)
            if buf.tell() > 3_000_000:
                raise ValueError("截图过大。")
            return {
                "jpeg": base64.b64encode(buf.getvalue()).decode("ascii"),
                "width": image.width,
                "height": image.height,
            }
        if self.request and self.request[0] == "decide":
            from . import cloud

            if not self.vision or not agent.can_plan(self.text, self.actions, True):
                raise ValueError("请检查问题和看屏设置。")
            proposal = cloud.propose(client(), self.text, self.capture(), [], "")
            if proposal.kind != "answer":
                raise ValueError("仅支持查看，不允许控制。")
            return proposal.label
        runner = agent.Runner(
            self.actions,
            capture=self.capture,
            authorize=self.authorize,
            status=self.status,
            cancelled=self.ticket,
            key=client,
            scope=self.within,
            bound=self.target is not None,
            preferences=self.current_notes,
            pace=self.options.pace,
        )
        if self.request and self.request[0] == "steps":
            result = runner.run_steps(self.request[1], dry_run=self.preview)
        else:
            result = runner.run(self.text, dry_run=self.preview)
        if self.preview and self.steps:
            return result + "  " + " → ".join(self.steps)
        return result
