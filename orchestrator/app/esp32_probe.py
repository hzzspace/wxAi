"""从 orchestrator 直接探测 ESP32（不依赖 agent）。

用途：控制台“PC↔ESP32 / ESP32↔iPhone(BLE)”状态。走 WA 帧协议发 `status`，
ESP32 返回 `mounted`（BLE 是否已连）即可。PC 不可达时返回明确原因。
"""

from __future__ import annotations

import json
import socket
import struct
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "agent-pc" / "config.json"

TYPE_CMD = 2
TYPE_ACK = 3
MAGIC = b"WA"
VERSION = 1


def _crc16(data: bytes) -> int:
    crc = 0xFFFF
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def _frame(seq: int, cmd: dict) -> bytes:
    payload = json.dumps(cmd, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    head = struct.pack("<2sBBHH", MAGIC, VERSION, TYPE_CMD, seq, len(payload))
    body = head[2:] + payload
    return head + payload + struct.pack("<H", _crc16(body))


def _read_frame(sock: socket.socket) -> dict | None:
    buf = bytearray()
    deadline = time.time() + 1.5
    while time.time() < deadline:
        try:
            chunk = sock.recv(4096)
        except socket.timeout:
            break
        if not chunk:
            break
        buf.extend(chunk)
        idx = buf.find(MAGIC)
        if idx < 0:
            continue
        del buf[:idx]
        if len(buf) < 8:
            continue
        _, ver, ftype, seq, plen = struct.unpack_from("<2sBBHH", buf)
        total = 8 + plen + 2
        if len(buf) < total:
            continue
        raw = bytes(buf[:total])
        payload = raw[8 : 8 + plen]
        (crc,) = struct.unpack_from("<H", raw, 8 + plen)
        if crc != _crc16(raw[2 : 8 + plen]):
            del buf[:1]
            continue
        if ftype == TYPE_ACK:
            try:
                return json.loads(payload.decode("utf-8"))
            except json.JSONDecodeError:
                return None
    return None


def _config() -> dict:
    try:
        return json.loads(CONFIG.read_text("utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _discover(port: int = 3233, timeout: float = 1.0) -> str | None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.settimeout(0.3)
    try:
        for target in ("255.255.255.255",):
            try:
                sock.sendto(b"WXAI_DISCOVER", (target, port))
            except OSError:
                pass
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                data, addr = sock.recvfrom(1024)
            except socket.timeout:
                continue
            try:
                info = json.loads(data.decode("utf-8"))
            except json.JSONDecodeError:
                continue
            if info.get("device") == "wxai-esp32s3":
                return str(info.get("ip") or addr[0])
    finally:
        sock.close()
    return None


def probe() -> dict:
    cfg = _config()
    if str(cfg.get("esp32_transport") or "").lower() == "serial":
        return {
            "connected": None,
            "ble": None,
            "ip": cfg.get("esp32_serial_port") or "COM5",
            "reason": "serial_managed_by_agent",
        }
    token = str(cfg.get("esp32_token") or "")
    port = int(cfg.get("esp32_port") or 3232)
    host = str(cfg.get("esp32_host") or "").strip()
    if not host or host.lower() == "auto":
        host = _discover(int(cfg.get("esp32_discovery_port") or 3233)) or ""
    if not host:
        return {"connected": False, "ble": None, "ip": None, "reason": "not_found"}
    started = time.perf_counter()
    try:
        with socket.create_connection((host, port), timeout=1.2) as sock:
            sock.settimeout(1.2)
            sock.sendall(_frame(1, {"cmd": "status", "token": token, "account": "probe"}))
            ack = _read_frame(sock)
            rtt = int((time.perf_counter() - started) * 1000)
            if ack is None:
                return {"connected": True, "ble": None, "ip": host, "rtt": rtt, "reason": "no_ack"}
            return {
                "connected": True,
                "ble": bool(ack.get("mounted")),
                "ip": host,
                "rtt": rtt,
                "reason": "ok",
                "persona": ack.get("persona"),
            }
    except OSError as exc:
        return {"connected": False, "ble": None, "ip": host, "reason": f"unreachable: {exc}"}
