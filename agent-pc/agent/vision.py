"""视觉定位：归一化坐标 + 锚点模板匹配。

铁律：
1. 永远不硬编码屏幕绝对坐标。窗口移动/缩放/换分辨率后，归一化坐标自动适配。
2. 匹配分数低于阈值 → 返回 None，调用方必须中止，**绝不盲点**。
3. 文字用 OCR，图标/按钮用模板匹配；两类结果都回到客户区像素坐标。

当前实现用 OpenCV（可选）。没装 cv2 时只有 MockMatcher 可用，便于联调。
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, Sequence

from .capture import Frame


@dataclass(frozen=True)
class NormRect:
    """相对窗口客户区的归一化矩形，取值 0~1。"""

    x: float
    y: float
    w: float
    h: float

    def clamp(self) -> "NormRect":
        x = min(max(self.x, 0.0), 1.0)
        y = min(max(self.y, 0.0), 1.0)
        w = min(max(self.w, 0.0), 1.0 - x)
        h = min(max(self.h, 0.0), 1.0 - y)
        return NormRect(x, y, w, h)

    def to_pixels(self, width: int, height: int) -> "Rect":
        r = self.clamp()
        x = round(r.x * width)
        y = round(r.y * height)
        return Rect(x, y, max(1, round(r.w * width)), max(1, round(r.h * height)))

    def center(self, width: int, height: int) -> tuple[int, int]:
        r = self.clamp()
        return round((r.x + r.w / 2) * width), round((r.y + r.h / 2) * height)


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    w: int
    h: int

    @property
    def cx(self) -> int:
        return self.x + self.w // 2

    @property
    def cy(self) -> int:
        return self.y + self.h // 2

    def contains(self, px: int, py: int) -> bool:
        return self.x <= px < self.x + self.w and self.y <= py < self.y + self.h


@dataclass
class Anchor:
    name: str
    template: str = ""
    roi: NormRect | None = None
    threshold: float = 0.85
    point: tuple[float, float] | None = None  # 归一化点，用于纯位置锚点
    description: str = ""


@dataclass
class Match:
    name: str
    score: float
    rect: Rect
    point: tuple[int, int]

    @property
    def ok(self) -> bool:
        return self.score >= 0


class Matcher(Protocol):
    def match(self, frame: Frame, anchor: Anchor) -> Match | None: ...


class MockMatcher:
    """联调用：按锚点名字返回预设分数/位置。"""

    def __init__(self, preset: dict[str, tuple[float, float, float]] | None = None):
        # name -> (score, nx, ny)
        self.preset = preset or {}

    def match(self, frame: Frame, anchor: Anchor) -> Match | None:
        if anchor.name not in self.preset:
            return None
        score, nx, ny = self.preset[anchor.name]
        if score < anchor.threshold:
            return None
        x, y = round(nx * frame.width), round(ny * frame.height)
        return Match(anchor.name, score, Rect(x - 8, y - 8, 16, 16), (x, y))


class CvMatcher:
    """OpenCV 模板匹配。模板应来自同一微信版本、同一缩放比例。"""

    def __init__(self, template_dir: str | Path = "templates"):
        self.template_dir = Path(template_dir)
        self._cache: dict[str, object] = {}

    def _load(self, name: str):
        import cv2

        if name not in self._cache:
            path = self.template_dir / name
            img = cv2.imread(str(path), cv2.IMREAD_COLOR)
            if img is None:
                raise FileNotFoundError(f"模板不存在或无法读取：{path}")
            self._cache[name] = img
        return self._cache[name]

    def match(self, frame: Frame, anchor: Anchor) -> Match | None:
        import cv2
        import numpy as np

        if not anchor.template:
            if anchor.point is None:
                return None
            x, y = round(anchor.point[0] * frame.width), round(anchor.point[1] * frame.height)
            return Match(anchor.name, 1.0, Rect(x - 4, y - 4, 8, 8), (x, y))

        img = np.frombuffer(frame.bgra, dtype=np.uint8).reshape((frame.height, frame.width, 4))
        gray = cv2.cvtColor(img, cv2.COLOR_BGRA2GRAY)
        tpl = cv2.cvtColor(self._load(anchor.template), cv2.COLOR_BGR2GRAY)

        roi = anchor.roi.to_pixels(frame.width, frame.height) if anchor.roi else Rect(0, 0, frame.width, frame.height)
        crop = gray[roi.y : roi.y + roi.h, roi.x : roi.x + roi.w]
        if crop.shape[0] < tpl.shape[0] or crop.shape[1] < tpl.shape[1]:
            return None

        res = cv2.matchTemplate(crop, tpl, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, max_loc = cv2.minMaxLoc(res)
        if max_val < anchor.threshold:
            return None
        x = roi.x + max_loc[0]
        y = roi.y + max_loc[1]
        h, w = tpl.shape[:2]
        return Match(anchor.name, float(max_val), Rect(x, y, w, h), (x + w // 2, y + h // 2))


def locate(
    matcher: Matcher,
    frame: Frame,
    anchor: Anchor,
    screen_origin: tuple[int, int] = (0, 0),
) -> Match | None:
    """返回的 point 已加上窗口客户区在屏幕上的原点，可直接发给 HID。"""
    m = matcher.match(frame, anchor)
    if m is None or m.score < anchor.threshold:
        return None
    m.point = (m.point[0] + screen_origin[0], m.point[1] + screen_origin[1])
    return m


# ---------------------------------------------------------------------------
# 拟人化轨迹
# ---------------------------------------------------------------------------

def bezier_points(
    start: tuple[float, float],
    end: tuple[float, float],
    steps: int = 30,
    curvature: float = 0.18,
    jitter: float = 0.6,
    rng: random.Random | None = None,
) -> list[tuple[int, int]]:
    rng = rng or random.Random()
    (x0, y0), (x2, y2) = start, end
    dx, dy = x2 - x0, y2 - y0
    length = math.hypot(dx, dy) or 1.0
    # 垂直方向偏移，形成轻微弧线
    ox, oy = -dy / length, dx / length
    bend = rng.uniform(-curvature, curvature) * length
    c1 = (x0 + dx * 0.33 + ox * bend, y0 + dy * 0.33 + oy * bend)
    c2 = (x0 + dx * 0.66 + ox * bend * 0.6, y0 + dy * 0.66 + oy * bend * 0.6)

    out: list[tuple[int, int]] = []
    for i in range(1, steps + 1):
        t = i / steps
        mt = 1 - t
        x = mt**3 * x0 + 3 * mt**2 * t * c1[0] + 3 * mt * t**2 * c2[0] + t**3 * x2
        y = mt**3 * y0 + 3 * mt**2 * t * c1[1] + 3 * mt * t**2 * c2[1] + t**3 * y2
        if i < steps:
            x += rng.uniform(-jitter, jitter)
            y += rng.uniform(-jitter, jitter)
        out.append((round(x), round(y)))
    out[-1] = (round(x2), round(y2))
    return out


def normalize_point(x: int, y: int, frame: Frame) -> tuple[float, float]:
    return x / max(1, frame.width), y / max(1, frame.height)


def denormalize_point(nx: float, ny: float, frame: Frame) -> tuple[int, int]:
    return round(nx * frame.width), round(ny * frame.height)


def clamp_point(x: int, y: int, frame: Frame, inset: int = 2) -> tuple[int, int]:
    return (
        min(max(x, inset), max(inset, frame.width - inset - 1)),
        min(max(y, inset), max(inset, frame.height - inset - 1)),
    )


def seq_center(rects: Sequence[Rect]) -> tuple[int, int]:
    if not rects:
        return 0, 0
    return (
        round(sum(r.cx for r in rects) / len(rects)),
        round(sum(r.cy for r in rects) / len(rects)),
    )
