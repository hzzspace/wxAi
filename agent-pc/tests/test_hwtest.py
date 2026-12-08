import sys
import unittest

from agent.discover import _local_broadcasts, pick
from agent.hwtest import _mouse_points, cursor_pos


class TestDiscover(unittest.TestCase):
    def test_broadcasts_include_global(self):
        targets = _local_broadcasts()
        self.assertIn("255.255.255.255", targets)
        self.assertTrue(all(t.count(".") == 3 for t in targets))

    def test_pick_by_serial(self):
        devs = [
            {"serial": "WXAI-AAAAAA", "ip": "192.168.1.10", "port": 3232},
            {"serial": "WXAI-BBBBBB", "ip": "192.168.1.11", "port": 3232},
        ]
        self.assertEqual(pick(devs)["ip"], "192.168.1.10")
        self.assertEqual(pick(devs, "WXAI-BBBBBB")["ip"], "192.168.1.11")
        self.assertIsNone(pick(devs, "WXAI-CCCCCC"))
        self.assertIsNone(pick([]))


class TestHwTestGeometry(unittest.TestCase):
    def test_points_inside_virtual_screen(self):
        vx, vy, vw, vh = -1920, 0, 3840, 1080
        for x, y in _mouse_points(vx, vy, vw, vh):
            self.assertGreaterEqual(x, vx)
            self.assertLessEqual(x, vx + vw)
            self.assertGreaterEqual(y, vy)
            self.assertLessEqual(y, vy + vh)

    @unittest.skipUnless(sys.platform == "win32", "仅 Windows")
    def test_cursor_readable(self):
        x, y = cursor_pos()
        self.assertIsInstance(x, int)
        self.assertIsInstance(y, int)


if __name__ == "__main__":
    unittest.main()
