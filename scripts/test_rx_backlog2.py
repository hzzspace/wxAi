from __future__ import annotations

import asyncio
import json
import struct
import time

import httpx
import websockets

DEV = "rxprobe2"
JPEG = bytes.fromhex(
    "ffd8ffe000104a46494600010100000100010000ffdb004300"
    + "08" * 63
    + "ffc0000b080001000101011100ffc40014000100000000000000000000000000000009"
    "ffda0008010100003f00d2cf20ffd9"
)


async def main() -> None:
    pings: list[float] = []

    async def ping_loop(client: httpx.AsyncClient) -> None:
        while True:
            t = time.time()
            try:
                await client.get("http://127.0.0.1:8000/api/v1/health", timeout=5)
                pings.append((time.time() - t) * 1000)
            except Exception:
                pings.append(9999)
            await asyncio.sleep(0.1)

    async with httpx.AsyncClient() as c:
        pt = asyncio.create_task(ping_loop(c))
        uri = f"ws://127.0.0.1:8000/ws/ios/frame?token=wxai-local&device={DEV}"
        async with websockets.connect(uri, max_size=2**23) as ws:
            await asyncio.wait_for(ws.recv(), timeout=5)
            await ws.send(json.dumps({"type": "hello", "h264": True, "version": "probe"}))
            t0 = time.time()
            for seq in range(1, 41):
                ts = int(time.time() * 1000)
                packet = b"WXF1" + struct.pack("<IQII", seq, ts, 1, 1) + JPEG
                await ws.send(packet)
                await asyncio.sleep(0.1)
            send_done = time.time() - t0
            await asyncio.sleep(0.2)
            d = (await c.get(f"http://127.0.0.1:8000/api/v1/ios/{DEV}/status")).json().get("data") or {}
            now = time.time() * 1000
            print("send_loop_s", round(send_done, 2),
                  "seq", d.get("seq"),
                  "transit_ms", round(now - (d.get("ts") or now)),
                  "received_age_ms", round((time.time() - (d.get("receivedAt") or 0)) * 1000))
        pt.cancel()
        print("health_rtt_ms max", round(max(pings)), "avg", round(sum(pings) / len(pings)), "n", len(pings))


asyncio.run(main())
