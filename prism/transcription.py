"""Opt-in loopback Whisper client. Never consult proxy, account or URL settings."""

from __future__ import annotations

import http.client
import io
import json
import secrets
import wave

import numpy as np

LANGUAGES = ("zh", "en", "auto")
_HOST = "127.0.0.1"
_PORT = 8178
_PATH = "/v1/audio/transcriptions"


class Unavailable(Exception):
    """A local server is unavailable. The caller can use the offline model."""


def transcribe(pcm: np.ndarray, language: str) -> str:
    """Submit a single complete command. No redirects or background traffic."""
    if (language not in LANGUAGES or pcm.ndim != 1 or not 0 < len(pcm) <= 30 * 16000
            or not np.isfinite(pcm).all()):
        raise ValueError("无效的语音或语言")
    wav = io.BytesIO()
    with wave.open(wav, "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(16000)
        stream.writeframes((np.clip(pcm, -1, 1) * 32767).astype("<i2").tobytes())

    boundary = secrets.token_hex(24)
    fields = {"model": "whisper-1", "response_format": "json"}
    if language != "auto":
        fields["language"] = language
    parts = [
        f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'
        for name, value in fields.items()
    ]
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
                 'filename="command.wav"\r\nContent-Type: audio/wav\r\n\r\n')
    body = "".join(parts).encode("ascii") + wav.getvalue() + f"\r\n--{boundary}--\r\n".encode("ascii")
    # Direct numeric connection. HTTPConnection never reads proxy settings,
    # follows a Location header, retries requests, or adds credentials.
    connection = http.client.HTTPConnection(_HOST, _PORT, timeout=4)
    connection.auto_open = False
    try:
        connection.connect()
        if connection.sock is None or connection.sock.getpeername()[:2] != (_HOST, _PORT):
            raise Unavailable()
        connection.request("POST", _PATH, body=body, headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Accept": "application/json", "Connection": "close",
        })
        response = connection.getresponse()
        if response.status != 200:
            raise Unavailable()
        payload = response.read(16385)
        if len(payload) > 16384:
            raise Unavailable()
        result = json.loads(payload.decode("utf-8"))
        if not isinstance(result, dict) or not isinstance(result.get("text"), str):
            raise Unavailable()
        return result["text"].strip(" ")
    except (OSError, http.client.HTTPException, ValueError, RecursionError):
        raise Unavailable() from None
    finally:
        connection.close()
