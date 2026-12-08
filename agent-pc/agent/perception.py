"""微信 4.x 结构化感知：ROI 精准 OCR + 变化检测 + 气泡/会话解析。

设计目标（按重要性排序）：
1. **只看需要看的区域**：标题、聊天区、会话列表分别裁剪 OCR，避免整窗 OCR。
2. **没变化就不 OCR**：每个 ROI 做 4px 抽样帧差，空闲轮询成本接近 0。
3. **左右分流**：聊天区左侧=对方消息（重点），右侧=自己消息（默认可关闭）。
4. **多行气泡合并**：同一侧、同一 x、纵向间距小的 OCR 行合成一条消息。
5. **会话列表三段式**：头像/图标 | 名称 + 消息片段 | 时间 + 免打扰。

这里只做「读」，不做任何点击/发送；坐标全部返回客户区坐标系。
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from typing import Sequence

from .capture import Frame, crop_frame
from .ocr import ChatLine, OcrItem, rebuild_lines
from .vision import Rect

log = logging.getLogger("wxai.perception")


# ---------------------------------------------------------------------------
# 帧差：ROI 没变就不跑 OCR
# ---------------------------------------------------------------------------


class RoiWatcher:
    """按 ROI 抽样比较灰度差，判断是否需要重新 OCR。"""

    def __init__(self, step: int = 4, threshold: float = 2.0):
        self.step = max(1, step)
        self.threshold = threshold
        self._last: dict[str, "object"] = {}

    def _sample(self, frame: Frame, rect: Rect):
        import numpy as np

        x0 = max(0, rect.x)
        y0 = max(0, rect.y)
        x1 = min(frame.width, rect.x + rect.w)
        y1 = min(frame.height, rect.y + rect.h)
        if x1 <= x0 or y1 <= y0:
            return None
        arr = np.frombuffer(frame.bgra, dtype=np.uint8).reshape((frame.height, frame.width, 4))
        # 只取 B 通道 + 抽样，足够判断画面是否变化，成本极低
        sample = arr[y0:y1:self.step, x0:x1:self.step, 0].astype(np.int16)
        return sample, x0, y0

    def changed(self, key: str, frame: Frame, rect: Rect) -> bool:
        import numpy as np

        got = self._sample(frame, rect)
        if got is None:
            return True
        sample, _, _ = got
        prev = self._last.get(key)
        self._last[key] = sample
        if prev is None or getattr(prev, "shape", None) != sample.shape:
            return True
        return bool((np.abs(sample - prev) > 8).sum() > 8)

    def changed_region(self, key: str, frame: Frame, rect: Rect) -> Rect | None:
        """返回发生变化的子区域；没变化返回 None，第一次调用返回整个 rect。"""
        import numpy as np

        got = self._sample(frame, rect)
        if got is None:
            return None
        sample, x0, y0 = got
        prev = self._last.get(key)
        self._last[key] = sample
        if prev is None or getattr(prev, "shape", None) != sample.shape:
            return rect
        diff = np.abs(sample - prev)
        mask = diff > 14
        if int(mask.sum()) < 30:
            return None
        rows = np.where(mask.any(axis=1))[0]
        cols = np.where(mask.any(axis=0))[0]
        if len(rows) == 0 or len(cols) == 0:
            return None
        rx0 = max(rect.x, x0 + int(cols[0]) * self.step)
        ry0 = max(rect.y, y0 + int(rows[0]) * self.step)
        rx1 = min(rect.x + rect.w, x0 + (int(cols[-1]) + 1) * self.step)
        ry1 = min(rect.y + rect.h, y0 + (int(rows[-1]) + 1) * self.step)
        return Rect(rx0, ry0, max(1, rx1 - rx0), max(1, ry1 - ry0))

    def reset(self) -> None:
        self._last.clear()


# ---------------------------------------------------------------------------
# 聊天区：左/右分流 + 多行合并
# ---------------------------------------------------------------------------


def merge_bubbles(lines: Sequence[ChatLine], x_tol: int = 28, gap: int = 14) -> list[ChatLine]:
    """把同一气泡内的多行 OCR 结果合并成一条消息。

    判据：同一侧、左边界接近、上一行底部到下一行顶部的间距足够小。
    """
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


def strip_sender_labels(lines: Sequence[ChatLine]) -> list[ChatLine]:
    """去掉左侧消息上方的「发送者昵称」/时间分隔行。

    只在「短、矮、后面紧跟着同侧内容」时判定为昵称；真实短消息即使被误删，
    也不会命中触发词，因此对主链路安全。
    """
    out: list[ChatLine] = []
    for i, ln in enumerate(lines):
        nxt = lines[i + 1] if i + 1 < len(lines) else None
        if (
            not ln.is_self
            and nxt is not None
            and not nxt.is_self
            and len(ln.text) <= 16
            and ln.rect.h <= 26
            and 0 <= (nxt.rect.y - (ln.rect.y + ln.rect.h)) <= 24
            and abs(nxt.rect.x - ln.rect.x) <= 26
        ):
            continue
        out.append(ln)
    return out


def attach_sender_labels(lines: Sequence[ChatLine]) -> list[ChatLine]:
    """把左侧消息上方的「发送者昵称」记到消息上，而不是直接丢掉。

    判定条件与 strip_sender_labels 一致（短、矮、紧贴下一条同侧消息），
    这样反 @ 时能拿到发送者；误判最多只是昵称不准，不会影响触发与发送。
    """
    out: list[ChatLine] = []
    for i, ln in enumerate(lines):
        nxt = lines[i + 1] if i + 1 < len(lines) else None
        if (
            not ln.is_self
            and nxt is not None
            and not nxt.is_self
            and len(ln.text) <= 16
            and ln.rect.h <= 26
            and 0 <= (nxt.rect.y - (ln.rect.y + ln.rect.h)) <= 24
            and abs(nxt.rect.x - ln.rect.x) <= 26
        ):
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
    """去掉居中的时间分隔、系统提示，避免被当成客户消息。"""
    out = []
    for ln in lines:
        text = ln.text.strip()
        if not text or _TIME_RE.match(text) or "撤回了一条消息" in text:
            continue
        out.append(ln)
    return out


@dataclass
class ConversationItem:
    """会话列表的一行：左图标 | 名称 + 片段 | 时间。"""

    name: str
    snippet: str
    time: str
    rect: Rect
    unread: bool = False
    muted: bool = False


def parse_conversations(items: Sequence[OcrItem], width: int) -> list[ConversationItem]:
    """从会话列表 OCR 框还原「名称 + 消息片段 + 时间」。

    WeChat 4.x 会话项约 64px 高：名称在上、片段在下，时间右对齐。
    这里直接用原始 OCR 框按行聚类，才能把「名称」和同行的「时间」分开；
    如果先用 rebuild_lines，名称和时间会被拼成一行。
    """
    if not items:
        return []
    right_col = width * 0.72

    # 1) 按 y 聚成文本行
    rows: list[dict] = []
    for it in sorted(items, key=lambda i: (i.rect.cy, i.rect.x)):
        if not it.text:
            continue
        placed = False
        for row in rows:
            if abs(row["cy"] - it.rect.cy) <= 8:
                row["items"].append(it)
                placed = True
                break
        if not placed:
            rows.append({"cy": it.rect.cy, "items": [it]})
    for row in rows:
        row["items"].sort(key=lambda i: i.rect.x)
        row["left"] = " ".join(i.text for i in row["items"] if i.rect.x < right_col).strip()
        row["right"] = " ".join(i.text for i in row["items"] if i.rect.x >= right_col).strip()
        row["top"] = min(i.rect.y for i in row["items"])
        row["bottom"] = max(i.rect.y + i.rect.h for i in row["items"])

    rows.sort(key=lambda r: r["cy"])

    # 2) 名称行 + 下一行片段
    out: list[ConversationItem] = []
    i = 0
    while i < len(rows):
        row = rows[i]
        name = row["left"]
        if not name:
            i += 1
            continue
        snippet = ""
        if i + 1 < len(rows):
            nxt = rows[i + 1]
            gap = nxt["top"] - row["bottom"]
            if -2 <= gap <= 24 and nxt["left"]:
                snippet = nxt["left"]
                i += 1
        bottom = rows[i]["bottom"] if i < len(rows) else row["bottom"]
        out.append(
            ConversationItem(
                name=name,
                snippet=snippet,
                time=row["right"],
                rect=Rect(0, row["top"], width, max(1, bottom - row["top"])),
            )
        )
        i += 1
    return out


# ---------------------------------------------------------------------------
# 读取器
# ---------------------------------------------------------------------------


@dataclass
class ChatReader:
    """对 WindowSession 的 OCR/布局做结构化封装，内部维护帧差缓存。

    performance:
    - 默认只 OCR 聊天区底部 80%（最新消息）和左侧 74%（客户消息）
    - 画面无变化时不跑 OCR
    - 关闭 OCR 方向分类（聊天文本都是水平的）
    """

    ocr: object
    layout: object
    min_conf: float = 0.85
    bottom_ratio: float = 0.80
    left_ratio: float = 0.74
    watcher: RoiWatcher = field(default_factory=RoiWatcher)
    last_ocr_ms: int = 0
    _title_cache: str = ""
    _chat_cache: list[ChatLine] = field(default_factory=list)

    def title(self, frame: Frame) -> str:
        rect = self.layout.title_rect(frame.width, frame.height)
        if not self.watcher.changed("title", frame, rect):
            return self._title_cache
        crop = crop_frame(frame, rect)
        items = self.ocr.read(crop)
        text = " ".join(i.text for i in items if i.text).strip()
        self._title_cache = text
        return text

    def chat(self, frame: Frame, include_self: bool = False) -> list[ChatLine]:
        chat = self.layout.chat_rect(frame.width, frame.height)

        # 只取底部区域：新消息在底部，越靠上越是历史消息
        h = min(chat.h, max(260, int(chat.h * self.bottom_ratio)))
        w = chat.w if include_self else max(120, int(chat.w * self.left_ratio))
        base_rect = Rect(chat.x, chat.y + chat.h - h, w, h)

        region = self.watcher.changed_region("chat", frame, base_rect)
        if region is None:
            return []
        # 只 OCR 真正变化的区域，再留一点上下文；新消息通常只占底部几十像素
        margin = 16
        rx0 = max(base_rect.x, region.x - margin)
        ry0 = max(base_rect.y, region.y - margin)
        rx1 = min(base_rect.x + base_rect.w, region.x + region.w + margin)
        ry1 = min(base_rect.y + base_rect.h, region.y + region.h + margin)
        if ry1 - ry0 < 96:
            need = 96 - (ry1 - ry0)
            ry0 = max(base_rect.y, ry0 - need)
            ry1 = min(base_rect.y + base_rect.h, ry0 + 96)
        if rx1 - rx0 < 220:
            need = 220 - (rx1 - rx0)
            rx0 = max(base_rect.x, rx0 - need)
            rx1 = min(base_rect.x + base_rect.w, rx0 + 220)
        ocr_rect = Rect(rx0, ry0, max(1, rx1 - rx0), max(1, ry1 - ry0))

        crop = crop_frame(frame, ocr_rect)
        started = time.perf_counter()
        items = self.ocr.read(crop)
        self.last_ocr_ms = int((time.perf_counter() - started) * 1000)
        if self.last_ocr_ms >= 700:
            log.info("聊天区 OCR %dms 区域=%dx%d (%s)", self.last_ocr_ms, crop.width, crop.height,
                     "含自己" if include_self else "仅左侧")

        lines = rebuild_lines(items, crop.width, crop.height, min_conf=self.min_conf)
        # 用完整聊天区宽度判断左右，而不是裁剪后的宽度
        split = chat.x + chat.w * 0.62
        for line in lines:
            cx = ocr_rect.x + line.rect.cx
            line.is_self = cx > split

        lines = merge_bubbles(strip_sender_labels(strip_noise(lines)))
        if not include_self:
            lines = [l for l in lines if not l.is_self]
        out: list[ChatLine] = []
        for l in lines:
            out.append(
                ChatLine(
                    l.text,
                    Rect(l.rect.x + ocr_rect.x, l.rect.y + ocr_rect.y, l.rect.w, l.rect.h),
                    l.is_self,
                    l.conf,
                )
            )
        self._chat_cache = out
        return out

    def conversations(self, frame: Frame) -> list[ConversationItem]:
        rect = self.layout.conv_rect(frame.width, frame.height)
        crop = crop_frame(frame, rect)
        items = self.ocr.read(crop)
        return parse_conversations(items, crop.width)

    def invalidate(self) -> None:
        self.watcher.reset()
        self._title_cache = ""
        self._chat_cache = []
