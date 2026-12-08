import unittest

from agent.config import AgentConfig
from agent.groups import GroupSpec, QuickReply
from agent.ocr import ChatLine
from agent.pipeline import AI_TAG, Pipeline, TokenBucket
from agent.vision import Rect
from agent.errors import SafetyAbort


class FakeBrain:
    def __init__(self, answer=None):
        self.answer = answer or {
            "decision": "answer",
            "tier": "T1",
            "text": "退款 7 个工作日到账",
            "citations": [{"id": "kb1"}],
        }
        self.calls = 0

    def ask(self, question, conv_id, group="", account="", history=None):
        self.calls += 1
        return dict(self.answer)


class FakeSession:
    def __init__(self, fail=False):
        self.sent = []
        self.fail = fail

    def send_answer(self, answer, group, quote_line=None, style=None):
        if self.fail:
            raise SafetyAbort("boom")
        self.sent.append((group, answer["text"]))
        return {"ok": True}


def cfg(**kw):
    base = dict(dry_run=True, per_minute=100, per_group_seconds=0, trigger_mode="at")
    base.update(kw)
    return AgentConfig(**base)


class TestPipeline(unittest.TestCase):
    def test_answer_sends(self):
        s = FakeSession()
        p = Pipeline(cfg(), s, FakeBrain())
        res = p.handle("退款多久", "Zoho 售后 1 群")
        self.assertTrue(res["ok"])
        self.assertEqual(len(s.sent), 1)
        self.assertEqual(p.stats.answered, 1)

    def test_handoff_not_sent(self):
        s = FakeSession()
        p = Pipeline(cfg(), s, FakeBrain({"decision": "handoff", "tier": "T0", "text": "转人工"}))
        res = p.handle("我要投诉", "群")
        self.assertFalse(res.get("sent"))
        self.assertEqual(s.sent, [])
        self.assertEqual(p.stats.handoff, 1)

    def test_trigger_keyword(self):
        s = FakeSession()
        p = Pipeline(cfg(trigger_mode="at+keyword", trigger_keywords=["退款"]), s, FakeBrain())
        res = p.handle("你好", "群")
        self.assertEqual(res.get("skipped"), "trigger")
        res2 = p.handle("退款多久", "群")
        self.assertTrue(res2["ok"])
        self.assertEqual(len(s.sent), 1)

    def test_rate_limit(self):
        s = FakeSession()
        p = Pipeline(cfg(per_minute=1), s, FakeBrain())
        p.handle("退款多久", "群")
        res = p.handle("退款多久", "群")
        self.assertEqual(res.get("skipped"), "rate-pending")
        self.assertTrue(res.get("ratePending"))
        self.assertEqual(len(s.sent), 1)

    def test_group_interval(self):
        s = FakeSession()
        p = Pipeline(cfg(per_minute=100, per_group_seconds=20), s, FakeBrain())
        p.handle("退款多久", "群A")
        res = p.handle("退款多久", "群A")
        self.assertEqual(res.get("skipped"), "rate-pending")
        self.assertTrue(res.get("ratePending"))
        # 不同群不受单群间隔影响
        res2 = p.handle("退款多久", "群B")
        self.assertTrue(res2["ok"])

    def test_consecutive_aborts_stop(self):
        s = FakeSession(fail=True)
        p = Pipeline(cfg(per_minute=100), s, FakeBrain())
        p.handle("a退款", "群")
        p.handle("b退款", "群")
        with self.assertRaises(SafetyAbort):
            p.handle("c退款", "群")

    def test_token_bucket(self):
        b = TokenBucket(per_minute=2)
        self.assertEqual(b.wait_seconds(), 0)
        b.take()
        b.take()
        self.assertGreater(b.wait_seconds(), 0)

    def test_quick_reply_bypasses_brain(self):
        spec = GroupSpec(
            id="g1",
            name="群",
            ai_tag=True,
            quick_replies=[QuickReply(match="版本", reply="当前版本 V1")],
        )
        s = FakeSession()
        brain = FakeBrain()
        p = Pipeline(cfg(), s, brain)
        line = ChatLine("@胡了 版本多少", Rect(330, 300, 200, 20), False, 0.99)
        res = p.handle_quick(spec.quick_replies[0], spec, line)
        self.assertTrue(res.get("quick"))
        self.assertEqual(brain.calls, 0)
        self.assertEqual(len(s.sent), 1)
        self.assertTrue(s.sent[0][1].startswith("当前版本 V1"))
        self.assertIn(AI_TAG, s.sent[0][1])

    def test_quick_reply_ai_tag_off(self):
        spec = GroupSpec(
            id="g1",
            name="群",
            ai_tag=False,
            quick_replies=[QuickReply(match="版本", reply="V1")],
        )
        s = FakeSession()
        p = Pipeline(cfg(), s, FakeBrain())
        line = ChatLine("@胡了 版本", Rect(330, 300, 200, 20), False, 0.99)
        p.handle_quick(spec.quick_replies[0], spec, line)
        self.assertEqual(s.sent[0][1], "V1")


if __name__ == "__main__":
    unittest.main()
