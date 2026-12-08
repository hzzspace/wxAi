"""OCR 适配与消息行重建。

生产推荐：RapidOCR（ONNX/CPU，中文好、部署简单）。
大模型 VLM 只做兜底，不参与每条消息的主链路，控制成本与延迟。

OCR 之后一定要做「行重建」：微信一条气泡可能被 OCR 拆成多个框，
必须按 y 聚类、按 x 排序合并，否则会把一句话拆成两条消息。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Protocol, Sequence

from .vision import Rect


@dataclass
class OcrItem:
    text: str
    rect: Rect
    conf: float = 0.0


@dataclass
class ChatLine:
    text: str
    rect: Rect
    is_self: bool = False
    conf: float = 0.0
    sender: str = ""

    @property
    def signature(self) -> str:
        return hashlib.sha1(f"{self.is_self}:{self.text}".encode("utf-8")).hexdigest()[:16]


class OcrEngine(Protocol):
    def read(self, frame) -> list[OcrItem]: ...


class RapidOcr:
    def __init__(self, min_conf: float = 0.85, det_limit_side_len: int = 640):
        from rapidocr_onnxruntime import RapidOCR

        try:
            # 640 在微信聊天字号上准确率与速度平衡较好（默认 960 约慢一倍）
            self.engine = RapidOCR(det_limit_side_len=det_limit_side_len)
        except TypeError:
            self.engine = RapidOCR()
        self.min_conf = min_conf

    def read(self, frame) -> list[OcrItem]:
        import numpy as np

        img = np.frombuffer(frame.bgra, dtype=np.uint8).reshape((frame.height, frame.width, 4))
        # RapidOCR 接受 BGR；丢 alpha。聊天文本都是水平的，关闭方向分类提速。
        bgr = img[:, :, :3]
        try:
            result, _ = self.engine(bgr, use_det=True, use_cls=False, use_rec=True)
        except TypeError:
            result, _ = self.engine(bgr)
        out: list[OcrItem] = []
        for box, text, score in result or []:
            if score < self.min_conf:
                continue
            xs = [p[0] for p in box]
            ys = [p[1] for p in box]
            x, y = int(min(xs)), int(min(ys))
            w, h = int(max(xs) - x), int(max(ys) - y)
            out.append(OcrItem(str(text).strip(), Rect(x, y, w, h), float(score)))
        return out


class MockOcr:
    """按脚本返回 OCR 结果；用于 pipeline 单测。"""

    def __init__(self, items: Sequence[OcrItem]):
        self.items = list(items)
        self.calls = 0

    def read(self, frame) -> list[OcrItem]:
        self.calls += 1
        return list(self.items)


def _v_overlap(a: Rect, b: Rect) -> bool:
    return not (a.y + a.h < b.y or b.y + b.h < a.y)


def _same_line(a: Rect, b: Rect, tol: int = 8) -> bool:
    return _v_overlap(a, b) or abs(a.cy - b.cy) <= tol


def rebuild_lines(
    items: Sequence[OcrItem],
    frame_width: int,
    frame_height: int,
    self_ratio: float = 0.62,
    min_conf: float = 0.0,
) -> list[ChatLine]:
    """把 OCR 框按行合并，并按左右判定「自己发的」。"""
    rows: list[list[OcrItem]] = []
    for it in sorted(items, key=lambda i: (i.rect.cy, i.rect.x)):
        if it.conf < min_conf or not it.text:
            continue
        placed = False
        for row in rows:
            if _same_line(row[-1].rect, it.rect):
                row.append(it)
                placed = True
                break
        if not placed:
            rows.append([it])

    lines: list[ChatLine] = []
    for row in rows:
        row.sort(key=lambda i: i.rect.x)
        text = " ".join(i.text for i in row).strip()
        if not text:
            continue
        x = min(i.rect.x for i in row)
        y = min(i.rect.y for i in row)
        right = max(i.rect.x + i.rect.w for i in row)
        bottom = max(i.rect.y + i.rect.h for i in row)
        rect = Rect(x, y, right - x, bottom - y)
        conf = min(i.conf for i in row)
        is_self = rect.cx > frame_width * self_ratio
        lines.append(ChatLine(text, rect, is_self, conf))
    return lines


def newest_foreign_line(lines: Sequence[ChatLine], seen: set[str]) -> ChatLine | None:
    for line in reversed(lines):
        if line.is_self:
            continue
        if line.signature in seen:
            continue
        return line
    return None


def last_self_text(lines: Sequence[ChatLine], limit: int = 3) -> str:
    own = [l.text for l in lines if l.is_self]
    return "\n".join(own[-limit:])
