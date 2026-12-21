"""Windows entry point. The smoke test uses no live mic, keyboard or desktop input."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import traceback


def _self_test():
    import tkinter as tk

    import numpy as np
    import sounddevice as sd
    import serial
    from threading import Event
    from prism.agent import Runner

    from prism.actions import Actions
    from prism.controller import packaged_models
    from prism.models import ready
    from prism.ui import PrismUI
    from prism.vault import protect, unprotect
    from prism.voice import SpeechModels

    def check(condition, message):
        if not condition:
            raise RuntimeError(message)

    check(sd.get_portaudio_version()[0] > 0, "PortAudio")
    with tempfile.TemporaryDirectory() as folder:
        plan = Actions(Path(folder)).plan("打开抖音")
        check(plan and plan.target == "www.douyin.com", "navigation")
        runner = Runner(
            Actions(Path(folder)),
            capture=lambda: None,
            status=lambda _: None,
            authorize=lambda *_: True,
            cancelled=Event(),
        )
        check("2 步" in runner.run("打开记事本，然后打开抖音", dry_run=True), "dry run")
        check(serial.VERSION == "3.5", "Core serial")
    if os.name == "nt":
        sample = os.urandom(64)
        sealed = protect(sample)
        check(sample != sealed and unprotect(sealed) == sample, "Windows DPAPI")
    root = tk.Tk()
    root.withdraw()
    root.deiconify = lambda: None
    try:
        ui = PrismUI(root, lambda *_: None)
        ui.update("listening", True)
        ui.update("level", 0.6)
        ui.update("partial", "打开抖音")
        ui._draw()
        root.update_idletasks()
        check(ui.canvas.find_all(), "canvas")
    finally:
        root.destroy()
    path = packaged_models()
    check(ready(path), "model checksums")
    model = SpeechModels(path)
    model.load(wake=True, speaker=True)
    check(model.speaker.dim == 192, "speaker")
    silence = np.zeros(16000, dtype=np.float32)
    check(isinstance(model.decode(silence), str), "Whisper")
    check(not model.hit(model.kws.create_stream(), silence), "wake word")


def main():
    if sys.platform == "win32" and getattr(sys, "frozen", False):
        # Keep the handle alive for the duration of the event loop.
        _dlls = os.add_dll_directory(str(Path(sys._MEIPASS) / "sherpa_onnx" / "lib"))
    if sys.argv[1:] == ["--self-test"]:
        try:
            _self_test()
            print("Prism offline smoke test passed")
        except Exception:
            traceback.print_exc()
            return 1
        return 0
    from prism import desktop

    _mutex = desktop.prepare()
    import tkinter as tk
    from prism.controller import Controller

    root = tk.Tk()
    _controller = Controller(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
