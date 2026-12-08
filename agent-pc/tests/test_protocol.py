import unittest

from agent.protocol import (
    TYPE_ACK,
    TYPE_CMD,
    FrameParser,
    crc16_ccitt,
    encode_command,
    encode_frame,
)


class TestCrc(unittest.TestCase):
    def test_known_value(self):
        # CRC16-CCITT-FALSE("123456789") = 0x29B1
        self.assertEqual(crc16_ccitt(b"123456789"), 0x29B1)


class TestFrame(unittest.TestCase):
    def test_roundtrip(self):
        raw = encode_command({"cmd": "ping"}, 7)
        parser = FrameParser()
        frames = list(parser.feed(raw))
        self.assertEqual(len(frames), 1)
        f = frames[0]
        self.assertEqual(f.ftype, TYPE_CMD)
        self.assertEqual(f.seq, 7)
        self.assertEqual(f.json(), {"cmd": "ping"})
        self.assertEqual(parser.dropped, 0)

    def test_partial_feed(self):
        raw = encode_command({"cmd": "move", "x": 812, "y": 733}, 12)
        parser = FrameParser()
        self.assertEqual(list(parser.feed(raw[:3])), [])
        self.assertEqual(list(parser.feed(raw[3:9])), [])
        frames = list(parser.feed(raw[9:]))
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0].json()["y"], 733)

    def test_multiple_frames(self):
        blob = encode_frame(TYPE_ACK, 1, b'{"ok":true}') + encode_frame(TYPE_ACK, 2, b'{"ok":true}')
        frames = list(FrameParser().feed(blob))
        self.assertEqual([f.seq for f in frames], [1, 2])

    def test_bad_crc_dropped(self):
        raw = bytearray(encode_command({"cmd": "ping"}, 1))
        raw[-1] ^= 0xFF
        parser = FrameParser()
        frames = list(parser.feed(bytes(raw)))
        self.assertEqual(frames, [])
        self.assertGreater(parser.dropped, 0)

    def test_resync_after_garbage(self):
        raw = b"\x00\x11garbage" + encode_command({"cmd": "ping"}, 3)
        frames = list(FrameParser().feed(raw))
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0].seq, 3)

    def test_unicode_payload(self):
        msg = {"cmd": "status", "note": "退款已发送"}
        f = list(FrameParser().feed(encode_command(msg, 9)))[0]
        self.assertEqual(f.json()["note"], "退款已发送")

    def test_reject_oversized(self):
        with self.assertRaises(ValueError):
            encode_frame(TYPE_CMD, 1, b"x" * 5000)


if __name__ == "__main__":
    unittest.main()
