"""Deterministic fixtures. No microphone, downloads or live user data."""
import threading
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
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
        self.assertEqual(self.events[self.events.index(("command","打开抖音"))-1],("command_source","manual"))

    def test_revoke_during_decode_blocks_late_command(self):
        for interrupt in (self.engine.cancel, self.engine.stop,
                          lambda: self.engine.set_busy(True), lambda: self.engine.start(False)):
            with self.subTest(interrupt=interrupt):
                enough = threading.Event()
                decoding = threading.Event()
                resume = threading.Event()
                count = 0

                @contextmanager
                def fake_mic(enough=enough):
                    def read():
                        nonlocal count
                        count += 1
                        if count > 16:
                            enough.set()
                            time.sleep(.001)
                            return None
                        return TONE
                    yield read

                def decode(_pcm, decoding=decoding, resume=resume):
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
            with patch("prism.vault.unprotect", return_value=value), self.assertRaises(v.VoiceError):
                self.engine._reference()

    def test_idle_stop_discards_unfinished_enrollment(self):
        self.engine._add_sample(0, PERSON)
        self.engine.stop()
        self.assertFalse(self.engine._samples)
        with self.assertRaises(v._Cancelled):
            self.engine._add_sample(0, PERSON)
        self.assertFalse(self.engine.enrolled)


def _syllable():
    """A deterministic, speech-band test signal. No real voices."""
    time_axis = np.arange(v.FRAME) / v.RATE
    return [(np.sin(2 * np.pi * (250 + 50 * (i % 12)) * time_axis)
             * (0.03 + 0.005 * (i % 8))).astype(np.float32) for i in range(24)]


class ConfirmationPolicyTests(unittest.TestCase):
    def test_exact_answer_only(self):
        for text in ["执行", "執行。", "执行！"]:
            self.assertIs(v._decision(text), True)
        self.assertIs(v._decision("取消。"), False)
        for text in ["直行", "执行？", "请执行", "不执行", "执行后取消", "执行执行",
                     "你好棱镜，执行", "执行打开抖音", "执行\n", "", "OK"]:
            self.assertIsNone(v._decision(text), text)

    def test_noise_and_clipping_are_inert(self):
        rng = np.random.default_rng(0)
        for active in (
            [TONE] * 30, [QUIET] * 30, _syllable()[:4],
            [np.ones(v.FRAME)] + _syllable(),
            list(rng.normal(0, .08, (24, v.FRAME))),
            _syllable() * 5,
        ):
            self.assertIsNone(v._answer_clip([QUIET] * 10 + active + [QUIET] * 34))
        self.assertIsNone(v._answer_clip(_syllable() + [QUIET] * 34))
        self.assertIsNotNone(v._answer_clip([QUIET] * 10 + _syllable() + [QUIET] * 34))

    def test_wasapi_capture_enables_mixer_and_drains_queued_frames(self):
        sd = Mock()
        sd.PortAudioError = RuntimeError
        sd.query_devices.return_value = {"hostapi": 2}
        sd.query_hostapis.return_value = {"name": "Windows WASAPI"}

        @contextmanager
        def stream(**kwargs):
            for _ in range(4):
                kwargs["callback"](TONE[:, None], v.FRAME, None, False)
            yield

        sd.InputStream.side_effect = stream
        with patch.dict("sys.modules", {"sounddevice": sd}), v._microphone(7) as read:
            np.testing.assert_array_equal(read(), TONE)
            self.assertEqual(len(read.drain()), 3)
            self.assertEqual(read.drain(), [])
        sd.WasapiSettings.assert_called_once_with(auto_convert=True)
        self.assertEqual(sd.InputStream.call_args.kwargs["device"], 7)
        self.assertIs(sd.InputStream.call_args.kwargs["extra_settings"], sd.WasapiSettings.return_value)

    def test_list_inputs_does_not_open_stream(self):
        sd = Mock()
        sd.query_hostapis.return_value = [{"name": "MME"}, {"name": "WASAPI"}]
        sd.query_devices.return_value = [
            {"max_input_channels": 0},
            {"max_input_channels": 1, "hostapi": 1, "name": "测试输入"},
        ]
        sd.PortAudioError = RuntimeError
        with patch.dict("sys.modules", {"sounddevice": sd}):
            self.assertEqual(v.list_inputs(), [(1, "测试输入 · WASAPI")])
            sd.query_devices.side_effect = RuntimeError()
            self.assertEqual(v.list_inputs(), [])
        sd.InputStream.assert_not_called()


class ExclusiveWorkerTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.events = []
        self.engine = v.VoiceEngine(Path(tmp.name), lambda k, x: self.events.append((k, x)))
        self.model = Mock()
        self.model.decode_answer.return_value = "执行。"
        self.model.decode.return_value = "打开抖音"
        self.model.turbo_active = True
        self.model.embed.return_value = PERSON
        self.enter = threading.Event()
        self.answers = []
        self.frames = [QUIET] * 25 + _syllable() + [QUIET] * 35

        @contextmanager
        def fake(*args):
            sequence = iter(self.frames)
            yield lambda: next(sequence, QUIET)

        for p in (patch.object(v, "SpeechModels", return_value=self.model),
                  patch.object(v, "_microphone", side_effect=fake)):
            self.mic = p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.shutdown)
        self.engine.start(False)
        self.engine.set_busy(True)

    def shutdown(self):
        thread = self.engine._worker
        self.engine.stop()
        if thread:
            thread.join(2)
            self.assertFalse(thread.is_alive())

    def answer(self, result):
        self.answers.append(result)
        self.enter.set()

    def test_confirm_exclusive_with_selected_device(self):
        self.engine.set_device(7)
        self.assertTrue(self.engine.confirm(self.answer))
        self.engine.press()
        self.engine.release()
        self.assertTrue(self.enter.wait(2))
        self.assertEqual(self.answers, [True])
        self.assertNotIn("command", dict(self.events))
        self.assertNotIn(("listening", True), self.events)
        self.assertTrue(any(x > 0 for k, x in self.events if k == "confirm_level"))
        self.assertEqual(dict(self.events)["confirm_level"], 0.0)
        self.mic.assert_called_once_with(7)
        self.model.decode_answer.assert_called_once()
        self.model.decode.assert_not_called()

    def test_owner_idle_and_short_deadline_require_manual(self):
        self.assertFalse(self.engine.confirm(self.answer, seconds=.5))
        self.engine.start(False, owner=True)
        self.assertFalse(self.engine.confirm(self.answer))
        self.engine.set_busy(False)
        self.engine.start(False)
        self.assertFalse(self.engine.confirm(self.answer))
        self.assertEqual(self.answers, [])
        self.mic.assert_not_called()

    def test_no_retry_after_clipped_first_word(self):
        self.frames = [QUIET] * 10 + _syllable()[:3] + [QUIET] * 35 + self.frames
        self.assertTrue(self.engine.confirm(self.answer))
        self.assertTrue(self.enter.wait(2))
        self.assertEqual(self.answers, [None])
        self.model.decode_answer.assert_not_called()

    def test_silence_times_out_without_asr(self):
        self.frames = []
        self.assertTrue(self.engine.confirm(self.answer))
        self.assertTrue(self.enter.wait(2))
        self.assertEqual(self.answers, [None])
        self.model.decode_answer.assert_not_called()

    def test_no_late_confirmation_after_cancellation(self):
        started = threading.Event()
        release = threading.Event()

        def blocking(_pcm):
            started.set()
            release.wait(2)
            return "执行"

        self.model.decode_answer.side_effect = blocking
        self.assertTrue(self.engine.confirm(self.answer))
        self.assertTrue(started.wait(2))
        self.assertFalse(self.engine.confirm(self.answer))
        self.assertEqual(self.engine.transcribe_pcm((TONE * 30000).astype("<i2").tobytes() * 32), "")
        self.engine.cancel()
        release.set()
        self.shutdown()
        self.assertEqual(self.answers, [])

    def test_deadline_checked_after_decode(self):
        now = [10.0]

        def late(_pcm):
            now[0] += 3
            return "执行"

        self.model.decode_answer.side_effect = late
        with patch.object(v.time, "monotonic", side_effect=lambda: now[0]):
            self.assertTrue(self.engine.confirm(self.answer, seconds=2))
            self.assertTrue(self.enter.wait(2))
            self.assertEqual(self.answers, [None])

    def test_core_pcm_is_separate_from_microphone(self):
        raw = (TONE * 30000).astype("<i2").tobytes() * 32
        self.assertEqual(self.engine.transcribe_pcm(raw), "打开抖音")
        for clip in [b"", bytes(8000), raw + b"x", bytes(v.CORE_MAX_SECONDS * 2 * v.RATE + 2)]:
            self.assertEqual(self.engine.transcribe_pcm(clip), "")
        self.engine.set_busy(False)
        self.assertEqual(self.engine.transcribe_pcm(raw), "")
        self.model.decode.assert_called_once()
        self.mic.assert_not_called()
        self.assertNotIn("command", dict(self.events))

    def test_owner_checks_before_preview_and_final(self):
        self.frames = [TONE] * 90 + [QUIET] * 26
        self.model.hit.side_effect = [None] * 49 + [10]
        self.model.decode.return_value = "你好，棱镜，打开抖音。"
        gen = self.engine._generation
        result = self.engine._record(self.model, gen, True, False, PERSON)
        self.assertEqual(result, "打开抖音")
        self.assertEqual(self.model.embed.call_count, 3)
        self.model.decode.assert_called_once()
        self.assertIn(("partial", "打开抖音"), self.events)

    def test_owner_with_unverified_command_never_previews(self):
        self.frames = [TONE] * 90 + [QUIET] * 26
        self.model.hit.side_effect = [None] * 49 + [10]
        self.model.embed.side_effect = [PERSON, OTHER, OTHER]
        with self.assertRaises(v._Rejected):
            self.engine._record(self.model, self.engine._generation, True, False, PERSON)
        self.model.decode.assert_not_called()
        self.assertNotIn("command", dict(self.events))
