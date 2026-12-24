"""视觉与 OCR 基础：Frame/Rect、裁剪、RapidOCR 封装、聊天行重建/气泡合并/发送人标注。"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Sequence

from .logs import get_log

log = get_log("OCR")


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
class Frame:
    width: int
    height: int
    bgra: bytes
    ts: float = 0.0
    seq: int = 0

    def bgr(self):
        import numpy as np

        img = np.frombuffer(self.bgra, dtype=np.uint8).reshape((self.height, self.width, 4))
        return img[:, :, :3]


def frame_from_jpeg(jpeg: bytes, seq: int = 0, ts: float = 0.0) -> Frame:
    import cv2
    import numpy as np

    img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    if img is None or img.size == 0:
        raise ValueError("JPEG 解码失败")
    bgra = cv2.cvtColor(img, cv2.COLOR_BGR2BGRA)
    return Frame(img.shape[1], img.shape[0], bgra.tobytes(), ts, seq)


def crop_frame(frame: Frame, rect: Rect) -> Frame:
    import numpy as np

    x0 = max(0, int(rect.x))
    y0 = max(0, int(rect.y))
    x1 = min(frame.width, int(rect.x + rect.w))
    y1 = min(frame.height, int(rect.y + rect.h))
    if x1 <= x0 or y1 <= y0:
        return Frame(1, 1, b"\x00\x00\x00\x00", frame.ts, frame.seq)
    img = np.frombuffer(frame.bgra, dtype=np.uint8).reshape((frame.height, frame.width, 4))
    sub = img[y0:y1, x0:x1].copy()
    return Frame(x1 - x0, y1 - y0, sub.tobytes(), frame.ts, frame.seq)


# --------------------------------------------------------------------------- OCR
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


class RapidOcrEngine:
    def __init__(self, det_limit: int = 960, min_conf: float = 0.80):
        from rapidocr_onnxruntime import RapidOCR

        self.det_limit = int(det_limit)
        self.min_conf = float(min_conf)
        try:
            self.engine = RapidOCR(det_limit_side_len=self.det_limit)
        except TypeError:
            self.engine = RapidOCR()

    def read(self, frame: Frame) -> list[OcrItem]:
        import numpy as np

        img = np.frombuffer(frame.bgra, dtype=np.uint8).reshape((frame.height, frame.width, 4))
        bgr = np.ascontiguousarray(img[:, :, :3])
        try:
            result, _ = self.engine(bgr, use_det=True, use_cls=False, use_rec=True)
        except TypeError:
            result, _ = self.engine(bgr)
        out: list[OcrItem] = []
        for box, text, score in result or []:
            if float(score) < self.min_conf:
                continue
            xs = [p[0] for p in box]
            ys = [p[1] for p in box]
            x, y = int(min(xs)), int(min(ys))
            w, h = int(max(xs) - x), int(max(ys) - y)
            t = str(text).strip()
            if t:
                out.append(OcrItem(t, Rect(x, y, w, h), float(score)))
        return out


# --------------------------------------------------------------------------- lines
def _v_overlap(a: Rect, b: Rect) -> bool:
    return not (a.y + a.h < b.y or b.y + b.h < a.y)


def _same_line(a: Rect, b: Rect, tol: int = 8) -> bool:
    return _v_overlap(a, b) or abs(a.cy - b.cy) <= tol


def rebuild_lines(
    items: Sequence[OcrItem],
    frame_width: int,
    frame_height: int,
    self_ratio: float = 0.56,
    min_conf: float = 0.0,
) -> list[ChatLine]:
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
        lines.append(ChatLine(text, rect, rect.cx > frame_width * self_ratio, conf))
    return lines


def merge_bubbles(lines: Sequence[ChatLine], x_tol: int = 28, gap: int = 16) -> list[ChatLine]:
    out: list[ChatLine] = []
    for ln in lines:
        if out:
            prev = out[-1]
            same_side = prev.is_self == ln.is_self
            gap_y = ln.rect.y - (prev.rect.y + prev.rect.h)
            if same_side and abs(ln.rect.x - prev.rect.x) <= x_tol and -2 <= gap_y <= gap:
                x = min(prev.rect.x, ln.rect.x)
                y = prev.rect.y
                right = max(prev.rect.x + prev.rect.w, ln.rect.x + ln.rect.w)
                bottom = max(prev.rect.y + prev.rect.h, ln.rect.y + ln.rect.h)
                out[-1] = ChatLine(
                    prev.text + "\n" + ln.text,
                    Rect(x, y, right - x, bottom - y),
                    prev.is_self,
                    min(prev.conf, ln.conf),
                    prev.sender,
                )
                continue
        out.append(ln)
    return out


def _is_sender_label(ln: ChatLine, nxt: ChatLine | None) -> bool:
    """判断一行是否像「发送者昵称」标签：更矮、单行短、紧贴同侧下一条消息、不是 @ 触发文本。"""
    if ln.is_self or nxt is None or nxt.is_self:
        return False
    t = ln.text.strip()
    if not t or t.startswith("@") or t.startswith("＠"):
        return False
    if len(t) > 16:
        return False
    # 昵称字号比消息正文小一号（相对高度判断，分辨率无关）
    if not (ln.rect.h <= nxt.rect.h * 0.9 or ln.rect.h <= max(10, nxt.rect.h - 3)):
        return False
    gap = nxt.rect.y - (ln.rect.y + ln.rect.h)
    return 0 <= gap <= max(14, int(nxt.rect.h * 1.5)) and abs(nxt.rect.x - ln.rect.x) <= 28


def attach_sender_labels(lines: Sequence[ChatLine]) -> list[ChatLine]:
    """把左侧消息上方的「发送者昵称」记到消息上。"""
    out: list[ChatLine] = []
    for i, ln in enumerate(lines):
        nxt = lines[i + 1] if i + 1 < len(lines) else None
        if _is_sender_label(ln, nxt):
            if not nxt.sender:
                nxt.sender = ln.text.strip().strip("：:").strip()
            continue
        out.append(ln)
    return out


_TIME_RE = re.compile(
    r"^("
    r"\d{1,2}:\d{2}"
    r"|(星期|周)[一二三四五六日天].*"
    r"|(昨天|今天|前天).*"
    r"|\d{4}年\d{1,2}月\d{1,2}日.*"
    r"|以下为新消息"
    r"|查看更多消息"
    r")$"
)


def strip_noise(lines: Sequence[ChatLine]) -> list[ChatLine]:
    out = []
    for ln in lines:
        text = ln.text.strip()
        if not text or _TIME_RE.match(text) or "撤回了一条消息" in text:
            continue
        out.append(ln)
    return out


def parse_chat_lines(items: Sequence[OcrItem], frame_width: int, frame_height: int, min_conf: float = 0.0) -> list[ChatLine]:
    lines = rebuild_lines(items, frame_width, frame_height, 0.56, min_conf)
    lines = strip_noise(lines)
    lines = attach_sender_labels(lines)
    lines = merge_bubbles(lines)
    return lines
