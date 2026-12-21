"""Offline Prism Core protocol tests. All serial traffic is synthetic."""

from __future__ import annotations

import base64
import queue
import struct
import unittest
from unittest.mock import Mock, patch

from prism import core

FRAME = struct.pack("<320h", *([12000, -12000] * 160))
ENCODED = base64.b64encode(FRAME).decode("ascii")


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.sent = []
        self.events = []
        self.board = core.Protocol(
            self.sent.append, lambda k, v: self.events.append((k, v)), bare=False, external=True
        )
        self.now = self.board.last

    def feed(self, *lines):
        for line in lines:
            self.now += .02
            self.board.feed(line, self.now)

    def connect_board(self):
        self.feed("READY 1", "MODE FULL")
        self.board.enable(True)

    def test_handshake_required_before_input_and_new_handshake_revokes_it(self):
        self.board.enable(True)
        self.feed("EV DOWN", "EV TOUCH", "EV STOP")
        self.assertFalse(self.events)
        self.connect_board()
        self.assertEqual(self.sent, ["MODE FULL"])
        self.feed("EV DOWN", f"PCM 0 {ENCODED}", "READY 1")
        self.assertEqual(self.events[-1], ("cancel", None))
        self.assertFalse(self.board.enabled)
        self.assertFalse(self.board.pcm)
        self.feed("MODE FULL", "EV DOWN", "EV UP")
        self.assertNotIn("audio", dict(self.events))
        self.assertFalse(self.board.enabled)

    def test_reject_mismatched_handshake(self):
        with self.assertRaises(ValueError):
            self.feed("MODE FULL")
        self.feed("READY 1")
        with self.assertRaises(ValueError):
            self.feed("MODE BARE")
        self.assertFalse(self.board.connected)

    def test_bare_board_only_controls_computer_microphone(self):
        self.board = core.Protocol(self.sent.append, lambda k, v: self.events.append((k, v)),
                                   bare=True, external=True)
        self.feed("READY 1", "MODE BARE")
        self.board.enable(True)
        self.feed("EV DOWN", "EV DOWN", "EV TOUCH", f"PCM 0 {ENCODED}", "EV UP", "EV UP")
        self.assertEqual(self.events, [("start", False), ("release", None)])
        self.assertNotIn("MIC ON", self.sent)

    def test_external_pcm_requires_exact_sequence_and_single_release(self):
        self.connect_board()
        self.feed("EV DOWN", f"PCM 0 {ENCODED}", f"PCM 1 {ENCODED}", "END 2", "EV UP", "EV UP")
        self.assertEqual(self.sent, ["MODE FULL", "MIC ON", "MIC OFF"])
        self.assertEqual([x for x in self.events if x[0] != "level"],
                         [("start", True), ("audio", FRAME * 2)])
        levels = [x for k, x in self.events if k == "level"]
        self.assertEqual(len(levels), 2)
        self.assertTrue(all(0 < level <= 1 for level in levels))
        self.assertFalse(self.board.pcm)

    def test_corruption_gap_repeated_frame_or_missing_end_cancels(self):
        self.connect_board()
        first = f"PCM 0 {ENCODED}"
        second = f"PCM 1 {ENCODED}"
        for lines in (
            [second], [first, first], [first, f"PCM 2 {ENCODED}"],
            [first, "PCM 1 " + "!" * 856], [first, "PCM 1 " + "A" * 856],
            [first, "END 1"], [first, second], [first, second, "END 1"],
            [first, second, "END 2", "END 2"], [first, second, "END 2", first],
        ):
            with self.subTest(size=len(lines)):
                self.events.clear()
                self.feed("EV DOWN", *lines, "EV UP")
                self.assertIn(("cancel", None), self.events)
                self.assertNotIn("audio", dict(self.events))
                self.assertFalse(self.board.pcm)

    def test_input_timeout_and_disconnect(self):
        self.connect_board()
        self.feed("EV DOWN", f"PCM 0 {ENCODED}")
        self.board.tick(self.now + .66)
        self.assertIn(("cancel", None), self.events)
        self.assertFalse(self.board.pcm)
        self.feed("PONG")
        with self.assertRaises(TimeoutError):
            self.board.tick(self.now + 2.1)

    def test_late_release_and_blocked_controls_cannot_submit(self):
        self.connect_board()
        self.feed("EV DOWN", f"PCM 0 {ENCODED}", f"PCM 1 {ENCODED}", "END 2")
        self.now += .45
        self.feed("EV UP")
        self.assertEqual(self.events[-1], ("cancel", None))
        self.feed("EV DOWN", f"PCM 0 {ENCODED}")
        self.board.blocked = True
        self.feed("EV UP", "EV DOWN", "EV TOUCH", "EV TURN 1", "EV APPROVE")
        self.assertEqual(self.events[-1], ("cancel", None))
        self.assertNotIn("audio", dict(self.events))
        self.feed("EV STOP")
        self.assertEqual(self.events[-1], ("stop", None))

    def test_test_mode_never_dispatches_and_rotation_is_rate_limited(self):
        self.connect_board()
        self.board.turn = "音量"
        self.board.enable(False)
        self.feed("EV TOUCH", "EV TURN 1", "EV DOWN", f"PCM 0 {ENCODED}", "EV UP")
        self.assertFalse(self.events)
        self.board.enable(True)
        self.feed("EV TOUCH", "EV TURN -1", "EV TURN -1", "EV TURN 1")
        self.assertEqual(self.events, [("touch", None), ("turn", ("音量", -1)), ("turn", ("音量", 1))])


class CoreTests(unittest.TestCase):
    def test_unknown_port_never_opens_a_device(self):
        board = core.Core(Mock())
        serial = Mock()
        with (patch.object(core, "ports", return_value=[]),
              patch.dict("sys.modules", {"serial": serial}), self.assertRaises(ValueError)):
            board.connect("COM3")
        serial.Serial.assert_not_called()
        self.assertIsNone(board.session)

    def test_serial_loop_invalid_input_disconnects_once(self):
        dispatch = Mock()
        board = core.Core(dispatch)
        for payload in (b"\xff", b"x" * 1025):
            dispatch.reset_mock()
            device = Mock(in_waiting=len(payload))
            device.read.side_effect = [payload, OSError()]
            board.session = core.Protocol(Mock(), Mock())
            board._loop(board.session, device, 42, queue.SimpleQueue())
            self.assertIsNone(board.session)
            device.close.assert_called_once()
            dispatch.assert_called_once_with(42, "disconnect", None)

    def test_replaced_session_cannot_disconnect_successor(self):
        dispatch = Mock()
        board = core.Core(dispatch)
        old = core.Protocol(Mock(), Mock())
        board.session = old
        fresh = core.Protocol(Mock(), Mock())
        device = Mock(in_waiting=1)

        def replace(_count):
            board.session = fresh
            return b""

        device.read.side_effect = replace
        board._loop(old, device, 1, queue.SimpleQueue())
        device.close.assert_called_once()
        self.assertIs(board.session, fresh)
        dispatch.assert_not_called()
        for state in ("ASK", "LOCK", "BUSY"):
            board.indicator(state)
            self.assertTrue(fresh.blocked)
        board.indicator("IDLE")
        self.assertFalse(fresh.blocked)
