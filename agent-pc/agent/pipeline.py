"""主循环：感知 → 触发 → Brain → 执行 → 校验 → 记录。

安全策略：
- 同一消息只处理一次（签名去重）
- 单号速率 + 单群间隔双限速
- 连续 3 次 SafetyAbort → 自动停止（不带着故障继续发）
- 任何感知/链路异常都不猜、不重试危险动作，只记录并等待人工
"""

from __future__ import annotations

import hashlib
import logging
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from .api import ApiError, BrainClient, EventClient
from .capture import CaptureError
from .clipboard import ClipboardError
from .config import AgentConfig
from .esp32 import Esp32Link, LinkError
from .groups import GroupSpec, QuickReply, Registry
from .ocr import ChatLine
from .errors import SafetyAbort

log = logging.getLogger("wxai.pipeline")

IGNORE_PATTERNS = ("撤回了一条消息", "加入了群聊", "移出了群聊", "拍了拍", "以上是打招呼", "你已添加了")
AI_TAG = "（本消息由 AI 助手生成）"


def conv_key(group: str) -> str:
    return hashlib.sha1(group.encode("utf-8")).hexdigest()[:12]


class TokenBucket:
    """滑动窗口限速。返回需要等待的秒数，由调用方决定 sleep 还是丢弃。"""

    def __init__(self, per_minute: int):
        self.per_minute = max(1, per_minute)
        self.events: deque[float] = deque()

    def _trim(self, now: float) -> None:
        while self.events and now - self.events[0] >= 60:
            self.events.popleft()

    def wait_seconds(self) -> float:
        now = time.time()
        self._trim(now)
        if len(self.events) < self.per_minute:
            return 0.0
        return max(0.0, 60 - (now - self.events[0]))

    def take(self) -> None:
        self.events.append(time.time())


@dataclass
class Stats:
    polls: int = 0
    at_events: int = 0
    answered: int = 0
    handoff: int = 0
    skipped: int = 0
    errors: int = 0
    aborts: int = 0
    quick_hits: int = 0


@dataclass
class Pipeline:
    cfg: AgentConfig
    session: Any
    brain: BrainClient
    events: EventClient | None = None
    registry: Registry = field(default_factory=lambda: Registry(strict=True))
    stats: Stats = field(default_factory=Stats)
    # 消息签名 -> 最后一次在屏幕上看到的时间（用于去重，同时允许同一句话隔一段时间再发）
    seen: dict[str, float] = field(default_factory=dict)
    bucket: TokenBucket = field(init=False)
    last_group_at: dict[str, float] = field(default_factory=dict)
    consecutive_aborts: int = 0
    queue: Any = None

    def __post_init__(self) -> None:
        self.bucket = TokenBucket(self.cfg.per_minute)
        self._groups_mtime = self._groups_file_mtime()
        self._cfg_mtime = self._config_file_mtime()
        self._self_seeded = False
        # 多群自动轮巡：在一个群空转超过 dwell 秒就切到下一个白名单群
        self._nav_idx = 0
        self._last_nav = 0.0
        self._current_group_id = ""
        self._current_since = time.time()
        try:
            self.dwell_seconds = float(getattr(self.cfg, "group_dwell_seconds", 25) or 25)
        except (TypeError, ValueError):
            self.dwell_seconds = 25.0
        self._last_queue_poll = 0.0
        self._last_mention = 0.0
        self._last_rotate = 0.0
        self._last_list_scan = 0.0
        self._list_seen: dict[str, float] = {}
        try:
            from .inspector import QueueClient

            base = getattr(self.cfg, "orchestrator_url", "")
            if base:
                self.queue = QueueClient(base, timeout=4.0)
        except Exception as exc:  # noqa: BLE001
            log.warning("巡检队列客户端未启用：%s", exc)

    def _config_file_mtime(self) -> float:
        try:
            from pathlib import Path

            return Path(getattr(self.cfg, "config_file", "config.json")).stat().st_mtime
        except OSError:
            return 0.0

    def _reload_config_if_changed(self) -> None:
        mtime = self._config_file_mtime()
        if not mtime or mtime == self._cfg_mtime:
            return
        self._cfg_mtime = mtime
        new = AgentConfig.load(getattr(self.cfg, "config_file", "config.json"))
        for name in (
            "read_self",
            "allow_self_dry_run",
            "per_minute",
            "per_group_seconds",
            "trigger_mode",
            "ocr_min_conf",
            "chat_ocr_ratio",
            "read_left_ratio",
        ):
            setattr(self.cfg, name, getattr(new, name))
        if hasattr(self.session, "cfg"):
            self.session.cfg = self.cfg
        reader = getattr(self.session, "_reader", None)
        if reader is not None:
            reader.bottom_ratio = self.cfg.chat_ocr_ratio
            reader.left_ratio = self.cfg.read_left_ratio
            reader.invalidate()
        log.info("配置已热加载：read_self=%s allow_self_dry_run=%s", self.cfg.read_self, self.cfg.allow_self_dry_run)

    def _groups_file_mtime(self) -> float:
        try:
            from pathlib import Path

            return Path(self.cfg.groups_file).stat().st_mtime
        except OSError:
            return 0.0

    def _reload_groups_if_changed(self) -> None:
        mtime = self._groups_file_mtime()
        if mtime and mtime != self._groups_mtime:
            self._groups_mtime = mtime
            self.registry = Registry.load(self.cfg.groups_file)
            names = ", ".join(g.name for g in self.registry.enabled) or "无"
            log.info("群白名单已热加载：%s", names)

    # ------------------------------------------------------------------ 单条
    def _should_answer(self, text: str) -> bool:
        if not text or len(text) < 2:
            return False
        if any(p in text for p in IGNORE_PATTERNS):
            return False
        mode = getattr(self.cfg, "trigger_mode", "at")
        if mode == "at+keyword":
            kws = getattr(self.cfg, "trigger_keywords", [])
            return any(k and k in text for k in kws)
        return True

    def _rate_limit(self, group: str, max_wait: float = 3.0) -> bool:
        """限速检查：短等待能过就等，过不了就返回 False（调用方不标记已处理，下一轮重试，避免漏消息）。"""
        deadline = time.time() + max_wait
        while True:
            wait = self.bucket.wait_seconds()
            gap = self.cfg.per_group_seconds - (time.time() - self.last_group_at.get(group, 0.0))
            need = max(wait, gap)
            if need <= 0:
                break
            if time.time() + need > deadline:
                log.info("单号/单群限速，需等待 %.1fs，本条下一轮再处理", need)
                return False
            time.sleep(min(need, 0.5))
        self.bucket.take()
        self.last_group_at[group] = time.time()
        return True

    def handle(
        self,
        question: str,
        group: str,
        line: ChatLine | None = None,
        trace_id: str = "",
        reply_style: str = "quote",
        group_id: str = "",
        seen_at: float = 0.0,
        dedupe_key: str = "",
    ) -> dict:
        trace_id = trace_id or hashlib.sha1(f"{time.time()}:{question}".encode()).hexdigest()[:8]
        self.stats.at_events += 1

        if not self._should_answer(question):
            self.stats.skipped += 1
            return {"ok": False, "skipped": "trigger", "traceId": trace_id}

        # 先等限速窗口；过不了就不入队、不让调用方标记已读，下一轮重试（不漏消息）。
        if not self._rate_limit(group):
            self.stats.skipped += 1
            return {"ok": False, "skipped": "rate-pending", "ratePending": True, "traceId": trace_id}

        qid = ""
        if self.events:
            matched = next(
                (t for t in (getattr(self.cfg, "trigger_keywords", []) or []) if t and t in question), ""
            )
            qitem = self.events.enqueue(
                group, group_id or group, str(getattr(line, "sender", "") or ""), question, matched,
                dedupe_key=dedupe_key, seen_at=seen_at,
            )
            qid = (qitem or {}).get("id", "")

        def mark(status: str, error: str = "", reply: str = "") -> None:
            if qid and self.events:
                self.events.set_status(qid, status, error=error, reply=reply)

        if self.events:
            self.events.event("INFO", "触发", f"[{group}] {question[:60]}", trace_id)

        ack = self._ack_text()
        if ack:
            answer = {
                "decision": "answer",
                "text": ack,
                "tier": "ACK",
                "citations": [],
                "issues": [],
            }
        else:
            try:
                answer = self.brain.ask(
                    question, conv_key(group), group=group, account=self.cfg.account_name
                )
            except ApiError as exc:
                self.stats.errors += 1
                log.error("Brain 调用失败：%s", exc)
                if self.events:
                    self.events.event("ERROR", "AI", f"Brain 失败：{exc}", trace_id)
                mark("failed", str(exc))
                return {"ok": False, "error": str(exc), "traceId": trace_id}

        decision = answer.get("decision", "abstain")
        if decision != "answer":
            self.stats.handoff += 1
            log.info("决策=%s，不发送：%s", decision, answer.get("text"))
            if self.events:
                self.events.event(
                    "WARN", "AI", f"[{group}] {decision}: {answer.get('reason') or answer.get('issues')}", trace_id
                )
            mark("skipped", decision)
            return {"ok": True, "decision": decision, "answer": answer, "traceId": trace_id}

        try:
            sent = self.session.send_answer(answer, group, quote_line=line, style=reply_style)
        except (SafetyAbort, LinkError, ClipboardError) as exc:
            self.stats.aborts += 1
            self.consecutive_aborts += 1
            log.error("发送中止：%s", exc)
            if self.events:
                self.events.event("ERROR", "执行", f"发送中止：{exc}", trace_id)
            if self.consecutive_aborts >= 3:
                raise SafetyAbort("连续 3 次发送中止，自动停止以防事故") from exc
            mark("failed", str(exc))
            return {"ok": False, "error": str(exc), "traceId": trace_id}

        self.consecutive_aborts = 0
        self.stats.answered += 1
        actual = str((sent or {}).get("text") or answer.get("text") or "")
        if self.events:
            self.events.bump("aiReply")
            if str((sent or {}).get("via") or "") in ("at", "quote"):
                self.events.bump("reverseAtSender")
        mark("done", reply=actual)
        if self.events:
            self.events.reply_sent(group, question, answer, trace_id)
        if getattr(self.cfg, "patrol_mode", False):
            try:
                self.session.go_list()
            except Exception:  # noqa: BLE001
                pass
        return {"ok": True, "decision": "answer", "answer": answer, "sent": sent, "text": actual, "traceId": trace_id}

    def handle_quick(
        self,
        qr: QuickReply,
        spec: GroupSpec,
        line: ChatLine,
        seen_at: float = 0.0,
        dedupe_key: str = "",
    ) -> dict:
        """固定快捷回复：不调 Brain，直接走与 AI 回复相同的安全发送链路。"""
        trace_id = hashlib.sha1(f"quick:{time.time()}:{qr.match}".encode()).hexdigest()[:8]
        self.stats.at_events += 1
        self.stats.quick_hits += 1
        qid = ""
        if self.events:
            qitem = self.events.enqueue(
                spec.name, spec.id, str(getattr(line, "sender", "") or ""), line.text, qr.match,
                dedupe_key=dedupe_key, seen_at=seen_at,
            )
            qid = (qitem or {}).get("id", "")
        # 固定快捷回复是确定性的，不受单群间隔限制（否则连续两条会被跳过）

        text = qr.reply.strip()
        if spec.ai_tag and AI_TAG not in text:
            text = f"{text}{AI_TAG}"
        answer = {
            "decision": "answer",
            "text": text,
            "intent": "quick",
            "tier": "Q",
            "citations": [],
            "issues": [],
        }
        if self.events:
            self.events.event("INFO", "快捷", f"[{spec.name}] 命中「{qr.match}」→ 固定回复", trace_id)
        try:
            sent = self.session.send_answer(answer, spec.name, quote_line=line, style=spec.reply_style)
        except (SafetyAbort, LinkError, ClipboardError) as exc:
            self.stats.aborts += 1
            self.consecutive_aborts += 1
            log.error("快捷回复发送中止：%s", exc)
            if self.events:
                self.events.event("ERROR", "执行", f"快捷回复中止：{exc}", trace_id)
            if self.consecutive_aborts >= 3:
                raise SafetyAbort("连续 3 次发送中止，自动停止以防事故") from exc
            if qid and self.events:
                self.events.set_status(qid, "failed", error=str(exc))
            return {"ok": False, "error": str(exc), "traceId": trace_id}

        self.consecutive_aborts = 0
        self.stats.answered += 1
        actual = str((sent or {}).get("text") or text)
        if qid and self.events:
            self.events.set_status(qid, "done", reply=actual)
        if self.events:
            self.events.bump("quickReplies")
            if str((sent or {}).get("via") or "") in ("at", "quote"):
                self.events.bump("reverseAtSender")
            self.events.reply_sent(spec.name, line.text, answer, trace_id)
        if getattr(self.cfg, "patrol_mode", False):
            try:
                self.session.go_list()
            except Exception:  # noqa: BLE001
                pass
        return {"ok": True, "decision": "answer", "quick": True, "answer": answer, "sent": sent, "traceId": trace_id}

    # ------------------------------------------------------------------ 循环
    def _scan_list(self) -> int:
        """巡检会话列表，把 [有人@我]+触发词 的群写入巡检队列。

        先用左下角微信图标 + 画面签名判断是否变化：没变化就跳过整页 OCR，
        避免 300ms 一次的高频 OCR 拖慢点击/发送。
        """
        probe = getattr(self.session, "page_changed", None)
        if probe is not None:
            try:
                on_list, changed = probe()
            except Exception as exc:  # noqa: BLE001
                log.debug("列表变化检测失败：%s", exc)
                on_list, changed = True, True
            if not on_list:
                return 0
            now = time.time()
            if not changed and now - self._last_list_scan < 2.5:
                return 0
            self._last_list_scan = now
        scan = getattr(self.session, "scan_list_mentions", None)
        if scan is None:
            return 0
        names = [g.name for g in self.registry.enabled]
        try:
            items = scan(names)
        except Exception as exc:  # noqa: BLE001
            log.warning("会话列表巡检失败：%s", exc)
            return 0
        now = time.time()
        queued = 0
        for it in items:
            spec = self.registry.resolve_group(it.get("group", ""))
            if spec is None:
                continue
            preview = str(it.get("preview") or "")
            body = str(it.get("text") or preview)
            matched = ""
            for trig in spec.triggers:
                if trig and (trig in preview or trig in body or trig.replace("@", "＠") in preview):
                    matched = trig
                    break
            # 预览被截断时可能看不到触发词；只要有 [有人@我] 仍入队，进群后再核对
            if spec.require_at and not matched and "有人@我" not in preview and "有人" not in preview:
                continue
            key = hashlib.sha1(
                f"{spec.id}|{it.get('sender')}|{body[:60]}".encode("utf-8")
            ).hexdigest()[:16]
            if now - self._list_seen.get(key, 0.0) < 300:
                continue
            self._list_seen[key] = now
            if self.events:
                self.events.enqueue(
                    spec.name,
                    spec.id,
                    str(it.get("sender") or ""),
                    body,
                    matched,
                    dedupe_key=key,
                    seen_at=now,
                )
            queued += 1
        if len(self._list_seen) > 1000:
            keep = sorted(self._list_seen.items(), key=lambda kv: kv[1])[-500:]
            self._list_seen = dict(keep)
        return queued

    def _try_mention_entry(self) -> bool:
        """列表页 @ 优先：扫描所有启用群，发现 @ 就直接进那个群。"""
        nav = getattr(self.session, "navigate_to_mention", None)
        if nav is None:
            return False
        names = [g.name for g in self.registry.enabled]
        if not names:
            return False
        try:
            got = nav(names)
        except Exception as exc:  # noqa: BLE001
            log.warning("列表 @ 扫描失败：%s", exc)
            return False
        if not got:
            return False
        spec = self.registry.resolve_group(got)
        if spec is None:
            return False
        self._current_group_id = spec.id
        self._current_since = time.time()
        self._last_nav = time.time()
        log.info("列表 @ 优先：进入「%s」", spec.name)
        return True

    def _process_inspect_item(self) -> bool:
        """执行控制台「巡检队列」里的一条 pending 任务。"""
        if self.queue is None:
            return False
        now = time.time()
        if now - self._last_queue_poll < 0.5:
            return False
        self._last_queue_poll = now
        try:
            item = self.queue.next_pending()
        except Exception:  # noqa: BLE001
            return False
        if not item:
            return False

        qid = str(item.get("id") or "")
        group = str(item.get("groupTitle") or item.get("groupId") or "")
        spec = next(
            (g for g in self.registry.enabled if g.name == group or g.name in group or group in g.name),
            None,
        )
        if spec is None:
            try:
                self.queue.set_status(qid, "skipped", error="不在启用群列表")
            except Exception:  # noqa: BLE001
                pass
            return True

        try:
            self.queue.set_status(qid, "running")
            title = self.session.title_text() or ""
            if not (spec.name in title or title in spec.name):
                if not self.session.ensure_group(spec.name):
                    self.queue.set_status(qid, "pending", error="未进入目标群（自动校准/列表识别失败：确认手机未锁屏、广播在推流）")
                    return True

            frame = self.session.fresh_frame()
            lines = self.session.read_lines(frame)
            triggers = [t for t in spec.triggers if t]
            sender = str(item.get("sender") or "").strip()
            line = None
            for cand in reversed(lines):
                if getattr(cand, "is_self", False):
                    continue
                if triggers and not any(
                    t in cand.text or t.replace("@", "＠") in cand.text for t in triggers
                ):
                    continue
                cs = (getattr(cand, "sender", "") or "").strip()
                if sender and cs and sender[:4] not in cs and cs not in sender:
                    continue
                line = cand
                break

            question = ""
            if line is not None:
                question = line.text
                sender = (getattr(line, "sender", "") or sender).strip()
            if not question:
                question = str(item.get("text") or "")
            for t in triggers:
                question = question.replace(t, " ").replace(t.replace("@", "＠"), " ")
            question = question.strip(" :：@＠\t\n")

            text = str(item.get("reply") or "").strip()
            if not text:
                text = self._ack_text()
            if not text:
                if not question:
                    self.queue.set_status(qid, "skipped", error="无法读取问题")
                    return True
                answer = self.brain.ask(
                    question,
                    f"inspect:{qid}",
                    group=spec.name,
                    account=self.cfg.account_name,
                )
                if answer.get("decision") != "answer":
                    self.queue.set_status(qid, "skipped", error=str(answer.get("decision") or "abstain"))
                    try:
                        self.session.go_list()
                    except Exception:  # noqa: BLE001
                        pass
                    return True
                text = str(answer.get("text") or "").strip()
            if not text:
                self.queue.set_status(qid, "skipped", error="无可用回复")
                return True

            if line is None and sender:
                class _Line:
                    pass

                line = _Line()
                line.sender = sender

            answer = {"decision": "answer", "text": text, "tier": "INSPECT", "citations": []}
            sent = self.session.send_answer(
                answer, spec.name, quote_line=line, style=spec.reply_style or "at"
            )
            actual = str((sent or {}).get("text") or text)
            self.queue.set_status(qid, "done", reply=actual)
            self.stats.answered += 1
            self._current_group_id = ""
            self._current_since = time.time()
            try:
                self.session.go_list()
            except Exception:  # noqa: BLE001
                pass
            log.info("巡检队列完成：%s ← %s", group, str(item.get("text") or "")[:40])
            return True
        except Exception as exc:  # noqa: BLE001
            try:
                self.queue.set_status(qid, "failed", error=str(exc)[:200])
            except Exception:  # noqa: BLE001
                pass
            log.warning("巡检队列失败：%s", exc)
            return True

    @staticmethod
    def _is_list_title(title: str) -> bool:
        return "微信" in title or "WeChat" in title

    def _ack_text(self) -> str:
        tpl = str(getattr(self.cfg, "ack_template", "") or "")
        if not tpl:
            return ""
        return tpl.replace("{time}", time.strftime("%H:%M")).replace(
            "{datetime}", time.strftime("%Y-%m-%d %H:%M")
        ).strip()

    def _rotate_group(self) -> bool:
        """切换到下一个白名单群（多群自动巡检）；只有一个群时用于回到该群。"""
        targets = self.registry.enabled
        if not targets:
            return False
        nav = getattr(self.session, "navigate_to_group", None)
        if nav is None:
            return False
        if len(targets) > 1:
            self._nav_idx = (self._nav_idx + 1) % len(targets)
        target = targets[self._nav_idx % len(targets)]
        try:
            ok = bool(nav(target.name))
        except Exception as exc:  # noqa: BLE001
            log.warning("轮巡切换到「%s」失败：%s", target.name, exc)
            ok = False
        self._current_since = time.time()
        if ok:
            self._current_group_id = target.id
            log.info("多群轮巡：已切换到「%s」", target.name)
        return ok

    def run_once(self) -> bool:
        """返回 True 表示本轮处理了一条消息。

        顺序很重要：**先确认群在白名单，再读消息**。
        不在白名单的群，连 OCR 正文都不做，避免任何误判。
        """
        self.stats.polls += 1
        from . import activity

        if activity.busy():
            if self.stats.polls % 20 == 1:
                log.info("指针校准中，暂停自动处理")
            return False
        if self.stats.polls % 20 == 1:
            self._reload_groups_if_changed()
            self._reload_config_if_changed()
        if self.events and self.stats.polls % 10 == 1:
            link = getattr(self.session, "link", None)
            esp32 = bool(getattr(link, "physical", False))
            ble = None
            if esp32:
                try:
                    ble = bool((link.status() or {}).get("mounted"))
                except Exception:  # noqa: BLE001
                    ble = None
            self.events.heartbeat(
                device=esp32,
                esp32=esp32,
                ble=ble,
                dryRun=bool(getattr(self.cfg, "dry_run", True)),
                adapter=getattr(self.cfg, "device", "pc"),
            )
        self.session.activate()
        frame = self.session.frame()

        title = self.session.title_text(frame)
        if getattr(self.cfg, "patrol_mode", True):
            if not self._is_list_title(title):
                # 用户手动打开了某个群：如果正好是队列里的目标，先处理队列
                if self._process_inspect_item():
                    return True
                try:
                    self.session.go_list()
                except Exception:  # noqa: BLE001
                    pass
                frame = self.session.fresh_frame()
                title = self.session.title_text(frame)
            if self._is_list_title(title):
                if self._process_inspect_item():
                    return True
                pointer = getattr(self.session, "ensure_pointer", None)
                if pointer is not None:
                    try:
                        pointer()
                    except Exception as exc:  # noqa: BLE001
                        log.debug("自动校准预热失败：%s", exc)
                self._scan_list()
                if self._process_inspect_item():
                    return True
                self.stats.skipped += 1
                return False
        spec = self.registry.resolve_group(title)
        if spec is None:
            now = time.time()
            # 1) 列表页有 @：优先进入那个群
            if now - self._last_mention > 10:
                self._last_mention = now
                if self._try_mention_entry():
                    frame = self.session.fresh_frame()
                    title = self.session.title_text(frame)
                    spec = self.registry.resolve_group(title)
            # 2) 控制台巡检队列
            if spec is None and self._process_inspect_item():
                return True
            # 3) 多群轮巡
            if spec is None and now - self._last_rotate > 20:
                self._last_rotate = now
                self._rotate_group()
                frame = self.session.fresh_frame()
                title = self.session.title_text(frame)
                spec = self.registry.resolve_group(title)
        if spec is None:
            self.stats.skipped += 1
            if self.stats.polls % 60 == 1:
                log.info("当前群「%s」不在白名单，跳过", title or "?")
            return False

        if self._current_group_id != spec.id:
            self._current_group_id = spec.id
            self._current_since = time.time()

        lines = self.session.read_lines(frame)
        target: ChatLine | None = None
        allow_self = bool(getattr(self.cfg, "dry_run", False) and getattr(self.cfg, "allow_self_dry_run", False))
        now = time.time()
        # 真实发送模式启动时忽略历史消息，避免回复停机期间的旧消息；
        # dry-run 不做这个保护，方便直接用当前最新消息做链路测试（不发出去）。
        if not getattr(self.cfg, "dry_run", True) and not self._self_seeded:
            for line in lines:
                self.seen[line.signature] = now
            self._self_seeded = True
            self._seen_group = spec.id
            log.info("启动保护：已忽略 %d 条历史消息，只处理启动后的新消息", len(lines))
            return False
        # 从别的页面/群切进来时，先吃掉当前可见的历史，避免一进群就回复旧消息；
        # 但如果是列表页看到「有人@我」才进的群，就只保留最新那条触发消息处理。
        if not getattr(self.cfg, "dry_run", True) and getattr(self, "_seen_group", None) != spec.id:
            cand = None
            if getattr(self.session, "entry_trigger", False):
                trig = list(getattr(spec, "triggers", []) or [])
                hits = [
                    line for line in lines
                    if not line.is_self and any(t and t in line.text for t in trig)
                ]
                cand = hits[-1] if hits else None
            for line in lines:
                if cand is not None and line is cand:
                    continue
                self.seen[line.signature] = now
            self._seen_group = spec.id
            if cand is None:
                log.info("进入群「%s」：忽略 %d 条已有消息，等待新消息", spec.name, len(lines))
                return False
            log.info("进群发现新 @：%s", cand.text[:50])
        for line in lines:
            if line.is_self and not allow_self:
                continue
            last = self.seen.get(line.signature)
            # 同一句话仍在屏幕上：续期，避免滚动时被当成新消息重复回复；
            # 超过 5 分钟再次出现则视为新消息（不漏队）。
            if last is not None and now - last < 300:
                self.seen[line.signature] = now
                continue
            target = line
            break
        if target is None:
            # 控制台巡检队列优先执行
            if self._process_inspect_item():
                return True
            # 当前群长时间没有新消息：先看列表里有没有 @，再轮巡
            if self.dwell_seconds > 0 and time.time() - self._current_since >= self.dwell_seconds:
                if self._try_mention_entry():
                    return True
                self._rotate_group()
            return False

        if spec.require_at and not any(
            t and t in target.text.replace("＠", "@") for t in spec.triggers
        ):
            log.debug("[%s] 未命中触发词 %s，忽略：%s", spec.name, spec.triggers, target.text[:40])
            self.seen[target.signature] = now
            self._prune_seen()
            return False

        log.info("[%s] 收到：%s", spec.name, target.text[:80])
        qr = spec.match_quick_reply(target.text)
        if qr is not None:
            res = self.handle_quick(qr, spec, target, seen_at=frame.ts, dedupe_key=target.signature)
        else:
            res = self.handle(
                target.text, spec.name, line=target, reply_style=spec.reply_style,
                group_id=spec.id, seen_at=frame.ts, dedupe_key=target.signature,
            )
        # 被限速挡下的消息不标记已读，下一轮继续处理，避免漏消息。
        if not (isinstance(res, dict) and res.get("ratePending")):
            self.seen[target.signature] = now
            self._prune_seen()
        self._current_since = time.time()
        return True

    def _prune_seen(self) -> None:
        if len(self.seen) > 5000:
            keep = sorted(self.seen.items(), key=lambda kv: kv[1])[-2000:]
            self.seen = dict(keep)

    def run_forever(self, max_idle_polls: int | None = None) -> None:
        log.info("开始轮询（dry_run=%s, 账号=%s）", self.cfg.dry_run, self.cfg.account_name)
        idle = 0
        while True:
            try:
                worked = self.run_once()
                idle = 0 if worked else idle + 1
                if max_idle_polls and idle >= max_idle_polls:
                    log.info("达到空转上限，退出")
                    return
            except SafetyAbort:
                raise
            except CaptureError as exc:
                self.stats.errors += 1
                log.warning("截图失败（窗口可能最小化）：%s；2s 后重试", exc)
                time.sleep(2)
            except (LinkError, OSError) as exc:
                self.stats.errors += 1
                log.error("链路/窗口异常：%s；5s 后重试", exc)
                time.sleep(5)
            time.sleep(self.cfg.poll_interval_ms / 1000)


def mock_lines(questions: list[str]) -> list[ChatLine]:
    from .vision import Rect

    out = []
    for i, q in enumerate(questions):
        out.append(ChatLine(q, Rect(320, 120 + i * 46, 420, 32), is_self=False, conf=0.98))
    return out
