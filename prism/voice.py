"""Local Windows speech pipeline. Audio stays in bounded RAM buffers.

The event receiver runs on a worker thread and must enqueue GUI work, not
call Tk directly. Only a 'command' event is actionable. A 'partial' may
disappear or change at any time. No model, file or microphone is opened by
importing this module.
"""
from __future__ import annotations

import math
import queue
import re
import tempfile
import threading
import time
from collections import deque
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from . import transcription
from .models import turbo_ready

RATE = 16000
# One Whisper context is 30 s. Reserve time for front/back padding and
# decoder tail. Never truncate longer recordings, including a late retraction.
CORE_MAX_SECONDS = 26
FRAME = 320  # 20 ms
KEYWORDS = Path(__file__).resolve().parent.parent / "assets" / "keywords.txt"
_PUNCT = "，。！, .!、?？：:；;　"
_PREFIX = re.compile(r"^你[，, ]*好[，, ]*(?:棱镜|稜鏡|棱鏡|稜镜|菱镜|菱鏡|凌镜|冷静|冷靜)")
_RETRACT = re.compile(r"(?:取消(?:吧|了|刚才的指令)?|算了|不用了|不要(?:再)?(?:执行|打开)了?|别执行了?|"
                      r"停止(?:执行)?|[Cc]ancel|[Nn]ever ?mind)$")
_CONTROLS = str.maketrans("請幫開啟動瀏覽器滾換轉頁個下載檔夾選擇計算機貼標籤點擊雙這裡傳輸設置執靜閉鍵錄製刪除別簽轉賬",
                         "请帮开启动浏览器滚换转页个下载档夹选择计算机贴标签点击双这里传输设置执静闭键录制删除别签转账")


def command_text(text: str, wake: bool) -> str:
    """Filter Whisper output. KWS alone never authorizes a command."""
    text = text.strip(_PUNCT)
    if not text or len(text) > 256 or not text.isprintable():
        return ""
    # Whisper occasionally repeats a short English sentence to the token
    # limit. Collapse only exact repetitions plus a final matching prefix.
    sentences = re.split(r"[.!?]\s+", text)
    if (len(sentences) >= 2 and sentences[0].isascii() and len(sentences[0]) > 2
            and all(part == sentences[0] for part in sentences[1:-1])
            and sentences[0].startswith(sentences[-1])):
        text = sentences[0]
    if text.casefold() in {"execute", "approve", "confirm", "yes", "ok", "proceed", "never mind"}:
        return ""
    prefix = _PREFIX.match(text)
    if wake and not prefix:
        return ""
    if prefix:
        text = text[prefix.end():].strip(_PUNCT)
    if _PREFIX.search(text) or re.search(r"[\[【<].*[\]】>]", text):
        return ""
    normalized = text.translate(_CONTROLS)
    compact = re.sub(r"[，。,.！!、?？：:；;\s]+", "", normalized)
    if (len(compact) < 2 or _RETRACT.search(compact)
            or compact in {"直行", "确定", "確定", "谢谢大家", "你好", "谢谢", "謝謝", "谢谢观看", "謝謝觀看", "再见", "再見", "执行", "执行吧",
                           "继续", "同意", "确认", "確認", "允许", "允許", "好的", "是的", "字幕"}):
        return ""
    # Correct known short Mandarin homophones only for whole launch requests.
    # Quoted material, URLs and dictation must keep their original spelling.
    m = re.fullmatch(r"(?:请)?(?:帮我)?(?:打开|启动)(?:我的)?(.+)", compact)
    if m:
        fix = {"door音": "抖音", "導音": "抖音", "导音": "抖音", "堵音": "抖音", "斗音": "抖音", "抖因": "抖音", "流冷气": "浏览器",
               "流冷氣": "浏览器", "下载文件家": "下载文件夹", "闭离闭离": "哔哩哔哩"}
        if m[1].lower() in fix:
            return "打开" + fix[m[1].lower()]
    if re.fullmatch(r"(?:打开计算计){1,3}", compact):
        return "打开计算器"
    if re.fullmatch(r"(?:切换到|切到)?[上下]一?个?标签[也夜耶]", compact):
        return compact[:-1] + "页"
    # Short audio can cause Whisper to loop a gesture until its token budget.
    # Never expand that into repeated input. Explicit counts use normal routing.
    if m := re.fullmatch(r"(向([上下])(?:滚动|滑动))\1*(?:向\2?[滚滑]?)?", compact):
        return m[1]
    if re.match(r"^(?:请)?(?:帮我)?(?:打开|启动|点击|双击|向[上下]|[上下]一|切换|关闭|滚动)", normalized):
        return normalized
    return text


class VoiceError(Exception):
    """Messages safe to show in the GUI, without user paths or transcripts."""


class _Cancelled(Exception):
    pass


def _unit(v):
    x = np.asarray(v, dtype=np.float32)
    norm = float(np.linalg.norm(x))
    if x.shape != (192,) or not math.isfinite(norm) or norm < 1e-7:
        raise VoiceError("声纹无效，请重新录入")
    return x / norm


def _voiced(pcm, threshold: float, minimum: int):
    """Trim only the ends, keeping a short pad for consonants."""
    blocks = pcm[:len(pcm) // FRAME * FRAME].reshape(-1, FRAME)
    active = np.flatnonzero(np.std(blocks, axis=1) > threshold)
    if len(active) < minimum:
        raise VoiceError("有效语音太短，请再说一遍")
    return pcm[max(0, int(active[0])-2)*FRAME:(int(active[-1])+3)*FRAME]


class SpeechModels:
    """Load local model files only. Safe to construct in a headless smoke test."""

    def __init__(self, models: Path):
        self.root = Path(models)
        self.asr = self.kws = self.speaker = None
        self.turbo_active = False
        self._selection = None
        self._base = None
        self._answer = None
        self.language = "zh"

    def set_language(self, language):
        if language not in transcription.LANGUAGES:
            raise ValueError("识别语言无效")
        if self.language != language:
            self.asr = self._base = self._selection = None
            self.language = language

    def _files(self, folder, names):
        paths = {n: self.root / folder / (n + (".txt" if n == "tokens" else ".onnx"))
                 for n in names}
        if not all(p.is_file() and p.stat().st_size for p in paths.values()):
            raise VoiceError("本机语音模型不完整，请先安装模型")
        return {n: str(p) for n, p in paths.items()}

    def _recognizer(self, turbo, language=None):
        import sherpa_onnx as sh

        files = self._files("turbo" if turbo else "whisper", ["encoder", "decoder", "tokens"])
        language = language or self.language
        model = sh.OfflineRecognizer.from_whisper(
            **files, language="" if language == "auto" else language, task="transcribe", num_threads=4 if turbo else 3,
            tail_paddings=180 if turbo else 60, enable_segment_timestamps=turbo)
        # Load weights and allocate the first inference buffers while idle.
        # Never ask for microphone access here or publish this dummy decode.
        self._decode(model, np.zeros(RATE, dtype=np.float32))
        return model

    def _load_asr(self, turbo):
        # A completed download can replace an earlier fallback. Avoid hashing
        # a gigabyte every time the microphone is reopened.
        try:
            revision = (self.root / "turbo").stat().st_mtime_ns if turbo else None
        except OSError:
            revision = None
        selection = (bool(turbo), revision)
        if self._selection == selection and self.asr is not None:
            return
        self.asr = None
        self.turbo_active = False
        if turbo and revision is not None and turbo_ready(self.root):
            try:
                self.asr = self._recognizer(True)
                self.turbo_active = True
            except (RuntimeError, ValueError, OSError, MemoryError, VoiceError):
                # Unsupported hardware or an allocation failure must leave
                # the original offline recognizer usable.
                self.asr = None
        if self.asr is None:
            if self._base is None:
                self._base = self._recognizer(False)
            self.asr = self._base
        self._selection = selection

    def load(self, wake: bool = False, speaker: bool = False, turbo: bool = True):
        import sherpa_onnx as sh

        self._load_asr(turbo)
        if wake and self.kws is None:
            if not KEYWORDS.is_file():
                raise VoiceError("缺少唤醒词文件")
            self.kws = sh.KeywordSpotter(
                **self._files("kws", ["encoder", "decoder", "joiner", "tokens"]),
                keywords_file=str(KEYWORDS), num_threads=1, keywords_score=1.5,
                keywords_threshold=.27, max_active_paths=10, num_trailing_blanks=1)
        if speaker and self.speaker is None:
            config = sh.SpeakerEmbeddingExtractorConfig(
                model=self._files("speaker", ["campplus"])["campplus"], num_threads=2)
            if not config.validate():
                raise VoiceError("本机声纹模型不可用")
            self.speaker = sh.SpeakerEmbeddingExtractor(config)
            if self.speaker.dim != 192:
                raise VoiceError("声纹模型版本不匹配")

    def hit(self, stream, frame):
        stream.accept_waveform(RATE, frame)
        while self.kws.is_ready(stream):
            self.kws.decode_stream(stream)
            # Fetch both fields once. Some versions consume the result on read.
            result = self.kws.keyword_spotter.get_result(stream)
            if result.keyword:
                stamps = result.timestamps
                if not stamps or not math.isfinite(stamps[-1]):
                    return 13
                # The KWS network advances 160 ms at a time.
                phase = round(stamps[-1] * 25) % 4
                return (300 - 40 * ((phase + 2) % 4)) // 20
        return None

    @staticmethod
    def _decode(model, pcm):
        stream = model.create_stream()
        stream.accept_waveform(RATE, pcm)
        model.decode_stream(stream)
        return stream.result.text.strip()

    def decode(self, pcm):
        text = self._decode(self.asr, pcm)
        if self.turbo_active:
            # Some short clips hit the token limit while repeating a prefix.
            # Re-decode the original audio rather than dispatch a broken loop.
            compact = re.sub(r"[，。,.！!、?？：:；;\s]+", "", text)
            if re.search(r"取消|算了|不用了|别执行|不要执行", compact.translate(_CONTROLS)):
                return ""
            if (re.match(r"^(.{2,40})\1", compact) or compact.count("你好") > 1
                    or any(compact.endswith(compact[:n]) for n in range(2, min(40, len(compact)//2) + 1))):
                if self.language == "zh":
                    return self.decode_answer(pcm)
                if self._base is None:
                    self._base = self._recognizer(False)
                return self._decode(self._base, pcm)
        return text

    def decode_answer(self, pcm):
        # A short yes/no utterance uses the same small local model regardless
        # of command settings. Never apply command corrections to an answer.
        if self.language != "zh":
            if self._answer is None:
                self._answer = self._recognizer(False, language="zh")
            return self._decode(self._answer, pcm)
        if self._base is None:
            self._base = self._recognizer(False)
        return self._decode(self._base, pcm)

    def embed(self, pcm):
        if len(pcm) < RATE // 2 or not np.isfinite(pcm).all() or (np.abs(pcm) > .999).mean() > .05:
            raise VoiceError("声音太短或失真，请再说一遍")
        stream = self.speaker.create_stream()
        stream.accept_waveform(RATE, pcm)
        stream.input_finished()
        if not self.speaker.is_ready(stream):
            raise VoiceError("语音不足，无法核对声纹")
        return _unit(self.speaker.compute(stream))


class _Preview:
    """One in-flight Whisper decode, no preview backlog. Only identical PCM
    may be reused. The final command always comes from the recording worker."""

    def __init__(self, model, publish):
        self.model = model
        self.publish = publish
        self.thread = None
        self.cache = None

    def try_decode(self, pcm):
        if self.thread and self.thread.is_alive():
            return

        def decode():
            try:
                text = self.model.decode(pcm)
                self.cache = (pcm, text)
                if text:
                    self.publish(text)
            except Exception:  # noqa: BLE001 - worker boundary
                # Speculation is optional. The final pass reports real failures.
                self.cache = None

        self.thread = threading.Thread(target=decode, name="Prism preview", daemon=True)
        self.thread.start()

    def join(self):
        if self.thread:
            self.thread.join()

    def finish(self, pcm):
        self.join()
        if self.cache and np.array_equal(self.cache[0], pcm):
            return self.cache[1]
        return self.model.decode(pcm)


class _InputFailure(VoiceError):
    pass


def list_inputs() -> list[tuple[int, str]]:
    """Enumerate microphones without opening any stream. Use None for default."""
    try:
        import sounddevice as sd
    except (ImportError, OSError):
        return []
    try:
        hosts = sd.query_hostapis()
        return [(index, f"{device['name']} · {hosts[device['hostapi']]['name']}")
                for index, device in enumerate(sd.query_devices())
                if device["max_input_channels"] > 0]
    except (sd.PortAudioError, OSError, RuntimeError, ValueError, IndexError, KeyError):
        return []


@contextmanager
def _microphone(device: int | None = None):
    """The PortAudio callback never invokes the UI, runs inference or waits."""
    import sounddevice as sd

    fifo = queue.Queue(maxsize=64)
    dropped = threading.Event()

    def callback(data, count, stamp, status):
        if status or count != FRAME:
            dropped.set()
            return
        try:
            fifo.put_nowait(data[:, 0].copy())
        except queue.Full:
            dropped.set()

    def read():
        if dropped.is_set():
            raise _InputFailure("麦克风数据不完整，本轮已取消")
        try:
            return fifo.get(timeout=.1)
        except queue.Empty:
            return None

    def drain():
        # A hotkey release can arrive while the consumer is behind. Include
        # queued audio, especially an already spoken cancellation, in the
        # final clip. Never wait here for audio recorded after release.
        return [fifo.get_nowait() for _ in range(fifo.qsize())]

    read.drain = drain
    try:
        info = sd.query_devices(device, "input")
        host = sd.query_hostapis(info["hostapi"])["name"]
        # The Windows shared mixer commonly runs at 48 kHz. Request its
        # converter only for WASAPI. The recognizer still receives 16 kHz.
        settings = sd.WasapiSettings(auto_convert=True) if "WASAPI" in host.upper() else None
        with sd.InputStream(samplerate=RATE, blocksize=FRAME, channels=1, dtype="float32",
                            callback=callback, device=device, extra_settings=settings):
            yield read
            if dropped.is_set():
                raise _InputFailure("麦克风数据不完整，本轮已取消")
    except sd.PortAudioError:
        raise _InputFailure("无法打开麦克风，请检查 Windows 输入设备和麦克风权限") from None


@dataclass
class _Request:
    """One non-command operation on the same exclusive model worker."""
    deadline: float
    callback: Callable[[bool | None], None] | None = None
    pcm: bytes = b""
    done: threading.Event = field(default_factory=threading.Event)
    text: str = ""


def _decision(text: str) -> bool | None:
    # Only a complete two-character answer is eligible. In particular, no
    # homophones, "don't execute", questions, partials, or appended commands.
    match = re.fullmatch(r"(执行|執行|取消)[。！!.]?", text.strip(" "))
    if match:
        return match[1] != "取消"
    return None


def _answer_clip(frames):
    """Reject stationary noise, clipped input and short transients before ASR."""
    blocks = np.stack(frames)
    energy = np.std(blocks, axis=1)
    active = np.flatnonzero(energy >= .009)
    if not 6 <= len(active) <= 80:
        return None
    first, end = int(active[0]), int(active[-1]) + 1
    if first < 5 or end - first > 95 or np.any(np.abs(blocks) >= .999):
        return None
    if np.max(energy[active]) < 1.35 * np.min(energy[active]):
        return None
    # A clear, changing speech band distinguishes speech from flat broadband
    # noise, DC offsets and steady tones. Uncertain input stays manual.
    spectrum = np.abs(np.fft.rfft(blocks[active] * np.hanning(FRAME))) ** 2
    power = spectrum.sum(axis=0)
    if power[2:77].sum() < .55 * power.sum() or power.max() > .40 * power.sum():
        return None
    # Preserve quiet lead-in, including a possible soft negative, rather than
    # slicing from the loud verb. A new utterance gets a new stream.
    return np.pad(blocks[:end + 29].reshape(-1), (max(0, 37 - first) * FRAME, 0))


class VoiceEngine:
    """Nonblocking controls. Stop, busy and mode changes revoke the generation
    synchronously. There is never more than one microphone stream."""

    def __init__(self, models: Path, emit: Callable[[str, object], None]):
        self.models = Path(models)
        self.emit = emit
        self._file = self.models.parent / "voiceprint.dat"
        self._cv = threading.Condition()
        self._generation = 0
        self._worker = None
        self._samples = []
        self._turbo = True
        self._language = "zh"
        self._service = False
        self._device = None
        self._request: _Request | None = None
        self._started = self._busy = self._wake = self._owner = False
        self._manual = self._learning = self._released = False

    @property
    def enrolled(self):
        return self._file.is_file()

    def _reference(self):
        from .vault import unprotect
        try:
            if self._file.stat().st_size > 8192:
                raise ValueError()
            clear = unprotect(self._file.read_bytes())
            return _unit(np.frombuffer(clear, dtype="<f4"))
        except (OSError, ValueError, VoiceError):
            raise VoiceError("无法读取声纹，未开启本人唤醒。请检查或重新录入") from None

    def _revoke(self):
        self._generation += 1
        if self._request is not None:
            if self._request.callback is not None:
                self.emit("confirm_level", 0.0)
            self._request.done.set()
            self._request = None
        self._manual = self._learning = self._released = False
        self.emit("listening", False)
        self.emit("partial", "")
        self.emit("level", 0.0)
        self._cv.notify_all()

    def _ensure_worker(self):
        if self._worker is None:
            self._worker = threading.Thread(target=self._run, name="Prism voice", daemon=True)
            self._worker.start()

    def set_turbo(self, value: bool):
        """Select installed Turbo weights, falling back to offline Base."""
        with self._cv:
            self._turbo = bool(value)
            self._revoke()
            if self._started:
                self.emit("ready", False)

    def set_language(self, lang: str):
        if lang not in transcription.LANGUAGES:
            raise ValueError("识别语言无效")
        with self._cv:
            if lang != self._language:
                self._language = lang
                self._revoke()
                if self._started:
                    self.emit("ready", False)

    def set_service(self, enabled: bool):
        if type(enabled) is not bool:
            raise ValueError("本地语音服务开关无效")
        with self._cv:
            if enabled != self._service:
                self._service = enabled
                self._revoke()

    def _final_text(self, gen, pcm, offline):
        # Only a final, still-current task can reach a separate service.
        # Never forward enrollment, preview, keyword, or confirmation audio.
        with self._cv:
            if gen != self._generation:
                raise _Cancelled()
            service, language = self._service, self._language
        if service:
            try:
                return transcription.transcribe(pcm, language)
            except transcription.Unavailable:
                self._send(gen, "status", "本机 Whisper 服务不可用，改用内置模型")
        return offline(pcm)

    def set_device(self, device: int | None):
        if device is not None and (type(device) is not int or device < 0):
            raise ValueError("麦克风编号无效")
        with self._cv:
            if self._device != device:
                self._device = device
                self._revoke()

    def _input(self):
        return _microphone() if self._device is None else _microphone(self._device)

    def confirm(self, callback: Callable[[bool | None], None], seconds: float = 10.0) -> bool:
        """Start one fresh ordinary confirmation while commands are suspended.

        Only the controller may designate an ordinary, non-sensitive operation.
        The receiver must enqueue the result and recheck the prompt and focus.
        Revoked requests do not call back. An ambiguous answer returns None.
        """
        with self._cv:
            if (not self._started or not self._busy or self._owner or self._request is not None
                    or not callable(callback) or not math.isfinite(seconds) or seconds < 2):
                return False
            self._revoke()
            self._request = _Request(time.monotonic() + min(10.0, seconds), callback=callback)
            self._ensure_worker()
            return True

    def transcribe_pcm(self, raw: bytes) -> str:
        """Decode one complete 16 kHz mono PCM16LE Core press on a caller thread.

        This blocking call does not emit commands. The controller owns the
        physical button session and must discard stale results after release.
        """
        if not isinstance(raw, bytes) or len(raw) % 2 or not 16 * FRAME <= len(raw) <= 2 * RATE * CORE_MAX_SECONDS:
            return ""
        with self._cv:
            if not self._started or not self._busy or self._request is not None:
                return ""
            self._revoke()
            task = self._request = _Request(time.monotonic() + 30, pcm=raw)
            self._ensure_worker()
        if not task.done.wait(30):
            with self._cv:
                if self._request is task:
                    self._revoke()
            return ""
        return task.text

    def start(self, wake: bool, owner: bool = False):
        with self._cv:
            self._revoke()
            self._started = True
            self._wake, self._owner = bool(wake), bool(owner)
            self.emit("ready", False)
            self._ensure_worker()

    def stop(self):
        with self._cv:
            self._started = self._wake = self._owner = False
            self._samples.clear()
            self._revoke()
            self.emit("ready", False)

    def cancel(self):
        with self._cv:
            self._revoke()

    def set_busy(self, value: bool):
        with self._cv:
            if self._busy != bool(value):
                self._busy = bool(value)
                self._revoke()

    def press(self):
        with self._cv:
            if not self._started or self._manual or self._learning or self._busy:
                return
            self._revoke()
            self._manual = True

    def release(self):
        with self._cv:
            if self._manual:
                self._released = True
                self._cv.notify_all()

    def enroll(self):
        with self._cv:
            if self._busy or self._learning or self._manual:
                return
            if self.enrolled:
                self.emit("error", "已有声纹，请先删除后再录入")
                return
            self._revoke()
            self._learning = True
            self._ensure_worker()

    def forget(self):
        with self._cv:
            self.stop()
            try:
                self._file.unlink(missing_ok=True)
            except OSError:
                self.emit("error", "未能删除声纹，请检查文件权限")
                return
            self.emit("enrolled", False)
            self.emit("status", "声纹已删除，语音已停止")

    def _send(self, gen, event, data):
        with self._cv:
            if gen != self._generation:
                raise _Cancelled()
            self.emit(event, data)

    def _add_sample(self, gen, vector):
        from .vault import protect
        with self._cv:
            if gen != self._generation:
                raise _Cancelled()
            if any(float(vector @ prev) < .5 for prev in self._samples):
                raise _Rejected("录入声音不一致，请重录这一句")
            if len(self._samples) < 2:
                self._samples.append(vector)
                self.emit("status", f"已录入 {len(self._samples)}/3，请再点录入并朗读下一句")
                return
            encrypted = protect(_unit(np.sum(self._samples + [vector], axis=0)).astype("<f4").tobytes())
            self._file.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=self._file.parent, delete=False) as f:
                temp = Path(f.name)
                f.write(encrypted)
            try:
                # Windows rename does not replace an existing template.
                if self.enrolled:
                    raise VoiceError("已有声纹，请先删除后再录入")
                temp.rename(self._file)
            finally:
                temp.unlink(missing_ok=True)
            self._samples.clear()
            self.emit("enrolled", True)
            self.emit("status", "声纹已录入，可开启「只听我的声音」")

    def _run(self):
        models = SpeechModels(self.models)
        gaps = deque()
        while True:
            with self._cv:
                if not (self._started or self._learning):
                    self._worker = None
                    return
                task = self._request
                if self._busy and task is None:
                    self._cv.wait()
                    continue
                gen = self._generation
                turbo = self._turbo
                language = self._language
                learning, manual = self._learning, self._manual
                wake = self._wake and not (learning or manual)
                owner = wake and self._owner
            models.set_language(language)
            if task is not None:
                self._process_request(models, gen, task, turbo)
                continue
            try:
                ref = self._reference() if owner else None
                models.load(wake=wake, speaker=learning or owner, turbo=turbo)
                with self._cv:
                    if gen != self._generation:
                        continue
                    self.emit("turbo_active", bool(models.turbo_active))
                    self.emit("ready", True)
                    if not (manual or learning or wake):
                        self._cv.wait_for(lambda gen=gen: gen != self._generation)
                        continue
                value = self._record(models, gen, wake, learning, ref)
                with self._cv:
                    if gen != self._generation:
                        continue
                    if learning:
                        self._add_sample(gen, value)
                    self._revoke()
                    if not learning:
                        if value:
                            self.emit("command_source", "wake" if wake else "manual")
                            self.emit("command", value)
                        else:
                            self.emit("status", "未收到明确指令或已取消")
            except _Cancelled:
                continue
            except Exception as exc:  # noqa: BLE001 - worker boundary
                with self._cv:
                    if gen != self._generation:
                        continue
                    self._revoke()
                    now = time.monotonic()
                    if isinstance(exc, _InputFailure) and wake:
                        while gaps and now - gaps[0] >= 30:
                            gaps.popleft()
                        if len(gaps) < 3:
                            gaps.append(now)
                            self.emit("status", "音频中断，正在重新连接麦克风")
                            self._cv.wait(timeout=.25 * len(gaps))
                            continue
                    if isinstance(exc, _Rejected):
                        self.emit("status", str(exc))
                        continue
                    self._started = False
                    self._samples.clear()
                    self.emit("ready", False)
                    self.emit("error", str(exc) if isinstance(exc, VoiceError)
                              else "本机语音启动失败，请检查模型、依赖和输入设备")

    def _process_request(self, models, gen, task, turbo):
        result = None
        try:
            models.load(turbo=turbo)
            with self._cv:
                if gen != self._generation:
                    return
            if time.monotonic() < task.deadline:
                if task.callback is not None:
                    result = self._listen_for_answer(models, gen, task.deadline)
                else:
                    pcm = np.frombuffer(task.pcm, dtype="<i2").astype(np.float32) / 32768.0
                    clip = _manual_pcm(pcm)
                    result = command_text(self._final_text(gen, clip, models.decode), wake=False)
        except Exception:  # noqa: BLE001 - fail closed on native input/ASR errors
            # No retry or fallback from a faulty prompt stream to ordinary
            # commands. A lost block, model error or ambiguous answer stays inert.
            result = None
        with self._cv:
            if gen != self._generation or self._request is not task:
                return
            if time.monotonic() >= task.deadline:
                result = None
            if task.callback is None:
                task.text = result or ""
            self._revoke()
            if task.callback is not None:
                try:
                    task.callback(result)
                except Exception:  # noqa: BLE001 - never replay a GUI callback
                    return

    def _listen_for_answer(self, models, gen, deadline):
        # A separate stream means no buffered command can become a response.
        # Consume at most one phrase. Never try again after a clipped "不".
        leading = deque(maxlen=37)
        frames = []
        quiet = total = 0
        with self._input() as read:
            while time.monotonic() < deadline and total < 500:
                with self._cv:
                    if self._generation != gen:
                        raise _Cancelled()
                frame = read()
                if frame is None:
                    continue
                if len(frame) != FRAME or not np.isfinite(frame).all():
                    return None
                total += 1
                rms = float(np.std(frame))
                self._send(gen, "confirm_level", min(1.0, math.sqrt(rms * 6)))
                if not frames:
                    if rms < .009:
                        leading.append(frame)
                        continue
                    if len(leading) < 5:
                        return None
                    frames.extend(leading)
                frames.append(frame)
                quiet = quiet + 1 if rms < .009 else 0
                if quiet >= 34:
                    break
                if len(frames) >= 200:
                    return None
            else:
                return None
        self._send(gen, "confirm_level", 0.0)
        clip = _answer_clip(frames)
        if clip is None or time.monotonic() >= deadline:
            return None
        return _decision(models.decode_answer(clip))

    def _record(self, models, gen, wake, learning, ref):
        """One utterance per stream. A failed or missing block cancels it."""
        def send(kind, value):
            self._send(gen, kind, value)

        split = wake and (self._language != "zh" or self._service)

        def audio(quiet):
            if split:
                # Keep the Chinese keyword out of English language detection.
                # The KeywordSpotter's lag marks the command boundary.
                return np.pad(_utterance(frames[trigger:], quiet), (35 * FRAME, 0))
            return _utterance(frames, quiet, manual=not wake)

        def preview(text):
            if (body := command_text(text, wake and not split)):
                send("partial", body)

        kws = models.kws.create_stream() if wake else None
        predictor = _Preview(models, preview)
        recent = deque(maxlen=120)
        frames = []
        floor, threshold = .001, .004
        silence = spoken = 0
        trigger = None if wake else 0
        next_preview = 46 if models.turbo_active else 23
        hints = 0
        ambient = []
        last = time.monotonic()
        try:
            with self._input() as read:
                if learning:
                    send("status", f"录入第 {len(self._samples)+1} 句，请朗读完整句子后停顿一秒")
                if not wake:
                    send("listening", True)
                announced = False
                while True:
                    with self._cv:
                        if self._generation != gen:
                            raise _Cancelled()
                        if self._released:
                            buffered = getattr(read, "drain", list)()
                            for block in buffered:
                                if len(block) != FRAME or not np.isfinite(block).all():
                                    raise _InputFailure("收到无效的音频帧")
                                frames.append(block)
                                if np.std(block) > threshold:
                                    silence = 0
                                    spoken += 1
                                else:
                                    silence += 1
                            if len(frames) >= 1000:
                                raise _Rejected("收音超时，本轮已取消")
                            if spoken < 8:
                                raise _Rejected("语音太短，已取消")
                            break
                    frame = read()
                    if frame is None:
                        if time.monotonic() - last > 3:
                            raise _InputFailure("麦克风没有返回声音数据")
                        continue
                    last = time.monotonic()
                    if len(frame) != FRAME or not np.isfinite(frame).all():
                        raise _InputFailure("收到无效的音频帧")
                    rms = float(np.std(frame))
                    if trigger is None:
                        if not announced:
                            if not self._samples:
                                send("status", "等待「你好，棱镜」")
                            announced = True
                        recent.append(frame)
                        floor = (.982 * floor + .018 * rms if rms < floor * 2.4
                                 else min(.009, floor + .000013))
                        threshold = max(.003, min(.025, floor * 2.7))
                        lag = models.hit(kws, frame)
                        if lag is None:
                            continue
                        frames = list(recent)
                        trigger = max(0, len(frames) - lag)
                        if ref is not None:
                            self._verify(models, ref, frames[max(0, trigger-83):trigger], threshold, .72)
                        send("listening", True)
                        send("status", "正在听指令")
                        if split:
                            if trigger < 8:
                                raise _Rejected("未听清唤醒词，请再说一遍")
                            keyword = models.decode_answer(np.concatenate(frames[:trigger]))
                            if not (_PREFIX.match(keyword) or
                                    re.match(r"^你好[ ,，]*(?:人境|仁敬|仁靖|人近)", keyword)):
                                raise _Rejected("未听清唤醒词，请再说一遍")
                        for part in frames[trigger:]:
                            if np.std(part) > threshold:
                                spoken += 1
                                silence = 0
                            else:
                                silence += 1
                        continue
                    frames.append(frame)
                    if learning and len(frames) <= 30:
                        # Estimate background from the quietest 15% of the
                        # initial 600 ms, then freeze before the main phrase.
                        ambient.append(rms)
                        floor = sorted(ambient)[(len(ambient) - 1) * 15 // 100]
                        threshold = max(.004, min(.028, 2.15 * floor))
                    if len(frames) % 2 == 0:
                        send("level", min(1.0, math.sqrt(rms * 6)))
                    if rms > threshold:
                        spoken += 1
                        silence = 0
                    else:
                        silence += 1
                    elapsed = len(frames) - trigger
                    if elapsed >= (510 if learning else 600 if wake else 1000):
                        raise _Rejected("收音超时，本轮已取消")
                    if learning:
                        if silence >= 32 and spoken >= 12:
                            break
                        continue
                    if wake and elapsed >= 235 and spoken < 8:
                        raise _Rejected("没有听到指令")
                    if spoken < 8:
                        continue
                    if ref is None:
                        if not silence and spoken >= next_preview and hints < 4:
                            hints += 1
                            predictor.try_decode(audio(0))
                            next_preview = spoken + (55 if models.turbo_active else 32)
                        if silence == 9:
                            predictor.try_decode(audio(silence))
                    elif silence == 9:
                        # A matching wake word alone cannot expose someone
                        # else's command. Verify the command at the first
                        # pause, then independently verify again at commit.
                        try:
                            self._verify(models, ref, _command_frames(frames, trigger, threshold),
                                         threshold, .70)
                        except _Rejected:
                            pass
                        else:
                            predictor.try_decode(audio(silence))
                    if wake and silence >= (26 if spoken >= 20 else 38):
                        break
            # Keep Escape available through final verification and decoding.
            send("level", 0.0)
            if learning:
                try:
                    voice = _voiced(np.concatenate(frames), threshold, 58)
                    if len(voice) < 22400:
                        raise VoiceError("语音太短，请完整朗读一句话")
                    return models.embed(voice)
                except VoiceError as exc:
                    raise _Rejected(str(exc)) from exc
            if ref is not None:
                self._verify(models, ref, _command_frames(frames, trigger, threshold), threshold, .70)
            def final_decode(pcm):
                text = predictor.finish(pcm)
                # Automatic Chinese recognition benefits from keeping the
                # full original utterance, especially for short commands.
                if split and (self._language == "zh" or (
                        self._language == "auto" and re.search(r"[一-鿿]", text))):
                    return command_text(models.decode_answer(_utterance(frames, silence)), True)
                return text

            text = self._final_text(gen, audio(silence), final_decode)
            return command_text(text, wake and not split)
        finally:
            predictor.join()

    @staticmethod
    def _verify(models, ref, frames, threshold, minimum):
        try:
            if not frames:
                raise VoiceError("没有有效声音")
            voice = _voiced(np.concatenate(frames), threshold, 16)
            if float(models.embed(voice) @ ref) < minimum:
                raise VoiceError("声音不匹配")
        except VoiceError as exc:
            raise _Rejected("声纹未通过，已忽略") from exc


class _Rejected(VoiceError):
    """A rejected utterance is recoverable, unlike a broken voice model."""


def _command_frames(frames, trigger, threshold):
    # Exclude any residual keyword vowel before a short post-wake pause.
    start, gap = trigger + 4, 0
    for index in range(trigger, min(len(frames), trigger + 24)):
        gap = gap + 1 if np.std(frames[index]) <= threshold else 0
        if gap >= 5:
            start = index + 1
    return frames[start:]


def _manual_pcm(pcm):
    voice = _voiced(pcm, .004, 8)
    return np.pad(voice, (35 * FRAME, 27 * FRAME))


def _utterance(frames, quiet, manual=False):
    # Equal content at the 180 ms prediction point and the 520 ms endpoint.
    # Resumed syllables change the byte sequence and force a fresh decode.
    end = len(frames) - max(quiet - 9, 0)
    pcm = np.concatenate(frames[:end])
    if manual:
        # Stabilize short hotkey clips. Start/end padding should not depend
        # on how far ahead of the first syllable the key was pressed.
        return _manual_pcm(pcm)
    return np.pad(pcm, (0, 20 * FRAME))
