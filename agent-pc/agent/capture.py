"""Windows 窗口发现与截屏。

抓取策略（按优先级）：
1. ``PrintWindow(PW_RENDERFULLCONTENT)``：微信 4.x 是 Qt + GPU 渲染，
   BitBlt 只能拿到纯白/纯灰；PrintWindow 带 2 号标志可以拿到真实画面，
   且**窗口被遮挡也能抓**（不用把微信顶在最前面）。
2. ``BitBlt`` 兜底：极少数驱动下 PrintWindow 失败时使用。

抓完统一裁到**客户区**，坐标原点与 ``ClientToScreen(0,0)`` 对齐，
上层再用归一化坐标换算，避免 DPI/分辨率漂移。

实测（微信 4.2.1.11 / 962x662）：
- BitBlt     唯一色 14   → 空白
- PrintWindow(2) 唯一色 8716 → 真实画面
"""

from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes
from dataclasses import dataclass

if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

    _user32.EnumWindows.argtypes = [ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM), wintypes.LPARAM]
    _user32.IsWindowVisible.argtypes = [wintypes.HWND]
    _user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    _user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    _user32.GetDC.argtypes = [wintypes.HWND]
    _user32.GetDC.restype = wintypes.HDC
    _user32.GetWindowDC.argtypes = [wintypes.HWND]
    _user32.GetWindowDC.restype = wintypes.HDC
    _user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    _user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    _user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
    _user32.PrintWindow.restype = wintypes.BOOL
    _user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _user32.IsIconic.argtypes = [wintypes.HWND]
    _user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.GetWindowLongW.restype = wintypes.LONG
    _user32.GetParent.argtypes = [wintypes.HWND]
    _user32.GetParent.restype = wintypes.HWND

    _gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    _gdi32.CreateCompatibleDC.restype = wintypes.HDC
    _gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    _gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    _gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    _gdi32.SelectObject.restype = wintypes.HGDIOBJ
    _gdi32.BitBlt.argtypes = [
        wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD,
    ]
    _gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    _gdi32.DeleteDC.argtypes = [wintypes.HDC]
    _gdi32.GetDIBits.argtypes = [
        wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
        ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT,
    ]

SRCCOPY = 0x00CC0020
DIB_RGB_COLORS = 0
BI_RGB = 0

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

if sys.platform == "win32":
    _user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    _user32.GetSystemMetrics.restype = ctypes.c_int


class CaptureError(RuntimeError):
    pass


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


@dataclass
class WindowInfo:
    hwnd: int
    title: str
    class_name: str
    width: int = 0
    height: int = 0
    x: int = 0
    y: int = 0


@dataclass
class Frame:
    width: int
    height: int
    bgra: bytes
    ts: float
    hwnd: int = 0
    origin_x: int = 0
    origin_y: int = 0

    @property
    def size(self) -> tuple[int, int]:
        return self.width, self.height


def crop_frame(frame: Frame, rect: "Rect") -> Frame:
    """裁剪客户区坐标下的 ROI，返回新的 Frame（origin 同步偏移）。"""
    import numpy as np

    x0 = max(0, int(rect.x))
    y0 = max(0, int(rect.y))
    x1 = min(frame.width, int(rect.x + rect.w))
    y1 = min(frame.height, int(rect.y + rect.h))
    if x1 <= x0 or y1 <= y0:
        return Frame(1, 1, b"\x00\x00\x00\x00", frame.ts, hwnd=frame.hwnd,
                     origin_x=frame.origin_x, origin_y=frame.origin_y)
    img = np.frombuffer(frame.bgra, dtype=np.uint8).reshape((frame.height, frame.width, 4))
    sub = img[y0:y1, x0:x1].copy()
    return Frame(
        x1 - x0,
        y1 - y0,
        sub.tobytes(),
        frame.ts,
        hwnd=frame.hwnd,
        origin_x=frame.origin_x + x0,
        origin_y=frame.origin_y + y0,
    )


def enable_dpi_awareness() -> None:
    """必须在任何窗口/坐标调用之前执行，否则 125% 缩放下坐标会偏。"""
    if sys.platform != "win32":
        return
    try:
        _user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # PER_MONITOR_AWARE_V2
        return
    except AttributeError:
        pass
    try:
        _shcore = ctypes.WinDLL("shcore")
        _shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            _user32.SetProcessDPIAware()
        except Exception:
            pass


def virtual_screen() -> tuple[int, int, int, int]:
    """虚拟桌面物理像素范围 (x, y, w, h)；绝对 HID 鼠标用它换算 0..32767。"""
    if sys.platform != "win32":
        return (0, 0, 1920, 1080)
    return (
        _user32.GetSystemMetrics(SM_XVIRTUALSCREEN),
        _user32.GetSystemMetrics(SM_YVIRTUALSCREEN),
        _user32.GetSystemMetrics(SM_CXVIRTUALSCREEN),
        _user32.GetSystemMetrics(SM_CYVIRTUALSCREEN),
    )


def _window_text(hwnd: int) -> str:
    n = _user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    _user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _class_name(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    _user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def list_windows(keyword: str = "", visible_only: bool = True) -> list[WindowInfo]:
    if sys.platform != "win32":
        return []
    out: list[WindowInfo] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _cb(hwnd, _):
        if visible_only and not _user32.IsWindowVisible(hwnd):
            return True
        title = _window_text(hwnd)
        if not title:
            return True
        if keyword and keyword.lower() not in title.lower():
            return True
        rect = wintypes.RECT()
        _user32.GetClientRect(hwnd, ctypes.byref(rect))
        pt = wintypes.POINT(0, 0)
        _user32.ClientToScreen(hwnd, ctypes.byref(pt))
        out.append(
            WindowInfo(
                hwnd=int(hwnd),
                title=title,
                class_name=_class_name(hwnd),
                width=rect.right - rect.left,
                height=rect.bottom - rect.top,
                x=pt.x,
                y=pt.y,
            )
        )
        return True

    _user32.EnumWindows(_cb, 0)
    return out


def find_window(title: str = "微信", exact: bool = False) -> WindowInfo | None:
    """找微信主窗口。

    规则（实测踩过坑）：
    1. 优先精确标题 + Qt 类名；浏览器标题里也含「微信」，绝不能选；
    2. 可见窗口里找不到时，再看隐藏/最小化的窗口（微信最小化很常见）；
    3. 只要存在 Qt 候选，就排除所有非 Qt 窗口。
    """
    if sys.platform != "win32":
        return None
    for visible_only in (True, False):
        pool: list[WindowInfo] = []
        for w in list_windows(visible_only=visible_only):
            if w.title == title:
                pool.append(w)
            elif title and title in w.title:
                pool.append(w)
        if not pool:
            continue
        qt = [w for w in pool if "Qt" in w.class_name]
        if qt:
            pool = qt
        else:
            # 没有 Qt 窗口时只接受精确标题，避免浏览器标签误命中
            pool = [w for w in pool if w.title == title]
        if not pool:
            continue
        if exact:
            return pool[0]
        pool.sort(key=lambda w: (0 if w.title == title else 1, -w.width * w.height))
        return pool[0]
    # 英文标题兜底
    for w in list_windows(visible_only=False):
        if w.title in ("WeChat", "Weixin") and "Qt" in w.class_name:
            return w
    return None


def ensure_visible(win: WindowInfo) -> None:
    """把最小化/隐藏的微信窗口恢复出来，但不抢焦点。"""
    if sys.platform != "win32":
        return
    if _user32.IsIconic(win.hwnd):
        _user32.ShowWindow(win.hwnd, 9)  # SW_RESTORE（最小化只能用这个恢复）
    elif not _user32.IsWindowVisible(win.hwnd):
        _user32.ShowWindow(win.hwnd, 4)  # SW_SHOWNOACTIVATE
    time.sleep(0.15)


def activate(win: WindowInfo) -> None:
    if sys.platform != "win32":
        return
    _user32.ShowWindow(win.hwnd, 9)  # SW_RESTORE
    _user32.SetForegroundWindow(win.hwnd)
    time.sleep(0.15)


class Win32Capture:
    """抓取窗口画面并裁到客户区。

    ``mode``: ``auto``（默认，PrintWindow→BitBlt 兜底）/ ``print`` / ``bitblt``。
    """

    def __init__(self, mode: str = "auto", blank_tolerance: int = 6):
        self.mode = mode
        self.blank_tolerance = blank_tolerance

    # ------------------------------------------------------------------ 底层
    def _draw(self, hwnd: int, w: int, h: int, how: str) -> bytes | None:
        src = _user32.GetDC(hwnd)
        if not src:
            return None
        mem = _gdi32.CreateCompatibleDC(src)
        bmp = _gdi32.CreateCompatibleBitmap(src, w, h)
        old = _gdi32.SelectObject(mem, bmp)
        try:
            if how == "print":
                ok = _user32.PrintWindow(hwnd, mem, 2)  # PW_RENDERFULLCONTENT
            else:
                ok = _gdi32.BitBlt(mem, 0, 0, w, h, src, 0, 0, SRCCOPY)
            if not ok:
                return None
            bmi = BITMAPINFO()
            bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            bmi.bmiHeader.biWidth = w
            bmi.bmiHeader.biHeight = -h  # top-down
            bmi.bmiHeader.biPlanes = 1
            bmi.bmiHeader.biBitCount = 32
            bmi.bmiHeader.biCompression = BI_RGB
            buf = ctypes.create_string_buffer(w * h * 4)
            got = _gdi32.GetDIBits(mem, bmp, 0, h, buf, ctypes.byref(bmi), DIB_RGB_COLORS)
            if got == 0:
                return None
            return buf.raw
        finally:
            _gdi32.SelectObject(mem, old)
            _gdi32.DeleteObject(bmp)
            _gdi32.DeleteDC(mem)
            _user32.ReleaseDC(hwnd, src)

    def _is_blank(self, bgra: bytes, w: int, h: int) -> bool:
        """抽样看亮度极差。真实微信界面一定有头像/文字，不会整屏同色。"""
        n = w * h * 4
        if n == 0:
            return True
        step = max(4, (n // 4000) & ~3)
        lo, hi = 255, 0
        for i in range(0, n - 3, step):
            v = bgra[i]
            if v < lo:
                lo = v
            if v > hi:
                hi = v
        return (hi - lo) <= self.blank_tolerance

    # ------------------------------------------------------------------ 公开
    def grab(self, win: WindowInfo | int) -> Frame:
        if sys.platform != "win32":
            raise CaptureError("截屏仅支持 Windows")
        hwnd = win.hwnd if isinstance(win, WindowInfo) else win
        if _user32.IsIconic(hwnd):
            _user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            time.sleep(0.25)

        wr = wintypes.RECT()
        if not _user32.GetWindowRect(hwnd, ctypes.byref(wr)):
            raise CaptureError(f"GetWindowRect 失败：{ctypes.get_last_error()}")
        ww, wh = wr.right - wr.left, wr.bottom - wr.top
        if ww <= 0 or wh <= 0:
            raise CaptureError(f"窗口尺寸异常：{ww}x{wh}")

        order = ["print", "bitblt"] if self.mode == "auto" else [self.mode]
        last_err = "未知"
        for how in order:
            raw = self._draw(hwnd, ww, wh, how)
            if raw is None:
                last_err = f"{how} 返回失败"
                continue
            if self._is_blank(raw, ww, wh):
                last_err = f"{how} 得到空白画面"
                continue

            # 裁到客户区
            cr = wintypes.RECT()
            _user32.GetClientRect(hwnd, ctypes.byref(cr))
            cw, ch = cr.right - cr.left, cr.bottom - cr.top
            pt = wintypes.POINT(0, 0)
            _user32.ClientToScreen(hwnd, ctypes.byref(pt))
            ox, oy = pt.x - wr.left, pt.y - wr.top
            if cw <= 0 or ch <= 0 or ox < 0 or oy < 0 or ox + cw > ww or oy + ch > wh:
                cw, ch, ox, oy = ww, wh, 0, 0
            if (cw, ch) == (ww, wh):
                body = raw
            else:
                row = ww * 4
                body = b"".join(
                    raw[(oy + y) * row + ox * 4 : (oy + y) * row + (ox + cw) * 4] for y in range(ch)
                )
            return Frame(cw, ch, body, time.time(), hwnd=hwnd, origin_x=pt.x, origin_y=pt.y)

        raise CaptureError(f"截屏失败：{last_err}（窗口可能被最小化）")


# ---------------------------------------------------------------------------
# 帧差（pHash 的简化版）：只用于「画面是否变化」，不用于识别
# ---------------------------------------------------------------------------

def ahash(frame: Frame, grid: int = 8) -> int:
    if not frame.bgra or frame.width <= 0 or frame.height <= 0:
        return 0
    vals: list[float] = []
    for gy in range(grid):
        for gx in range(grid):
            x = min(frame.width - 1, int((gx + 0.5) * frame.width / grid))
            y = min(frame.height - 1, int((gy + 0.5) * frame.height / grid))
            i = (y * frame.width + x) * 4
            b, g, r = frame.bgra[i], frame.bgra[i + 1], frame.bgra[i + 2]
            vals.append(0.114 * b + 0.587 * g + 0.299 * r)
    avg = sum(vals) / len(vals)
    bits = 0
    for i, v in enumerate(vals):
        if v > avg:
            bits |= 1 << i
    return bits


def hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def frame_changed(prev: Frame | None, cur: Frame, threshold: int = 2) -> bool:
    if prev is None:
        return True
    return hamming(ahash(prev), ahash(cur)) > threshold
