import unittest

from agent.ocr import ChatLine, OcrItem, newest_foreign_line, rebuild_lines
from agent.vision import Rect


def item(text, x, y, w=80, h=18, conf=0.98):
    return OcrItem(text, Rect(x, y, w, h), conf)


class TestRebuild(unittest.TestCase):
    def test_merges_same_line(self):
        items = [item("退款", 600, 100, 40), item("多久到账", 646, 102, 90)]
        lines = rebuild_lines(items, 1000, 700)
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0].text, "退款 多久到账")
        self.assertTrue(lines[0].is_self)  # 右侧，自己发的

    def test_rejects_low_conf(self):
        lines = rebuild_lines([item("噪声", 100, 100, conf=0.4)], 1000, 700, min_conf=0.85)
        self.assertEqual(lines, [])

    def test_newest_foreign(self):
        lines = [
            ChatLine("旧消息", Rect(100, 10, 100, 20), False, 0.9),
            ChatLine("自己的", Rect(700, 40, 100, 20), True, 0.9),
            ChatLine("新消息", Rect(100, 70, 100, 20), False, 0.9),
        ]
        seen = {lines[0].signature}
        got = newest_foreign_line(lines, seen)
        self.assertIsNotNone(got)
        self.assertEqual(got.text, "新消息")

    def test_signature_stable(self):
        a = ChatLine("你好", Rect(0, 0, 10, 10), False)
        b = ChatLine("你好", Rect(50, 50, 90, 20), False)
        self.assertEqual(a.signature, b.signature)


if __name__ == "__main__":
    unittest.main()
