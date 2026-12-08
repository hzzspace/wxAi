"""Windows 剪贴板：写中文 → 由 ESP32 按 Ctrl+V 粘贴。

HID 只能打 ASCII，中文必须走剪贴板。写完后**必须回读校验**，
避免把上一条消息粘进当前输入框（这是最危险的事故之一）。
"""

from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _user32.OpenClipboard.argtypes = [wintypes.HWND]
    _user32.OpenClipboard.restype = wintypes.BOOL
    _user32.CloseClipboard.argtypes = []
    _user32.CloseClipboard.restype = wintypes.BOOL
    _user32.EmptyClipboard.argtypes = []
    _user32.EmptyClipboard.restype = wintypes.BOOL
    _user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    _user32.SetClipboardData.restype = wintypes.HANDLE
    _user32.GetClipboardData.argtypes = [wintypes.UINT]
    _user32.GetClipboardData.restype = wintypes.HANDLE
    _user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
    _user32.IsClipboardFormatAvailable.restype = wintypes.BOOL

    _kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    _kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    _kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    _kernel32.GlobalLock.restype = ctypes.c_void_p
    _kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    _kernel32.GlobalUnlock.restype = wintypes.BOOL
    _kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    _kernel32.GlobalFree.restype = wintypes.HGLOBAL


class ClipboardError(RuntimeError):
    pass


def _require_windows() -> None:
    if sys.platform != "win32":
        raise ClipboardError("剪贴板实现仅支持 Windows")


def _open(retries: int = 10, delay: float = 0.02) -> None:
    for _ in range(retries):
        if _user32.OpenClipboard(None):
            return
        time.sleep(delay)
    raise ClipboardError(f"OpenClipboard 失败：{ctypes.get_last_error()}")


def write_text(text: str) -> None:
    _require_windows()
    _open()
    try:
        if not _user32.EmptyClipboard():
            raise ClipboardError("EmptyClipboard 失败")
        buf = ctypes.create_unicode_buffer(text)
        size = ctypes.sizeof(buf)
        handle = _kernel32.GlobalAlloc(GMEM_MOVEABLE, size)
        if not handle:
            raise ClipboardError("GlobalAlloc 失败")
        ptr = _kernel32.GlobalLock(handle)
        if not ptr:
            _kernel32.GlobalFree(handle)
            raise ClipboardError("GlobalLock 失败")
        try:
            ctypes.memmove(ptr, ctypes.cast(buf, ctypes.c_void_p), size)
        finally:
            _kernel32.GlobalUnlock(handle)
        if not _user32.SetClipboardData(CF_UNICODETEXT, handle):
            _kernel32.GlobalFree(handle)
            raise ClipboardError("SetClipboardData 失败")
        # 成功后所有权归系统，不能再 GlobalFree
    finally:
        _user32.CloseClipboard()


def read_text() -> str:
    _require_windows()
    _open()
    try:
        if not _user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
            return ""
        handle = _user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = _kernel32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            _kernel32.GlobalUnlock(handle)
    finally:
        _user32.CloseClipboard()


def write_and_verify(text: str, timeout: float = 0.5) -> str:
    """写入后回读；不一致直接抛错，宁可不发也不发错。"""
    write_text(text)
    deadline = time.time() + timeout
    last = ""
    while time.time() < deadline:
        last = read_text()
        if last == text:
            return last
        time.sleep(0.02)
    raise ClipboardError(f"剪贴板校验失败：写入 {len(text)} 字，回读 {len(last)} 字")


def clear() -> None:
    if sys.platform != "win32":
        return
    _open()
    try:
        _user32.EmptyClipboard()
    finally:
        _user32.CloseClipboard()
