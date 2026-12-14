"""验证 0.5.2 服务端：hello 自动 H.264、自动码率、重复连接拒绝。"""

from __future__ import annotations

import asyncio
import json
import struct
import time

import httpx
import websockets

DEV = "tune2"
JPEG = bytes.fromhex(
    "ffd8ffe000104a46494600010100000100010000ffdb004300"
    + "08" * 63
    + "ffc0000b080001000101011100ffc40014000100000000000000000000000000000009"
    "ffda0008010100003f00d2cf20ffd9"
)


async def first(dev: str):
    return await websockets.connect(
        f"ws://127.0.0.1:8000/ws/ios/frame?token=wxai-local&device={dev}",
        max_size=2**23,
    )


async def main() -> None:
    a = await first(DEV)
    print("config0", await asyncio.wait_for(a.recv(), 5))
    await a.send(json.dumps({"type": "hello", "h264": True, "version": "0.5.2 (7)"}))
    for _ in range(3):
        msg = await asyncio.wait_for(a.recv(), 5)
        print("config1", msg)
        if isinstance(msg, str) and '"codec": "h264"' in msg:
            break
    # 发一帧，证明连接活跃
    await a.send(b"WXF1" + struct.pack("<IQII", 1, int(time.time() * 1000), 1, 1) + JPEG)
    print("ack", await asyncio.wait_for(a.recv(), 5))

    b = await first(DEV)
    try:
        cfg = await asyncio.wait_for(b.recv(), 3)
        print("second got", cfg)
    except Exception as exc:
        print("second rejected", type(exc).__name__, exc)
    try:
        await b.send(b"WXF1" + struct.pack("<IQII", 2, int(time.time() * 1000), 1, 1) + JPEG)
        await asyncio.sleep(0.3)
    except Exception as exc:
        print("second send failed", type(exc).__name__)
    await b.close()
    await a.close()

    async with httpx.AsyncClient() as c:
        d = (await c.get(f"http://127.0.0.1:8000/api/v1/ios/{DEV}/status")).json()["data"]
        print("applied", d.get("applied"))
        print("caps", d.get("capsH264"), d.get("extVersion"))
        print("videoAgeMs", d.get("videoAgeMs"), "queueDelayMs", d.get("queueDelayMs"))


asyncio.run(main())
