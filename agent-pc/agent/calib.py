"""指针校准：把「屏幕像素坐标」映射成「从归位点出发的相对计数」。

ESP32 在 iPhone 上是相对鼠标，iOS 还有指针加速，所以做不到真正的绝对定位。
做法（按需求）：

1. 先 `home`：把指针连续推到左上角，得到一个确定的起点；
2. 在控制台里点选目标像素、用方向键慢慢把指针挪到目标上，记录
   `(px, py) -> (dx, dy)`；
3. 运行时按锚点做分段线性插值，得到任意像素相对起点的计数，
   `home -> move_slow(dx,dy) -> click`。

锚点越多越准；至少两个（上下分布）才能插值。
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field
from pathlib import Path

log = logging.getLogger("wxai.calib")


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
        return cls(
            path=p,
            width=int(raw.get("width", 0)),
            height=int(raw.get("height", 0)),
            anchors=anchors,
        )

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "width": int(self.width),
            "height": int(self.height),
            "anchors": [asdict(a) for a in self.anchors],
        }
        self.path.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")

    def set_anchor(self, name: str, px: int, py: int, dx: int, dy: int) -> Anchor:
        a = Anchor(name or f"p{len(self.anchors)}", int(px), int(py), int(dx), int(dy))
        self.anchors = [x for x in self.anchors if x.name != a.name]
        self.anchors.append(a)
        self.save()
        return a

    def remove_anchor(self, name: str) -> bool:
        before = len(self.anchors)
        self.anchors = [x for x in self.anchors if x.name != name]
        if len(self.anchors) != before:
            self.save()
            return True
        return False

    def ready(self) -> bool:
        return len(self.anchors) >= 1

    # ------------------------------------------------------------------ 映射
    @staticmethod
    def _interp(points: list[tuple[float, float]], value: float) -> float | None:
        """一维分段线性插值；两端做斜率延拓（避免屏幕边缘点不到）。"""
        if not points:
            return None
        # 同一像素可能被多个锚点重复记录（例如 4 点校准的左右边缘），
        # 先去重，否则端点斜率会退化成常数，屏幕最底部/最右侧永远点不到。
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
