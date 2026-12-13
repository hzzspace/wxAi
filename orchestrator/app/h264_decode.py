"""H.264 (AVCC) 解码器：把 iPhone 硬编码的 H.264 还原成 BGR 帧。

为什么在 orchestrator 解码：
- iPhone 只发一路 H.264，带宽最低、手机只编码一次；
- 控制台用 WebCodecs 直接解 H.264；
- agent 的 OCR 需要 JPEG，由这里解码后按低帧率转 JPEG，避免 iPhone 再编码一路 JPEG。

线程模型：WS 线程只入队（队列满丢最旧），独立线程解码，绝不阻塞帧接收。
"""

from __future__ import annotations

import base64
import queue
import threading
import time
from typing import Callable

FrameCallback = Callable[[object, int, int, int], None]


def avcc_to_annexb(data: bytes) -> bytes:
    """4 字节长度前缀的 AVCC -> Annex B（00 00 00 01）。"""
    out = bytearray()
    i = 0
    n = len(data)
    while i + 4 <= n:
        size = int.from_bytes(data[i : i + 4], "big")
        i += 4
        if size <= 0 or i + size > n:
            break
        out += b"\x00\x00\x00\x01"
        out += data[i : i + size]
        i += size
    return bytes(out)


def _sps_pps_annexb(avcc: bytes) -> bytes:
    """从 AVCDecoderConfigurationRecord 取出 SPS/PPS，拼成 Annex B。"""
    if len(avcc) < 7 or avcc[0] != 1:
        return b""
    out = bytearray()
    try:
        pos = 5
        num_sps = avcc[pos] & 0x1F
        pos += 1
        for _ in range(num_sps):
            size = int.from_bytes(avcc[pos : pos + 2], "big")
            pos += 2
            out += b"\x00\x00\x00\x01" + avcc[pos : pos + size]
            pos += size
        num_pps = avcc[pos]
        pos += 1
        for _ in range(num_pps):
            size = int.from_bytes(avcc[pos : pos + 2], "big")
            pos += 2
            out += b"\x00\x00\x00\x01" + avcc[pos : pos + size]
            pos += size
    except Exception:  # noqa: BLE001
        return b""
    return bytes(out)


class H264Decoder:
    def __init__(self, on_frame: FrameCallback, name: str = "h264"):
        self.on_frame = on_frame
        self.name = name
        self._q: queue.Queue[tuple[bytes, bool]] = queue.Queue(maxsize=8)
        self._lock = threading.Lock()
        self._ctx = None
        self._avcc = b""
        self._sps_pps = b""
        self._need_sps = True
        self._w = 0
        self._h = 0
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.seq = 0
        self.error = ""
        self.decoded = 0
        self.dropped = 0

    # ------------------------------------------------------------------ setup
    def configure(self, description_b64: str, width: int = 0, height: int = 0) -> bool:
        try:
            import av

            avcc = base64.b64decode(description_b64 or "")
        except Exception as exc:  # noqa: BLE001
            self.error = f"配置解析失败：{exc}"
            return False
        with self._lock:
            self._avcc = avcc
            self._sps_pps = _sps_pps_annexb(avcc)
            self._need_sps = True
            self._w = int(width or 0)
            self._h = int(height or 0)
            try:
                ctx = av.CodecContext.create("h264", "r")
                ctx.thread_type = "AUTO"
                self._ctx = ctx
                self.seq = 0
                self.error = ""
            except Exception as exc:  # noqa: BLE001
                self._ctx = None
                self.error = f"解码器初始化失败：{exc}"
                return False
        self._ensure_thread()
        return True

    def _ensure_thread(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name=f"wxai-h264-{self.name}", daemon=True)
        self._thread.start()

    # ------------------------------------------------------------------- feed
    def feed(self, avcc_payload: bytes, key: bool = False) -> None:
        if not avcc_payload:
            return
        item = (avcc_payload, bool(key))
        try:
            self._q.put_nowait(item)
        except queue.Full:
            self.dropped += 1
            try:
                self._q.get_nowait()
            except queue.Empty:
                pass
            try:
                self._q.put_nowait(item)
            except queue.Full:
                pass

    # ------------------------------------------------------------------- loop
    def _loop(self) -> None:
        import av

        while not self._stop.is_set():
            try:
                payload, key = self._q.get(timeout=0.5)
            except queue.Empty:
                continue
            with self._lock:
                ctx = self._ctx
                need_sps = self._need_sps
                sps_pps = self._sps_pps
            if ctx is None:
                continue
            try:
                annexb = avcc_to_annexb(payload)
                if not annexb:
                    continue
                if (need_sps or key) and sps_pps:
                    annexb = sps_pps + annexb
                    with self._lock:
                        self._need_sps = False
                packets = ctx.parse(annexb) or [av.Packet(annexb)]
                for pkt in packets:
                    for frame in ctx.decode(pkt):
                        arr = frame.to_ndarray(format="bgr24")
                        self.decoded += 1
                        self.seq += 1
                        try:
                            self.on_frame(arr, self.seq, arr.shape[1], arr.shape[0])
                        except Exception as exc:  # noqa: BLE001
                            self.error = f"帧回调失败：{exc}"
            except Exception as exc:  # noqa: BLE001
                self.error = f"解码失败：{exc}"
                # 出错后等下一个关键帧重新注入 SPS/PPS
                with self._lock:
                    self._need_sps = True
                    try:
                        self._ctx = av.CodecContext.create("h264", "r")
                        self._ctx.thread_type = "AUTO"
                    except Exception:  # noqa: BLE001
                        self._ctx = None
                continue

    def status(self) -> dict:
        return {
            "configured": self._ctx is not None,
            "decoded": self.decoded,
            "seq": self.seq,
            "dropped": self.dropped,
            "error": self.error,
        }

    def reset(self) -> None:
        with self._lock:
            self._ctx = None
            self._avcc = b""
        self.seq = 0
        self.decoded = 0
        try:
            while True:
                self._q.get_nowait()
        except queue.Empty:
            pass

    def close(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None
        self.reset()
