import json
import tempfile
import unittest
from pathlib import Path

from agent.groups import GroupSpec, QuickReply, Registry, normalize_name, parse_title


class TestParseTitle(unittest.TestCase):
    def test_half_width(self):
        self.assertEqual(parse_title("固件群 (3)"), ("固件群", 3))

    def test_full_width(self):
        self.assertEqual(parse_title("固件群（12）"), ("固件群", 12))

    def test_no_members(self):
        self.assertEqual(parse_title("固件群"), ("固件群", None))

    def test_normalize(self):
        self.assertEqual(normalize_name(" 固件 群（3） "), "固件群(3)")


class TestRegistry(unittest.TestCase):
    def make(self):
        return Registry(
            account_nickname="胡了",
            groups=[
                GroupSpec(
                    id="g1",
                    name="固件群",
                    aliases=["固件群2"],
                    member_count=3,
                    avatar_hash="1fa9ad8d636b7363",
                    triggers=["@胡了"],
                )
            ],
        )

    def test_exact_name(self):
        r = self.make()
        self.assertIsNotNone(r.resolve_group("固件群 (3)"))

    def test_alias(self):
        r = self.make()
        self.assertIsNotNone(r.resolve_group("固件群2"))

    def test_member_mismatch(self):
        r = self.make()
        self.assertIsNone(r.resolve_group("固件群 (5)"))

    def test_member_unknown_allowed(self):
        r = self.make()
        self.assertIsNotNone(r.resolve_group("固件群"))

    def test_unknown_group_rejected(self):
        r = self.make()
        self.assertIsNone(r.resolve_group("家人"))

    def test_disabled(self):
        r = self.make()
        r.groups[0].enabled = False
        self.assertIsNone(r.resolve_group("固件群"))

    def test_avatar_mismatch(self):
        r = self.make()
        self.assertIsNone(r.resolve_group("固件群 (3)", avatar_hash="0000000000000000"))

    def test_trigger_required(self):
        r = self.make()
        g, why = r.resolve_question("固件群 (3)", "@胡了 怎么更新")
        self.assertIsNotNone(g)
        g2, why2 = r.resolve_question("固件群 (3)", "今天天气不错")
        self.assertIsNone(g2)
        self.assertIn("触发词", why2)

    def test_roundtrip(self):
        r = self.make()
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "groups.json"
            r.save(p)
            raw = json.loads(p.read_text("utf-8"))
            self.assertEqual(raw["account"]["nickname"], "胡了")
            loaded = Registry.load(p)
            self.assertEqual(len(loaded.groups), 1)
            self.assertEqual(loaded.groups[0].avatar_hash, "1fa9ad8d636b7363")

    def test_quick_reply_contains(self):
        g = GroupSpec(
            id="g1",
            name="群",
            quick_replies=[QuickReply(match="版本", reply="当前版本 V1")],
        )
        self.assertIsNotNone(g.match_quick_reply("@胡了 版本多少"))
        self.assertIsNotNone(g.match_quick_reply("@胡了 当前版本多少"))
        self.assertIsNone(g.match_quick_reply("@胡了 价格多少"))

    def test_quick_reply_ignores_fillers(self):
        g = GroupSpec(
            id="g1",
            name="群",
            quick_replies=[
                QuickReply(match="1提交了吗", reply="全都提交了"),
                QuickReply(match="2都提交了吗", reply="全部提交了"),
            ],
        )
        hit = g.match_quick_reply("@胡了1都提交了吗")
        self.assertIsNotNone(hit)
        self.assertEqual(hit.reply, "全都提交了")
        self.assertIsNone(g.match_quick_reply("@胡了3都提交了吗"))

    def test_quick_reply_exact_and_regex(self):
        g = GroupSpec(
            id="g1",
            name="群",
            quick_replies=[
                QuickReply(match="ping", reply="pong", mode="exact"),
                QuickReply(match=r"v\d+", reply="版本号", mode="regex"),
            ],
        )
        self.assertIsNotNone(g.match_quick_reply("ping"))
        self.assertIsNone(g.match_quick_reply("ping 一下"))
        self.assertIsNotNone(g.match_quick_reply("@胡了 看下 v12"))

    def test_quick_reply_roundtrip(self):
        g = GroupSpec(
            id="g1",
            name="群",
            ai_tag=False,
            quick_replies=[QuickReply(match="版本", reply="V1")],
        )
        r = Registry(account_nickname="胡了", groups=[g])
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "groups.json"
            r.save(p)
            raw = json.loads(p.read_text("utf-8"))
            self.assertEqual(raw["groups"][0]["quickReplies"][0]["match"], "版本")
            self.assertFalse(raw["groups"][0]["aiTag"])
            loaded = Registry.load(p)
            self.assertEqual(loaded.groups[0].quick_replies[0].reply, "V1")
            self.assertFalse(loaded.groups[0].ai_tag)


if __name__ == "__main__":
    unittest.main()
