"""巡检队列执行器。

职责（对应需求点 3 的闭环）：
  取队列 next → 校验/找到群 → 进群 → 唤起输入框 → 写入回复 → 发送 → 反@发送者 → 返回列表 → 标记 done

设计要点：
- **所有等待时间来自 orchestrator 的 config**（毫秒），现场可快可慢。
- **功能开关**决定是否反@、是否自动滑动找群、是否处理完返回列表。
- **可注入 controller**：dry-run 用 DryRunController 只记录；实机用 LinkController。
- 任何异常都把该条标记 failed，不会卡在 running。

不直接依赖 ESP32/窗口：这样可以在没有硬件时单测整条编排逻辑。
"""

from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

log = logging.getLogger("wxai.inspector")


# --------------------------------------------------------------------------- #
# 配置结构
# --------------------------------------------------------------------------- #

@dataclass
class Timing:
    enter_group_ms: int = 350
    wait_chat_ms: int = 600
    open_input_ms: int = 300
    type_reply_ms: int = 200
    submit_ms: int = 350
    back_to_list_ms: int = 400
    swipe_ms: int = 450
    max_swipe: int = 6

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Timing":
        return cls(
            enter_group_ms=int(d.get("enterGroupMs", 350)),
            wait_chat_ms=int(d.get("waitChatMs", 600)),
            open_input_ms=int(d.get("openInputMs", 300)),
            type_reply_ms=int(d.get("typeReplyMs", 200)),
            submit_ms=int(d.get("submitMs", 350)),
            back_to_list_ms=int(d.get("backToListMs", 400)),
            swipe_ms=int(d.get("swipeMs", 450)),
            max_swipe=int(d.get("maxSwipe", 6)),
        )


@dataclass
class Flags:
    reverse_at_sender: bool = True
    hide_keyboard_when_idle: bool = True
    auto_scroll_find: bool = True
    quick_replies: bool = True
    ai_reply: bool = True
    back_to_list: bool = True

    @classmethod
    def from_list(cls, items: list[dict[str, Any]]) -> "Flags":
        by = {i.get("name"): bool(i.get("enabled", True)) for i in items or []}
        return cls(
            reverse_at_sender=by.get("reverseAtSender", True),
            hide_keyboard_when_idle=by.get("hideKeyboardWhenIdle", True),
            auto_scroll_find=by.get("autoScrollFind", True),
            quick_replies=by.get("quickReplies", True),
            ai_reply=by.get("aiReply", True),
            back_to_list=by.get("backToList", True),
        )


# --------------------------------------------------------------------------- #
# 队列客户端
# --------------------------------------------------------------------------- #

class QueueClient:
    def __init__(self, base_url: str, timeout: float = 4.0):
        self.base = base_url.rstrip("/")
        self.timeout = timeout

    def _get(self, path: str) -> dict:
        with urllib.request.urlopen(f"{self.base}{path}", timeout=self.timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _post(self, path: str, payload: dict) -> dict:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base}{path}", data=data,
            headers={"Content-Type": "application/json; charset=utf-8"}, method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def queue(self) -> list[dict[str, Any]]:
        return self._get("/api/v1/inspect/queue").get("data") or []

    def next_pending(self) -> dict[str, Any] | None:
        for item in self.queue():
            if item.get("status") == "pending":
                return item
        return None

    def config(self) -> tuple[Timing, Flags]:
        data = self._get("/api/v1/inspect/config").get("data") or {}
        return Timing.from_dict(data.get("timing") or {}), Flags.from_list(data.get("flags") or [])

    def set_status(self, qid: str, status: str, *, error: str = "", reply: str = "") -> None:
        self._post(f"/api/v1/inspect/queue/{qid}/status", {"status": status, "error": error, "reply": reply})

    def add_step(self, qid: str, name: str, note: str = "", wait_ms: int = 0) -> None:
        self._post(f"/api/v1/inspect/queue/{qid}/step", {"name": name, "note": note, "waitMs": wait_ms})

    def bump(self, flag: str) -> None:
        try:
            self._post(f"/api/v1/inspect/flags/{flag}/usage", {})
        except Exception:  # noqa: BLE001
            pass


# --------------------------------------------------------------------------- #
# 控制器
# --------------------------------------------------------------------------- #

class Controller(Protocol):
    def ensure_group(self, title: str, max_swipe: int) -> bool: ...
    def open_input(self) -> None: ...
    def commit(self, reply: str) -> None: ...
    def back_to_list(self) -> None: ...


class DryRunController:
    """只记录动作，不触碰任何硬件。"""

    def __init__(self, log_fn: Callable[[str], None] | None = None):
        self.actions: list[str] = []
        self._log = log_fn or (lambda m: log.info("[DRY] %s", m))

    def _record(self, msg: str) -> None:
        self.actions.append(msg)
        self._log(msg)

    def ensure_group(self, title: str, max_swipe: int) -> bool:
        self._record(f"定位群「{title}」(最多滑动 {max_swipe} 次)")
        return True

    def open_input(self) -> None:
        self._record("点击输入框，唤起自定义键盘")

    def commit(self, reply: str) -> None:
        self._record(f"写入并发送：{reply[:60]}")

    def back_to_list(self) -> None:
        self._record("点击左上角 < 返回消息列表")


class LinkController:
    """实机控制器骨架。

    真正在 iPhone 上跑需要：
    - iOS 会话（IosSession）+ ESP32 链路（Esp32Link）
    - 已校准的 features 坐标（listItem / chatInput / chatBack ...）
    未完成校准时会明确抛错，避免盲点。
    """

    def __init__(self, session: Any, link: Any, features: dict[str, dict[str, float]],
                 screen: tuple[int, int]):
        self.session = session
        self.link = link
        self.features = features or {}
        self.screen = screen

    def _tap(self, feature: str) -> None:
        point = self.features.get(feature)
        if not point:
            raise RuntimeError(f"缺少特征坐标 {feature}，请先在控制台校准")
        w, h = self.screen
        self.link.move_abs(int(point["x"] * w), int(point["y"] * h))
        self.link.click()

    def ensure_group(self, title: str, max_swipe: int) -> bool:
        actual = self.session.title_text()
        if actual and (title in actual or actual in title):
            return True
        raise RuntimeError(
            f"当前不在目标群「{title}」（实际「{actual}」）；多群自动导航需先完成列表页校准"
        )

    def open_input(self) -> None:
        self._tap("chatInput")

    def commit(self, reply: str) -> None:
        answer = {"decision": "answer", "text": reply, "tier": "INSPECT"}
        self.session.send_answer(answer, group="")

    def back_to_list(self) -> None:
        self._tap("chatBack")


# --------------------------------------------------------------------------- #
# 执行器
# --------------------------------------------------------------------------- #

@dataclass
class Inspector:
    queue: QueueClient
    controller: Controller
    reply_fn: Callable[[dict[str, Any]], str]
    sleep: Callable[[float], None] = time.sleep
    max_items: int = 0
    stats: dict[str, int] = field(default_factory=lambda: {"done": 0, "failed": 0, "skipped": 0})

    def _wait(self, ms: int) -> None:
        if ms > 0:
            self.sleep(ms / 1000.0)

    def process_one(self) -> bool:
        item = self.queue.next_pending()
        if not item:
            return False

        qid = item["id"]
        timing, flags = self.queue.config()
        group = item.get("groupTitle") or item.get("groupId") or "?"
        self.queue.set_status(qid, "running")
        log.info("巡检开始：%s ← %s", group, (item.get("text") or "")[:40])

        try:
            self.queue.add_step(qid, "locate_group", group, timing.swipe_ms)
            if not self.controller.ensure_group(group, timing.max_swipe if flags.auto_scroll_find else 0):
                self.queue.set_status(qid, "skipped", error="未找到目标群")
                self.stats["skipped"] += 1
                return True
            if flags.auto_scroll_find:
                self.queue.bump("autoScrollFind")

            self._wait(timing.enter_group_ms)
            self.queue.add_step(qid, "enter_group", "", timing.enter_group_ms)

            self._wait(timing.wait_chat_ms)
            self.queue.add_step(qid, "wait_chat", "", timing.wait_chat_ms)

            if flags.hide_keyboard_when_idle:
                self.queue.add_step(qid, "open_input", "自定义键盘", timing.open_input_ms)
                self.queue.bump("hideKeyboardWhenIdle")
            self.controller.open_input()
            self._wait(timing.open_input_ms)

            prefilled = bool((item.get("reply") or "").strip())
            reply = (item.get("reply") or self.reply_fn(item) or "").strip()
            if not reply:
                self.queue.set_status(qid, "skipped", error="无可用回复")
                self.stats["skipped"] += 1
                return True
            self.queue.bump("quickReplies" if prefilled else "aiReply")

            sender = (item.get("sender") or "").strip()
            if flags.reverse_at_sender and sender and not reply.startswith("@"):
                reply = f"@{sender} {reply}"
                self.queue.bump("reverseAtSender")

            self._wait(timing.type_reply_ms)
            self.queue.add_step(qid, "type_reply", reply[:40], timing.type_reply_ms)

            self.controller.commit(reply)
            self._wait(timing.submit_ms)
            self.queue.add_step(qid, "submit", "", timing.submit_ms)

            self.queue.set_status(qid, "done", reply=reply)
            self.stats["done"] += 1
            log.info("巡检完成：%s", group)

            if flags.back_to_list:
                self._wait(timing.back_to_list_ms)
                self.controller.back_to_list()
                self.queue.bump("backToList")
            return True
        except Exception as exc:  # noqa: BLE001
            self.queue.set_status(qid, "failed", error=str(exc))
            self.stats["failed"] += 1
            log.error("巡检失败：%s → %s", group, exc)
            return True

    def run_forever(self, poll_ms: int = 1000) -> None:
        log.info("巡检执行器启动（dry-run=%s）", isinstance(self.controller, DryRunController))
        done = 0
        while True:
            worked = self.process_one()
            if worked:
                done += 1
                if self.max_items and done >= self.max_items:
                    log.info("达到 max_items=%d，退出", self.max_items)
                    return
            else:
                self.sleep(poll_ms / 1000.0)
