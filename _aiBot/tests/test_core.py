"""纯逻辑自检：python tests/test_core.py（不需要硬件/画面）。"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from aibot.calib import Anchor, Calib  # noqa: E402
from aibot.config import ConfigStore, GroupStore, _deep_merge, DEFAULTS  # noqa: E402
from aibot.queue import TaskQueue  # noqa: E402
from aibot.vision import (  # noqa: E402
    ChatLine,
    OcrItem,
    Rect,
    attach_sender_labels,
    merge_bubbles,
    rebuild_lines,
    strip_noise,
)


def test_calib():
    tmp = Path(tempfile.mkdtemp()) / "calib.json"
    c = Calib(tmp)
    c.anchors = [
        Anchor("auto_tr", 400, 40, 0, 0),
        Anchor("auto_tl", 40, 40, -320, 0),
        Anchor("auto_bl", 40, 900, -320, 520),
        Anchor("auto_br", 400, 900, 300, 520),
    ]
    c.width, c.height = 440, 955
    c.save()
    c2 = Calib.load(tmp)
    assert c2.ready() and len(c2.anchors) == 4
    assert c2.counts_for(40, 40) == (-320, 0)
    mid = c2.counts_for(220, 470)
    assert mid is not None and -320 < mid[0] < 300 and 0 < mid[1] < 520
    # 边缘外推（屏幕最右/最下不会塌成端点）
    far = c2.counts_for(1000, 2000)
    assert far is not None and far[0] > 300 and far[1] > 520


def test_queue_dedupe():
    q = TaskQueue(ttl_sec=300)
    t1 = q.enqueue("固件群", "张三", "[有人@我] 张三: @胡了 测试", "@胡了", dedupe_key="k1")
    t2 = q.enqueue("固件群", "张三", "[有人@我] 张三: @胡了 测试", "@胡了", dedupe_key="k1")
    assert t1 is not None and t2 is None
    q.step(t1, "开始", "note")
    assert q.next_pending().id == t1.id
    q.set_status(t1, "running")
    assert q.running().id == t1.id
    q.set_status(t1, "done", reply="12:00 收到")
    assert q.stats()["done"] == 1
    t3 = q.enqueue("固件群", "李四", "hi", "", source="manual", dedupe_key="manual|1")
    assert t3 is not None and q.next_pending().id == t3.id


def test_config():
    tmp = Path(tempfile.mkdtemp())
    cs = ConfigStore(tmp)
    assert cs.get()["port"] == 8118
    cs.update({"universal_triggers": "@胡了，@客服", "ack_template": "{time} 收到"})
    c = cs.get()
    assert c["universal_triggers"] == ["@胡了", "@客服"]
    assert c["port"] == 8118
    gs = GroupStore(tmp / "data" / "groups.json")
    saved = gs.save([{"name": "固件群", "enabled": True, "triggers": [], "requireAt": True, "replyStyle": "quote"}])
    assert saved["groups"][0]["name"] == "固件群"
    assert gs.resolve("固件群 (3)")["name"] == "固件群"
    m = _deep_merge(DEFAULTS, {"timing": {"after_tap_ms": 500}})
    assert m["timing"]["after_tap_ms"] == 500 and m["timing"]["after_send_ms"] == 700


def test_vision_lines():
    # 两行同一个左侧气泡 + 上方发送人昵称 + 居中时间
    items = [
        OcrItem("10:21", Rect(200, 100, 40, 14), 0.99),
        OcrItem("张三", Rect(30, 150, 30, 14), 0.99),
        OcrItem("@胡了 你好", Rect(30, 172, 120, 18), 0.98),
        OcrItem("我是补充", Rect(30, 194, 90, 18), 0.98),
        OcrItem("12:34 收到", Rect(260, 300, 100, 18), 0.99),
    ]
    lines = rebuild_lines(items, 440, 955, self_ratio=0.56)
    lines = strip_noise(lines)
    lines = attach_sender_labels(lines)
    lines = merge_bubbles(lines)
    other = [l for l in lines if not l.is_self]
    own = [l for l in lines if l.is_self]
    assert len(other) == 1 and other[0].sender == "张三" and "我是补充" in other[0].text
    assert len(own) == 1 and own[0].text == "12:34 收到"


if __name__ == "__main__":
    test_calib()
    test_queue_dedupe()
    test_config()
    test_vision_lines()
    print("ALL TESTS PASSED")
