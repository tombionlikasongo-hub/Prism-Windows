"""Local Windows speech pipeline. Audio stays in bounded RAM buffers.

The event receiver runs on a worker thread and must enqueue GUI work, not
call Tk directly. Only a 'command' event is actionable. A 'partial' may
disappear or change at any time. No model, file or microphone is opened by
importing this module.
"""
from __future__ import annotations

from collections import deque
from contextlib import contextmanager
import math
from pathlib import Path
import queue
import re
import tempfile
import threading
import time
from typing import Callable

import numpy as np

RATE = 16000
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

    def load(self, wake: bool = False, speaker: bool = False):
        import sherpa_onnx as sh

        def files(folder, names):
            paths = {n: self.root / folder / (n + (".txt" if n == "tokens" else ".onnx"))
                     for n in names}
            if not all(p.is_file() and p.stat().st_size for p in paths.values()):
                raise VoiceError("本机语音模型不完整，请先安装模型")
            return {n: str(p) for n, p in paths.items()}

        if self.asr is None:
            self.asr = sh.OfflineRecognizer.from_whisper(
                **files("whisper", ["encoder", "decoder", "tokens"]),
                language="zh", task="transcribe", num_threads=3, tail_paddings=60)
        if wake and self.kws is None:
            if not KEYWORDS.is_file():
                raise VoiceError("缺少唤醒词文件")
            self.kws = sh.KeywordSpotter(
                **files("kws", ["encoder", "decoder", "joiner", "tokens"]),
                keywords_file=str(KEYWORDS), num_threads=1, keywords_score=1.5,
                keywords_threshold=.27, max_active_paths=10, num_trailing_blanks=1)
        if speaker and self.speaker is None:
            config = sh.SpeakerEmbeddingExtractorConfig(
                model=files("speaker", ["campplus"])["campplus"], num_threads=2)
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

    def decode(self, pcm):
        stream = self.asr.create_stream()
        stream.accept_waveform(RATE, pcm)
        self.asr.decode_stream(stream)
        return stream.result.text.strip()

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
            except Exception:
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


@contextmanager
def _microphone():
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

    try:
        with sd.InputStream(samplerate=RATE, blocksize=FRAME, channels=1, dtype="float32",
                            callback=callback):
            yield read
    except sd.PortAudioError:
        raise _InputFailure("无法打开麦克风，请检查 Windows 输入设备和麦克风权限") from None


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
        except Exception:
            raise VoiceError("无法读取声纹，未开启本人唤醒。请检查或重新录入") from None

    def _revoke(self):
        self._generation += 1
        self._manual = self._learning = self._released = False
        self.emit("listening", False)
        self.emit("partial", "")
        self.emit("level", 0.0)
        self._cv.notify_all()

    def _ensure_worker(self):
        if self._worker is None:
            self._worker = threading.Thread(target=self._run, name="Prism voice", daemon=True)
            self._worker.start()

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
                if self._busy:
                    self._cv.wait()
                    continue
                gen = self._generation
                learning, manual = self._learning, self._manual
                wake = self._wake and not (learning or manual)
                owner = wake and self._owner
            try:
                ref = self._reference() if owner else None
                models.load(wake=wake, speaker=learning or owner)
                with self._cv:
                    if gen != self._generation:
                        continue
                    self.emit("ready", True)
                    if not (manual or learning or wake):
                        self._cv.wait_for(lambda: gen != self._generation)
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
                            self.emit("command", value)
                        else:
                            self.emit("status", "未收到明确指令或已取消")
            except _Cancelled:
                continue
            except Exception as exc:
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

    def _record(self, models, gen, wake, learning, ref):
        """One utterance per stream. A failed or missing block cancels it."""
        def send(kind, value):
            self._send(gen, kind, value)

        def preview(text):
            if (body := command_text(text, wake)):
                send("partial", body)

        kws = models.kws.create_stream() if wake else None
        predictor = _Preview(models, preview)
        recent = deque(maxlen=120)
        frames = []
        floor, threshold = .001, .004
        silence = spoken = 0
        trigger = None if wake else 0
        next_preview = 28
        last = time.monotonic()
        try:
            with _microphone() as read:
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
                        for part in frames[trigger:]:
                            if np.std(part) > threshold:
                                spoken += 1
                                silence = 0
                            else:
                                silence += 1
                        continue
                    frames.append(frame)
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
                        if not silence and spoken >= next_preview and next_preview < 200:
                            predictor.try_decode(_utterance(frames, 0, manual=not wake))
                            next_preview = spoken + 45
                        if silence == 9:
                            predictor.try_decode(_utterance(frames, silence, manual=not wake))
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
                self._verify(models, ref, frames[trigger+4:], threshold, .70)
            text = predictor.finish(_utterance(frames, silence, manual=not wake))
            return command_text(text, wake)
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


def _utterance(frames, quiet, manual=False):
    # Equal content at the 180 ms prediction point and the 520 ms endpoint.
    # Resumed syllables change the byte sequence and force a fresh decode.
    end = len(frames) - max(quiet - 9, 0)
    pcm = np.concatenate(frames[:end])
    if manual:
        # Stabilize short hotkey clips. Start/end padding should not depend
        # on how far ahead of the first syllable the key was pressed.
        pcm = _voiced(pcm, .004, 8)
        return np.pad(pcm, (35 * FRAME, 27 * FRAME))
    return np.pad(pcm, (0, 20 * FRAME))
