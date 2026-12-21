"""Local synthetic archives and dummy recognizers. No network or microphone."""

from __future__ import annotations

import hashlib
import io
import tarfile
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, call, patch

import numpy as np

from prism import models, voice


def _sha(data):
    return hashlib.sha256(data).hexdigest()


class InstallerTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "models"
        self.entries = {
            "turbo/encoder.onnx": b"encoder",
            "turbo/decoder.onnx": b"decoder",
            "turbo/tokens.txt": b"tokens",
        }

    def archive(self, invalid=False, omit=False):
        buffer = io.BytesIO()
        files = {}
        with tarfile.open(fileobj=buffer, mode="w:bz2") as package:
            for name, data in self.entries.items():
                member = "package/" + name
                files[name] = (member, _sha(data))
                if omit and name.endswith(".txt"):
                    continue
                if invalid:
                    data += b"tampered"
                info = tarfile.TarInfo(member)
                info.size = len(data)
                package.addfile(info, io.BytesIO(data))
            # A valid archive can contain unrelated files. Extraction must
            # use only known destinations, never trust member paths.
            extra = tarfile.TarInfo("../outside")
            extra.size = 3
            package.addfile(extra, io.BytesIO(b"bad"))
        data = buffer.getvalue()
        return ("Turbo", "https://example.org/model", _sha(data), files), data

    def test_optional_install_and_repair_keep_original_base(self):
        base = self.root / "whisper" / "encoder.onnx"
        base.parent.mkdir(parents=True)
        base.write_bytes(b"base")
        pack, data = self.archive()
        with patch.object(models, "TURBO_PACK", pack), patch.object(models, "_get") as get:
            get.side_effect = lambda _url, path, *_: path.write_bytes(data)
            self.assertFalse(models.turbo_ready(self.root))
            models.install_turbo(self.root, progress=lambda _: None)
            self.assertTrue(models.turbo_ready(self.root))
            self.assertFalse((self.root / "outside").exists())
            models.install_turbo(self.root, progress=lambda _: None)
            get.assert_called_once()
            token = self.root / "turbo" / "tokens.txt"
            token.write_bytes(b"wrong")
            self.assertFalse(models.turbo_ready(self.root))
            models.install_turbo(self.root, progress=lambda _: None)
            self.assertEqual(get.call_count, 2)
            self.assertEqual(token.read_bytes(), b"tokens")
            self.assertEqual(base.read_bytes(), b"base")

    def test_invalid_archive_or_member_never_overwrites_existing_files(self):
        previous = self.root / "turbo" / "encoder.onnx"
        previous.parent.mkdir(parents=True)
        previous.write_bytes(b"old")
        for bad, omit in [(False, False), (True, False), (False, True)]:
            pack, data = self.archive(invalid=bad, omit=omit)
            if not bad and not omit:
                data += b"tampered"
            with patch.object(models, "TURBO_PACK", pack), patch.object(models, "_get") as get:
                get.side_effect = lambda _url, path, *_, payload=data: path.write_bytes(payload)
                with self.assertRaises(ValueError):
                    models.install_turbo(self.root, progress=lambda _: None)
                self.assertEqual(previous.read_bytes(), b"old")
                self.assertFalse(models.turbo_ready(self.root))

    def test_base_pack_and_optional_files_are_separate(self):
        base = {name for *_, files in models.PACKS for name in files}
        extra = set(models.TURBO_PACK[3])
        self.assertEqual(len(base), 8)
        self.assertEqual(len(extra), 3)
        self.assertFalse(base & extra)
        self.assertTrue(all(name.startswith("turbo/") for name in extra))
        self.assertTrue(models.TURBO_PACK[1].startswith(models.BASE))

    def test_download_rejects_downgrade_and_oversize(self):
        self.root.mkdir()
        for url in ["http://example.org/model", "https://example.org/model"]:
            reply = io.BytesIO(b"abc")
            reply.geturl = lambda url=url: url
            with patch.object(models.urllib.request, "urlopen", return_value=reply), self.assertRaises(ValueError):
                models._get("https://example.org/model", self.root / "tmp", lambda _: None, limit=2)


class RecognizerTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "turbo").mkdir()
        self.model = voice.SpeechModels(self.root)

    def test_turbo_is_verified_and_prewarmed_only_once(self):
        fake = Mock()
        fake.OfflineRecognizer.from_whisper.return_value.create_stream.return_value.result.text = ""
        with (patch.dict("sys.modules", {"sherpa_onnx": fake}),
              patch.object(voice, "turbo_ready", return_value=True) as ready,
              patch.object(self.model, "_files", return_value={}) as files):
            self.model.load(turbo=True)
            self.model.load(turbo=True)
            ready.assert_called_once_with(self.root)
            self.assertTrue(self.model.turbo_active)
            fake.OfflineRecognizer.from_whisper.return_value.decode_stream.assert_called_once()
            self.model.load(turbo=False)
            self.assertFalse(self.model.turbo_active)
            self.assertEqual([item.args[0] for item in files.call_args_list], ["turbo", "whisper"])

    def test_corrupt_or_unsupported_turbo_falls_back_to_base(self):
        with patch.object(voice, "turbo_ready", return_value=False), patch.object(self.model, "_recognizer") as load:
            self.model._load_asr(True)
            load.assert_called_once_with(False)
            self.assertFalse(self.model.turbo_active)
        self.model = voice.SpeechModels(self.root)
        base = object()
        with (patch.object(voice, "turbo_ready", return_value=True),
              patch.object(self.model, "_recognizer", side_effect=[RuntimeError(), base]) as load):
            self.model._load_asr(True)
            self.assertEqual(load.call_args_list, [call(True), call(False)])
            self.assertIs(self.model.asr, base)
            self.assertFalse(self.model.turbo_active)

    def test_turbo_repeated_prefix_requires_fresh_base_decode(self):
        self.model.turbo_active = True
        pcm = np.zeros(voice.RATE, dtype=np.float32)
        with (patch.object(self.model, "_decode", return_value="打开浏览器打开浏"),
              patch.object(self.model, "decode_answer", return_value="打开浏览器") as retry):
            self.assertEqual(self.model.decode(pcm), "打开浏览器")
            retry.assert_called_once_with(pcm)
        with (patch.object(self.model, "_decode", return_value="打开抖音，取消，打开抖音"),
              patch.object(self.model, "decode_answer") as retry):
            self.assertEqual(self.model.decode(pcm), "")
            retry.assert_not_called()
