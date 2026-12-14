"""给服务端灌入已知时间戳的帧，测「服务端接收 → 状态可见」是否有积压。"""

from __future__ import annotations

import asyncio
import json
import struct
import time

import httpx
import websockets

DEV = "rxprobe"
JPEG = bytes.fromhex(
    "ffd8ffe000104a46494600010100000100010000ffdb004300"
    + "08" * 63
    + "ffc0000b080001000101011100ffc40014000100000000000000000000000000000009"
    "ffda0008010100003f00d2cf20ffd9"
)


async def main() -> None:
    uri = f"ws://127.0.0.1:8000/ws/ios/frame?token=wxai-local&device={DEV}"
    async with websockets.connect(uri, max_size=2**23) as ws:
        await asyncio.wait_for(ws.recv(), timeout=5)  # config
        await ws.send(json.dumps({"type": "hello", "h264": True, "version": "probe"}))
        for seq in range(1, 31):
            ts = int(time.time() * 1000)
            packet = b"WXF1" + struct.pack("<IQII", seq, ts, 1, 1) + JPEG
            await ws.send(packet)
            await asyncio.sleep(0.1)
        await asyncio.sleep(0.2)

    async with httpx.AsyncClient() as c:
        d = (await c.get(f"http://127.0.0.1:8000/api/v1/ios/{DEV}/status")).json().get("data") or {}
        now = time.time() * 1000
        print("seq", d.get("seq"), "transit_ms", round(now - (d.get("ts") or now)))
        print("adaptive", d.get("adaptive"))


asyncio.run(main())
