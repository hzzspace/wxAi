import unittest

from wxai_kb.chunk import Chunk
from wxai_kb.retrieve import HybridRetriever, LexicalReranker, RetrievedChunk
from wxai_kb.store import InMemoryIndex
from wxai_kb.templates import render_template


def chunks():
    return [
        Chunk("a", "退款将在 7 个工作日内原路退回，具体到账时间以银行处理为准。", {"title": "Zoho Desk 退款政策"}),
        Chunk("b", "Zoho Desk Professional 版年付价格为 USD 240 / 用户 / 年。", {"title": "Zoho Desk 价格"}),
        Chunk("c", "进入设置 > 数据管理 > 导入，上传 CSV 文件并映射字段。", {"title": "如何导入客户"}),
    ]


class TestSparse(unittest.TestCase):
    def test_search_and_update(self):
        idx = InMemoryIndex()
        idx.add("a", "退款 7 个工作日")
        idx.add("a", "退款 10 个工作日")
        self.assertEqual(len(idx.docs), 1)
        hits = idx.search("退款", k=5)
        self.assertEqual(hits[0].id, "a")
        self.assertIn("10", hits[0].text)


class TestHybrid(unittest.TestCase):
    def test_finds_refund(self):
        r = HybridRetriever()
        r.add_chunks(chunks())
        hits = r.search("退款几天到账", k=3)
        self.assertTrue(hits)
        self.assertIn("退款", hits[0].text)
        self.assertGreaterEqual(hits[0].score, 0.2)

    def test_min_score_filters(self):
        r = HybridRetriever()
        r.add_chunks(chunks())
        hits = r.search("完全无关的问题 XYZ", k=3, min_score=0.9)
        self.assertEqual(hits, [])

    def test_lexical_reranker_range(self):
        rr = LexicalReranker()
        docs = [RetrievedChunk("a", "退款 7 个工作日"), RetrievedChunk("b", "价格 USD 240")]
        scores = rr.rerank("退款多久", docs)
        self.assertEqual(len(scores), 2)
        self.assertGreater(scores[0], scores[1])
        self.assertTrue(0 <= scores[0] <= 1)


class TestTemplates(unittest.TestCase):
    def test_refund_range(self):
        r = render_template("refund", "退款将在 7-14 个工作日内原路退回")
        self.assertIsNotNone(r)
        self.assertFalse(r.missing)
        self.assertIn("7-14", r.text)

    def test_refund_missing_days(self):
        r = render_template("refund", "退款按原支付渠道退回，请联系客服")
        self.assertIsNotNone(r)
        self.assertIn("days", r.missing)

    def test_price_compact(self):
        r = render_template("price", "Professional 版 USD 240 / 用户 / 年", "Zoho Desk 价格")
        self.assertFalse(r.missing)
        self.assertIn("USD240", r.text)
        self.assertIn("Zoho Desk", r.text)

    def test_sla(self):
        r = render_template("sla", "标准响应时效为 2 小时")
        self.assertFalse(r.missing)
        self.assertIn("2小时", r.text)


if __name__ == "__main__":
    unittest.main()
