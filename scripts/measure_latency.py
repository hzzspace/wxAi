"""测量 iPhone 广播端到端延迟：手机时间戳 -> PC 收到，以及帧率/码率。

用法：python scripts/measure_latency.py [device] [seconds]
"""

from __future__ import annotations

import sys
import time

import httpx

BASE = "http://127.0.0.1:8000/api/v1"
device = sys.argv[1] if len(sys.argv) > 1 else "iphone12"
seconds = float(sys.argv[2]) if len(sys.argv) > 2 else 8.0

with httpx.Client(timeout=5) as c:
    first = None
    samples = []
    t0 = time.time()
    while time.time() - t0 < seconds:
        d = c.get(f"{BASE}/ios/{device}/status").json().get("data") or {}
        now_ms = time.time() * 1000
        ts = d.get("ts")
        transit = (now_ms - ts) if ts else None
        samples.append((d.get("seq"), transit, d.get("jpegBytes"), d.get("height")))
        if first is None:
            first = d
        time.sleep(0.2)
    last = samples[-1]
    seq0 = next((s[0] for s in samples if s[0] is not None), None)
    seq1 = last[0]
    dur = time.time() - t0
    fps = ((seq1 - seq0) / dur) if seq0 is not None and seq1 is not None else None
    transits = [s[1] for s in samples if s[1] is not None]
    final = c.get(f"{BASE}/ios/{device}/status").json().get("data") or {}
    print(
        {
            "device": device,
            "connected": first.get("frameConnected"),
            "size": f"{first.get('width')}x{first.get('height')}",
            "jpegKB": round((first.get("jpegBytes") or 0) / 1024, 1),
            "fps": round(fps, 1) if fps else None,
            "transit_ms_avg": round(sum(transits) / len(transits), 0) if transits else None,
            "transit_ms_min": round(min(transits), 0) if transits else None,
            "transit_ms_max": round(max(transits), 0) if transits else None,
            "age_s": first.get("age"),
            "adaptive": final.get("adaptive"),
            "applied": final.get("applied"),
            "latencyMs": final.get("latencyMs"),
            "queueDelayMs": final.get("queueDelayMs"),
            "decode": final.get("decode"),
            "h264Error": final.get("h264Error"),
        }
    )
