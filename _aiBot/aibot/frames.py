"""最新帧中继：采集线程写入，巡检/预览/校准读取。"""

from __future__ import annotations

import threading
import time
from collections import deque


class FrameHub:
    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._jpeg: bytes = b""
        self._meta: dict = {}
        self._seq = 0
        self._times: deque[float] = deque(maxlen=90)

    # ------------------------------------------------------------ 写入
    def publish(self, jpeg: bytes, meta: dict) -> None:
        now = time.time()
        with self._cond:
            self._jpeg = jpeg
            self._meta = dict(meta)
            self._meta["receivedAt"] = now
            self._seq = int(meta.get("seq") or self._seq + 1)
            self._times.append(now)
            self._cond.notify_all()

    # ------------------------------------------------------------ 读取
    def seq(self) -> int:
        with self._cond:
            return self._seq

    def latest(self) -> tuple[bytes, dict]:
        with self._cond:
            return self._jpeg, dict(self._meta)

    def latest_jpeg(self) -> bytes:
        with self._cond:
            return self._jpeg

    def meta(self) -> dict:
        with self._cond:
            return dict(self._meta)

    def wait_new(self, after_seq: int, timeout: float = 1.2) -> tuple[bytes, dict]:
        deadline = time.time() + max(0.02, timeout)
        with self._cond:
            while self._seq <= int(after_seq):
                remain = deadline - time.time()
                if remain <= 0:
                    break
                self._cond.wait(remain)
            return self._jpeg, dict(self._meta)

    # ------------------------------------------------------------ 状态
    def fps(self) -> float:
        with self._cond:
            ts = [t for t in self._times if time.time() - t <= 2.0]
            if len(ts) < 2:
                return 0.0
            span = ts[-1] - ts[0]
            return round((len(ts) - 1) / span, 1) if span > 0 else 0.0

    def has_fresh(self, max_age: float = 2.0) -> bool:
        with self._cond:
            if not self._jpeg or not self._meta:
                return False
            return (time.time() - float(self._meta.get("receivedAt") or 0.0)) <= max_age

    def age(self) -> float | None:
        with self._cond:
            if not self._meta:
                return None
            return round(time.time() - float(self._meta.get("receivedAt") or 0.0), 2)

    def status(self) -> dict:
        with self._cond:
            meta = dict(self._meta)
            has = bool(self._jpeg) and (time.time() - float(meta.get("receivedAt") or 0.0)) <= 2.0
        return {
            "connected": has,
            "seq": self._seq,
            "fps": self.fps(),
            "width": meta.get("width"),
            "height": meta.get("height"),
            "jpegBytes": len(self._jpeg),
            "age": self.age(),
            "receivedAt": meta.get("receivedAt"),
            "src": meta.get("src") or "usb",
        }
