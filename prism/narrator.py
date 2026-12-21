"""Optional OpenAI result narration. PCM and WAV remain in memory."""

from __future__ import annotations

import http.client
import io
import json
import re
import socket
import threading
import wave
from contextlib import suppress

from . import preferences, providers

VOICES = ("alloy", "ash", "coral", "echo", "fable", "nova", "onyx", "sage", "shimmer")
_PLAY = threading.Lock()
_LIMIT = 24_000 * 2 * 90
_PRIVATE = re.compile(
    r"[/\\@]|https?:|www\.|(?:\d[\s.,-]*){5}|(?:\w+\.)+(?:com|org|net|cn|exe|pdf|docx?|xlsx?|txt)\b"
    r"|地址|住址|姓名|邮件|邮箱|电话|联系人|账户|持卡人|账单|登录|签署|签约|余额|隐私|银行卡"
    r"|身份证|护照|病历|诊断|输入|键入|粘贴|剪贴板|填写|发送|password|passcode|account|address|credential"
    r"|e-?mail|phone|credit card|private|cookie|clipboard|session|login|user.?name|auth|invoice|payment",
    re.IGNORECASE,
)


def _fetch(folder, text, options, stop):
    key = providers._secret(folder, "openai")
    if stop.is_set():
        return b""
    body = json.dumps({
        "model": "gpt-4o-mini-tts", "input": text[:180],
        "voice": options.remote_voice if options.remote_voice in VOICES else "alloy",
        "response_format": "pcm", "speed": round(2 ** (max(-5, min(5, options.rate)) / 5), 2),
    }, ensure_ascii=False).encode("utf-8")
    # Direct, certificate-verified TLS. No ambient proxy, configurable origin,
    # redirect handler, retry, or access to a selected vision provider.
    connection = http.client.HTTPSConnection("api.openai.com", timeout=12)
    finished = threading.Event()
    try:
        connection.connect()
        if stop.is_set():
            return b""
        stream = connection.sock

        def interrupt():
            while not finished.wait(.05):
                if stop.is_set():
                    with suppress(OSError):
                        stream.shutdown(socket.SHUT_RDWR)
                    return

        threading.Thread(target=interrupt, daemon=True).start()
        connection.request("POST", "/v1/audio/speech", body=body, headers={
            "Authorization": "Bearer " + key, "Content-Type": "application/json", "Connection": "close",
        })
        response = connection.getresponse()
        if response.status != 200 or response.getheader("Content-Type", "").split(";")[0].lower() not in (
            "audio/pcm", "audio/raw", "audio/l16", "application/octet-stream"
        ):
            raise ValueError("语音服务不可用")
        data = bytearray()
        while not stop.is_set():
            chunk = response.read(8192)
            if not chunk:
                if not data or len(data) % 2:
                    raise ValueError("语音数据不完整")
                return bytes(data)
            if len(data) + len(chunk) > _LIMIT:
                raise ValueError("语音过长")
            data.extend(chunk)
        return b""
    finally:
        finished.set()
        connection.close()


def _play(pcm, stop):
    import winsound

    data = io.BytesIO()
    with wave.open(data, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(24000)
        wav.writeframes(pcm)

    # Windows disallows SND_ASYNC with memory-backed audio. Keep the bytes
    # alive through synchronous playback and cancel from the control thread.
    with _PLAY:
        if stop.is_set():
            return
        finished = threading.Event()

        def interrupt():
            while not finished.wait(.05):
                if stop.is_set():
                    winsound.PlaySound(None, 0)
                    return

        watcher = threading.Thread(target=interrupt, daemon=True)
        watcher.start()
        try:
            if not stop.is_set():
                winsound.PlaySound(data.getvalue(), winsound.SND_MEMORY | winsound.SND_NODEFAULT)
        finally:
            finished.set()
            watcher.join()


def speak(folder, text, options, stop):
    """Run on the narration worker. Never repeat a partially played utterance."""
    if (options.speak is not True or stop.is_set() or not isinstance(text, str)
            or not text.strip() or preferences.sensitive(text)):
        return
    if options.openai_tts is True and text.isprintable() and not _PRIVATE.search(text):
        try:
            pcm = _fetch(folder, text.strip(), options, stop)
        except (OSError, ValueError, http.client.HTTPException):
            pcm = b""
        if pcm and not stop.is_set():
            _play(pcm, stop)
            return
    if not stop.is_set():
        preferences.narrate(text, options, stop)
