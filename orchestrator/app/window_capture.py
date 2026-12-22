"""窗口采集：抓取 Mirrorfox（USB 投屏）窗口里的 iPhone 画面。

为什么不用虚拟摄像头：Mirrorfox 免费版的虚拟摄像头只输出占位手机框；
窗口里是真实的 60fps USB 画面。这里用 **Windows Graphics Capture（WGC）**
按窗口抓取，即使 Mirrorfox 被其它窗口遮挡也能拿到画面（屏幕像素抓取不行）；
再自动识别窗口里的手机屏幕矩形并只抓这一块，避免把工具栏/背景送进 OCR。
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
        self._crop_box: tuple[int, int, int, int] | None = None
        self._last_detect = 0.0
        self._last_emit = 0.0
        self._frame_at = 0.0

    # ------------------------------------------------------------------ window
    def _find(self) -> int:
        """按标题自动查找 Mirrorfox 主窗口（忽略隐藏/不可见窗口）。"""
        user32 = ctypes.windll.user32
        found: list[tuple[int, int]] = []  # (area, hwnd)
        EnumProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
        target = (self.title or "").strip().lower()

        def _cb(hwnd, _lparam):
            try:
                if not user32.IsWindowVisible(hwnd):
                    return True
                n = user32.GetWindowTextLengthW(hwnd)
                if n <= 0:
                    return True
                buf = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(hwnd, buf, n + 1)
                if target not in buf.value.strip().lower():
                    return True
                r = _RECT()
                user32.GetWindowRect(hwnd, ctypes.byref(r))
                found.append(((r.right - r.left) * (r.bottom - r.top), int(hwnd)))
            except Exception:  # noqa: BLE001
                pass
            return True

        try:
            user32.EnumWindows(EnumProc(_cb), 0)
        except Exception:  # noqa: BLE001
            pass
        if found:
            found.sort(reverse=True)
            self._hwnd = found[0][1]
            return self._hwnd
        # 兜底：标题精确匹配（隐藏窗口）
        self._hwnd = user32.FindWindowW(None, self.title)
        return self._hwnd

    @staticmethod
    def _is_minimized(hwnd: int) -> bool:
        try:
            return bool(ctypes.windll.user32.IsIconic(hwnd))
        except Exception:  # noqa: BLE001
            return False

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

    def _ensure_restored(self) -> None:
        """最小化时恢复窗口（不抢焦点、不改大小）。

        WGC 按窗口抓取，不需要铺满屏幕；窗口大小完全交给用户，保持小窗即可。
        """
        try:
            user32 = ctypes.windll.user32
            hwnd = self._hwnd or self._find()
            if hwnd and self._is_minimized(hwnd):
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE（不激活）
                time.sleep(0.4)
        except Exception as exc:  # noqa: BLE001
            log.debug("恢复 Mirrorfox 窗口失败：%s", exc)

    # ---------------------------------------------------------------- detect
    @staticmethod
    def _has_content(shot) -> bool:
        """判断抓取区域是否是真实手机画面（过滤 Mirrorfox 蓝底占位/纯色）。"""
        try:
            import cv2
            import numpy as np
        except Exception:  # noqa: BLE001
            return True
        if shot is None or shot.size == 0:
            return False
        gray = cv2.cvtColor(shot, cv2.COLOR_BGR2GRAY)
        if float(gray.std()) < 8.0:
            return False
        b = shot[:, :, 0].astype(np.int16)
        g = shot[:, :, 1].astype(np.int16)
        r = shot[:, :, 2].astype(np.int16)
        blue_frac = float(((b - np.maximum(g, r)) > 30).mean())
        return blue_frac <= 0.45

    @staticmethod
    def _detect_phone(img) -> tuple[int, int, int, int] | None:
        """在窗口画面里找手机屏幕矩形（竖屏长条，深色/浅色界面都适用）。"""
        try:
            import cv2
            import numpy as np
        except Exception:  # noqa: BLE001
            return None
        h, w = img.shape[:2]
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        best = None
        # 1) 边缘矩形：手机外框在任何界面（含深色夜间模式）都有清晰边界
        edges = cv2.Canny(gray, 30, 90)
        edges = cv2.dilate(edges, np.ones((3, 3), np.uint8), iterations=1)
        contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        for c in contours:
            x, y, cw, ch = cv2.boundingRect(c)
            if ch < h * 0.35 or cw < 120 or cw * ch < h * w * 0.06:
                continue
            ratio = cw / max(1, ch)
            if ratio < 0.35 or ratio > 0.62:
                continue
            if best is None or cw * ch > best[4]:
                best = (x, y, cw, ch, cw * ch)
        # 2) 亮色块兜底（浅色界面 / 边缘弱时）
        if best is None:
            hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
            mask = ((hsv[:, :, 2] > 90) & (hsv[:, :, 1] > 35)).astype(np.uint8) * 255
            mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8), iterations=2)
            n, _labels, stats, _cents = cv2.connectedComponentsWithStats(mask, 8)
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
        sub_c = img[y : y + ch, x : x + cw]
        sub = gray[y : y + ch, x : x + cw]
        if sub.size == 0:
            return None
        # Mirrorfox 无设备时左侧面板是饱和蓝渐变 + “添加设备”：蓝占比极高
        b = sub_c[:, :, 0].astype(np.int16)
        g = sub_c[:, :, 1].astype(np.int16)
        r = sub_c[:, :, 2].astype(np.int16)
        blue_frac = float(((b - np.maximum(g, r)) > 30).mean())
        if blue_frac > 0.45:
            return None
        if float(sub.std()) < 8.0:
            return None
        # 略微收进 1%，避开圆角/边框
        mx, my = int(cw * 0.01), int(ch * 0.01)
        x, y, cw, ch = x + mx, y + my, max(1, cw - 2 * mx), max(1, ch - 2 * my)

        # 3) 精修：去掉外框/边框/工具栏，只留真正的屏幕内容
        #    以候选框右/下边缘的 Mirrorfox 背景色为基准，逐行/逐列算“非背景占比”
        ox, oy = max(0, x - mx), max(0, y - my)
        sub_full = img[oy : min(h, y + ch + my), ox : min(w, x + cw + mx)].astype(np.int16)
        sh, sw = sub_full.shape[:2]
        if sh > 80 and sw > 40:
            bg = np.median(
                np.concatenate([sub_full[:, max(0, sw - 4) :].reshape(-1, 3), sub_full[max(0, sh - 4) :].reshape(-1, 3)]),
                axis=0,
            )
            diff = np.abs(sub_full - bg).sum(axis=2) > 40
            rows = diff.mean(axis=1)
            cols = diff.mean(axis=0)
            ys = np.where(rows > 0.6)[0]
            xs = np.where(cols > 0.4)[0]
            if len(ys) > 60 and len(xs) > 30:
                rx0, rx1 = int(xs[0]), int(xs[-1]) + 1
                ry0, ry1 = int(ys[0]), int(ys[-1]) + 1
                rw, rh = rx1 - rx0, ry1 - ry0
                ratio2 = rw / max(1, rh)
                if rw >= cw * 0.6 and rh >= ch * 0.6 and 0.40 <= ratio2 <= 0.52:
                    return (ox + rx0, oy + ry0, rw, rh)
        return (x, y, cw, ch)

    # ------------------------------------------------------------------ loop
    def start(self) -> bool:
        if self.running:
            return True
        if not self._find():
            self.error = f"找不到窗口「{self.title}」"
            return False
        try:
            import windows_capture  # noqa: F401
        except Exception as exc:  # noqa: BLE001
            self.error = f"缺少 windows-capture：{exc}（pip install windows-capture）"
            return False
        self._ensure_restored()
        self._stop.clear()
        self._crop_box = None
        self._last_detect = 0.0
        self._shape = None
        self.error = ""
        self._thread = threading.Thread(target=self._loop, name="wxai-window", daemon=True)
        self.running = True
        self._thread.start()
        return True

    def _process(self, buf) -> None:
        """处理一帧 WGC 画面（BGRA ndarray）。"""
        import cv2
        import numpy as np

        now = time.time()
        self._frame_at = now
        # 窗口被移动/缩放 / 布局变化（如切紧凑视图）→ 立刻重新识别手机画面区域
        if self._shape != buf.shape:
            self._shape = buf.shape
            self._crop_box = None
            self._last_detect = 0.0
        if now - self._last_emit < (0.92 / self.fps):
            return
        full = None
        if self._crop_box is None or now - self._last_detect > 2.0:
            full = np.ascontiguousarray(buf[:, :, :3])
            phone = self._detect_phone(full)
            self._last_detect = now
            if phone is None:
                if self._crop_box is not None:
                    x, y, w, h = self._crop_box
                    probe = full[y : y + h, x : x + w]
                    if not self._has_content(probe):
                        self._crop_box = None
                        self.crop = None
                if self._crop_box is None:
                    self.error = "未检测到手机画面（Mirrorfox 暂无设备/未投屏）"
                    return
            else:
                self._crop_box = phone
                self.crop = phone
        if self._crop_box is None:
            return
        x, y, w, h = self._crop_box
        H, W = buf.shape[:2]
        if x < 0 or y < 0 or x + w > W or y + h > H:
            # 窗口尺寸变了，下一帧重新检测
            self._crop_box = None
            self._last_detect = 0.0
            return
        shot = np.ascontiguousarray(buf[y : y + h, x : x + w, :3])
        if shot.size == 0:
            return
        hh, ww = shot.shape[:2]
        if max(hh, ww) > self.max_side:
            scale = self.max_side / max(hh, ww)
            shot = cv2.resize(shot, (int(ww * scale), int(hh * scale)), interpolation=cv2.INTER_AREA)
            hh, ww = shot.shape[:2]
        ok, enc = cv2.imencode(".jpg", shot, [int(cv2.IMWRITE_JPEG_QUALITY), self.quality])
        if not ok:
            return
        jpeg = enc.tobytes()
        self.seq += 1
        self._last_emit = now
        meta = {
            "device": self.device,
            "seq": self.seq,
            "ts": int(now * 1000),
            "width": ww,
            "height": hh,
            "src": "usb",
            "receivedAt": now,
        }
        self.meta = meta
        self.error = ""
        if self.on_frame:
            try:
                self.on_frame(jpeg, meta)
            except Exception as exc:  # noqa: BLE001
                log.debug("on_frame 回调异常：%s", exc)

    def _loop(self) -> None:
        from windows_capture import WindowsCapture

        while not self._stop.is_set():
            hwnd = self._find()
            if not hwnd:
                self.error = f"窗口「{self.title}」已关闭"
                time.sleep(0.5)
                continue
            if self._is_minimized(hwnd):
                self._ensure_restored()
            try:
                cap = WindowsCapture(window_hwnd=hwnd, cursor_capture=False)
            except Exception as exc:  # noqa: BLE001
                self.error = f"WGC 初始化失败：{exc}"
                time.sleep(0.8)
                continue
            ctl = {"control": None}
            self._frame_at = 0.0

            @cap.event
            def on_frame_arrived(frame, control):
                ctl["control"] = control
                try:
                    self._process(frame.frame_buffer)
                except Exception as exc:  # noqa: BLE001
                    self.error = str(exc)[:200]

            @cap.event
            def on_closed():
                pass

            try:
                control = cap.start_free_threaded()
                ctl["control"] = control
            except Exception as exc:  # noqa: BLE001
                self.error = f"WGC 启动失败：{exc}"
                time.sleep(1.0)
                continue
            started = time.time()
            reason = ""
            while not self._stop.is_set():
                time.sleep(0.3)
                hwnd = self._find()
                if not hwnd:
                    reason = "closed"
                    break
                if self._is_minimized(hwnd):
                    self._ensure_restored()
                    started = time.time()
                    continue
                if self._frame_at < started - 0.5 and time.time() - started > 2.5:
                    reason = "no-frames"
                    break
                if self._frame_at and time.time() - self._frame_at > 3.0:
                    reason = "stalled"
                    break
            try:
                if ctl["control"] is not None:
                    ctl["control"].stop()
            except Exception:  # noqa: BLE001
                pass
            if self._stop.is_set():
                break
            if reason == "closed":
                self.error = f"窗口「{self.title}」已关闭"
            else:
                self.error = "窗口画面流中断，正在重连…"
            time.sleep(0.4)

    def stop(self) -> None:
        self._stop.set()
        self.running = False
        if self._thread is not None:
            self._thread.join(timeout=3)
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
