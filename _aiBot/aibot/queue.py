"""巡检任务队列：FIFO、去重、步骤记录。"""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Task:
    id: str
    group: str
    sender: str = ""
    preview: str = ""
    trigger: str = ""
    source: str = "list"          # list / top / sweep / manual
    status: str = "pending"       # pending / running / done / skipped / failed
    reply: str = ""
    error: str = ""
    created: float = field(default_factory=time.time)
    updated: float = field(default_factory=time.time)
    steps: list[dict] = field(default_factory=list)

    def to_dict(self, max_steps: int = 14) -> dict:
        return {
            "id": self.id,
            "group": self.group,
            "sender": self.sender,
            "preview": self.preview,
            "trigger": self.trigger,
            "source": self.source,
            "status": self.status,
            "reply": self.reply,
            "error": self.error,
            "created": self.created,
            "updated": self.updated,
            "steps": self.steps[-max_steps:],
        }


class TaskQueue:
    def __init__(self, ttl_sec: float = 300.0, max_keep: int = 60):
        self._lock = threading.RLock()
        self._tasks: list[Task] = []
        self._recent: dict[str, float] = {}
        self._ttl = ttl_sec
        self._max_keep = max_keep
        self._seq = 0

    def set_ttl(self, ttl: float) -> None:
        self._ttl = max(10.0, float(ttl))

    # ------------------------------------------------------------------ 入队
    def enqueue(
        self,
        group: str,
        sender: str = "",
        preview: str = "",
        trigger: str = "",
        *,
        source: str = "list",
        dedupe_key: str = "",
        text: str = "",
    ) -> Task | None:
        now = time.time()
        key = dedupe_key or f"{group}|{sender}|{(text or preview)[:60]}"
        with self._lock:
            last = self._recent.get(key)
            if last is not None and now - last < self._ttl:
                return None
            # 队列已满则拒绝新任务
            pending = sum(1 for t in self._tasks if t.status in ("pending", "running"))
            if pending >= 50:
                return None
            self._recent[key] = now
            self._seq += 1
            task = Task(
                id=f"t{self._seq}",
                group=str(group or "").strip(),
                sender=str(sender or "").strip(),
                preview=str(preview or "").strip(),
                trigger=str(trigger or "").strip(),
                source=source,
                created=now,
                updated=now,
            )
            if text:
                task.preview = task.preview or str(text)
            self._tasks.append(task)
            self._trim(now)
            return task

    def _trim(self, now: float) -> None:
        # 清理过期的去重键
        if len(self._recent) > 800:
            self._recent = {k: v for k, v in self._recent.items() if now - v < self._ttl}
        # 只保留最近 max_keep 条已完成任务
        done = [t for t in self._tasks if t.status in ("done", "skipped", "failed")]
        if len(done) > self._max_keep:
            drop = set(id(t) for t in done[: len(done) - self._max_keep])
            self._tasks = [t for t in self._tasks if id(t) not in drop]

    # ------------------------------------------------------------------ 取任务
    def next_pending(self) -> Task | None:
        with self._lock:
            for t in self._tasks:
                if t.status == "pending":
                    return t
        return None

    def get(self, task_id: str) -> Task | None:
        with self._lock:
            for t in self._tasks:
                if t.id == task_id:
                    return t
        return None

    def running(self) -> Task | None:
        with self._lock:
            for t in self._tasks:
                if t.status == "running":
                    return t
        return None

    # ------------------------------------------------------------------ 更新
    def set_status(self, task: Task | str, status: str, *, reply: str = "", error: str = "") -> Task | None:
        task_id = task if isinstance(task, str) else task.id
        with self._lock:
            t = next((x for x in self._tasks if x.id == task_id), None)
            if t is None:
                return None
            t.status = status
            t.updated = time.time()
            if reply:
                t.reply = reply
            if error:
                t.error = error
            return t

    def step(self, task: Task | str, name: str, note: str = "") -> None:
        task_id = task if isinstance(task, str) else task.id
        with self._lock:
            t = next((x for x in self._tasks if x.id == task_id), None)
            if t is None:
                return
            t.steps.append({"name": name, "note": note, "ts": time.time()})
            t.updated = time.time()

    def clear(self) -> None:
        with self._lock:
            self._tasks = [t for t in self._tasks if t.status == "running"]
            self._recent.clear()

    # ------------------------------------------------------------------ 查询
    def stats(self) -> dict:
        with self._lock:
            c = {"pending": 0, "running": 0, "done": 0, "skipped": 0, "failed": 0, "total": len(self._tasks)}
            for t in self._tasks:
                c[t.status] = c.get(t.status, 0) + 1
            return c

    def snapshot(self, limit: int = 30) -> dict:
        with self._lock:
            stats = self.stats()
            items = [t.to_dict() for t in self._tasks[-limit:]]
        return {"summary": stats, "items": list(reversed(items))}

    def pending_count(self) -> int:
        with self._lock:
            return sum(1 for t in self._tasks if t.status in ("pending", "running"))
