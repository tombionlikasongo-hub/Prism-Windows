"""Prism Core R1 USB CDC. No path for arbitrary input or approving a prompt."""

from __future__ import annotations

import base64
import math
import queue
import re
import struct
import threading
import time


def ports():
    from serial.tools import list_ports

    return [d.device for d in list_ports.comports() if re.fullmatch(r"COM[1-9]\d{0,3}", d.device)]


class Protocol:
    def __init__(self, write, dispatch, bare=True, external=False):
        self.write = write
        self.dispatch = dispatch
        self.bare = bare
        self.external = external and not bare
        self.pending = self.connected = self.enabled = self.held = self.sending = False
        self.blocked = False
        self.pcm = bytearray()
        self.next = 0
        self.end = False
        self.last = time.monotonic()
        self.down = self.last_frame = self.last
        self.turn = "关闭"
        self.last_turn = 0.0
        self.message = "正在握手"
        self.peak = 0

    def reset(self, reason="采集已取消"):
        sending = self.sending
        if self.held and self.external:
            self.write("MIC OFF")
        self.held = self.sending = self.end = False
        self.pcm.clear()
        self.next = self.peak = 0
        self.message = reason
        if sending:
            self.dispatch("cancel", None)

    def enable(self, enabled):
        if not enabled:
            self.reset("已停止设备控制")
        self.enabled = bool(enabled and self.connected and not self.held)

    def tick(self, now):
        if now - self.last > (2 if self.connected or self.pending else 8):
            raise TimeoutError()
        if self.held and (now - self.down >= 60 or self.external and now - self.last_frame > 0.65):
            self.reset("采集超时")

    def feed(self, line, now):
        if line == "READY 1":
            self.enable(False)
            self.connected = False
            self.pending = True
            self.last = now
            self.write("MODE BARE" if self.bare else "MODE FULL")
            return
        if line.startswith("MODE "):
            if not self.pending or line != ("MODE BARE" if self.bare else "MODE FULL"):
                raise ValueError("握手失败")
            self.connected = True
            self.pending = False
            self.last = now
            self.message = "裸板已连接" if self.bare else "机芯已连接"
            return
        if not self.connected:
            return
        if line == "PONG":
            self.last = now
            return
        if line == "EV STOP":
            self.reset("双击停止")
            if self.enabled:
                self.dispatch("stop", None)
            return
        if self.blocked:
            if self.held:
                self.reset()
            return
        if line == "EV DOWN" and not self.held:
            self.sending = self.enabled
            self.held = True
            self.down = self.last_frame = now
            self.message = "正在收音" if self.enabled else "验机 · 已按下"
            if self.external:
                self.write("MIC ON")
            if self.sending:
                self.dispatch("start", self.external)
        elif line == "EV UP" and self.held:
            if (
                now - self.down >= 60
                or self.external
                and (not self.end or self.next < 2 or now - self.last_frame > 0.4)
            ):
                self.reset("录音不完整，已取消")
                return
            if self.sending:
                self.dispatch(
                    "audio" if self.external else "release", bytes(self.pcm) if self.external else None
                )
            self.sending = False
            self.reset("已松开")
        elif line.startswith(("PCM", "END")) and self.external and self.held:
            if line == f"END {self.next}" and not self.end:
                self.end = True
                return
            match = re.fullmatch(r"PCM (\d{1,4}) ([A-Za-z0-9+/=]{856})", line)
            if not match or self.end or self.next >= 3000 or match[1] != str(self.next):
                self.reset("音频缺帧，已取消")
                return
            try:
                block = base64.b64decode(match[2], validate=True)
            except ValueError:
                block = b""
            if len(block) != 640:
                self.reset("音频格式异常")
                return
            self.last_frame = now
            self.next += 1
            self.peak = min(
                100, round(300 * math.sqrt(sum(x * x for x in struct.unpack("<320h", block)) / 320) / 32768)
            )
            if self.sending:
                self.pcm.extend(block)
                self.dispatch("level", self.peak / 100)
        elif not self.bare and not self.held and line == "EV TOUCH":
            self.message = "轻触"
            if self.enabled:
                self.dispatch("touch", None)
        elif (
            not self.bare
            and not self.held
            and line in ("EV TURN 1", "EV TURN -1")
            and now - self.last_turn > 0.025
        ):
            self.last_turn = now
            self.message = "旋转 " + line.split()[-1]
            if self.enabled and self.turn != "关闭":
                self.dispatch("turn", (self.turn, int(line.split()[-1])))
        elif line.startswith("ERR"):
            self.reset("设备故障")


class Core:
    def __init__(self, dispatch):
        self.dispatch = dispatch
        self.session = None
        self.worker = None
        self.serial = 0
        self.state = "IDLE"
        self.level = 0
        self.problem = "未连接"
        self.indication = None

    def connect(self, port, bare=True, external=False, turn="关闭"):
        if port not in ports() or self.session:
            raise ValueError("请选择可用的 USB 串口。")
        import serial

        device = serial.Serial(port, 115200, timeout=0.025, write_timeout=0.25)
        self.serial += 1
        identity = self.serial

        def send(line):
            data = (line + "\n").encode("ascii")
            if device.write(data) != len(data):
                raise OSError()

        def dispatch(k, v):
            self.dispatch(identity, k, v)

        s = Protocol(send, dispatch, bare, external)
        s.turn = turn
        self.session = s
        self._ops = queue.SimpleQueue()
        self.worker = threading.Thread(target=self._loop, args=(s, device, identity, self._ops), daemon=True)
        self.worker.start()

    def _loop(self, s, device, identity, ops):
        beat = meter = 0.0
        sent = None
        line = bytearray()
        try:
            while self.session is s:
                now = time.monotonic()
                while not ops.empty():
                    s.enable(ops.get())
                s.tick(now)
                if now >= beat:
                    if not s.pending:
                        s.write("PING" if s.connected else "HELLO 1")
                    beat = now + (0.5 if s.connected else 1)
                if s.connected:
                    state = self.state
                    if self.indication and self.indication[1] > now and not s.enabled:
                        state = self.indication[0]
                    if sent != state:
                        sent = state
                        s.write("STATE " + state)
                    if state == "LISTEN" and now >= meter:
                        meter = now + 0.04
                        s.write(f"LEVEL {int(min(1, max(0, self.level)) * 100)}")
                chunk = device.read(min(8192, max(1, device.in_waiting)))
                for c in chunk:
                    if c == 10:
                        s.feed(line.rstrip(b"\r").decode("ascii"), now)
                        line.clear()
                    elif len(line) >= 1024 or (c != 13 and not 32 <= c <= 126):
                        raise ValueError()
                    else:
                        line.append(c)
        except (OSError, ValueError):
            self.problem = "连接异常，请检查串口或固件"
        finally:
            device.close()
            if self.session is s:
                self.session = None
                self.dispatch(identity, "disconnect", None)

    def enable(self, value):
        if self.session:
            self._ops.put(bool(value))

    def disconnect(self):
        self.session = None
        self.serial += 1
        self.problem = "已断开"

    def indicator(self, state, level=0):
        self.state = state
        self.level = level
        if self.session:
            self.session.blocked = state in ("ASK", "LOCK", "BUSY")
