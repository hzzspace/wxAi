"""窗口采集：抓取 Mirrorfox（USB 投屏）窗口里的 iPhone 画面。

为什么不用虚拟摄像头：Mirrorfox 免费版的虚拟摄像头只输出占位手机框；
窗口里是真实的 60fps USB 画面。这里自动找到窗口中的手机屏幕矩形并只抓这一块，
避免把工具栏/背景一起送进 OCR。
"""

from __future__ import annotations

import ctypes
import logging
import threading
import time
from ctypes import wintypes
from typing import Callable

log = logging.getLogger("wxai.window")


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class WindowCapture:
    def __init__(
        self,
        title: str = "Mirrorfox",
        device: str = "iphone12",
        fps: float = 60.0,
        quality: int = 88,
        max_side: int = 1600,
        on_frame: Callable[[bytes, dict], None] | None = None,
    ):
        self.title = title
        self.device = device
        self.fps = max(1.0, min(60.0, float(fps)))
        self.quality = max(40, min(95, int(quality)))
        self.max_side = max(480, int(max_side))
        self.on_frame = on_frame
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._hwnd = 0
        self.seq = 0
        self.meta: dict = {}
        self.error = ""
        self.running = False
        self.crop: tuple[int, int, int, int] | None = None

    # ------------------------------------------------------------------ window
    def _find(self) -> int:
        user32 = ctypes.windll.user32
        self._hwnd = user32.FindWindowW(None, self.title)
        return self._hwnd

    def _client_rect(self) -> tuple[int, int, int, int] | None:
        if not self._hwnd:
            return None
        user32 = ctypes.windll.user32
        r = _RECT()
        if not user32.GetClientRect(self._hwnd, ctypes.byref(r)):
            return None
        pt = _POINT(0, 0)
        user32.ClientToScreen(self._hwnd, ctypes.byref(pt))
        return (int(pt.x), int(pt.y), int(r.right - r.left), int(r.bottom - r.top))

    @staticmethod
    def _detect_phone(img) -> tuple[int, int, int, int] | None:
        """在窗口客户区里找最大的竖屏亮块（手机画面）。"""
        try:
            import cv2
            import numpy as np
        except Exception:  # noqa: BLE001
            return None
        h, w = img.shape[:2]
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
        mask = ((hsv[:, :, 2] > 90) & (hsv[:, :, 1] > 35)).astype(np.uint8) * 255
        kernel = np.ones((5, 5), np.uint8)
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=2)
        n, _labels, stats, _cents = cv2.connectedComponentsWithStats(mask, 8)
        best = None
        for i in range(1, n):
            x, y, cw, ch, area = (int(stats[i, k]) for k in range(5))
            if ch < h * 0.45 or cw < 80 or area < h * w * 0.08:
                continue
            ratio = cw / max(1, ch)
            if ratio < 0.30 or ratio > 0.70:
                continue
            if best is None or area > best[4]:
                best = (x, y, cw, ch, area)
        if best is None:
            return None
        x, y, cw, ch = best[:4]
        # 真实手机画面一定有文字/图标/壁纸细节；Mirrorfox 的“暂无设备”蓝底是平滑渐变
        sub = gray[y : y + ch, x : x + cw]
        if sub.size == 0 or float(sub.std()) < 14.0:
            return None
        # 略微收进 1%，避开圆角/边框
        mx, my = int(cw * 0.01), int(ch * 0.01)
        return (x + mx, y + my, max(1, cw - 2 * mx), max(1, ch - 2 * my))

    # ------------------------------------------------------------------ loop
    def start(self) -> bool:
        if self.running:
            return True
        if not self._find():
            self.error = f"找不到窗口「{self.title}」"
            return False
        try:
            user32 = ctypes.windll.user32
            user32.ShowWindow(self._hwnd, 3)  # 最大化，手机画面最大
            user32.SetForegroundWindow(self._hwnd)
            time.sleep(0.6)
        except Exception:  # noqa: BLE001
            pass
        try:
            import mss  # noqa: F401
        except Exception as exc:  # noqa: BLE001
            self.error = f"缺少 mss：{exc}"
            return False
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="wxai-window", daemon=True)
        self.running = True
        self._thread.start()
        return True

    def _loop(self) -> None:
        import mss
        import cv2
        import numpy as np

        period = 1.0 / self.fps
        with mss.mss() as sct:
            last_detect = 0.0
            mon = None
            while not self._stop.is_set():
                started = time.time()
                try:
                    if not self._find():
                        self.error = f"窗口「{self.title}」已关闭"
                        time.sleep(0.5)
                        continue
                    cr = self._client_rect()
                    if cr is None:
                        time.sleep(0.2)
                        continue
                    cx, cy, cw, ch = cr
                    # 每 2 秒重新检测手机区域；窗口大小变化也重测
                    if mon is None or time.time() - last_detect > 2.0:
                        full = np.array(sct.grab({"left": cx, "top": cy, "width": cw, "height": ch}))[:, :, :3]
                        phone = self._detect_phone(full)
                        if phone is None:
                            self.error = "未检测到手机画面（Mirrorfox 暂无设备/未投屏）"
                            mon = None
                            last_detect = time.time()
                            time.sleep(0.2)
                            continue
                        px, py, pw, ph = phone
                        self.crop = (px, py, pw, ph)
                        mon = {
                            "left": cx + px,
                            "top": cy + py,
                            "width": max(2, min(pw, cw - px)),
                            "height": max(2, min(ph, ch - py)),
                        }
                        last_detect = time.time()
                    shot = np.array(sct.grab(mon))[:, :, :3]
                    if shot.size == 0:
                        continue
                    h, w = shot.shape[:2]
                    if max(h, w) > self.max_side:
                        scale = self.max_side / max(h, w)
                        shot = cv2.resize(shot, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
                        h, w = shot.shape[:2]
                    ok, enc = cv2.imencode(".jpg", shot, [int(cv2.IMWRITE_JPEG_QUALITY), self.quality])
                    if not ok:
                        continue
                    jpeg = enc.tobytes()
                    self.seq += 1
                    now = time.time()
                    meta = {
                        "device": self.device,
                        "seq": self.seq,
                        "ts": int(now * 1000),
                        "width": w,
                        "height": h,
                        "src": "usb",
                        "receivedAt": now,
                    }
                    self.meta = meta
                    self.error = ""
                    if self.on_frame:
                        self.on_frame(jpeg, meta)
                except Exception as exc:  # noqa: BLE001
                    self.error = str(exc)[:200]
                    time.sleep(0.3)
                time.sleep(max(0.0, period - (time.time() - started)))

    def stop(self) -> None:
        self._stop.set()
        self.running = False
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None

    def status(self) -> dict:
        return {
            "running": self.running,
            "title": self.title,
            "device": self.device,
            "fps": self.fps,
            "quality": self.quality,
            "seq": self.seq,
            "width": self.meta.get("width"),
            "height": self.meta.get("height"),
            "crop": self.crop,
            "error": self.error,
        }
