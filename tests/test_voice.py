"""Deterministic fixtures. No microphone, downloads or live user data."""
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import Mock, patch

import numpy as np

from prism import voice as v

TONE = np.tile(np.array([.03, -.03], dtype=np.float32), v.FRAME // 2)
QUIET = np.zeros_like(TONE)
PERSON, OTHER = np.eye(192, dtype=np.float32)[:2]


class TextTests(unittest.TestCase):
    def test_command_requires_wake_and_action(self):
        valid = [
            ("你好，棱镜，打開抖音。", "打开抖音"),
            ("你好，冷靜，打開下載文件夾。", "打开下载文件夹"),
            ("你好棱镜，向下滚动，向下滚动，向下", "向下滚动"),
            ("你好棱镜，下一个标签也。", "下一个标签页"),
        ]
        for text, expected in valid:
            self.assertEqual(v.command_text(text, wake=True), expected)
        self.assertEqual(v.command_text("打开 xxx.cn", False), "打开 xxx.cn")
        for text in ("打开抖音", "你好，棱镜", "你好棱镜，谢谢观看", "你好棱镜，[音乐]",
                     "你好棱镜，打开抖音，取消", "你好棱镜，执行", "你好，棱镜，不用了"):
            self.assertEqual(v.command_text(text, True), "", text)

    def test_preview_reused_only_when_pcm_unchanged(self):
        model = Mock()
        model.decode.side_effect = ["打开抖音", "打开抖音取消"]
        partials = []
        preview = v._Preview(model, partials.append)
        audio = [TONE] * 50 + [QUIET] * 9
        preview.try_decode(v._utterance(audio, 9))
        final = audio + [QUIET] * 17
        self.assertEqual(preview.finish(v._utterance(final, 26)), "打开抖音")
        self.assertEqual(partials, ["打开抖音"])
        self.assertEqual(model.decode.call_count, 1)
        self.assertEqual(preview.finish(v._utterance(final + [TONE], 0)), "打开抖音取消")
        self.assertEqual(model.decode.call_count, 2)


class SpeechTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.events = []
        self.ready = threading.Event()
        self.failed = threading.Event()

        def emit(kind, value):
            self.events.append((kind, value))
            if kind == "ready" and value:
                self.ready.set()
            if kind == "error":
                self.failed.set()

        self.engine = v.VoiceEngine(Path(tmp.name) / "models", emit)
        self.models = Mock()
        self.models.decode.return_value = "你好棱镜，打开抖音。"
        self.models.embed.return_value = PERSON
        for name, value in (("SpeechModels", self.models), ("_microphone", None)):
            p = patch.object(v, name, return_value=value)
            m = p.start()
            self.addCleanup(p.stop)
            if name == "_microphone":
                self.mic = m
        self.addCleanup(self.shutdown)

    def shutdown(self):
        thread = self.engine._worker
        self.engine.stop()
        if thread:
            thread.join(2)
            self.assertFalse(thread.is_alive())

    def test_manual_preload_does_not_open_input(self):
        self.engine.start(False)
        self.assertTrue(self.ready.wait(2))
        self.mic.assert_not_called()

    def test_missing_owner_never_falls_back_to_public_wake(self):
        self.engine.start(True, True)
        self.assertTrue(self.failed.wait(2))
        self.mic.assert_not_called()
        self.assertNotIn(("ready", True), self.events)

    def test_manual_release_dispatches_exactly_once(self):
        enough = threading.Event()
        done = threading.Event()
        frames = iter([TONE] * 35)
        emit = self.engine.emit

        def observe(kind, value):
            emit(kind, value)
            if kind == "command":
                done.set()

        @contextmanager
        def fake_mic():
            def read():
                frame = next(frames, None)
                if frame is None:
                    enough.set()
                    time.sleep(.001)
                return frame
            yield read

        self.engine.emit = observe
        self.mic.side_effect = fake_mic
        self.engine.start(False)
        self.engine.press()
        self.engine.press()
        self.assertTrue(enough.wait(2))
        self.assertFalse(done.is_set())
        self.engine.release()
        self.engine.release()
        self.assertTrue(done.wait(2))
        self.shutdown()
        self.assertEqual([x for k, x in self.events if k == "command"], ["打开抖音"])

    def test_revoke_during_decode_blocks_late_command(self):
        for interrupt in (self.engine.cancel, self.engine.stop,
                          lambda: self.engine.set_busy(True), lambda: self.engine.start(False)):
            with self.subTest(interrupt=interrupt):
                enough = threading.Event()
                decoding = threading.Event()
                resume = threading.Event()
                count = 0

                @contextmanager
                def fake_mic():
                    def read():
                        nonlocal count
                        count += 1
                        if count > 16:
                            enough.set()
                            time.sleep(.001)
                            return None
                        return TONE
                    yield read

                def decode(_pcm):
                    decoding.set()
                    resume.wait(2)
                    return "打开抖音"

                self.models.decode.side_effect = decode
                self.mic.side_effect = fake_mic
                self.engine.set_busy(False)
                self.engine.start(False)
                self.engine.press()
                self.assertTrue(enough.wait(2))
                self.engine.release()
                self.assertTrue(decoding.wait(2))
                self.ready.clear()
                interrupt()
                self.engine.set_busy(False)
                resume.set()
                if interrupt != self.engine.stop:
                    self.assertTrue(self.ready.wait(2))
                self.shutdown()
                self.assertNotIn("command", dict(self.events))

    def test_wake_endpoint_no_speculative_command(self):
        frames = iter([TONE] * 90 + [QUIET] * 26)
        self.models.hit.side_effect = [None] * 49 + [10]

        @contextmanager
        def fake_mic():
            yield lambda: next(frames)

        self.mic.side_effect = fake_mic
        result = self.engine._record(self.models, 0, True, False, None)
        self.assertEqual(result, "打开抖音")
        self.assertIn(("listening", True), self.events)
        self.assertNotIn("command", dict(self.events))
        self.assertIsNone(next(frames, None))

    def test_owner_rejects_wrong_or_insufficient_voice(self):
        for frames in ([TONE] * 40, [TONE] * 3, [QUIET] * 40, []):
            with self.assertRaises(v._Rejected):
                self.engine._verify(self.models, OTHER, frames, .004, .70)
        self.engine._verify(self.models, PERSON, [TONE] * 40, .004, .70)

    def test_enrollment_keeps_only_protected_template(self):
        with patch("prism.vault.protect", return_value=b"protected") as protect:
            self.engine._add_sample(0, PERSON)
            with self.assertRaises(v._Rejected):
                self.engine._add_sample(0, OTHER)
            self.engine._add_sample(0, PERSON)
            self.assertFalse(self.engine.enrolled)
            self.engine._add_sample(0, PERSON)
            protect.assert_called_once_with(PERSON.astype("<f4").tobytes())
        self.assertEqual(self.engine._file.read_bytes(), b"protected")
        with patch("prism.vault.unprotect", return_value=PERSON.astype("<f4").tobytes()):
            np.testing.assert_array_equal(self.engine._reference(), PERSON)
        self.assertFalse(self.engine._samples)
        self.engine.forget()
        self.assertFalse(self.engine.enrolled)

    def test_bad_template_is_rejected(self):
        self.engine._file.write_bytes(b"corrupt")
        for value in (b"", b"abc", np.full(192, np.nan, dtype="<f4").tobytes()):
            with patch("prism.vault.unprotect", return_value=value):
                with self.assertRaises(v.VoiceError):
                    self.engine._reference()

    def test_idle_stop_discards_unfinished_enrollment(self):
        self.engine._add_sample(0, PERSON)
        self.engine.stop()
        self.assertFalse(self.engine._samples)
        with self.assertRaises(v._Cancelled):
            self.engine._add_sample(0, PERSON)
        self.assertFalse(self.engine.enrolled)
