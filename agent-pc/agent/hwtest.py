"""硬件闭环自检：PC → WiFi/TCP → ESP32 → USB HID → Windows → 读回。

不依赖微信、不依赖 OCR、不依赖模板。用来回答一个唯一的问题：

    「PC 发出的指令，真的变成了 Windows 里的鼠标和键盘事件吗？」

测试内容：
1. **绝对鼠标**：移动到屏幕三个已知点，用 GetCursorPos 读回真实光标位置。
2. **鼠标点击**：把光标移到测试窗口中心并点击，窗口自己记录是否收到点击。
3. **HID 键盘**：向测试窗口输入 ``0123456789``，读回控件文本比对。

为什么用 Tk 窗口而不是记事本：不污染用户文件、不需要处理「是否保存」，
且能直接读回控件内容，闭环判定是确定性的。

注意：本测试会真实移动鼠标、真实按键。请在没有正在进行的微信操作时运行。
"""

from __future__ import annotations

import ctypes
import sys
import threading
import time
from ctypes import wintypes
from typing import Any

if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    _user32.GetCursorPos.restype = wintypes.BOOL


class HwTestError(RuntimeError):
    pass


def cursor_pos() -> tuple[int, int]:
    if sys.platform != "win32":
        raise HwTestError("光标读取仅支持 Windows")
    pt = wintypes.POINT()
    if not _user32.GetCursorPos(ctypes.byref(pt)):
        raise HwTestError(f"GetCursorPos 失败：{ctypes.get_last_error()}")
    return pt.x, pt.y


def _mouse_points(vx: int, vy: int, vw: int, vh: int) -> list[tuple[int, int]]:
    return [
        (vx + int(vw * 0.20), vy + int(vh * 0.20)),
        (vx + int(vw * 0.80), vy + int(vh * 0.80)),
        (vx + int(vw * 0.50), vy + int(vh * 0.50)),
    ]


def _tk_roundtrip(link, expected: str, timeout: float = 15.0) -> dict[str, Any]:
    import tkinter as tk

    result: dict[str, Any] = {"clicked": False, "typed": "", "error": None, "center": None}
    root = tk.Tk()
    root.title("wxai-hwtest · 可以关闭")
    root.geometry("520x260+220+180")
    root.attributes("-topmost", True)

    tip = tk.Label(root, text="wxAi 硬件闭环自检", font=("Microsoft YaHei", 14, "bold"))
    tip.pack(pady=(18, 4))
    entry = tk.Entry(root, font=("Consolas", 20), justify="center")
    entry.pack(padx=24, pady=12, fill="x")
    hint = tk.Label(root, text="正在测试鼠标与键盘，请勿操作…", fg="#888")
    hint.pack()

    def on_click(_event=None):
        result["clicked"] = True

    root.bind_all("<Button-1>", on_click)
    root.update()
    center = (
        root.winfo_rootx() + root.winfo_width() // 2,
        root.winfo_rooty() + root.winfo_height() // 2,
    )
    result["center"] = center

    def worker() -> None:
        try:
            time.sleep(0.7)
            # 1) 移到窗口中心并点击：同时验证绝对定位与点击
            link.move_abs(center[0], center[1], duration_ms=120)
            time.sleep(0.2)
            link.click("left")
            time.sleep(0.5)

            # 2) 聚焦输入框后逐字输入
            root.after(0, entry.focus_force)
            time.sleep(0.3)
            for ch in expected:
                link.key_tap(ch, [], hold_ms=45)
                time.sleep(0.07)
            time.sleep(0.5)
        except Exception as exc:  # noqa: BLE001
            result["error"] = str(exc)
        finally:
            try:
                root.after(0, root.quit)
            except Exception:  # noqa: BLE001
                pass

    threading.Thread(target=worker, name="hwtest-hid", daemon=True).start()
    root.after(int(timeout * 1000), root.quit)
    root.mainloop()
    try:
        result["typed"] = entry.get()
    except Exception:  # noqa: BLE001
        pass
    try:
        root.destroy()
    except Exception:  # noqa: BLE001
        pass
    return result


def run(link, expected: str = "0123456789", tolerance: int = 10) -> dict[str, Any]:
    """执行完整自检。调用方负责 connect/close；本函数只发动作并读回。"""
    from .capture import enable_dpi_awareness, virtual_screen

    enable_dpi_awareness()
    vx, vy, vw, vh = virtual_screen()
    if vw <= 0 or vh <= 0:
        raise HwTestError(f"虚拟桌面尺寸异常：{vx},{vy},{vw},{vh}")

    link.sync_screen()

    mouse: list[dict[str, Any]] = []
    for tx, ty in _mouse_points(vx, vy, vw, vh):
        link.move_abs(tx, ty, duration_ms=160)
        time.sleep(0.22)
        ax, ay = cursor_pos()
        err = max(abs(ax - tx), abs(ay - ty))
        mouse.append({"target": [tx, ty], "actual": [ax, ay], "err": err, "ok": err <= tolerance})

    ui = _tk_roundtrip(link, expected)
    keyboard_ok = ui["typed"] == expected
    mouse_ok = all(m["ok"] for m in mouse)
    click_ok = bool(ui["clicked"])
    ok = mouse_ok and click_ok and keyboard_ok and ui["error"] is None

    return {
        "ok": ok,
        "screen": [vx, vy, vw, vh],
        "mouse": mouse,
        "mouseOk": mouse_ok,
        "click": click_ok,
        "expected": expected,
        "typed": ui["typed"],
        "keyboardOk": keyboard_ok,
        "clickPoint": ui["center"],
        "error": ui["error"],
    }
