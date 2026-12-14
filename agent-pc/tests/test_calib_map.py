"""指针校准映射：4/5 点自动校准后，屏幕边缘也要能外推到。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agent.calib import Anchor, Calib


def auto_calib() -> Calib:
    return Calib(
        path=Path(tempfile.gettempdir()) / "wxai-test-calib.json",
        width=480,
        height=1038,
        anchors=[
            Anchor("auto_tr", 458, 15, 0, 0),
            Anchor("auto_tl", 20, 15, -320, 0),
            Anchor("auto_bl", 20, 900, -320, 520),
            Anchor("auto_br", 440, 900, 0, 520),
            Anchor("auto_mr", 458, 500, 0, 260),
        ],
    )


class CalibMapTest(unittest.TestCase):
    def test_home_is_zero(self):
        dx, dy = auto_calib().counts_for(458, 15)
        self.assertEqual((dx, dy), (0, 0))

    def test_bottom_input_extrapolates(self):
        dx, dy = auto_calib().counts_for(30, 970)
        self.assertLess(dx, -300)   # 左上返回箭头要往左
        self.assertGreater(dy, 520)  # 底部输入框要比最低锚点更往下

    def test_mid_screen_monotonic(self):
        c = auto_calib()
        left = c.counts_for(100, 500)
        mid = c.counts_for(240, 500)
        right = c.counts_for(440, 500)
        self.assertIsNotNone(left)
        self.assertIsNotNone(mid)
        self.assertIsNotNone(right)
        assert left and mid and right
        self.assertLess(left[0], mid[0])
        self.assertLess(mid[0], right[0])


if __name__ == "__main__":
    unittest.main()
