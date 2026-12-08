import unittest

from agent.ocr import ChatLine, OcrItem
from agent.perception import (
    ConversationItem,
    merge_bubbles,
    parse_conversations,
    strip_noise,
    strip_sender_labels,
)
from agent.vision import Rect


class TestConversationParse(unittest.TestCase):
    def test_name_snippet_time(self):
        # 名称 + 时间同一行；片段在下一行
        items = [
            OcrItem("固件群", Rect(64, 10, 60, 18), 0.99),
            OcrItem("19:14", Rect(196, 10, 36, 16), 0.98),
            OcrItem("@胡了测试一下", Rect(64, 34, 110, 16), 0.97),
            OcrItem("老婆", Rect(64, 84, 40, 18), 0.99),
            OcrItem("16:11", Rect(196, 84, 36, 16), 0.98),
            OcrItem("[位置]青山湖公园", Rect(64, 108, 120, 16), 0.97),
        ]
        convs = parse_conversations(items, 242)
        self.assertEqual(len(convs), 2)
        self.assertEqual(convs[0].name, "固件群")
        self.assertEqual(convs[0].snippet, "@胡了测试一下")
        self.assertEqual(convs[0].time, "19:14")
        self.assertEqual(convs[1].name, "老婆")
        self.assertEqual(convs[1].time, "16:11")

    def test_empty(self):
        self.assertEqual(parse_conversations([], 242), [])


class TestBubbleMerge(unittest.TestCase):
    def test_merge_multiline(self):
        lines = [
            ChatLine("第一行", Rect(390, 100, 80, 18), False, 0.99),
            ChatLine("第二行", Rect(392, 120, 80, 18), False, 0.99),
            ChatLine("另一条", Rect(390, 180, 80, 18), False, 0.99),
        ]
        merged = merge_bubbles(lines)
        self.assertEqual(len(merged), 2)
        self.assertIn("第一行\n第二行", merged[0].text)
        self.assertEqual(merged[0].rect.y, 100)

    def test_no_merge_diff_side(self):
        lines = [
            ChatLine("左", Rect(390, 100, 20, 18), False, 0.99),
            ChatLine("右", Rect(700, 118, 20, 18), True, 0.99),
        ]
        self.assertEqual(len(merge_bubbles(lines)), 2)


class TestNoise(unittest.TestCase):
    def test_time_line_removed(self):
        lines = [
            ChatLine("星期三 19:59", Rect(500, 90, 100, 16), False, 0.99),
            ChatLine("正常消息", Rect(390, 120, 100, 18), False, 0.99),
            ChatLine("19:14", Rect(600, 200, 40, 16), True, 0.99),
        ]
        out = strip_noise(lines)
        self.assertEqual([l.text for l in out], ["正常消息"])

    def test_sender_label_removed(self):
        lines = [
            ChatLine("半瓶神仙水", Rect(372, 243, 70, 18), False, 0.99),
            ChatLine("直接回复内容1就行了", Rect(387, 276, 150, 18), False, 0.99),
        ]
        out = strip_sender_labels(lines)
        self.assertEqual([l.text for l in out], ["直接回复内容1就行了"])

    def test_real_short_message_kept_when_no_next(self):
        lines = [ChatLine("好的", Rect(390, 100, 30, 18), False, 0.99)]
        self.assertEqual(len(strip_sender_labels(lines)), 1)


if __name__ == "__main__":
    unittest.main()
