"""指针校准：像素坐标 ↔ 从归位点出发的鼠标计数；含自动校准（4~5 点红点采样）。"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from . import cursor

log = logging.getLogger("aibot.calib")

AUTO_PREFIX = "auto_"


@dataclass
class Anchor:
    name: str
    px: int
    py: int
    dx: int
    dy: int


@dataclass
class Calib:
    path: Path
    width: int = 0
    height: int = 0
    anchors: list[Anchor] = field(default_factory=list)

    @classmethod
    def load(cls, path: str | Path) -> "Calib":
        p = Path(path)
        if not p.exists():
            return cls(path=p)
        try:
            raw = json.loads(p.read_text("utf-8"))
        except Exception as exc:  # noqa: BLE001
            log.warning("校准文件读取失败：%s", exc)
            return cls(path=p)
        anchors = []
        for a in raw.get("anchors") or []:
            try:
                anchors.append(
                    Anchor(
                        str(a.get("name") or ""),
                        int(a.get("px", 0)),
                        int(a.get("py", 0)),
                        int(a.get("dx", 0)),
                        int(a.get("dy", 0)),
                    )
                )
            except (TypeError, ValueError):
                continue
        return cls(p, int(raw.get("width", 0)), int(raw.get("height", 0)), anchors)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {"width": int(self.width), "height": int(self.height), "anchors": [asdict(a) for a in self.anchors]}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
        tmp.replace(self.path)

    def set_anchor(self, name: str, px: int, py: int, dx: int, dy: int) -> Anchor:
        a = Anchor(name or f"p{len(self.anchors)}", int(px), int(py), int(dx), int(dy))
        self.anchors = [x for x in self.anchors if x.name != a.name]
        self.anchors.append(a)
        self.save()
        return a

    def ready(self) -> bool:
        return len(self.anchors) >= 1

    @staticmethod
    def _interp(points: list[tuple[float, float]], value: float) -> float | None:
        if not points:
            return None
        dedup: dict[float, float] = {}
        for px, dx in points:
            dedup.setdefault(float(px), float(dx))
        pts = sorted(dedup.items())
        if len(pts) == 1:
            return pts[0][1]
        if value <= pts[0][0]:
            (x0, y0), (x1, y1) = pts[0], pts[1]
        elif value >= pts[-1][0]:
            (x0, y0), (x1, y1) = pts[-2], pts[-1]
        else:
            x0 = y0 = x1 = y1 = 0.0
            for i in range(len(pts) - 1):
                if pts[i][0] <= value <= pts[i + 1][0]:
                    (x0, y0), (x1, y1) = pts[i], pts[i + 1]
                    break
        if x1 == x0:
            return y0
        return y0 + (y1 - y0) * (value - x0) / (x1 - x0)

    def counts_for(self, px: int, py: int) -> tuple[int, int] | None:
        if not self.anchors:
            return None
        xs = [(a.px, a.dx) for a in self.anchors]
        ys = [(a.py, a.dy) for a in self.anchors]
        dx = self._interp(xs, float(px))
        dy = self._interp(ys, float(py))
        if dx is None or dy is None:
            return None
        return int(round(dx)), int(round(dy))

    def summary(self) -> dict:
        return {
            "width": self.width,
            "height": self.height,
            "anchors": [asdict(a) for a in self.anchors],
            "ready": self.ready(),
        }


# --------------------------------------------------------------------------- 自动校准
def _detect_cursor(link, hub, hint: tuple[float, float] | None, tries: int = 10) -> dict | None:
    for _ in range(tries):
        time.sleep(0.16)
        jpeg, _meta = hub.latest()
        got = cursor.detect(jpeg, hint)
        if got:
            return got
        try:
            link.move_rel(1, 0)
            link.move_rel(-1, 0)
        except Exception:  # noqa: BLE001
            pass
    return None


def auto_calibrate(
    link: Any,
    hub: Any,
    calib_path: Path,
    mod_log: Any = None,
    moves: tuple[tuple[int, int], ...] = ((-320, 0), (-320, 520), (300, 520), (0, 260)),
) -> dict:
    """home + 单方向移动采样，把 auto_tr/tl/bl/br/mr 锚点写入 calib.json。"""
    mlog = mod_log
    if mlog is not None:
        mlog.step("开始自动校准：归位到右上角…")
    jpeg, meta = hub.latest()
    w, h = int(meta.get("width") or 0), int(meta.get("height") or 0)
    if not jpeg or w <= 0 or h <= 0:
        return {"ok": False, "error": "拿不到画面（等待 Mirrorfox 画面）"}
    try:
        link.home()
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"ESP32 home 失败：{exc}"}
    p0 = _detect_cursor(link, hub, (w - 30, 25))
    if p0 is None:
        return {"ok": False, "error": "home 后没找到红色指针（手机是否锁屏/指针已隐藏？）"}

    points: list[tuple[int, int, dict]] = [(0, 0, p0)]
    hints = [
        (30, 30),
        (30, max(30, h - 140)),
        (w - 30, max(30, h - 140)),
        (w - 30, h // 2),
    ]
    labels = ["左上", "左下", "右下", "右中"]
    for idx, ((dx, dy), hint) in enumerate(zip(moves, hints)):
        try:
            link.home()
            link.move_slow(dx, dy, step=64, delay_ms=4)
        except Exception as exc:  # noqa: BLE001
            if mlog:
                mlog.warn(f"校准采样 {labels[idx]} 失败：{exc}")
            continue
        got = _detect_cursor(link, hub, hint)
        if got:
            points.append((dx, dy, got))
            if mlog:
                mlog.info(f"采样 {labels[idx]}：像素({got['x']},{got['y']}) ← 计数({dx},{dy})")
        else:
            if mlog:
                mlog.warn(f"采样 {labels[idx]} 未找到红点")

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
        try:
            link.home()
        except Exception:  # noqa: BLE001
            pass
        return {
            "ok": False,
            "error": f"指针检测点不足（{len(unique)} 个，跨度 {max(xs) - min(xs)}x{max(ys) - min(ys)}）",
        }

    calib = Calib.load(calib_path)
    names = ["auto_tr", "auto_tl", "auto_bl", "auto_br", "auto_mr"]
    calib.anchors = [a for a in calib.anchors if not a.name.startswith(AUTO_PREFIX)]
    for i, (cdx, cdy, p) in enumerate(unique):
        name = names[i] if i < len(names) else f"{AUTO_PREFIX}{i}"
        calib.anchors.append(Anchor(name, int(p["x"]), int(p["y"]), int(cdx), int(cdy)))
    calib.width = w
    calib.height = h
    calib.save()
    try:
        link.home()
    except Exception:  # noqa: BLE001
        pass
    if mlog:
        mlog.ok(f"自动校准完成：{len(unique)} 点，基准 {w}×{h}，已保存")
    return {
        "ok": True,
        "points": len(unique),
        "width": w,
        "height": h,
        "anchors": [{"name": a.name, "px": a.px, "py": a.py, "dx": a.dx, "dy": a.dy} for a in calib.anchors if a.name.startswith(AUTO_PREFIX)],
    }
