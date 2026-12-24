"""wxAi Keyboard 扩展（WS）桥接：向键盘扩展发送 insert / send / delete 指令。

协议（与已安装 iOS 扩展一致）：
  WS /ws/ios/keyboard?token=wxai-local&device=iphone12
  PC → {"type":"insert","text":"..."} | {"type":"send"} | {"type":"delete"}
"""

from __future__ import annotations

import asyncio
import json
import threading

from .logs import get_log

log = get_log("键盘")


class KeyboardBridge:
    def __init__(self) -> None:
        # ws -> {"device": str, "loop": event loop, "send": async fn(text)}
        self._clients: dict[object, dict] = {}
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None

    def set_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    # ------------------------------------------------------------------ 注册
    def register(self, ws: object, device: str, loop=None, sender=None) -> None:
        loop = loop or self._loop
        if sender is None:
            def sender(text: str, _ws=ws):
                return _ws.send_text(text)
        entry = {"device": device or "", "loop": loop, "send": sender}
        with self._lock:
            self._clients[ws] = entry
        log.ok(f"键盘扩展已连接（device={device}，在线 {self.count()}）")

    def unregister(self, ws: object) -> None:
        with self._lock:
            entry = self._clients.pop(ws, None)
        if entry is not None:
            log.warn(f"键盘扩展断开（device={entry.get('device')}，在线 {self.count()}）")

    def count(self, device: str | None = None) -> int:
        with self._lock:
            if device:
                return sum(1 for e in self._clients.values() if e.get("device") == device)
            return len(self._clients)

    # ------------------------------------------------------------------ 发送
    def _send_all(self, payload: dict, device: str | None = None, timeout: float = 1.5) -> int:
        with self._lock:
            targets = [
                (ws, e) for ws, e in self._clients.items() if not device or e.get("device") == device
            ]
        if not targets:
            return 0
        text = json.dumps(payload, ensure_ascii=False)
        sent = 0
        dead = []
        for ws, entry in targets:
            loop = entry.get("loop")
            try:
                if loop is None or not loop.is_running():
                    dead.append(ws)
                    continue
                fut = asyncio.run_coroutine_threadsafe(entry["send"](text), loop)
                fut.result(timeout=timeout)
                sent += 1
            except Exception:  # noqa: BLE001
                dead.append(ws)
        if dead:
            with self._lock:
                for ws in dead:
                    self._clients.pop(ws, None)
        return sent

    def insert(self, text: str, device: str | None = None) -> int:
        if not text:
            return 0
        # 长文本分块发送，避免单帧过大或输入法丢字
        content = str(text)
        if len(content) <= 60:
            return self._send_all({"type": "insert", "text": content}, device)
        sent = 0
        for i in range(0, len(content), 60):
            got = self._send_all({"type": "insert", "text": content[i : i + 60]}, device)
            if not got:
                return 0
            sent = max(sent, got)
        return sent

    def send(self, device: str | None = None) -> int:
        return self._send_all({"type": "send"}, device)

    def delete(self, count: int = 1, device: str | None = None) -> int:
        n = max(1, min(int(count or 1), 400))
        sent = 0
        for _ in range(n):
            got = self._send_all({"type": "delete"}, device)
            if not got:
                break
            sent = max(sent, got)
        return sent
