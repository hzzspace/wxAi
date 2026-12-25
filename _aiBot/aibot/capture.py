"""Mirrorfox 窗口采集（Windows Graphics Capture 按窗口抓）。

- 自动按标题追踪 Mirrorfox 主窗口，不锁定位置/大小，被遮挡也能抓；
- 自动识别窗口里的 iPhone 画面矩形并精修裁剪（过滤“添加设备”蓝底占位）；
- 窗口缩放/切换紧凑视图（帧尺寸变化）立刻重测；最小化自动恢复（不改大小、不抢焦点）；
- 画面写入 FrameHub 供巡检/预览/校准使用。
"""

from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes
from typing import Callable

from .logs import get_log

log = get_log("画面")


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class WindowCapture:
    def __init__(self, cfg_store, hub, on_frame: Callable[[bytes, dict], None] | None = None):
        self.cfg_store = cfg_store
        self.hub = hub
        self.on_frame = on_frame
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._hwnd = 0
        self._crop_box: tuple[int, int, int, int] | None = None
        self._last_detect = 0.0
        self._last_emit = 0.0
        self._last_resize = 0.0
        self._gen = 0
        self._shape = None
        self._frame_at = 0.0
        self.seq = 0
        self.crop: tuple[int, int, int, int] | None = None
        self.error = ""
        self.running = False
        self._title_cache = "Mirrorfox"

    # ---------------------------------------------------------------- config
    @property
    def title(self) -> str:
        try:
            self._title_cache = str(self.cfg_store.get().get("window_title") or "Mirrorfox")
        except Exception:  # noqa: BLE001
            pass
        return self._title_cache

    def _opt(self, key: str, default):
        try:
            return self.cfg_store.get().get(key, default)
        except Exception:  # noqa: BLE001
            return default

    @property
    def fps(self) -> float:
        return max(5.0, min(60.0, float(self._opt("capture_fps", 60))))

    @property
    def quality(self) -> int:
        return max(40, min(95, int(self._opt("capture_quality", 88))))

    @property
    def max_side(self) -> int:
        return max(480, int(self._opt("capture_max_side", 1600)))

    # ---------------------------------------------------------------- window
    def _find(self) -> int:
        user32 = ctypes.windll.user32
        target = (self.title or "").strip().lower()
        found: list[tuple[int, int]] = []
        EnumProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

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
        self._hwnd = user32.FindWindowW(None, self.title)
        return self._hwnd

    @staticmethod
    def _is_minimized(hwnd: int) -> bool:
        try:
            return bool(ctypes.windll.user32.IsIconic(hwnd))
        except Exception:  # noqa: BLE001
            return False

    def _enlarge_window(self) -> None:
        """手机画面太小（OCR 会读错）：把 Mirrorfox 自动调到窄高 900×1100（画面约 379×821）。"""
        try:
            user32 = ctypes.windll.user32
            hwnd = self._hwnd or self._find()
            if not hwnd:
                return
            r = _RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(r))
            sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
            w, h = 900, 1100
            x = max(0, min(int(r.left), max(0, sw - w)))
            y = max(0, min(int(r.top), max(0, sh - h)))
            # SWP_NOSIZE? 需要调整大小；NOZORDER|NOACTIVATE 不抢焦点
            user32.SetWindowPos(hwnd, 0, x, y, w, h, 0x0014)
            log.warn("Mirrorfox 窗口内手机画面过小，已自动放大到 900×1100（画面约 379×821，识别更准）")
        except Exception as exc:  # noqa: BLE001
            log.debug(f"自动放大 Mirrorfox 窗口失败：{exc}")

    def _ensure_restored(self) -> None:
        try:
            user32 = ctypes.windll.user32
            hwnd = self._hwnd or self._find()
            if hwnd and self._is_minimized(hwnd):
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE（不激活）
                time.sleep(0.4)
        except Exception as exc:  # noqa: BLE001
            log.debug(f"恢复 Mirrorfox 窗口失败：{exc}")

    @staticmethod
    def _window_size(hwnd: int) -> tuple[int, int]:
        try:
            r = _RECT()
            ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(r))
            return (int(r.right - r.left), int(r.bottom - r.top))
        except Exception:  # noqa: BLE001
            return (0, 0)

    # ---------------------------------------------------------------- detect
    @staticmethod
    def _has_content(shot) -> bool:
        try:
            import cv2
            import numpy as np  # noqa: F401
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
        return blue_frac <= 0.62

    @staticmethod
    def _looks_like_screen(sub) -> bool:
        """排除蓝底占位/纯色：必须有一定细节且不是大片饱和蓝。"""
        try:
            import cv2
            import numpy as np
        except Exception:  # noqa: BLE001
            return True
        if sub is None or sub.size == 0:
            return False
        gray = cv2.cvtColor(sub, cv2.COLOR_BGR2GRAY)
        if float(gray.std()) < 8.0:
            return False
        b = sub[:, :, 0].astype(np.int16)
        g = sub[:, :, 1].astype(np.int16)
        r = sub[:, :, 2].astype(np.int16)
        blue_frac = float(((b - np.maximum(g, r)) > 30).mean())
        return blue_frac <= 0.62

    @staticmethod
    def _trim_box(img, box):
        """按候选框右/下边缘的背景色，去掉外框/发光/圆角，只留下屏幕内容。"""
        import numpy as np

        h, w = img.shape[:2]
        x, y, cw, ch = box
        if cw <= 40 or ch <= 80:
            return None
        sub = img[y : y + ch, x : x + cw].astype(np.int16)
        sh, sw = sub.shape[:2]
        bg = np.median(
            np.concatenate([sub[:, max(0, sw - 4) :].reshape(-1, 3), sub[max(0, sh - 4) :].reshape(-1, 3)]),
            axis=0,
        )
        diff = np.abs(sub - bg).sum(axis=2) > 40
        ys = np.where(diff.mean(axis=1) > 0.6)[0]
        xs = np.where(diff.mean(axis=0) > 0.4)[0]
        if len(ys) < sh * 0.5 or len(xs) < sw * 0.5:
            return None
        rx0, rx1 = int(xs[0]), int(xs[-1]) + 1
        ry0, ry1 = int(ys[0]), int(ys[-1]) + 1
        rw, rh = rx1 - rx0, ry1 - ry0
        ratio = rw / max(1, rh)
        if not (0.425 <= ratio <= 0.505) or rw * rh < cw * ch * 0.55:
            return None
        nx, ny = x + rx0, y + ry0
        if nx < 0 or ny < 0 or nx + rw > w or ny + rh > h:
            return None
        return (int(nx), int(ny), int(rw), int(rh))

    @staticmethod
    def _detect_phone(img) -> tuple[int, int, int, int] | None:
        """在窗口画面里找 iPhone 屏幕矩形。

        1) 边缘轮廓候选（高长条，宽高比 0.35~0.60）；
        2) 每个候选按比例/细节过滤蓝底占位；
        3) 先按背景色去外框精修（比例需接近 iPhone 的 0.46），否则候选本身满足比例也可用。
        """
        try:
            import cv2
            import numpy as np
        except Exception:  # noqa: BLE001
            return None
        h, w = img.shape[:2]
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        edges = cv2.Canny(gray, 25, 85)
        edges = cv2.dilate(edges, np.ones((3, 3), np.uint8), iterations=1)
        contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        cands = []
        for c in contours:
            x, y, cw, ch = cv2.boundingRect(c)
            if ch < h * 0.35 or cw < 120 or cw * ch < h * w * 0.05:
                continue
            ratio = cw / max(1, ch)
            if not (0.35 <= ratio <= 0.60):
                continue
            sub = img[y : y + ch, x : x + cw]
            if not WindowCapture._looks_like_screen(sub):
                continue
            cands.append((cw * ch, int(x), int(y), int(cw), int(ch), ratio))
        cands.sort(key=lambda c: c[0], reverse=True)
        for _area, x, y, cw, ch, ratio in cands[:6]:
            trimmed = WindowCapture._trim_box(img, (x, y, cw, ch))
            if trimmed is not None:
                tx, ty, tw, th = trimmed
                if WindowCapture._looks_like_screen(img[ty : ty + th, tx : tx + tw]):
                    return trimmed
            if 0.425 <= ratio <= 0.505:
                return (x, y, cw, ch)
        # 兜底：亮色块（浅色界面 / 边缘弱时）
        hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
        mask = ((hsv[:, :, 2] > 90) & (hsv[:, :, 1] > 35)).astype(np.uint8) * 255
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8), iterations=2)
        n, _labels, stats, _cents = cv2.connectedComponentsWithStats(mask, 8)
        best = None
        for i in range(1, n):
            x, y, cw, ch, area = (int(stats[i, k]) for k in range(5))
            if ch < h * 0.45 or cw < 80 or area < h * w * 0.08:
                continue
            ratio = cw / max(1, ch)
            if ratio < 0.30 or ratio > 0.70:
                continue
            sub = img[y : y + ch, x : x + cw]
            if not WindowCapture._looks_like_screen(sub):
                continue
            if best is None or area > best[4]:
                best = (x, y, cw, ch, area)
        if best is None:
            return None
        x, y, cw, ch = best[:4]
        mx, my = int(cw * 0.01), int(ch * 0.01)
        return (x + mx, y + my, max(1, cw - 2 * mx), max(1, ch - 2 * my))

    # ---------------------------------------------------------------- process
    def _process(self, buf) -> None:
        import cv2
        import numpy as np

        now = time.time()
        self._frame_at = now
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
                    err = "未检测到手机画面（Mirrorfox 暂无设备/未投屏）"
                    if err != self.error:
                        log.warn(err)
                    self.error = err
                    return
            else:
                self._crop_box = phone
                self.crop = phone
                if self.error:
                    log.ok(f"已锁定手机画面：{phone[2]}×{phone[3]}（裁剪 {list(phone)}）")
                min_w = int(self._opt("min_phone_width", 340) or 340)
                if phone[2] < min_w and now - self._last_resize > 15.0:
                    self._last_resize = now
                    self._enlarge_window()
        if self._crop_box is None:
            return
        x, y, w, h = self._crop_box
        H, W = buf.shape[:2]
        if x < 0 or y < 0 or x + w > W or y + h > H:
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
            "device": self._opt("device", "iphone12"),
            "seq": self.seq,
            "ts": int(now * 1000),
            "width": ww,
            "height": hh,
            "src": "usb",
        }
        if self.error and self.error.startswith("窗口"):
            log.ok("窗口采集已恢复")
        self.error = ""
        self.hub.publish(jpeg, meta)
        if self.on_frame:
            try:
                self.on_frame(jpeg, meta)
            except Exception as exc:  # noqa: BLE001
                log.debug(f"on_frame 回调异常：{exc}")

    # ---------------------------------------------------------------- loop
    def start(self) -> bool:
        if self.running:
            return True
        try:
            import windows_capture  # noqa: F401
        except Exception as exc:  # noqa: BLE001
            self.error = f"缺少 windows-capture：{exc}（pip install windows-capture）"
            log.error(self.error)
            return False
        self._stop.clear()
        self._crop_box = None
        self._last_detect = 0.0
        self._shape = None
        self.seq = 0
        self.error = ""
        self.running = True
        self._thread = threading.Thread(target=self._loop, name="aibot-capture", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        self.running = False
        if self._thread is not None:
            self._thread.join(timeout=2.5)
            self._thread = None

    def restart(self) -> bool:
        self.stop()
        time.sleep(0.2)
        return self.start()

    def _loop(self) -> None:
        from windows_capture import WindowsCapture

        while not self._stop.is_set():
            hwnd = self._find()
            if not hwnd:
                err = f"未找到窗口「{self.title}」（请打开 Mirrorfox USB 投屏）"
                if err != self.error:
                    log.warn(err)
                self.error = err
                time.sleep(1.0)
                continue
            if self._is_minimized(hwnd):
                self._ensure_restored()
            try:
                cap = WindowsCapture(window_hwnd=hwnd, cursor_capture=False)
            except Exception as exc:  # noqa: BLE001
                self.error = f"WGC 初始化失败：{exc}"
                time.sleep(1.0)
                continue
            ctl = {"control": None}
            self._frame_at = 0.0
            self._gen += 1
            my_gen = self._gen

            @cap.event
            def on_frame_arrived(frame, control):
                ctl["control"] = control
                if self._stop.is_set() or my_gen != self._gen:
                    # 旧会话残留回调：停掉，避免同一帧被重复处理
                    try:
                        control.stop()
                    except Exception:  # noqa: BLE001
                        pass
                    return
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
            start_size = self._window_size(hwnd)
            reason = ""
            while not self._stop.is_set():
                time.sleep(0.3)
                hwnd = self._find()
                if not hwnd:
                    reason = "closed"
                    break
                if self._window_size(hwnd) != start_size:
                    # 用户拖动/缩放了 Mirrorfox 窗口：重建 WGC 会话以拿到新尺寸画面
                    reason = "resized"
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
            if reason == "resized":
                log.info("窗口尺寸变化，重建画面采集…")
                time.sleep(0.2)
                continue
            if reason == "closed":
                self.error = f"窗口「{self.title}」已关闭"
                log.warn(self.error + "，等待重新打开…")
            time.sleep(0.5)

    def status(self) -> dict:
        return {
            "running": self.running,
            "window": bool(self._hwnd),
            "title": self.title,
            "seq": self.seq,
            "crop": list(self.crop) if self.crop else None,
            "width": self.hub.meta().get("width"),
            "height": self.hub.meta().get("height"),
            "error": self.error,
        }
