"""实机测试：home 后移动固定计数，读取红色指针像素，推导映射。"""

from __future__ import annotations

import json
import time
import urllib.request

from agent.config import AgentConfig
from agent.serial_link import SerialLink


def cursor() -> dict | None:
    req = urllib.request.Request(
        "http://127.0.0.1:8000/api/v1/ios/iphone12/cursor", data=b"{}", method="POST"
    )
    with urllib.request.urlopen(req, timeout=5) as resp:
        return json.loads(resp.read().decode("utf-8")).get("data")


def detect(link: SerialLink, label: str) -> dict | None:
    for i in range(8):
        time.sleep(0.12)
        d = cursor()
        if d:
            print(label, d)
            return d
        # 指针隐藏时轻抖一下，让 iOS 重新显示
        try:
            link.move_rel(1, 0)
            link.move_rel(-1, 0)
        except Exception:
            pass
    print(label, "not detected")
    return None


def main() -> None:
    cfg = AgentConfig.load("config.json")
    link = SerialLink(cfg, dry_run=False)
    assert link.connect(), "serial connect failed"
    try:
        print("status", link.status())
        link.home()
        p0 = detect(link, "p0")
        link.move_slow(-180, 260, step=64, delay_ms=4)
        p1 = detect(link, "p1")
        link.move_slow(-180, 420, step=64, delay_ms=4)
        p2 = detect(link, "p2")
        print("counts p1=-180,260 p2=-360,680")
        print("delta px p0->p1", (p1["x"] - p0["x"], p1["y"] - p0["y"]) if p0 and p1 else None)
        print("delta px p1->p2", (p2["x"] - p1["x"], p2["y"] - p1["y"]) if p1 and p2 else None)
        link.home()
    finally:
        link.close()


if __name__ == "__main__":
    main()
