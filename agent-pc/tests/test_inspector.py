import unittest

from agent.inspector import Flags, Inspector, Timing


class FakeQueue:
    def __init__(self, items, timing=None, flags=None):
        self.items = items
        self.timing = timing or Timing(enter_group_ms=0, wait_chat_ms=0, open_input_ms=0,
                                       type_reply_ms=0, submit_ms=0, back_to_list_ms=0)
        self.flags = flags or Flags()
        self.steps = []

    def next_pending(self):
        return next((i for i in self.items if i["status"] == "pending"), None)

    def config(self):
        return self.timing, self.flags

    def set_status(self, qid, status, *, error="", reply=""):
        item = next(i for i in self.items if i["id"] == qid)
        item["status"] = status
        if error:
            item["error"] = error
        if reply:
            item["reply"] = reply

    def add_step(self, qid, name, note="", wait_ms=0):
        self.steps.append((qid, name, note, wait_ms))

    def bump(self, flag):
        pass


class FakeController:
    def __init__(self, fail_commit=False):
        self.actions = []
        self.fail_commit = fail_commit

    def ensure_group(self, title, max_swipe):
        self.actions.append(("ensure", title, max_swipe))
        return True

    def open_input(self):
        self.actions.append(("open_input",))

    def commit(self, reply):
        if self.fail_commit:
            raise RuntimeError("send failed")
        self.actions.append(("commit", reply))

    def back_to_list(self):
        self.actions.append(("back",))


def make_item(**kw):
    base = {
        "id": "q1", "groupTitle": "固件群", "sender": "小明", "text": "@胡了 1 提交了吗",
        "status": "pending", "reply": "",
    }
    base.update(kw)
    return base


class TimingTests(unittest.TestCase):
    def test_from_dict(self):
        t = Timing.from_dict({"enterGroupMs": 100, "maxSwipe": 3, "unknown": 9})
        self.assertEqual(t.enter_group_ms, 100)
        self.assertEqual(t.max_swipe, 3)

    def test_defaults(self):
        t = Timing.from_dict({})
        self.assertEqual(t.max_swipe, 6)


class FlagsTests(unittest.TestCase):
    def test_from_list(self):
        f = Flags.from_list([
            {"name": "reverseAtSender", "enabled": False},
            {"name": "backToList", "enabled": False},
        ])
        self.assertFalse(f.reverse_at_sender)
        self.assertFalse(f.back_to_list)
        self.assertTrue(f.auto_scroll_find)


class InspectorTests(unittest.TestCase):
    def test_process_done_with_reverse_at(self):
        q = FakeQueue([make_item()])
        ctrl = FakeController()
        insp = Inspector(queue=q, controller=ctrl, reply_fn=lambda i: "已提交", sleep=lambda s: None)
        self.assertTrue(insp.process_one())
        self.assertEqual(q.items[0]["status"], "done")
        self.assertTrue(q.items[0]["reply"].startswith("@小明"))
        self.assertIn(("ensure", "固件群", 6), ctrl.actions)
        self.assertTrue(any(a[0] == "commit" for a in ctrl.actions))
        self.assertIn(("back",), ctrl.actions)
        self.assertEqual(insp.stats["done"], 1)

    def test_skip_when_no_reply(self):
        q = FakeQueue([make_item()])
        insp = Inspector(queue=q, controller=FakeController(), reply_fn=lambda i: "", sleep=lambda s: None)
        self.assertTrue(insp.process_one())
        self.assertEqual(q.items[0]["status"], "skipped")

    def test_failed_on_commit_error(self):
        q = FakeQueue([make_item()])
        insp = Inspector(queue=q, controller=FakeController(fail_commit=True),
                         reply_fn=lambda i: "ok", sleep=lambda s: None)
        self.assertTrue(insp.process_one())
        self.assertEqual(q.items[0]["status"], "failed")
        self.assertIn("send failed", q.items[0]["error"])

    def test_no_pending_returns_false(self):
        q = FakeQueue([make_item(status="done")])
        insp = Inspector(queue=q, controller=FakeController(), reply_fn=lambda i: "x", sleep=lambda s: None)
        self.assertFalse(insp.process_one())

    def test_prefilled_reply_used(self):
        q = FakeQueue([make_item(reply="固定回复")])
        insp = Inspector(queue=q, controller=FakeController(), reply_fn=lambda i: "AI回复", sleep=lambda s: None)
        insp.process_one()
        self.assertIn("固定回复", q.items[0]["reply"])


if __name__ == "__main__":
    unittest.main()
