import random
import unittest

from agent.capture import Frame, ahash, frame_changed, hamming
from agent.vision import (
    Anchor,
    MockMatcher,
    NormRect,
    bezier_points,
    clamp_point,
    locate,
    normalize_point,
)


class TestNormRect(unittest.TestCase):
    def test_pixels(self):
        r = NormRect(0.5, 0.25, 0.25, 0.5)
        px = r.to_pixels(1000, 800)
        self.assertEqual((px.x, px.y, px.w, px.h), (500, 200, 250, 400))
        self.assertEqual(r.center(1000, 800), (625, 400))

    def test_clamp(self):
        r = NormRect(0.9, 0.9, 0.5, 0.5).clamp()
        self.assertAlmostEqual(r.x + r.w, 1.0)
        self.assertAlmostEqual(r.y + r.h, 1.0)


class TestMatcher(unittest.TestCase):
    def test_mock_threshold(self):
        f = Frame(1000, 800, b"", 0)
        mm = MockMatcher({"send_btn": (0.9, 0.9, 0.8), "bad": (0.5, 0.1, 0.1)})
        m = locate(mm, f, Anchor("send_btn", threshold=0.85), (100, 50))
        self.assertIsNotNone(m)
        self.assertEqual(m.point, (1000, 690))  # 900+100, 640+50

        self.assertIsNone(locate(mm, f, Anchor("bad", threshold=0.85)))
        self.assertIsNone(locate(mm, f, Anchor("missing", threshold=0.85)))


class TestBezier(unittest.TestCase):
    def test_endpoints(self):
        pts = bezier_points((10, 10), (200, 120), steps=20, jitter=0, rng=random.Random(1))
        self.assertEqual(pts[-1], (200, 120))
        self.assertEqual(len(pts), 20)
        self.assertTrue(all(0 <= x <= 200 for x, _ in pts))

    def test_point_helpers(self):
        f = Frame(1920, 1080, b"", 0)
        nx, ny = normalize_point(960, 540, f)
        self.assertAlmostEqual(nx, 0.5)
        self.assertAlmostEqual(ny, 0.5)
        self.assertEqual(clamp_point(-5, 2000, f), (2, 1077))


class TestHash(unittest.TestCase):
    def _pattern(self, shift: int = 0):
        buf = bytearray()
        for i in range(64):
            v = (i * 4 + shift) % 256
            buf += bytes([v, v, v, 255])
        return Frame(8, 8, bytes(buf), 0)

    def test_same(self):
        a = self._pattern()
        self.assertFalse(frame_changed(a, self._pattern()))
        self.assertEqual(hamming(ahash(a), ahash(a)), 0)

    def test_changed(self):
        self.assertTrue(frame_changed(self._pattern(0), self._pattern(120), threshold=2))


if __name__ == "__main__":
    unittest.main()
