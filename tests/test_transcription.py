"""Offline language selection and simulated HTTP. No system inputs or network."""

from __future__ import annotations

import io
import unittest
import wave
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import numpy as np

from prism import transcription, voice


class LoopbackTests(unittest.TestCase):
    def setUp(self):
        self.pcm = np.linspace(-.5, .5, 16000, dtype=np.float32)
        self.factory = self.enterContext(patch.object(transcription.http.client, "HTTPConnection"))
        self.conn = self.factory.return_value
        self.conn.sock.getpeername.return_value = ("127.0.0.1", 8178)
        self.reply = self.conn.getresponse.return_value
        self.reply.status = 200
        self.reply.read.return_value = b'{"text":"Open the browser."}'

    def test_fixed_direct_endpoint_and_in_memory_wav(self):
        self.assertEqual(transcription.transcribe(self.pcm, "en"), "Open the browser.")
        self.factory.assert_called_once_with("127.0.0.1", 8178, timeout=4)
        self.assertEqual(self.conn.request.call_args.args, ("POST", "/v1/audio/transcriptions"))
        kwargs = self.conn.request.call_args.kwargs
        body = kwargs["body"]
        self.assertNotIn("Authorization", kwargs["headers"])
        self.assertIn(b'name="language"\r\n\r\nen\r\n', body)
        self.assertIn(b'name="model"\r\n\r\nwhisper-1\r\n', body)
        with wave.open(io.BytesIO(body[body.index(b"RIFF"):]), "rb") as audio:
            self.assertEqual(audio.getparams()[:4], (1, 2, 16000, 16000))
        self.conn.close.assert_called_once()

    def test_automatic_language_omits_hint(self):
        transcription.transcribe(self.pcm, "auto")
        self.assertNotIn(b'name="language"', self.conn.request.call_args.kwargs["body"])

    def test_reject_nonlocal_peer_before_transmission(self):
        self.conn.sock.getpeername.return_value = ("192.0.2.1", 8178)
        with self.assertRaises(transcription.Unavailable):
            transcription.transcribe(self.pcm, "zh")
        self.conn.request.assert_not_called()

    def test_redirect_never_followed(self):
        self.reply.status = 307
        with self.assertRaises(transcription.Unavailable):
            transcription.transcribe(self.pcm, "zh")
        self.factory.assert_called_once()
        self.conn.request.assert_called_once()
        self.reply.read.assert_not_called()
        self.conn.close.assert_called_once()

    def test_reject_unexpected_or_excessive_response(self):
        for data in (b'[1]', b'{"text":false}', b'invalid', b"x" * 16385):
            self.reply.read.return_value = data
            with self.assertRaises(transcription.Unavailable):
                transcription.transcribe(self.pcm, "en")

    def test_no_untrusted_language_or_audio(self):
        with self.assertRaises(ValueError):
            transcription.transcribe(self.pcm, "en\r\ninvalid")
        with self.assertRaises(ValueError):
            transcription.transcribe(np.array([np.nan]), "auto")
        self.factory.assert_not_called()


class SelectionTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.engine = voice.VoiceEngine(root, Mock())
        self.model = voice.SpeechModels(root)
        self.pcm = np.zeros(16000, dtype=np.float32)
        self.service = self.enterContext(patch.object(transcription, "transcribe"))

    def test_default_offline_and_enabling_revokes_old_audio(self):
        offline = Mock(return_value="打开浏览器")
        self.assertEqual(self.engine._final_text(0, self.pcm, offline), "打开浏览器")
        self.engine.set_language("en")
        self.engine.set_service(True)
        with self.assertRaises(voice._Cancelled):
            self.engine._final_text(0, self.pcm, offline)
        self.service.assert_not_called()
        self.service.return_value = "Open the browser."
        self.assertEqual(self.engine._final_text(self.engine._generation, self.pcm, offline), "Open the browser.")
        self.service.assert_called_once_with(self.pcm, "en")
        offline.assert_called_once()

    def test_local_server_failure_uses_offline_model(self):
        self.engine.set_service(True)
        self.service.side_effect = transcription.Unavailable()
        offline = Mock(return_value="打开抖音")
        self.assertEqual(self.engine._final_text(self.engine._generation, self.pcm, offline), "打开抖音")
        offline.assert_called_once_with(self.pcm)

    def test_confirmation_is_always_chinese_and_offline(self):
        self.engine.set_service(True)
        fake = Mock()
        fake.OfflineRecognizer.from_whisper.return_value.create_stream.return_value.result.text = "执行"
        with patch.dict("sys.modules", {"sherpa_onnx": fake}), patch.object(self.model, "_files", return_value={}):
            self.model.set_language("en")
            self.model.load(turbo=False)
            self.model.decode_answer(self.pcm)
            self.model.set_language("auto")
            self.model.load(turbo=False)
        calls = fake.OfflineRecognizer.from_whisper.call_args_list
        self.assertEqual([c.kwargs["language"] for c in calls], ["en", "zh", ""])
        self.service.assert_not_called()

    def test_wake_prefix_and_previews_stay_inside_the_engine(self):
        self.engine.set_service(True)
        self.engine.set_language("en")
        fake = Mock(turbo_active=False)
        fake.hit.side_effect = [None] * 49 + [10]
        fake.decode_answer.return_value = "你好，棱镜"
        fake.decode.return_value = "Open the"
        keyword = np.tile([.06, -.06], 160).astype(np.float32)
        command = keyword * .5
        seq = iter([keyword] * 40 + [command] * 50 + [np.zeros_like(command)] * 26)
        self.service.return_value = "Open the browser."
        with patch.object(self.engine, "_input", return_value=nullcontext(lambda: next(seq))):
            text = self.engine._record(fake, self.engine._generation, True, False, None)
        self.assertEqual(text, "Open the browser")
        fake.decode_answer.assert_called_once()
        self.service.assert_called_once()
        self.assertLess(np.max(self.service.call_args.args[0]), .04)
        self.assertEqual(self.service.call_args.args[1], "en")

    def test_english_sentence_loop_is_not_repeated(self):
        self.assertEqual(voice.command_text("Scroll down. Scroll down. Scroll", False), "Scroll down")
        self.assertEqual(voice.command_text("Open it. Then cancel.", False), "")
        self.assertEqual(voice.command_text("Execute.", False), "")

    def test_invalid_settings_are_not_coerced(self):
        with self.assertRaises(ValueError):
            self.engine.set_language("de")
        with self.assertRaises(ValueError):
            self.engine.set_service("false")
        self.assertFalse(self.engine._service)
        self.assertEqual(self.engine._language, "zh")
