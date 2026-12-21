"""All credentials, network responses and playback devices are simulated."""

from __future__ import annotations

import io
import json
import threading
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from prism import narrator


class NarratorTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path("synthetic")
        self.options = SimpleNamespace(speak=True, openai_tts=True, remote_voice="coral", rate=0)
        self.stop = threading.Event()
        self.local = self.enterContext(patch.object(narrator.preferences, "narrate"))
        self.secret = self.enterContext(patch.object(narrator.providers, "_secret", return_value="mock"))
        self.https = self.enterContext(patch.object(narrator.http.client, "HTTPSConnection"))
        self.conn = self.https.return_value
        self.reply = self.conn.getresponse.return_value
        self.reply.status = 200
        self.reply.getheader.return_value = "application/octet-stream"
        self.reply.read.side_effect = [bytes(4800), b""]
        self.sound = Mock(SND_MEMORY=4, SND_NODEFAULT=2)
        self.enterContext(patch.dict("sys.modules", {"winsound": self.sound}))

    def speak(self, text="已完成操作"):
        narrator.speak(self.folder, text, self.options, self.stop)

    def test_explicit_consent_and_master_switch(self):
        self.options.speak = False
        self.speak()
        self.local.assert_not_called()
        self.options.speak = True
        self.options.openai_tts = False
        self.speak()
        self.local.assert_called_once()
        self.secret.assert_not_called()
        self.https.assert_not_called()

    def test_fixed_model_origin_and_memory_pcm(self):
        self.speak()
        self.secret.assert_called_once_with(self.folder, "openai")
        self.https.assert_called_once_with("api.openai.com", timeout=12)
        self.assertEqual(self.conn.request.call_args.args, ("POST", "/v1/audio/speech"))
        kwargs = self.conn.request.call_args.kwargs
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer mock")
        self.assertEqual(json.loads(kwargs["body"]), {
            "input": "已完成操作", "voice": "coral", "speed": 1.0,
            "response_format": "pcm", "model": "gpt-4o-mini-tts",
        })
        self.conn.close.assert_called_once()
        self.local.assert_not_called()
        self.sound.PlaySound.assert_called_once()
        payload, flags = self.sound.PlaySound.call_args.args
        self.assertEqual(flags, 6)
        with wave.open(io.BytesIO(payload), "rb") as stream:
            self.assertEqual(stream.getparams()[:4], (1, 2, 24000, 2400))

    def test_sensitive_results_do_not_reach_cloud(self):
        for content in ("验证码为 1234", "密码隐藏", "合同已签署", "邮箱 a@example.org",
                        r"打开 C:\Users\Example\Desktop", "https://example.org", "姓名在这里"):
            self.speak(content)
        self.secret.assert_not_called()
        self.https.assert_not_called()

    def test_missing_openai_key_never_uses_another_provider(self):
        self.secret.side_effect = ValueError()
        self.speak()
        self.secret.assert_called_once_with(self.folder, "openai")
        self.https.assert_not_called()
        self.local.assert_called_once()

    def test_redirect_never_followed(self):
        self.reply.status = 307
        self.speak()
        self.https.assert_called_once()
        self.conn.request.assert_called_once()
        self.reply.read.assert_not_called()
        self.sound.PlaySound.assert_not_called()
        self.local.assert_called_once()

    def test_malformed_or_non_audio_responses_are_not_played(self):
        self.reply.getheader.return_value = "application/json"
        self.speak()
        self.reply.getheader.return_value = "audio/pcm"
        self.reply.read.side_effect = [b"x", b""]
        self.speak()
        self.reply.read.side_effect = [bytes(128)]
        with patch.object(narrator, "_LIMIT", 80):
            self.speak()
        self.sound.PlaySound.assert_not_called()
        self.assertEqual(self.local.call_count, 3)

    def test_stop_before_request_or_during_download(self):
        self.stop.set()
        self.speak()
        self.secret.assert_not_called()
        self.stop.clear()

        def stop_download(_count):
            self.stop.set()
            return bytes(8)

        self.reply.read.side_effect = stop_download
        self.speak()
        self.conn.close.assert_called_once()
        self.sound.PlaySound.assert_not_called()
        self.local.assert_not_called()

    def test_stop_interrupts_pending_response(self):
        cancelled = threading.Event()
        self.conn.sock.shutdown.side_effect = lambda _: cancelled.set()

        def wait_for_response():
            self.stop.set()
            self.assertTrue(cancelled.wait(1))
            raise OSError()

        self.conn.getresponse.side_effect = wait_for_response
        self.speak()
        self.conn.close.assert_called_once()
        self.local.assert_not_called()
        self.sound.PlaySound.assert_not_called()

    def test_stop_interrupts_synchronous_memory_playback(self):
        cancelled = threading.Event()

        def play(data, _flags):
            if data is None:
                cancelled.set()
            else:
                self.stop.set()
                self.assertTrue(cancelled.wait(1))

        self.sound.PlaySound.side_effect = play
        self.speak()
        self.assertTrue(cancelled.is_set())
        self.local.assert_not_called()
