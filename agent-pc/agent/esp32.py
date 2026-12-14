"""ESP32-S3 链路：WiFi TCP + 帧协议 + ACK 关联 + 故障安全。

重要原则：
- **绝不**在本机合成输入事件。所有键鼠动作只走 ESP32。
- 点击/按键类命令**不自动重试**（重复点击可能发错消息）；超时即中止本轮。
- 链路断开时固件会在 2s 内释放所有按键；PC 侧同时停止后续动作。
"""

from __future__ import annotations

import json
import logging
import socket
import threading
import time
from concurrent.futures import Future, TimeoutError as FutureTimeout
from dataclasses import dataclass
from typing import Any, Callable

from .config import AgentConfig
from .protocol import Frame, FrameParser, TYPE_ACK, TYPE_EVENT, TYPE_HELLO, encode_command

log = logging.getLogger("wxai.esp32")

IDEMPOTENT = {"ping", "move", "move_rel", "release_all", "status", "persona"}


class LinkError(RuntimeError):
    pass


class LinkTimeout(LinkError):
    pass


@dataclass
class Ack:
    ok: bool
    seq: int
    data: dict
    rtt_ms: int


class Esp32Link:
    def __init__(self, cfg: AgentConfig, dry_run: bool | None = None):
        self.cfg = cfg
        self.dry_run = cfg.dry_run if dry_run is None else dry_run
        self._sock: socket.socket | None = None
        self._seq = 0
        self._pending: dict[int, Future] = {}
        self._lock = threading.Lock()
        self._send_lock = threading.Lock()
        self._reader: threading.Thread | None = None
        self._stop = threading.Event()
        self._connected = False
        self._last_rtt = 0
        self._event_cb: Callable[[dict], None] | None = None
        self.parser = FrameParser()
        self.host = ""
        self.port = cfg.esp32_port

    # ------------------------------------------------------------------ 连接
    @property
    def connected(self) -> bool:
        return self._connected or self.dry_run

    @property
    def physical(self) -> bool:
        """真实 TCP 是否在线（dry-run 的 connected 不算）。"""
        return self._connected

    def on_event(self, cb: Callable[[dict], None]) -> None:
        self._event_cb = cb

    def _resolve(self) -> tuple[str, int]:
        """host=auto 时用 UDP 广播发现；否则用配置里的固定 IP。"""
        host = (self.cfg.esp32_host or "").strip()
        if host and host.lower() != "auto":
            return host, self.cfg.esp32_port
        from .discover import discover, pick

        log.info("ESP32 host=auto，UDP %d 广播发现中…", self.cfg.esp32_discovery_port)
        devices = discover(timeout=2.0, port=self.cfg.esp32_discovery_port)
        dev = pick(devices, self.cfg.esp32_serial)
        if not dev:
            raise LinkError(
                "未发现 ESP32：确认 PC 与设备在同一 WiFi、固件已启动、UDP 3233 未被防火墙拦截"
            )
        log.info("发现 ESP32：%s @ %s:%s", dev.get("serial"), dev.get("ip"), dev.get("port"))
        return str(dev["ip"]), int(dev.get("port") or self.cfg.esp32_port)

    def connect(self, attempts: int = 3) -> bool:
        if self.dry_run:
            log.warning("DRY-RUN：不连接 ESP32，所有动作只记录不执行")
            self._connected = True
            return True
        last: Exception | None = None
        for i in range(attempts):
            try:
                host, port = self._resolve()
                sock = socket.create_connection((host, port), timeout=self.cfg.esp32_timeout)
                sock.settimeout(self.cfg.esp32_timeout)
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                self._sock = sock
                self.host, self.port = host, port
                self._connected = True
                self._stop.clear()
                self._reader = threading.Thread(target=self._recv_loop, name="esp32-rx", daemon=True)
                self._reader.start()
                self._send({"cmd": "hello", "token": self.cfg.esp32_token, "account": self.cfg.account_id}, retry=1)
                try:
                    self.sync_screen()
                except LinkError as exc:
                    log.warning("下发虚拟桌面尺寸失败（绝对鼠标可能偏移）：%s", exc)
                log.info("ESP32 已连接 %s:%s", host, port)
                return True
            except (OSError, LinkError) as exc:
                last = exc
                log.warning("ESP32 连接失败（第 %d 次）：%s", i + 1, exc)
                time.sleep(0.6 * (i + 1))
        log.error("ESP32 连接最终失败：%s", last)
        return False

    def close(self) -> None:
        self._stop.set()
        self._connected = False
        try:
            if self._sock:
                self._sock.close()
        except OSError:
            pass
        self._sock = None
        for fut in list(self._pending.values()):
            if not fut.done():
                fut.set_exception(LinkError("link closed"))
        self._pending.clear()

    # ------------------------------------------------------------------ 收发
    def _next_seq(self) -> int:
        with self._lock:
            self._seq = (self._seq + 1) & 0xFFFF
            return self._seq

    def _recv_loop(self) -> None:
        assert self._sock is not None
        while not self._stop.is_set():
            try:
                chunk = self._sock.recv(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            if not chunk:
                break
            for frame in self.parser.feed(chunk):
                self._dispatch(frame)
        self._connected = False
        for fut in list(self._pending.values()):
            if not fut.done():
                fut.set_exception(LinkError("connection lost"))
        self._pending.clear()
        log.error("ESP32 链路断开；固件应在 2s 内释放所有按键，本轮停止发送")

    def _dispatch(self, frame: Frame) -> None:
        if frame.ftype == TYPE_ACK:
            fut = self._pending.pop(frame.seq, None)
            if fut and not fut.done():
                data = frame.json() or {}
                fut.set_result(data)
        elif frame.ftype == TYPE_EVENT:
            data = frame.json() or {}
            log.info("ESP32 事件：%s", data)
            if self._event_cb:
                self._event_cb(data)
        elif frame.ftype == TYPE_HELLO:
            log.info("ESP32 HELLO：%s", frame.json())

    def _send(self, cmd: dict, retry: int = 0, timeout: float | None = None) -> dict:
        cmd.setdefault("token", self.cfg.esp32_token)
        cmd["account"] = self.cfg.account_id
        if self.dry_run:
            safe = {k: ("***" if k == "token" else v) for k, v in cmd.items()}
            log.info("[DRY] %s", json.dumps(safe, ensure_ascii=False))
            return {"ok": True, "dryRun": True}

        if not self._sock or not self._connected:
            log.warning("ESP32 未连接，尝试重连一次")
            if not self.connect(attempts=1):
                raise LinkError("ESP32 未连接")

        timeout = timeout or self.cfg.esp32_timeout
        last: Exception | None = None
        tries = retry + 1 if cmd.get("cmd") in IDEMPOTENT else 1
        for _ in range(tries):
            seq = self._next_seq()
            fut: Future = Future()
            self._pending[seq] = fut
            started = time.perf_counter()
            try:
                frame = encode_command(cmd, seq)
                with self._send_lock:
                    self._sock.sendall(frame)
                data = fut.result(timeout=timeout)
                rtt = int((time.perf_counter() - started) * 1000)
                self._last_rtt = rtt
                if not data.get("ok", True):
                    raise LinkError(f"ESP32 拒绝命令：{data}")
                return {**data, "rtt_ms": rtt}
            except FutureTimeout:
                last = LinkTimeout(f"命令 {cmd.get('cmd')} 超时 {timeout}s")
            except OSError as exc:
                last = LinkError(f"发送失败：{exc}")
            finally:
                self._pending.pop(seq, None)
            if cmd.get("cmd") not in IDEMPOTENT:
                break
        raise last or LinkError("未知链路错误")

    # ------------------------------------------------------------------ 高层命令
    def ping(self) -> dict:
        return self._send({"cmd": "ping"}, retry=1)

    def status(self) -> dict:
        return self._send({"cmd": "status"}, retry=1)

    def move_abs(self, x: int, y: int, duration_ms: int = 180) -> dict:
        return self._send(
            {"cmd": "move", "x": int(x), "y": int(y), "abs": True, "dur": int(duration_ms)}, retry=1
        )

    def move_rel(self, dx: int, dy: int) -> dict:
        return self._send({"cmd": "move_rel", "dx": int(dx), "dy": int(dy)}, retry=1)

    def click(self, button: str = "left", count: int = 1) -> dict:
        # 危险动作：不重试
        return self._send({"cmd": "click", "button": button, "count": count})

    def key_tap(self, code: str, mods: list[str] | None = None, hold_ms: int = 60) -> dict:
        return self._send({"cmd": "key", "code": code, "mods": mods or [], "hold": hold_ms})

    def key_down(self, code: str) -> dict:
        return self._send({"cmd": "key_down", "code": code})

    def key_up(self, code: str) -> dict:
        return self._send({"cmd": "key_up", "code": code})

    def release_all(self) -> dict:
        return self._send({"cmd": "release_all"}, retry=1)

    def wheel(self, delta: int) -> dict:
        return self._send({"cmd": "wheel", "delta": int(delta)}, retry=1)

    def drag(self, dx: int, dy: int, step: int = 32, delay_ms: int = 8) -> dict:
        return self._send(
            {"cmd": "drag", "dx": int(dx), "dy": int(dy), "step": int(step), "delay": int(delay_ms)},
            timeout=max(2.0, (abs(dx) + abs(dy)) / 300 + 1.0),
        )

    def paste(self) -> dict:
        return self.key_tap("V", ["ctrl"], hold_ms=40)

    def press_enter(self) -> dict:
        return self.key_tap("ENTER", [], hold_ms=40)

    def set_persona(self, level: str) -> dict:
        return self._send({"cmd": "persona", "level": level}, retry=1)

    def sync_screen(self) -> dict:
        """把虚拟桌面物理像素范围告诉固件：绝对 HID 鼠标换算 0..32767 需要它。"""
        from .capture import virtual_screen

        x, y, w, h = virtual_screen()
        return self._send({"cmd": "screen", "x": x, "y": y, "w": w, "h": h}, retry=1)

    @property
    def last_rtt_ms(self) -> int:
        return self._last_rtt
