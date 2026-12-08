"""HTTP 客户端：Brain（问答）+ Orchestrator（日志/事件）。

只用标准库 urllib，避免在客服 PC 上装一堆依赖。
"""

from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request

log = logging.getLogger("wxai.api")


class ApiError(RuntimeError):
    pass


def _post(url: str, payload: dict, timeout: float = 10.0) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json; charset=utf-8"}, method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")[:300]
        raise ApiError(f"HTTP {exc.code}: {body}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ApiError(f"无法连接 {url}: {exc}") from exc


def _get(url: str, timeout: float = 3.0) -> dict:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        raise ApiError(f"GET {url} 失败: {exc}") from exc


class BrainClient:
    def __init__(self, base_url: str, timeout: float = 12.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def health(self) -> dict:
        return _get(f"{self.base_url}/health")

    def ask(
        self,
        question: str,
        conv_id: str,
        group: str = "",
        account: str = "",
        history: list[dict] | None = None,
    ) -> dict:
        started = time.perf_counter()
        data = _post(
            f"{self.base_url}/answer",
            {
                "question": question,
                "conv_id": conv_id,
                "group": group,
                "account": account,
                "history": history or [],
            },
            timeout=self.timeout,
        )
        data["_client_ms"] = int((time.perf_counter() - started) * 1000)
        return data


class EventClient:
    def __init__(self, base_url: str, account: str, timeout: float = 2.0, device: str = ""):
        self.base_url = base_url.rstrip("/")
        self.account = account
        self.device = device
        self.timeout = timeout

    def heartbeat(self, online: bool = True, **extra) -> None:
        try:
            _post(
                f"{self.base_url}/api/v1/agent/heartbeat",
                {"account": self.account, "online": online, **extra},
                timeout=self.timeout,
            )
        except ApiError as exc:
            log.debug("心跳上报失败（不影响主流程）：%s", exc)

    def event(self, level: str, node: str, msg: str, trace_id: str = "", **extra) -> None:
        try:
            payload = {"level": level, "node": node, "msg": msg, "account": self.account,
                       "traceId": trace_id, **extra}
            if self.device:
                payload.setdefault("device", self.device)
            _post(f"{self.base_url}/api/v1/agent/event", payload, timeout=self.timeout)
        except ApiError as exc:
            log.debug("事件上报失败（不影响主流程）：%s", exc)

    def reply_sent(self, group: str, question: str, answer: dict, trace_id: str) -> None:
        self.event(
            "INFO",
            "执行",
            f"[{group}] 已发送 tier={answer.get('tier')} q={question[:30]}",
            trace_id,
            group=group,
            tier=answer.get("tier"),
            citations=len(answer.get("citations") or []),
        )

    def enqueue(
        self,
        group: str,
        group_id: str,
        sender: str,
        text: str,
        matched: str = "",
        dedupe_key: str = "",
        seen_at: float = 0.0,
    ) -> dict | None:
        """命中触发词时，把这条消息放进巡检队列（有序、可标记完成）。"""
        try:
            data = _post(
                f"{self.base_url}/api/v1/inspect/enqueue",
                {
                    "groupId": group_id or group,
                    "groupTitle": group,
                    "sender": sender,
                    "text": text,
                    "matched": matched,
                    "dedupeKey": dedupe_key,
                    "seenAt": seen_at,
                },
                timeout=self.timeout,
            )
            return data.get("data")
        except ApiError as exc:
            log.debug("入队失败（不影响主流程）：%s", exc)
            return None

    def set_status(self, qid: str, status: str, *, error: str = "", reply: str = "") -> None:
        """把 pipeline 的实际处理结果回写到队列，避免一直 pending。"""
        try:
            _post(
                f"{self.base_url}/api/v1/inspect/queue/{qid}/status",
                {"status": status, "error": error, "reply": reply},
                timeout=self.timeout,
            )
        except ApiError as exc:
            log.debug("巡检状态回写失败：%s", exc)

    def bump(self, flag: str) -> None:
        """记录功能开关的真实使用次数（只在真的用到了才加）。"""
        try:
            _post(f"{self.base_url}/api/v1/inspect/flags/{flag}/usage", {}, timeout=self.timeout)
        except ApiError as exc:
            log.debug("功能计数失败：%s", exc)
