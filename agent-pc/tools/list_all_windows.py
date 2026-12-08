"""列出所有顶层窗口（含不可见/托盘窗口），用于定位微信 4.x 主窗口。

微信 4.x 的窗口类名与 3.x 不同，且常驻托盘时主窗口是隐藏的。
`capture.list_windows()` 只返回可见窗口，定位不到时用这个脚本。
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

if sys.platform != "win32":
    raise SystemExit("仅 Windows")

user32 = ctypes.WinDLL("user32", use_last_error=True)

EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [EnumWindowsProc, wintypes.LPARAM]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetParent.argtypes = [wintypes.HWND]
user32.GetParent.restype = wintypes.HWND


def _pid_name(pid: int) -> str:
    import subprocess

    try:
        out = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            encoding="mbcs",
            errors="replace",
        ).stdout.strip()
        return out.split(",")[0].strip('"') if out else "?"
    except Exception:  # noqa: BLE001
        return "?"


def main() -> int:
    rows = []

    def cb(hwnd, _lp):
        length = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value
        cls = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls, 256)
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        visible = bool(user32.IsWindowVisible(hwnd))
        parent = user32.GetParent(hwnd)
        if title or cls.value.startswith("WeChat") or cls.value.startswith("Weixin"):
            rows.append(
                (
                    hwnd,
                    int(pid.value),
                    visible,
                    bool(parent),
                    cls.value,
                    title,
                    rect.left,
                    rect.top,
                    rect.right - rect.left,
                    rect.bottom - rect.top,
                )
            )
        return True

    user32.EnumWindows(EnumWindowsProc(cb), 0)
    rows.sort(key=lambda r: (not r[2], r[1], r[0]))
    print(f"{'HWND':>10} {'PID':>7} {'VIS':>3} {'CHILD':>5} {'CLASS':<28} {'RECT':<24} TITLE")
    for hwnd, pid, vis, child, cls, title, x, y, w, h in rows:
        print(
            f"{hwnd:>10} {pid:>7} {str(vis):>3} {str(child):>5} {cls:<28} "
            f"{f'{x},{y} {w}x{h}':<24} {title}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
