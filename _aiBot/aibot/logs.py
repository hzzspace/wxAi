"""统一日志：控制台终端（内存环形缓冲）+ 文件轮转。

控制台通过 /api/console/poll?since=seq 增量拉取，无需 WebSocket。
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from logging.handlers import RotatingFileHandler
from pathlib import Path

_LEVEL_TO_STR = {
    logging.DEBUG: "debug",
    logging.INFO: "info",
    logging.WARNING: "warn",
    logging.ERROR: "error",
    logging.CRITICAL: "error",
}


class LogBus:
    def __init__(self, maxlen: int = 2500):
        self._items: deque[dict] = deque(maxlen=maxlen)
        self._seq = 0
        self._lock = threading.Lock()

    def add(self, level: str, module: str, text: str) -> dict:
        now = time.time()
        with self._lock:
            self._seq += 1
            item = {
                "seq": self._seq,
                "ts": now,
                "time": time.strftime("%H:%M:%S", time.localtime(now)),
                "level": level,
                "module": module,
                "text": str(text),
            }
            self._items.append(item)
            return item

    def since(self, seq: int = 0, limit: int = 400) -> tuple[list[dict], int]:
        with self._lock:
            if self._seq < seq:
                seq = 0
            items = [it for it in self._items if it["seq"] > seq]
            if limit and len(items) > limit:
                items = items[-limit:]
            return items, self._seq

    def tail(self, n: int = 120) -> list[dict]:
        with self._lock:
            return list(self._items)[-n:]


bus = LogBus()


class BusHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        try:
            level = getattr(record, "lvl", None) or _LEVEL_TO_STR.get(record.levelno, "info")
            module = getattr(record, "mod", None) or record.name.split(".")[-1]
            text = record.getMessage()
            if record.exc_info:
                text += "\n" + logging.Formatter().formatException(record.exc_info)
            bus.add(level, module, text)
        except Exception:  # noqa: BLE001
            pass


class ModLog:
    """带模块标签的轻量 logger：log.info/ok/warn/error/step。"""

    def __init__(self, module: str):
        self.module = module
        self._log = logging.getLogger(f"aibot.{module}")

    def _emit(self, level: str, msg: str) -> None:
        lvl = {"ok": "INFO", "step": "INFO"}.get(level, level.upper())
        if lvl == "WARN":
            lvl = "WARNING"
        self._log.log(getattr(logging, lvl, logging.INFO), msg, extra={"mod": self.module, "lvl": level})

    def debug(self, msg: str) -> None:
        self._emit("debug", msg)

    def info(self, msg: str) -> None:
        self._emit("info", msg)

    def ok(self, msg: str) -> None:
        self._emit("ok", msg)

    def warn(self, msg: str) -> None:
        self._emit("warn", msg)

    def error(self, msg: str) -> None:
        self._emit("error", msg)

    def step(self, msg: str) -> None:
        self._emit("step", msg)


def get_log(module: str) -> ModLog:
    return ModLog(module)


_configured = False


def setup_logging(data_dir: Path, level: str = "INFO") -> None:
    global _configured
    if _configured:
        return
    _configured = True
    logs_dir = Path(data_dir) / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    fmt = logging.Formatter("%(asctime)s %(levelname)-5s %(name)s | %(message)s", "%H:%M:%S")
    con = logging.StreamHandler()
    con.setFormatter(fmt)
    bus_handler = BusHandler()
    fh = RotatingFileHandler(logs_dir / "aibot.log", maxBytes=3_000_000, backupCount=3, encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)-5s %(name)s | %(message)s"))
    root.addHandler(con)
    root.addHandler(bus_handler)
    root.addHandler(fh)
    # 降低第三方噪音
    for name in ("uvicorn.access", "uvicorn.error", "websockets", "PIL", "httpx"):
        logging.getLogger(name).setLevel(logging.WARNING)
