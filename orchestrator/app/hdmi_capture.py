"""HDMI / UVC 采集源：把 iPhone 投屏线的画面接入 orchestrator。

为什么需要：ReplayKit 广播依赖 WiFi，弱网会掉帧；iPhone 的 Lightning/USB-C
数字 AV 转换器输出 HDMI，接入 **USB HDMI 采集卡** 后，PC 可当成普通摄像头读取。

注意：只有「HDMI 线」不够，PC 端必须有 USB 采集卡（UVC）。
没有采集卡时本模块保持关闭，原广播链路不受影响。

帧通过 ``on_frame(jpeg, meta)`` 回调交给 orchestrator，元数据与 WXF1 一致：
``seq`` / ``ts`` / ``width`` / ``height`` / ``src=hdmi``。
"""

from __future__ import annotations

import logging
import os
import threading
import time
from typing import Callable

log = logging.getLogger("wxai.hdmi")


def _trim_black_borders(frame):
    """去掉采集卡在 iPhone 竖屏两侧加的黑边；只裁边缘，不动内容。"""
    try:
        import numpy as np

        gray = frame.mean(axis=2)
        h, w = gray.shape
        rows = gray.mean(axis=1)
        cols = gray.mean(axis=0)
        top = 0
        while top < h - 2 and rows[top] < 8:
            top += 1
        bottom = h - 1
        while bottom > top + 2 and rows[bottom] < 8:
            bottom -= 1
        left = 0
        while left < w - 2 and cols[left] < 8:
            left += 1
        right = w - 1
        while right > left + 2 and cols[right] < 8:
            right -= 1
        # 只有黑边足够厚才裁，避免把深色界面本身裁掉
        if (top > h * 0.02 or bottom < h * 0.98 or left > w * 0.02 or right < w * 0.98):
            crop = frame[top : bottom + 1, left : right + 1]
            if crop.size and crop.shape[0] > 50 and crop.shape[1] > 50:
                return crop
        return frame
    except Exception:  # noqa: BLE001
        return frame


def _open_capture(cv2, cand):
    """打开采集源：整数索引依次尝试 DSHOW/MSMF/默认后端；也支持视频文件。"""
    if isinstance(cand, int):
        for backend in (cv2.CAP_DSHOW, cv2.CAP_MSMF, 0):
            cap = cv2.VideoCapture(cand, backend) if backend else cv2.VideoCapture(cand)
            if cap.isOpened():
                ok, frame = cap.read()
                if ok and frame is not None:
                    return cap, frame
            cap.release()
        return None, None
    cap = cv2.VideoCapture(cand)
    if not cap.isOpened():
        cap.release()
        return None, None
    ok, frame = cap.read()
    if not ok or frame is None:
        cap.release()
        return None, None
    return cap, frame


class HdmiCapture:
    def __init__(
        self,
        source: str | int = "auto",
        device: str = "iphone12",
        fps: float = 30.0,
        quality: int = 80,
        max_side: int = 1600,
        on_frame: Callable[[bytes, dict], None] | None = None,
    ):
        self.source = source
        self.device = device
        self.fps = max(1.0, float(fps))
        self.quality = max(30, min(95, int(quality)))
        self.max_side = max(480, int(max_side))
        self.on_frame = on_frame
        self._cap = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self.seq = 0
        self.jpeg: bytes = b""
        self.meta: dict = {}
        self.error = ""
        self.running = False

    # ------------------------------------------------------------------ open
    def _candidates(self):
        if isinstance(self.source, int):
            return [self.source]
        s = str(self.source or "auto").strip()
        if s.isdigit():
            return [int(s)]
        if s and s.lower() != "auto":
            return [s]  # 允许传入视频文件，便于无硬件时测试
        return list(range(6))

    def open(self) -> bool:
        try:
            import cv2
        except Exception as exc:  # noqa: BLE001
            self.error = f"缺少 opencv：{exc}"
            return False
        for cand in self._candidates():
            try:
                cap, frame = _open_capture(cv2, cand)
                if cap is None:
                    continue
                # USB 2.0 采集卡在 YUY2 下通常只能 1080p5；先请求 MJPG 才能 1080p30/60
                try:
                    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
                except Exception:  # noqa: BLE001
                    pass
                try:
                    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                except Exception:  # noqa: BLE001
                    pass
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1920)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 1080)
                cap.set(cv2.CAP_PROP_FPS, self.fps)
                self._cap = cap
                self.source_used = cand
                self.error = ""
                log.info("HDMI 采集源已打开：%s", cand)
                return True
            except Exception as exc:  # noqa: BLE001
                self.error = str(exc)[:200]
                continue
        self.error = self.error or "未找到可用的采集设备（需要 USB HDMI 采集卡）"
        return False

    # ------------------------------------------------------------------ loop
    def start(self) -> bool:
        if self.running:
            return True
        if self._cap is None and not self.open():
            return False
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="wxai-hdmi", daemon=True)
        self.running = True
        self._thread.start()
        return True

    def _loop(self) -> None:
        import cv2

        period = 1.0 / self.fps
        while not self._stop.is_set():
            started = time.time()
            try:
                ok, frame = self._cap.read()
            except Exception as exc:  # noqa: BLE001
                self.error = f"读取失败：{exc}"
                ok, frame = False, None
            if not ok or frame is None:
                time.sleep(0.2)
                continue
            frame = _trim_black_borders(frame)
            h, w = frame.shape[:2]
            longest = max(w, h)
            if longest > self.max_side:
                scale = self.max_side / float(longest)
                frame = cv2.resize(frame, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
                h, w = frame.shape[:2]
            ok, enc = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), self.quality])
            if not ok:
                continue
            jpeg = enc.tobytes()
            with self._lock:
                self.seq += 1
                self.jpeg = jpeg
                self.meta = {
                    "seq": self.seq,
                    "ts": int(time.time() * 1000),
                    "width": int(w),
                    "height": int(h),
                    "src": "hdmi",
                    "receivedAt": time.time(),
                }
            if self.on_frame:
                try:
                    self.on_frame(jpeg, dict(self.meta))
                except Exception as exc:  # noqa: BLE001
                    self.error = f"回调失败：{exc}"
            elapsed = time.time() - started
            if elapsed < period:
                time.sleep(period - elapsed)

    def stop(self) -> None:
        self._stop.set()
        self.running = False
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None
        if self._cap is not None:
            try:
                self._cap.release()
            except Exception:  # noqa: BLE001
                pass
            self._cap = None

    def status(self) -> dict:
        with self._lock:
            return {
                "running": self.running,
                "source": str(getattr(self, "source_used", self.source)),
                "device": self.device,
                "seq": self.seq,
                "width": self.meta.get("width"),
                "height": self.meta.get("height"),
                "fps": self.fps,
                "bytes": len(self.jpeg),
                "error": self.error,
            }


def from_env(on_frame: Callable[[bytes, dict], None]) -> HdmiCapture:
    return HdmiCapture(
        source=os.environ.get("WXAI_HDMI_SOURCE", "auto"),
        device=os.environ.get("WXAI_HDMI_DEVICE", "iphone12"),
        fps=float(os.environ.get("WXAI_HDMI_FPS", "30")),
        quality=int(os.environ.get("WXAI_HDMI_QUALITY", "88")),
        max_side=int(os.environ.get("WXAI_HDMI_MAX_SIDE", "1600")),
        on_frame=on_frame,
    )
