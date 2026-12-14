"""局域网自动发现：iPhone 发 UDP 广播，PC 回自己的局域网 IP / 端口。

只依赖标准库；广播内容固定前缀，避免误回应其它 UDP 包。
"""

from __future__ import annotations

import asyncio
import json
import os
import socket


def _local_ip(peer: tuple[str, int]) -> str:
    """拿到「和这个 peer 通信时本机使用的 IP」，多网卡时也不会选错。"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((peer[0], 9))
        return s.getsockname()[0]
    except OSError:
        try:
            return socket.gethostbyname(socket.gethostname())
        except OSError:
            return "127.0.0.1"
    finally:
        s.close()


class _DiscoveryProtocol(asyncio.DatagramProtocol):
    def __init__(self, api_port: int, device: str) -> None:
        self.api_port = api_port
        self.device = device
        self.transport: asyncio.DatagramTransport | None = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = transport  # type: ignore[assignment]

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        if self.transport is None:
            return
        text = data[:64].decode("utf-8", "ignore").strip().upper()
        if "WXAI" not in text:
            return
        payload = {
            "wxai": 1,
            "host": _local_ip(addr),
            "port": self.api_port,
            "device": self.device,
            "name": socket.gethostname(),
        }
        try:
            self.transport.sendto(json.dumps(payload).encode("utf-8"), addr)
        except OSError:
            pass


async def start(api_port: int) -> asyncio.DatagramTransport | None:
    port = int(os.environ.get("WXAI_DISCOVERY_PORT", "47823"))
    loop = asyncio.get_running_loop()
    try:
        transport, _ = await loop.create_datagram_endpoint(
            lambda: _DiscoveryProtocol(api_port, os.environ.get("WXAI_HDMI_DEVICE", "iphone12")),
            local_addr=("0.0.0.0", port),
        )
        print(f"[discovery] UDP {port} 已监听（iPhone 自动发现）", flush=True)
        return transport  # type: ignore[return-value]
    except OSError as exc:
        print(f"[discovery] UDP {port} 启动失败：{exc}", flush=True)
        return None
