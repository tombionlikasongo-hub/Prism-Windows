"""Download explicitly selected, pinned files. Never extract archive paths."""

from __future__ import annotations

import hashlib
import os
import shutil
import tarfile
import tempfile
import urllib.request
from pathlib import Path

BASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
KWS = "sherpa-onnx-kws-zipformer-zh-en-3M-2025-12-20"
WHISPER = "sherpa-onnx-whisper-base"
TURBO = "sherpa-onnx-whisper-turbo"
_BASE_LIMIT = 240_000_000
_TURBO_LIMIT = 680_000_000
# Optional and independent of the offline package. The original eight
# resources remain mandatory and usable after a failed Turbo download.
TURBO_PACK = (
    "Whisper Turbo",
    BASE + "asr-models/" + TURBO + ".tar.bz2",
    "b11acbbcd660b44a8e0df33724feb5aaa709cf65668f2823d59f656312544f22",
    {
        "turbo/encoder.onnx": (
            TURBO + "/turbo-encoder.int8.onnx",
            "b02dcdf54f348741e93fe732b67d933c8dcb6735655f710640143081db38878b",
        ),
        "turbo/decoder.onnx": (
            TURBO + "/turbo-decoder.int8.onnx",
            "20accd02388482eb3a46bd615631adfdc85e1eb2c7db9ea3f02a40ffe6b81547",
        ),
        "turbo/tokens.txt": (
            TURBO + "/turbo-tokens.txt",
            "b34b360dbb493e781e479794586d661700670d65564001f23024971d1f2fa126",
        ),
    },
)
PACKS = (
    (
        "唤醒词",
        BASE + "kws-models/" + KWS + ".tar.bz2",
        "68447f4fbc67e70eee3a93961f36e81e98f47aef73ce7e7ca00885c6cd3616a6",
        {
            "kws/encoder.onnx": (
                KWS + "/encoder-epoch-13-avg-2-chunk-8-left-64.int8.onnx",
                "2ca84d6bfe73e1ea3c9c49f600f7cad1c9ddd423c53c906b8bfe802444dd78d5",
            ),
            "kws/decoder.onnx": (
                KWS + "/decoder-epoch-13-avg-2-chunk-8-left-64.onnx",
                "63a22dd60f40fff082ac3e09afa507f6787da36df76ded2fbe145fa233e22c21",
            ),
            "kws/joiner.onnx": (
                KWS + "/joiner-epoch-13-avg-2-chunk-8-left-64.int8.onnx",
                "190d4067b4cc20b72a42a1916e69d92052000fb7051a427ebb1bc72a69207dc1",
            ),
            "kws/tokens.txt": (
                KWS + "/tokens.txt",
                "2d3f32311f9b692b964da3c90e830258d3e78e013cb0c992dbfb15cd5a1a71b0",
            ),
        },
    ),
    (
        "声纹",
        BASE + "speaker-recongition-models/3dspeaker_speech_campplus_sv_zh-cn_16k-common.onnx",
        "e6af4d4c444f3dab01d991bb9b7d5af98eb979e329f6c8880a19d5553561ed25",
        {"speaker/campplus.onnx": (None, "e6af4d4c444f3dab01d991bb9b7d5af98eb979e329f6c8880a19d5553561ed25")},
    ),
    (
        "Whisper",
        BASE + "asr-models/" + WHISPER + ".tar.bz2",
        "911b2083efd7c0dca2ac3b358b75222660dc09fb716d64fbfc417ba6c99ff3de",
        {
            "whisper/encoder.onnx": (
                WHISPER + "/base-encoder.int8.onnx",
                "0b8fb1304b6109976038efff5ace81720e00386f3ff6b54ee8c75291ca0a1e11",
            ),
            "whisper/decoder.onnx": (
                WHISPER + "/base-decoder.int8.onnx",
                "9759d217388a01b3a4c7c15533201067b48ae819c4daafc8624e64b9409dc02d",
            ),
            "whisper/tokens.txt": (
                WHISPER + "/base-tokens.txt",
                "b34b360dbb493e781e479794586d661700670d65564001f23024971d1f2fa126",
            ),
        },
    ),
)


def valid(path, digest, limit=_BASE_LIMIT):
    if not path.is_file() or path.stat().st_size > limit:
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == digest


def ready(folder):
    return all(valid(folder / dest, digest) for *_, items in PACKS for dest, (_, digest) in items.items())


def turbo_ready(folder: Path) -> bool:
    """Check all three local weights before loading the optional recognizer."""
    try:
        return all(valid(folder / dest, digest, _TURBO_LIMIT) for dest, (_, digest) in TURBO_PACK[3].items())
    except OSError:
        return False


def _get(url, path, progress, limit=_BASE_LIMIT):
    with urllib.request.urlopen(url, timeout=45) as response, path.open("wb") as out:
        if not response.geturl().startswith("https://"):
            raise ValueError("模型下载地址不安全。")
        total = 0
        while chunk := response.read(1 << 20):
            total += len(chunk)
            if total > limit:
                raise ValueError("模型文件超出预期大小。")
            out.write(chunk)
            if (total >> 20) % 4 == 0:
                progress(total >> 20)


def install(folder: Path, progress=print, *, bundled=None):
    _install(folder, PACKS, progress, bundled, _BASE_LIMIT)


def install_turbo(folder: Path, progress=print, *, bundled=None):
    """Explicit opt-in only. Never called automatically by the speech engine."""
    _install(folder, (TURBO_PACK,), progress, bundled, _TURBO_LIMIT)


def _install(folder: Path, packs, progress, bundled, limit):
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as scratch:
        tmp = Path(scratch)
        for title, url, digest, files in packs:
            if all(valid(folder / rel, pair[1], limit) for rel, pair in files.items()):
                continue
            progress("正在准备 " + title)
            if bundled is not None:
                for rel, (_, sha) in files.items():
                    if not valid(bundled / rel, sha, limit):
                        raise ValueError("离线模型校验失败，请重新下载软件包。")
                    (tmp / rel).parent.mkdir(exist_ok=True)
                    shutil.copyfile(bundled / rel, tmp / rel)
            else:
                archive = tmp / "download"
                _get(url, archive, lambda mb, title=title: progress(f"{title} · 已下载 {mb} MB"), limit)
                progress(f"正在校验 {title} 安装包")
                if not valid(archive, digest, limit):
                    raise ValueError("模型文件校验失败。")
                if len(files) == 1:
                    dest = tmp / next(iter(files))
                    dest.parent.mkdir(exist_ok=True)
                    archive.replace(dest)
                else:
                    progress(f"正在解压 {title}")
                    wanted = {name: rel for rel, (name, _) in files.items()}
                    with tarfile.open(archive, "r|bz2") as package:
                        for member in package:
                            if member.name not in wanted or not member.isfile():
                                continue
                            if not 0 < member.size <= limit:
                                raise ValueError("解压模型文件超出预期大小。")
                            dest = tmp / wanted[member.name]
                            dest.parent.mkdir(exist_ok=True)
                            with package.extractfile(member) as src, dest.open("wb") as out:
                                shutil.copyfileobj(src, out)
            for rel, (_, sha) in files.items():
                if not valid(tmp / rel, sha, limit):
                    raise ValueError("模型内容无效。")
            for rel in files:
                (folder / rel).parent.mkdir(exist_ok=True)
                os.replace(tmp / rel, folder / rel)


if __name__ == "__main__":
    import sys

    install(Path(sys.argv[1]))
