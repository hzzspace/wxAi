"""指针自动校准：不需要人点屏幕。

原理：
1. `home` 把 iOS 指针推到右上角；
2. 依次发出几组已知计数（上左 / 下左 / 下右），每一步都从画面里识别红色指针的真实像素；
3. 用「计数 → 像素」的 4 个点写入校准锚点，后续 home → 按计数移动 → 点击。

指针加速仍然存在，所以锚点用快速移动（step=64）采样；运行时也用同样的速度，
误差主要在屏幕边缘，重要的小目标再配合闭环修正。
"""

from __future__ import annotations

import json
import logging
import time
import urllib.request
from typing import Any

from .calib import Calib

log = logging.getLogger("wxai.autocalib")

AUTO_PREFIX = "auto_"


def _post(url: str, body: dict | None = None, timeout: float = 3.0) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(body or {}, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _get(url: str, timeout: float = 3.0) -> dict:
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def cursor_at(base: str, device: str, hint: tuple[float, float] | None, timeout: float = 3.0) -> dict | None:
    body = {"x": hint[0], "y": hint[1]} if hint else {}
    try:
        obj = _post(f"{base}/api/v1/ios/{device}/cursor", body, timeout)
    except Exception as exc:  # noqa: BLE001
        log.debug("读取指针失败：%s", exc)
        return None
    if obj.get("stale") or obj.get("cached"):
        return None
    data = obj.get("data")
    return data if isinstance(data, dict) else None


def detect(
    link: Any,
    base: str,
    device: str,
    hint: tuple[float, float],
    tries: int = 10,
) -> dict | None:
    for _ in range(tries):
        time.sleep(0.18)
        got = cursor_at(base, device, hint)
        if got:
            return got
        try:
            link.move_rel(1, 0)
            link.move_rel(-1, 0)
        except Exception:  # noqa: BLE001
            pass
    return None


def _screen(base: str, device: str) -> tuple[int, int]:
    try:
        obj = _get(f"{base}/api/v1/ios/{device}/status")
        d = obj.get("data") or {}
        return int(d.get("width") or 0), int(d.get("height") or 0)
    except Exception:  # noqa: BLE001
        return 0, 0


def auto_calibrate(
    link: Any,
    calib: Calib,
    base: str = "http://127.0.0.1:8000",
    device: str = "iphone12",
    moves: tuple[tuple[int, int], ...] = ((-320, 0), (-320, 520), (300, 520), (0, 260)),
    busy_seconds: float = 0.5,
) -> dict:
    """执行 4 点自动校准并把 auto_* 锚点写入 calib。返回摘要。

    每个点都从 home 出发做一次**单方向**移动，保证「计数 → 像素」的样本不
    受往返/边缘夹紧影响。
    """
    from . import activity

    activity.note_calib(float(busy_seconds))
    w, h = _screen(base, device)
    if w <= 0 or h <= 0:
        return {"ok": False, "error": "拿不到画面尺寸"}

    link.home()
    p0 = detect(link, base, device, (w - 30, 25))
    if p0 is None:
        return {"ok": False, "error": "home 后没找到红色指针（手机是否锁屏/指针已隐藏？）"}

    points: list[tuple[int, int, dict]] = [(0, 0, p0)]
    hints = [
        (30, 30),                    # 左上
        (30, max(30, h - 140)),      # 左下
        (w - 30, max(30, h - 140)),  # 右下
        (w - 30, h // 2),            # 右中（补纵向中间点）
    ]
    for (dx, dy), hint in zip(moves, hints):
        link.home()
        link.move_slow(dx, dy, step=64, delay_ms=4)
        got = detect(link, base, device, hint)
        if got:
            points.append((dx, dy, got))

    # 去重/校验：至少 3 个点，且横向/纵向跨度够大
    by_vec = {(dx, dy): p for dx, dy, p in points}
    left = by_vec.get((-320, 0))
    bottom = by_vec.get((-320, 520))
    snapped: list[tuple[int, int, dict]] = []
    for dx, dy, p in points:
        if left is not None and abs(p["x"] - left["x"]) <= 15:
            dx = -320
        elif abs(p["x"] - p0["x"]) <= 15:
            dx = 0
        if bottom is not None and abs(p["y"] - bottom["y"]) <= 15:
            dy = 520
        elif abs(p["y"] - p0["y"]) <= 15:
            dy = 0
        snapped.append((dx, dy, p))

    unique: list[tuple[int, int, dict]] = []
    for cdx, cdy, p in snapped:
        if any(abs(p["x"] - q["x"]) < 6 and abs(p["y"] - q["y"]) < 6 for _, _, q in unique):
            continue
        unique.append((cdx, cdy, p))
    xs = [p["x"] for _, _, p in unique]
    ys = [p["y"] for _, _, p in unique]
    if len(unique) < 3 or (max(xs) - min(xs)) < w * 0.15 or (max(ys) - min(ys)) < h * 0.15:
        link.home()
        return {
            "ok": False,
            "error": f"指针检测点不足（{len(unique)} 个，跨度 {max(xs)-min(xs)}x{max(ys)-min(ys)}）",
        }

    names = ["auto_tr", "auto_tl", "auto_bl", "auto_br", "auto_mr"]
    calib.anchors = [a for a in calib.anchors if not a.name.startswith(AUTO_PREFIX)]
    for i, (cdx, cdy, p) in enumerate(unique):
        name = names[i] if i < len(names) else f"{AUTO_PREFIX}{i}"
        calib.set_anchor(name, p["x"], p["y"], cdx, cdy)
    calib.width = w
    calib.height = h
    calib.save()
    link.home()
    log.info(
        "指针自动校准完成：%d 点，%dx%d，anchors=%s",
        len(unique), w, h,
        [(a.name, a.px, a.py, a.dx, a.dy) for a in calib.anchors if a.name.startswith(AUTO_PREFIX)],
    )
    return {"ok": True, "points": len(unique), "width": w, "height": h,
            "anchors": [{"name": a.name, "px": a.px, "py": a.py, "dx": a.dx, "dy": a.dy}
                        for a in calib.anchors if a.name.startswith(AUTO_PREFIX)]}
