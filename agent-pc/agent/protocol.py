"""PC ↔ ESP32-S3 帧协议。

    +--------+---------+--------+--------+--------+---------+--------+--------+
    | 'W' 'A'| version | type   | seq u16 LE      | len u16 | payload | crc u16|
    +--------+---------+--------+--------+--------+---------+--------+--------+
      2B         1B        1B       2B               2B       len B     2B

CRC16-CCITT-FALSE（poly 0x1021, init 0xFFFF），覆盖 version..payload。
type: 1=HELLO 2=CMD 3=ACK 4=EVENT
payload: UTF-8 JSON（命令/应答），便于固件用 cJSON 解析与人工抓包。

约束：
- 单帧 payload ≤ 4096B；超长直接拒绝，避免固件内存被撑爆。
- 坏 magic 逐字节重同步；坏 CRC 整帧丢弃，不猜测。
- seq 由 PC 分配，ACK 必须原样带回，防止「上一条命令的 ACK」被误认。
"""

from __future__ import annotations

import json
import struct
from dataclasses import dataclass
from typing import Any, Iterator

MAGIC = b"WA"
VERSION = 1
MAX_PAYLOAD = 4096

TYPE_HELLO = 1
TYPE_CMD = 2
TYPE_ACK = 3
TYPE_EVENT = 4

HEADER = struct.Struct("<2sBBHH")
CRC = struct.Struct("<H")
HEADER_LEN = HEADER.size
FRAME_OVERHEAD = HEADER_LEN + CRC.size


def crc16_ccitt(data: bytes) -> int:
    crc = 0xFFFF
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc


@dataclass
class Frame:
    ftype: int
    seq: int
    payload: bytes

    def json(self) -> Any:
        try:
            return json.loads(self.payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None


def encode_frame(ftype: int, seq: int, payload: bytes = b"") -> bytes:
    if len(payload) > MAX_PAYLOAD:
        raise ValueError(f"payload {len(payload)} > {MAX_PAYLOAD}")
    if not 0 <= seq <= 0xFFFF:
        raise ValueError("seq out of range")
    head = HEADER.pack(MAGIC, VERSION, ftype, seq, len(payload))
    body = head[2:] + payload
    return head + payload + CRC.pack(crc16_ccitt(body))


def encode_command(cmd: dict, seq: int) -> bytes:
    payload = json.dumps(cmd, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return encode_frame(TYPE_CMD, seq, payload)


class FrameParser:
    """增量解析。不可变长度字段，无需复杂状态机。"""

    def __init__(self) -> None:
        self._buf = bytearray()
        self.dropped = 0

    def feed(self, data: bytes) -> Iterator[Frame]:
        self._buf.extend(data)
        while True:
            # 重同步：找到 magic
            idx = self._buf.find(MAGIC)
            if idx < 0:
                # 保留最后 1 字节，可能是半个 magic
                if len(self._buf) > 1:
                    self.dropped += len(self._buf) - 1
                    del self._buf[:-1]
                return
            if idx > 0:
                self.dropped += idx
                del self._buf[:idx]
            if len(self._buf) < HEADER_LEN:
                return
            magic, version, ftype, seq, plen = HEADER.unpack_from(self._buf)
            if magic != MAGIC or version != VERSION:
                self.dropped += 1
                del self._buf[0]
                continue
            if plen > MAX_PAYLOAD:
                self.dropped += HEADER_LEN
                del self._buf[:HEADER_LEN]
                continue
            total = FRAME_OVERHEAD + plen
            if len(self._buf) < total:
                return
            raw = bytes(self._buf[:total])
            payload = raw[HEADER_LEN : HEADER_LEN + plen]
            (crc,) = CRC.unpack_from(raw, HEADER_LEN + plen)
            if crc != crc16_ccitt(raw[2 : HEADER_LEN + plen]):
                self.dropped += total
                del self._buf[:total]
                continue
            del self._buf[:total]
            yield Frame(ftype, seq, payload)
