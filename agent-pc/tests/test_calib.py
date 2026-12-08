import tempfile
import unittest
from pathlib import Path

from agent.calib import Anchor, Calib


class CalibTest(unittest.TestCase):
    def make(self) -> Calib:
        return Calib(
            path=Path(tempfile.gettempdir()) / "wxai_calib_test.json",
            width=640,
            height=1384,
            anchors=[
                Anchor("chatBack", 40, 100, 35, 95),
                Anchor("chatInput", 320, 1180, 300, 1150),
                Anchor("mentionSearch", 300, 760, 280, 740),
            ],
        )

    def test_interpolate_between_anchors(self):
        c = self.make()
        self.assertEqual(c.counts_for(320, 1180), (300, 1150))
        dx, dy = c.counts_for(200, 640)
        self.assertTrue(0 < dx < 300)
        self.assertTrue(95 < dy < 740)

    def test_extrapolate_outside(self):
        c = self.make()
        dx, dy = c.counts_for(0, 0)
        self.assertLess(dx, 40)
        self.assertLess(dy, 95)

    def test_empty_returns_none(self):
        self.assertIsNone(Calib(path=Path("nope.json")).counts_for(1, 2))


if __name__ == "__main__":
    unittest.main()
