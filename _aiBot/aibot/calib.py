"""指针校准：像素坐标 ↔ 从右上角归位点出发的鼠标计数；含自动校准（红点采样）。

指针移动特性（实测 379×821 画面）：
- `home` 把指针推到右上角固定位置（≈ (w-16, 18)）；
- `move_slow(step=16, delay=8)` 近似线性：约 0.93 像素/计数，适合定位与闭环修正；
- 小步校正（单次 ≤ 40 计数）误差 1~3px。
"""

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
FAST_STEP = 16
FAST_DELAY = 8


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
        return len(self.anchors) >= 2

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
def _cursor_at(link: Any, hub: Any, hint: tuple[float, float] | None, settle: float = 0.34, timeout: float = 1.0) -> dict | None:
    """等待 HID 生效并取稳定后的红点位置。"""
    time.sleep(settle)
    t0 = time.time()
    last = None
    same = 0
    while time.time() - t0 < timeout:
        got = cursor.detect(hub.latest_jpeg(), hint)
        if got:
            p = (got["x"], got["y"])
            if last is not None and abs(p[0] - last[0]) <= 1 and abs(p[1] - last[1]) <= 1:
                same += 1
                if same >= 2:
                    return got
            else:
                same = 0
            last = p
        time.sleep(0.06)
    if last is not None:
        got = cursor.detect(hub.latest_jpeg(), hint)
        if got:
            return got
    return None


def auto_calibrate(
    link: Any,
    hub: Any,
    calib_path: Path,
    mod_log: Any = None,
) -> dict:
    """home → 单轴采样 5 点（右上/左上/右上偏下/中下/右下）→ 写 auto_* 锚点。"""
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
    p0 = _cursor_at(link, hub, (w - 30, 25), settle=0.30)
    if p0 is None:
        return {"ok": False, "error": "home 后没找到红色指针（手机锁屏/指针隐藏/ESP32 未连）"}
    if p0["x"] < w * 0.75 or p0["y"] > h * 0.15:
        return {"ok": False, "error": f"home 后指针位置异常 ({p0['x']},{p0['y']})，期望在右上角"}

    # 单轴采样，线性映射更干净（避免斜向移动的加速度交叉耦合）
    samples = [
        (-180, 0, "左中上", "auto_x1"),
        (-330, 0, "左上角", "auto_x2"),
        (0, 180, "右中上", "auto_y1"),
        (0, 360, "右中", "auto_y2"),
        (0, 520, "右下", "auto_y3"),
    ]
    anchors: list[tuple[str, int, int, int, int]] = [("auto_tr", p0["x"], p0["y"], 0, 0)]
    for dx, dy, label, name in samples:
        try:
            link.home()
            time.sleep(0.12)
            link.move_slow(dx, dy, step=FAST_STEP, delay_ms=FAST_DELAY)
        except Exception as exc:  # noqa: BLE001
            if mlog:
                mlog.warn(f"校准采样「{label}」移动失败：{exc}")
            continue
        pred_x = max(24, min(w - 24, int(p0["x"] + 0.93 * dx)))
        pred_y = max(24, min(h - 24, int(p0["y"] + 0.93 * dy)))
        got = _cursor_at(link, hub, (pred_x, pred_y))
        if got is None:
            if mlog:
                mlog.warn(f"采样「{label}」未识别到指针")
            continue
        if abs(got["x"] - pred_x) > w * 0.30 or abs(got["y"] - pred_y) > h * 0.30:
            if mlog:
                mlog.warn(f"采样「{label}」位置异常 ({got['x']},{got['y']})，期望≈({pred_x},{pred_y})")
            continue
        anchors.append((name, got["x"], got["y"], dx, dy))
        if mlog:
            mlog.info(f"采样 {label}：像素({got['x']},{got['y']}) ← 计数({dx},{dy})")

    if len(anchors) < 4:
        try:
            link.home()
        except Exception:  # noqa: BLE001
            pass
        return {"ok": False, "error": f"有效采样点不足（{len(anchors)} 个）"}

    calib = Calib.load(calib_path)
    calib.anchors = [a for a in calib.anchors if not a.name.startswith(AUTO_PREFIX)]
    for name, px, py, dx, dy in anchors:
        calib.anchors.append(Anchor(name, int(px), int(py), int(dx), int(dy)))
    calib.width = w
    calib.height = h
    calib.save()
    try:
        link.home()
    except Exception:  # noqa: BLE001
        pass
    if mlog:
        mlog.ok(f"自动校准完成：{len(anchors)} 点，基准 {w}×{h}，已保存")
    return {
        "ok": True,
        "points": len(anchors),
        "width": w,
        "height": h,
        "anchors": [
            {"name": a.name, "px": a.px, "py": a.py, "dx": a.dx, "dy": a.dy}
            for a in calib.anchors
            if a.name.startswith(AUTO_PREFIX)
        ],
    }
