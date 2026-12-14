"""快速切换画面参数并观察端到端延迟。"""

from __future__ import annotations

import json
import sys
import time

import httpx

BASE = "http://127.0.0.1:8000/api/v1"
DEV = "iphone12"
body = json.loads(sys.argv[1]) if len(sys.argv) > 1 else {}
wait = float(sys.argv[2]) if len(sys.argv) > 2 else 6.0

with httpx.Client(timeout=10) as c:
    print("apply", body, c.post(f"{BASE}/ios/{DEV}/config", json=body).json())
    t0 = time.time()
    while time.time() - t0 < wait:
        d = c.get(f"{BASE}/ios/{DEV}/status").json().get("data") or {}
        now = time.time() * 1000
        ts = d.get("ts")
        print(
            round(time.time() - t0, 1),
            "seq", d.get("seq"),
            "size", f"{d.get('width')}x{d.get('height')}",
            "KB", round((d.get("jpegBytes") or 0) / 1024, 1),
            "transit_ms", round(now - ts) if ts else None,
            "decode", bool(d.get("decode")),
        )
        time.sleep(1.0)
