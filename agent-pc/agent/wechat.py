"""微信窗口操作：读会话、定位输入框、引用回复、发送后校验。

MVP 只做「当前已打开的群」：切换群由运营手动或后续用会话列表 OCR 完成。
每条消息发送前必须依次通过：
  1. 群名一致（防止切错群）
  2. 输入框锚点命中（防止点空）
  3. 剪贴板回读一致（防止粘错）
  4. 粘贴后输入框 OCR 校验（防止 HID 没按下去）
  5. 发送后输入框为空（防止重复发送）
任一步失败 → 中止，不按 Enter。
"""

from __future__ import annotations

import difflib
import json
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from .capture import CaptureError
from .clipboard import ClipboardError, write_and_verify
from .config import AgentConfig
from .esp32 import Esp32Link, LinkError
from .ocr import ChatLine, OcrEngine
from .perception import ChatReader, ConversationItem
from .vision import Anchor, Matcher, MockMatcher, NormRect, Rect, locate

log = logging.getLogger("wxai.wechat")


class SafetyAbort(RuntimeError):
    pass


class QuoteUnavailable(SafetyAbort):
    pass


@dataclass
class Layout:
    """微信 4.x 布局（像素锚定，抗窗口缩放）。

    关键观察：左侧导航(64) + 会话列表(242) 是**固定像素宽**，
    右侧聊天区才随窗口伸缩。所以聊天区用「左边固定、右边贴边」描述，
    而不是把整窗归一化——否则用户拉宽窗口后 ROI 会漂。
    """

    conv_x: int = 76
    conv_w: int = 242
    chat_x: int = 306
    header_h: int = 70
    input_from_bottom: int = 150   # 输入区顶边距窗口底部
    input_h: int = 120
    send_from_right: int = 45
    send_from_bottom: int = 32
    title_x: int = 316
    title_y: int = 36
    title_w: int = 600
    title_h: int = 40

    def conv_rect(self, fw: int, fh: int) -> Rect:
        return Rect(self.conv_x, self.header_h, min(self.conv_w, max(1, fw - self.conv_x)), max(1, fh - self.header_h))

    def chat_rect(self, fw: int, fh: int) -> Rect:
        y = self.header_h
        bottom = fh - self.input_from_bottom
        return Rect(self.chat_x, y, max(1, fw - self.chat_x), max(1, bottom - y))

    def input_rect(self, fw: int, fh: int) -> Rect:
        y = fh - self.input_from_bottom
        return Rect(self.chat_x + 10, y, max(1, fw - self.chat_x - 20), self.input_h)

    def title_rect(self, fw: int, fh: int) -> Rect:
        return Rect(self.title_x, self.title_y, min(self.title_w, max(1, fw - self.title_x)), self.title_h)

    def input_point(self, fw: int, fh: int) -> tuple[int, int]:
        r = self.input_rect(fw, fh)
        return r.cx, r.y + min(r.h // 2, 70)

    def send_point(self, fw: int, fh: int) -> tuple[int, int]:
        return fw - self.send_from_right, fh - self.send_from_bottom

    @classmethod
    def load(cls, path: str | Path) -> "Layout":
        p = Path(path)
        if not p.exists():
            return cls()
        raw = json.loads(p.read_text("utf-8"))
        out = cls()
        for k, v in raw.items():
            if hasattr(out, k) and isinstance(v, int):
                setattr(out, k, v)
        return out

    def save(self, path: str | Path) -> None:
        data = {k: v for k, v in self.__dict__.items() if isinstance(v, int)}
        Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")


DEFAULT_ANCHORS = {
    "input_box": Anchor("input_box", point=(0.62, 0.83), threshold=0.0, description="输入框中心"),
    "send_btn": Anchor("send_btn", "send_btn.png", NormRect(0.88, 0.86, 0.12, 0.13), 0.85),
    "at_badge": Anchor("at_badge", "at_badge.png", NormRect(0.08, 0.105, 0.24, 0.88), 0.85, description="[有人@我]"),
    "quote_menu": Anchor("quote_menu", "quote_menu.png", NormRect(0.2, 0.2, 0.65, 0.65), 0.82),
    "at_popup": Anchor("at_popup", "at_popup.png", NormRect(0.2, 0.2, 0.65, 0.65), 0.82),
    "at_first": Anchor("at_first", "at_first.png", NormRect(0.2, 0.2, 0.65, 0.65), 0.82),
}


def normalize_outgoing(text: str, max_chars: int = 1200) -> str:
    t = re.sub(r"\r\n?", "\n", text).strip()
    t = re.sub(r"\n{3,}", "\n\n", t)
    # WeChat 的 Enter 直接发送；多行必须 Shift+Enter。MVP 直接压成单行，避免半句话发出去。
    t = re.sub(r"\s*\n+\s*", " ", t)
    if len(t) > max_chars:
        raise SafetyAbort(f"回复过长：{len(t)} > {max_chars}")
    return t


@dataclass
class WindowSession:
    cfg: AgentConfig
    link: Esp32Link
    capture: object
    matcher: Matcher
    ocr: OcrEngine
    layout: Layout = field(default_factory=lambda: Layout.load("calibration.json"))

    def __post_init__(self) -> None:
        self._win = None
        self._anchors = dict(DEFAULT_ANCHORS)
        self._reader = ChatReader(
            ocr=self.ocr,
            layout=self.layout,
            min_conf=self.cfg.ocr_min_conf,
            bottom_ratio=self.cfg.chat_ocr_ratio,
            left_ratio=self.cfg.read_left_ratio,
        )

    # ------------------------------------------------------------------ 窗口
    def window(self):
        if self._win is None:
            from .capture import find_window

            self._win = find_window(self.cfg.window_title)
        if self._win is None:
            raise SafetyAbort(f"未找到微信窗口「{self.cfg.window_title}」")
        return self._win

    def activate(self) -> None:
        # dry-run 只读，不抢前台，避免干扰正在用电脑的人
        if getattr(self.cfg, "dry_run", False):
            return
        from .capture import activate

        activate(self.window())
        time.sleep(0.2)

    def frame(self):
        win = self.window()
        try:
            return self.capture.grab(win)
        except CaptureError:
            # 微信最小化时 PrintWindow/BitBlt 都可能拿到空白：恢复窗口后再试一次
            from .capture import ensure_visible

            log.warning("截图空白，尝试恢复微信窗口后重试")
            ensure_visible(win)
            time.sleep(0.35)
            return self.capture.grab(win)

    def anchor(self, name: str) -> Anchor:
        return self._anchors[name]

    def _screen(self, frame, point: tuple[int, int]) -> tuple[int, int]:
        return point[0] + frame.origin_x, point[1] + frame.origin_y

    # ------------------------------------------------------------------ 读
    def read_lines(self, frame=None, include_self: bool | None = None) -> list[ChatLine]:
        """只 OCR 聊天区；画面没变化时返回空列表（不重复处理旧消息）。"""
        frame = frame or self.frame()
        if include_self is None:
            include_self = bool(
                getattr(self.cfg, "read_self", False)
                or (getattr(self.cfg, "dry_run", False) and getattr(self.cfg, "allow_self_dry_run", False))
            )
        return self._reader.chat(frame, include_self=include_self)

    def read_conversations(self, frame=None) -> list[ConversationItem]:
        """结构化读取会话列表：名称 / 消息片段 / 时间。"""
        frame = frame or self.frame()
        return self._reader.conversations(frame)

    def title_text(self, frame=None) -> str:
        """只 OCR 群标题 ROI；标题不变时走缓存。"""
        frame = frame or self.frame()
        return self._reader.title(frame)

    def has_at(self, frame=None) -> bool:
        frame = frame or self.frame()
        try:
            return locate(self.matcher, frame, self.anchor("at_badge")) is not None
        except FileNotFoundError as exc:
            raise SafetyAbort(f"缺少 @ 角标模板：{exc}") from exc

    def verify_group(self, expected: str) -> None:
        actual = self.title_text()
        if not actual:
            raise SafetyAbort("无法读取群标题，拒绝发送")
        ratio = difflib.SequenceMatcher(None, actual, expected).ratio()
        if expected not in actual and actual not in expected and ratio < 0.6:
            raise SafetyAbort(f"群不一致：期望「{expected}」，实际「{actual}」")

    def ensure_group(self, name: str) -> bool:
        """把微信切到目标群：先 Esc 退出搜索/弹层，再点会话列表里的群名。

        只应在启动时调用一次。若每个轮询都调用，会跟正在操作电脑的人抢窗口。
        """
        frame = self.frame()
        title = self.title_text(frame)
        if name and (name in title or title in name):
            return True
        try:
            self.link.key_tap("ESC")
            time.sleep(0.2)
        except Exception as exc:  # noqa: BLE001
            log.debug("Esc 失败：%s", exc)
        if self.open_group(name):
            return True
        log.warning("未能切换到群「%s」，当前标题「%s」", name, self.title_text())
        return False

    # ------------------------------------------------------------------ 动作
    def _click_at(self, frame, point: tuple[int, int], button: str = "left") -> None:
        if self.link is None:
            raise SafetyAbort("未连接 ESP32：dry-run 下禁止任何点击")
        x, y = self._screen(frame, point)
        self.link.move_abs(x, y, duration_ms=160)
        self.link.click(button=button)
        time.sleep(0.12)

    def focus_input(self, frame=None) -> None:
        frame = frame or self.frame()
        self._click_at(frame, self.layout.input_point(frame.width, frame.height))

    def _input_text(self, frame=None) -> str:
        frame = frame or self.frame()
        items = self.ocr.read(frame)
        box = self.layout.input_rect(frame.width, frame.height)
        words = [i.text for i in items if box.contains(i.rect.cx, i.rect.cy)]
        return " ".join(words).strip()

    def input_empty(self, frame=None) -> bool:
        return len(self._input_text(frame)) <= 1

    def _wait_input_contains(self, expected: str, timeout: float = 1.0) -> bool:
        needle = re.sub(r"\s+", "", expected)[:12]
        deadline = time.time() + timeout
        while time.time() < deadline:
            got = re.sub(r"\s+", "", self._input_text())
            if needle and (needle in got or difflib.SequenceMatcher(None, needle, got[: len(needle)]).ratio() > 0.55):
                return True
            time.sleep(0.12)
        return False

    def right_click_line(self, line: ChatLine, frame=None) -> None:
        frame = frame or self.frame()
        self._click_at(frame, (line.rect.cx, line.rect.cy), button="right")
        time.sleep(0.25)

    def quote(self, line: ChatLine) -> None:
        """右键 → 「引用」。优先模板；模板缺失时用 OCR 找菜单项。"""
        frame = self.frame()
        self.right_click_line(line, frame)
        for _ in range(3):
            f2 = self.frame()
            try:
                m = locate(self.matcher, f2, self.anchor("quote_menu"))
            except FileNotFoundError:
                m = None
            if m:
                self._click_at(f2, m.point)
                return
            # OCR 兜底：微信 4.x 右键菜单是自绘的，模板常随主题变化
            hit = self._find_text(f2, ("引用",))
            if hit is not None:
                self._click_at(f2, hit)
                return
            time.sleep(0.18)
        raise QuoteUnavailable("未找到「引用」菜单，降级为普通回复")

    def _find_text(self, frame, needles: tuple[str, ...]) -> tuple[int, int] | None:
        """在当前画面里找包含任一关键词的 OCR 文本，返回其中心点。"""
        try:
            items = self.ocr.read(frame)
        except Exception as exc:  # noqa: BLE001
            log.debug("OCR 找文本失败：%s", exc)
            return None
        best = None
        for it in items:
            if any(n in it.text for n in needles):
                if best is None or it.conf > best.conf:
                    best = it
        if best is None:
            return None
        return best.rect.cx, best.rect.cy

    def at_mention(self, name: str) -> None:
        """@ 成员：Shift+2 → 弹层 → 粘贴昵称 → 点第一个候选。默认不用。"""
        frame = self.frame()
        self.focus_input(frame)
        self.link.key_tap("2", ["shift"])
        time.sleep(0.25)
        if locate(self.matcher, self.frame(), self.anchor("at_popup")) is None:
            raise QuoteUnavailable("＠ 弹层未校准")
        write_and_verify(name)
        self.link.paste()
        time.sleep(0.3)
        m = locate(self.matcher, self.frame(), self.anchor("at_first"))
        if m is None:
            raise QuoteUnavailable("＠ 候选未命中")
        self._click_at(self.frame(), m.point)

    # ------------------------------------------------------------------ 发送
    def send_text(self, text: str, quote_line: ChatLine | None = None, style: str = "quote") -> dict:
        text = normalize_outgoing(text)
        if not text:
            raise SafetyAbort("空回复，拒绝发送")

        if self.cfg.dry_run:
            log.warning("[DRY] 将发送：%s", text)
            return {"ok": True, "dryRun": True, "chars": len(text)}

        frame = self.frame()
        if quote_line is not None and style == "quote":
            try:
                self.quote(quote_line)
            except QuoteUnavailable as exc:
                log.warning("%s；改用普通回复", exc)

        self.focus_input()

        # 中文：写剪贴板 → 硬件 Ctrl+V
        write_and_verify(text)
        self.link.paste()
        time.sleep(0.18)

        if not self._wait_input_contains(text):
            raise SafetyAbort("粘贴后输入框校验失败，已中止（未按 Enter）")

        self.link.press_enter()
        time.sleep(0.25)

        if not self.input_empty():
            raise SafetyAbort("发送后输入框非空，可能未发送成功；已停止，等待人工确认")

        log.info("已发送 %d 字", len(text))
        return {"ok": True, "chars": len(text)}

    def send_answer(
        self,
        answer: dict,
        group: str,
        quote_line: ChatLine | None = None,
        style: str | None = None,
    ) -> dict:
        if answer.get("decision") != "answer":
            log.info("决策=%s，不自动发送：%s", answer.get("decision"), answer.get("text"))
            return {"ok": False, "skipped": True, "decision": answer.get("decision")}
        self.activate()
        self.verify_group(group)
        return self.send_text(answer["text"], quote_line=quote_line, style=style or self.cfg.reply_style)

    # ------------------------------------------------------------------ 群切换（可选）
    def open_group(self, name: str) -> bool:
        frame = self.frame()
        conv = self.layout.conv_rect(frame.width, frame.height)
        items = self.ocr.read(frame)
        target = [i for i in items if conv.contains(i.rect.cx, i.rect.cy) and name in i.text]
        if not target:
            return False
        self._click_at(frame, (target[0].rect.cx, target[0].rect.cy))
        time.sleep(0.4)
        self.verify_group(name)
        return True
