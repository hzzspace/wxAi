"""模拟新版 iPhone 扩展，验证 hello / 自动 H.264 / 帧回执协议。"""

from __future__ import annotations

import asyncio
import json
import struct
import time

import httpx
import websockets

BASE = "http://127.0.0.1:8000/api/v1"
DEV = "prototest"


async def main() -> None:
    uri = f"ws://127.0.0.1:8000/ws/ios/frame?token=wxai-local&device={DEV}"
    async with websockets.connect(uri, max_size=2**23) as ws:
        cfg = await asyncio.wait_for(ws.recv(), timeout=5)
        print("initial config:", cfg)
        await ws.send(json.dumps({"type": "hello", "h264": True, "version": "0.5.0 (5)"}))
        for _ in range(3):
            msg = await asyncio.wait_for(ws.recv(), timeout=5)
            print("after hello:", msg)
            if isinstance(msg, str) and '"type": "config"' in msg and '"h264"' in msg:
                break
        # 发一帧 1x1 JPEG（WXF1）
        jpeg = bytes.fromhex("ffd8ffe000104a46494600010100000100010000ffdb004300" + "08" * 63 + "ffc0000b080001000101011100ffc40014000100000000000000000000000000000009ffda0008010100003f00d2cf20ffd9")
        seq = 1
        ts = int(time.time() * 1000)
        packet = b"WXF1" + struct.pack("<IQII", seq, ts, 1, 1) + jpeg
        await ws.send(packet)
        ack = await asyncio.wait_for(ws.recv(), timeout=5)
        print("ack:", ack)

    async with httpx.AsyncClient() as c:
        for _ in range(6):
            d = (await c.get(f"{BASE}/ios/{DEV}/status")).json().get("data") or {}
            print(
                "status:",
                {
                    "applied": d.get("applied"),
                    "capsH264": d.get("capsH264"),
                    "extVersion": d.get("extVersion"),
                    "jpegBytes": d.get("jpegBytes"),
                    "adaptive": d.get("adaptive"),
                },
            )
            await asyncio.sleep(0.5)


asyncio.run(main())
