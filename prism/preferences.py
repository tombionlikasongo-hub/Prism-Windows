"""Local preferences, encrypted task receipts and a cancellable offline narrator."""

from __future__ import annotations

from dataclasses import dataclass, asdict, fields
import base64
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

from . import vault


def protected_write(path, obj):
    data = vault.protect(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf8"))
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def protected_read(path):
    if path.stat().st_size > 1024 * 1024:
        raise ValueError("本机记录过大。")
    return json.loads(vault.unprotect(path.read_bytes()))


def sensitive(text):
    return bool(
        re.search(
            r"口令|账号|密码|验证码|密钥|转账|支付|签字|合同|付款|身份证|银行卡|手机号|sk-[a-z0-9_-]{10,}|"
            r"password|api.?key|token|secret|bearer|[a-z0-9._-]+@[a-z0-9._-]+|\d{7,}|[a-z0-9_-]{26,}",
            text,
            re.I,
        )
    )


def checked_notes(raw):
    data = json.loads(raw)
    if not isinstance(data, dict) or len(data) > 32:
        raise ValueError("应用偏好最多保存 32 项。")
    for app, note in data.items():
        if (
            not isinstance(app, str)
            or not re.fullmatch(r"[\w .()-]{1,100}\.exe", app)
            or not isinstance(note, str)
            or not 1 <= len(note) <= 360
            or sensitive(note)
        ):
            raise ValueError("应用偏好请填写程序名和不含敏感信息的简短文字。")
    return data


@dataclass
class Options:
    talk: str = "Ctrl+Shift+Space"
    panel: str = "Ctrl+Shift+P"
    stop: str = "Ctrl+Shift+X"
    reduced: bool = False
    confirm_voice: bool = False
    countdown: int = 10
    automatic_balance: bool = True
    turbo: bool = True
    device: int = -1
    speak: bool = False
    openai_tts: bool = False
    remote_voice: str = "alloy"
    welcomed: bool = False
    daily: bool = False
    provider: str = "deepseek"
    model: str = ""
    language: str = "zh"
    service: bool = False
    pace: str = "正常"
    flight_speed: str = "正常"
    follow: bool = False
    compact: bool = True
    marks: bool = True
    app_notes: str = "{}"
    rate: int = 0
    voice_name: str = ""
    remember: bool = True
    keep_history: bool = True
    notes: str = ""
    use_notes: bool = False
    practice: bool = False
    mode: str = "drive"
    tolerance: int = 12

    def checked(self):
        from .desktop import parse_combo

        from . import providers

        from .narrator import VOICES

        if self.remote_voice not in VOICES:
            raise ValueError("请选择支持的朗读声音。")
        providers.validate(self.provider, self.model)
        if self.language not in ("zh", "en", "auto"):
            raise ValueError("请选择识别语言。")
        if self.pace not in ("稳妥", "正常", "快") or self.flight_speed not in ("慢", "正常", "快"):
            raise ValueError("请选择合适的操作速度。")
        checked_notes(self.app_notes)
        defaults = Options()
        for field in fields(self):
            if type(getattr(self, field.name)) is not type(getattr(defaults, field.name)):
                raise ValueError("设置值类型不正确。")
        combos = {parse_combo(k) for k in (self.talk, self.panel, self.stop)}
        if len(combos) != 3:
            raise ValueError("三个快捷键不能重复。")
        if self.mode not in (
            "drive",
            "guide",
            "dry-run",
            "background",
        ) or self.tolerance not in (4, 12, 32):
            raise ValueError("不支持的操作模式。")
        if not 3 <= self.countdown <= 30 or not -5 <= self.rate <= 5 or not -1 <= self.device <= 4096:
            raise ValueError("请检查倒计时、麦克风和语速。")
        if len(self.notes) > 360 or sensitive(self.notes):
            raise ValueError("偏好最多 360 字，请移除敏感信息。")
        if len(self.voice_name) > 128:
            raise ValueError("声音名称过长。")
        return self

    @classmethod
    def read(cls, folder):
        path = folder / "settings.dat"
        if not path.exists():
            return cls()
        try:
            data = protected_read(path)
            return cls(**data).checked()
        except (ValueError, TypeError, RecursionError, OSError):
            return cls(mode="dry-run", automatic_balance=False, keep_history=False)

    def save(self, folder):
        protected_write(folder / "settings.dat", asdict(self.checked()))


class History:
    """Never store screenshots, raw speech, model answers or typed payloads."""

    def __init__(self, folder):
        self.path = folder / "activity.dat"
        self.items = []
        if self.path.is_file():
            try:
                rows = protected_read(self.path)
                if isinstance(rows, list):
                    self.items = [
                        r
                        for r in rows[:100]
                        if isinstance(r, dict)
                        and all(isinstance(r.get(k), str) for k in ("time", "title", "outcome", "mode"))
                        and isinstance(r.get("steps"), list)
                        and all(isinstance(t, str) for t in r["steps"])
                    ]
            except (ValueError, TypeError, OSError, RecursionError):
                pass

    def add(self, title, mode, steps, outcome, elapsed):
        if (
            sensitive(title)
            or any(step.startswith("输入文字") for step in steps)
            or re.search(
                r"(?i)输入|写入|填入|填写|发送|粘贴|输入框|type\b|paste\b|桌面|打开.*[.]\w{2,4}\b|键入",
                title,
            )
        ):
            title = "本机操作（内容已隐藏）"
        steps = list(steps)[:16]
        record = {
            "title": title[:90],
            "time": time.strftime("%m-%d %H:%M"),
            "mode": mode,
            "steps": steps,
            "outcome": outcome,
            "ms": round(elapsed * 1000),
        }
        items = [record, *self.items[:99]]
        protected_write(self.path, items)
        self.items = items

    def clear(self):
        self.path.unlink(missing_ok=True)
        self.items = []


# Fixed local System.Speech program. User text is supplied only as data on stdin.
def _sapi(program, content=None):
    exe = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    return subprocess.Popen(
        [
            str(exe),
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "$ErrorActionPreference='Stop';Add-Type -AssemblyName System.Speech;"
            "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;" + program,
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=0x08000000,
    )


def voices():
    if os.name != "nt":
        return []
    p = _sapi(
        "[Console]::OutputEncoding=[Text.Encoding]::UTF8; $s.GetInstalledVoices()|ForEach-Object { $_.VoiceInfo.Name }"
    )
    try:
        return p.communicate(timeout=6)[0].decode("utf-8-sig").strip().splitlines()
    except subprocess.TimeoutExpired:
        p.kill()
        p.wait()
        return []


def narrate(text, options, stop):
    if stop.is_set() or not text or sensitive(text):
        return
    p = _sapi(
        "$v=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String([Console]::In.ReadToEnd()))|ConvertFrom-Json;"
        "if($v.voice){$s.SelectVoice($v.voice)};$s.Rate=$v.rate;$s.Speak($v.text);$s.Dispose()"
    )
    raw = json.dumps(
        {"voice": options.voice_name, "rate": options.rate, "text": text[:180]},
        ensure_ascii=False,
    )
    try:
        p.stdin.write(base64.b64encode(raw.encode()))
        p.stdin.close()
        deadline = time.monotonic() + 40
        while p.poll() is None:
            if stop.wait(0.08) or time.monotonic() > deadline:
                p.kill()
                break
    finally:
        p.wait(timeout=3)
        p.stdout.close()
