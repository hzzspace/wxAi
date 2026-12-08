import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from wxai_kb.answer import (
    AI_SUFFIX,
    AnswerEngine,
    IntentRouter,
    LLMVerifier,
    RuleVerifier,
    apply_ai_tag,
    product_entities,
)
from wxai_kb.chunk import Chunk
from wxai_kb.llm import StaticGenerator
from wxai_kb.retrieve import HybridRetriever, RetrievedChunk
from wxai_kb.tools import MockZohoTools
from wxai_kb.zoho import build_sample_chunks


def sample_retriever():
    r = HybridRetriever()
    r.add_chunks(build_sample_chunks())
    return r


def flow_retriever():
    r = HybridRetriever()
    r.add_chunks(
        [
            Chunk(
                "flow1",
                "Zoho Flow 是一个集成平台，可以连接不同应用，支持 Webhook 与定时触发。",
                {"title": "Zoho Flow 介绍", "source": "zoho_desk_kb"},
            )
        ]
    )
    return r


def make_engine(**kw):
    defaults = dict(retriever=sample_retriever(), tools=MockZohoTools())
    defaults.update(kw)
    return AnswerEngine(**defaults)


class TestRouter(unittest.TestCase):
    def setUp(self):
        self.router = IntentRouter()

    def test_complaint_first(self):
        self.assertEqual(self.router.route("我要投诉，退款一直不到账").intent.value, "complaint")

    def test_refund(self):
        self.assertEqual(self.router.route("退款多久到账").intent.value, "refund")

    def test_price(self):
        self.assertEqual(self.router.route("Zoho Desk 专业版多少钱").intent.value, "price")

    def test_order_id(self):
        r = self.router.route("订单 ZS-2024-000123 到哪了")
        self.assertEqual(r.intent.value, "order")
        self.assertEqual(r.entity_id, "ZS-2024-000123")

    def test_ticket_id(self):
        r = self.router.route("工单 #10245 进度如何")
        self.assertEqual(r.intent.value, "ticket")
        self.assertEqual(r.entity_id, "10245")

    def test_warranty_serial(self):
        r = self.router.route("SN-2023-8891 还在保修吗")
        self.assertEqual(r.intent.value, "warranty")
        self.assertEqual(r.entity_id, "SN-2023-8891")

    def test_warranty_policy_without_serial(self):
        r = self.router.route("Zoho 产品保修多久")
        self.assertEqual(r.intent.value, "warranty")
        self.assertEqual(r.entity_id, "")


class TestAnswerEngine(unittest.TestCase):
    def test_refund_t1_with_ai_tag(self):
        res = make_engine().answer("退款多久到账")
        self.assertEqual(res.decision, "answer")
        self.assertEqual(res.tier, "T1")
        self.assertIn("7", res.text)
        self.assertIn("工作日", res.text)
        self.assertTrue(res.text.endswith(AI_SUFFIX))
        self.assertTrue(res.citations)
        self.assertGreater(res.evidence_score, 0.2)

    def test_ai_tag_off(self):
        res = make_engine(ai_tag=False).answer("退款多久到账")
        self.assertNotIn(AI_SUFFIX, res.text)

    def test_ai_tag_first_only(self):
        eng = make_engine(ai_tag_style="first")
        first = eng.answer("退款多久到账", conv_id="c1")
        second = eng.answer("退款多久到账", conv_id="c1")
        self.assertIn(AI_SUFFIX, first.text)
        self.assertNotIn(AI_SUFFIX, second.text)
        other = eng.answer("退款多久到账", conv_id="c2")
        self.assertIn(AI_SUFFIX, other.text)

    def test_complaint_handoff(self):
        res = make_engine().answer("我要投诉你们")
        self.assertEqual(res.decision, "handoff")
        self.assertIn("人工", res.text)
        self.assertNotIn(AI_SUFFIX, res.text)

    def test_order_found(self):
        res = make_engine().answer("订单 ZS-2024-000123 到哪了")
        self.assertEqual(res.decision, "answer")
        self.assertEqual(res.tier, "T0")
        self.assertIn("已发货", res.text)
        self.assertIn("SF1234567890", res.text)

    def test_order_missing_id_clarify(self):
        res = make_engine().answer("帮我查下订单")
        self.assertEqual(res.decision, "clarify")
        self.assertIn("订单号", res.text)

    def test_order_not_found_handoff(self):
        res = make_engine().answer("订单 ZS-9999-000999 状态")
        self.assertEqual(res.decision, "handoff")

    def test_stale_kb_blocks_price(self):
        eng = make_engine(kb_synced_at=datetime.now(timezone.utc) - timedelta(hours=3))
        res = eng.answer("Zoho Desk 专业版多少钱")
        self.assertEqual(res.decision, "handoff")
        self.assertIn("kb_stale", res.issues)

    def test_product_mismatch_blocks_mixed_policy(self):
        # 证据只有 Desk，问题问 CRM，不允许把 Desk 政策套过去
        res = make_engine().answer("Zoho CRM 的退款政策是什么")
        self.assertIn(res.decision, {"handoff", "abstain"})
        self.assertNotEqual(res.decision, "answer")

    def test_insufficient_evidence_abstains(self):
        res = make_engine().answer("火星上的天气怎么样")
        self.assertIn(res.decision, {"abstain", "handoff"})
        self.assertNotEqual(res.decision, "answer")

    def test_t2_extractive_grants_howto(self):
        res = make_engine().answer("Zoho CRM 怎么从 Excel 导入客户")
        self.assertEqual(res.decision, "answer")
        self.assertIn(res.tier, {"T1", "T2", "T3"})
        self.assertIn("导入", res.text)

    @patch("wxai_kb.answer.extractive_answer", return_value=("", None))
    def test_t3_grounded_answer_passes(self, _):
        gen = StaticGenerator("Zoho Flow 是一个集成平台，可以连接不同应用。")
        eng = make_engine(retriever=flow_retriever(), generator=gen)
        res = eng.answer("Zoho Flow 是做什么的")
        self.assertEqual(res.decision, "answer")
        self.assertEqual(res.tier, "T3")
        self.assertIn("Zoho Flow", res.text)

    @patch("wxai_kb.answer.extractive_answer", return_value=("", None))
    def test_t3_hallucinated_number_blocked(self, _):
        gen = StaticGenerator("我们使用 99 台服务器和量子加密。")
        eng = make_engine(retriever=flow_retriever(), generator=gen)
        res = eng.answer("Zoho Flow 的架构是什么")
        self.assertEqual(res.decision, "handoff")
        self.assertEqual(gen.calls, 2)  # 首答 + 一次重写

    @patch("wxai_kb.answer.extractive_answer", return_value=("", None))
    def test_cross_vendor_verifier_vetoes(self, _):
        gen = StaticGenerator("Zoho Flow 可以连接不同应用。")
        verifier = LLMVerifier(StaticGenerator('{"ok": false, "score": 0.1, "issues": ["unsupported"]}'))
        eng = make_engine(retriever=flow_retriever(), generator=gen, verifier=verifier)
        res = eng.answer("Zoho Flow 是做什么的")
        self.assertEqual(res.decision, "handoff")

    def test_tool_error_handoff(self):
        class Boom:
            def order_status(self, oid):
                raise RuntimeError("crm down")

            def ticket_status(self, tid):
                raise RuntimeError("crm down")

            def stock(self, sku):
                raise RuntimeError("crm down")

            def warranty(self, sn):
                raise RuntimeError("crm down")

        res = make_engine(tools=Boom()).answer("订单 ZS-2024-000123 到哪了")
        self.assertEqual(res.decision, "handoff")
        self.assertTrue(any("tool_error" in i for i in res.issues))


class TestTagAndEntities(unittest.TestCase):
    def test_tag_idempotent(self):
        t = apply_ai_tag("回答")
        self.assertEqual(apply_ai_tag(t), t)

    def test_tag_disabled(self):
        self.assertEqual(apply_ai_tag("回答", enabled=False), "回答")

    def test_products(self):
        self.assertEqual(product_entities("Zoho Desk 和 Zoho CRM 怎么选"), ["Zoho Desk", "Zoho CRM"])

    def test_rule_verifier_numbers(self):
        v = RuleVerifier().verify("退款多久", "退款需要 99 天", "退款需要 7 天")
        self.assertFalse(v.ok)


if __name__ == "__main__":
    unittest.main()
