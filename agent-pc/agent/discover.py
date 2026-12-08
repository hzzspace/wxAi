"""ESP32-S3 局域网自动发现（UDP 广播）。

固件在 UDP 3233 监听 ``WXAI_DISCOVER``，回一段 JSON：

    {"device":"wxai-esp32s3","ip":"192.168.1.50","port":3232,"serial":"WXAI-A1B2C3"}

为什么需要它：ESP32 走 WiFi + DHCP，IP 会变。写死 IP 在换路由器/重启后
必然失联；让 PC 广播发现，配置里只写 ``esp32_host: "auto"`` 即可。

安全：发现包不含 token，只用于找设备；真正命令仍要 token。
"""

from __future__ import annotations

import json
import logging
import socket
import time

log = logging.getLogger("wxai.discover")

MAGIC = b"WXAI_DISCOVER"


def _local_broadcasts() -> list[str]:
    """返回 255.255.255.255 + 本机 /24 广播地址，覆盖常见办公网。"""
    targets = {"255.255.255.255"}
    try:
        host = socket.gethostbyname(socket.gethostname())
        if host and not host.startswith("127."):
            parts = host.split(".")
            if len(parts) == 4:
                targets.add(".".join(parts[:3] + ["255"]))
    except OSError:
        pass
    return sorted(targets)


def discover(timeout: float = 2.0, port: int = 3233) -> list[dict]:
    """广播发现，返回去重后的设备列表。超时内没回应返回空列表。"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.settimeout(0.25)
    try:
        for target in _local_broadcasts():
            try:
                sock.sendto(MAGIC, (target, port))
            except OSError as exc:
                log.debug("广播到 %s 失败：%s", target, exc)

        deadline = time.time() + timeout
        found: dict[str, dict] = {}
        while time.time() < deadline:
            try:
                data, addr = sock.recvfrom(1024)
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                info = json.loads(data.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            if not isinstance(info, dict) or info.get("device") != "wxai-esp32s3":
                continue
            info.setdefault("ip", addr[0])
            info.setdefault("port", 3232)
            key = info.get("serial") or info["ip"]
            found[str(key)] = info
        return list(found.values())
    finally:
        sock.close()


def pick(devices: list[dict], serial: str = "") -> dict | None:
    if not devices:
        return None
    if serial:
        for d in devices:
            if d.get("serial") == serial:
                return d
        return None
    return devices[0]
