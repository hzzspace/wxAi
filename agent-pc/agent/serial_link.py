"""ESP32-S3 USB 串口链路（PC ↔ ESP32），与 Esp32Link 同接口。

协议：一行一个 JSON，前缀 "WXAI "
    PC →  WXAI {"cmd":"status","token":"..."}\n
    设备 → WXAI {"ok":true,"mounted":true,...}\n
日志也走同一串口，读取端只处理包含 "WXAI " 的行。
"""

from __future__ import annotations

import json
import logging
import threading
import time

import serial

from .config import AgentConfig

log = logging.getLogger("wxai.serial")


class SerialLinkError(RuntimeError):
    pass


class SerialLink:
    def __init__(self, cfg: AgentConfig, dry_run: bool | None = None):
        self.cfg = cfg
        self.dry_run = cfg.dry_run if dry_run is None else dry_run
        self.port = cfg.esp32_serial_port
        self.baud = cfg.esp32_baud
        self.host = self.port
        self.port_num = 0
        self._ser: serial.Serial | None = None
        self._lock = threading.RLock()
        self._cond = threading.Condition()
        self._ack: dict | None = None
        self._closed = False
        self._last_rtt = 0
        self._reader: threading.Thread | None = None

    # ------------------------------------------------------------------ 连接
    @property
    def connected(self) -> bool:
        return self._ser is not None or self.dry_run

    @property
    def physical(self) -> bool:
        return self._ser is not None

    def connect(self, attempts: int = 3) -> bool:
        if self.dry_run:
            log.warning("DRY-RUN：不打开串口 %s", self.port)
            return True
        for i in range(attempts):
            try:
                self._ser = serial.Serial(self.port, self.baud, timeout=0.2, write_timeout=1)
                self._ser.reset_input_buffer()
                self._ser.reset_output_buffer()
                self._closed = False
                self._reader = threading.Thread(target=self._read_loop, name="esp32-serial", daemon=True)
                self._reader.start()
                ack = self._request({"cmd": "hello", "account": self.cfg.account_id}, timeout=2.0)
                if ack and ack.get("ok"):
                    log.info("串口 ESP32 已连接 %s @ %d", self.port, self.baud)
                    return True
                log.warning("串口 hello 失败：%s", ack)
            except Exception as exc:  # noqa: BLE001
                log.warning("串口连接失败（第 %d 次）：%s", i + 1, exc)
            self.close()
            time.sleep(0.4 * (i + 1))
        log.error("串口 ESP32 连接最终失败（%s）", self.port)
        return False

    def close(self) -> None:
        self._closed = True
        try:
            if self._ser is not None:
                self._ser.close()
        except OSError:
            pass
        self._ser = None
        with self._cond:
            self._cond.notify_all()

    def _read_loop(self) -> None:
        buf = b""
        while not self._closed and self._ser is not None:
            try:
                data = self._ser.read(4096)
            except Exception:  # noqa: BLE001
                break
            if not data:
                continue
            buf += data
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                line = raw.decode("utf-8", "replace")
                idx = line.find("WXAI ")
                if idx < 0:
                    continue
                try:
                    obj = json.loads(line[idx + 5 :].strip())
                except json.JSONDecodeError:
                    continue
                with self._cond:
                    self._ack = obj
                    self._cond.notify_all()

    # ------------------------------------------------------------------ 收发
    def _request(self, cmd: dict, timeout: float = 1.5) -> dict:
        if self.dry_run:
            safe = {k: ("***" if k == "token" else v) for k, v in cmd.items()}
            log.info("[DRY-serial] %s", json.dumps(safe, ensure_ascii=False))
            return {"ok": True, "dryRun": True}

        with self._lock:
            if self._ser is None:
                raise SerialLinkError("串口未连接")
            with self._cond:
                self._ack = None
            payload = dict(cmd)
            payload.setdefault("token", self.cfg.esp32_token)
            line = ("WXAI " + json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
            started = time.perf_counter()
            try:
                self._ser.write(line)
                self._ser.flush()
            except Exception as exc:  # noqa: BLE001
                raise SerialLinkError(f"串口写入失败：{exc}") from exc
            with self._cond:
                if not self._cond.wait(timeout):
                    raise SerialLinkError(f"串口命令 {cmd.get('cmd')} 超时")
                ack = self._ack or {}
            self._last_rtt = int((time.perf_counter() - started) * 1000)
            if not ack.get("ok", True):
                raise SerialLinkError(f"ESP32 拒绝：{ack}")
            return ack

    # ------------------------------------------------------------------ 高层
    def ping(self) -> dict:
        return self._request({"cmd": "ping"}, timeout=1.0)

    def status(self) -> dict:
        return self._request({"cmd": "status"})

    def move_abs(self, x: int, y: int, duration_ms: int = 180) -> dict:
        return self._request({"cmd": "move", "x": int(x), "y": int(y), "abs": True, "dur": int(duration_ms)})

    def move_rel(self, dx: int, dy: int) -> dict:
        return self._request({"cmd": "move_rel", "dx": int(dx), "dy": int(dy)})

    def home(self) -> dict:
        return self._request({"cmd": "home"}, timeout=2.5)

    def move_slow(self, dx: int, dy: int, step: int = 8, delay_ms: int = 12) -> dict:
        return self._request(
            {"cmd": "move_slow", "dx": int(dx), "dy": int(dy), "step": int(step), "delay": int(delay_ms)},
            timeout=max(1.5, abs(dx + dy) / 400 + 1.0),
        )

    def press(self, hold_ms: int = 800) -> dict:
        return self._request({"cmd": "press", "hold": int(hold_ms)}, timeout=hold_ms / 1000 + 1.0)

    def wheel(self, delta: int) -> dict:
        return self._request({"cmd": "wheel", "delta": int(delta)})

    def drag(self, dx: int, dy: int, step: int = 32, delay_ms: int = 8) -> dict:
        return self._request(
            {"cmd": "drag", "dx": int(dx), "dy": int(dy), "step": int(step), "delay": int(delay_ms)},
            timeout=max(1.5, (abs(dx) + abs(dy)) / 300 + 1.0),
        )

    def click(self, button: str = "left", count: int = 1) -> dict:
        return self._request({"cmd": "click", "button": button, "count": count})

    def key_tap(self, code: str, mods: list[str] | None = None, hold_ms: int = 60) -> dict:
        return self._request({"cmd": "key", "code": code, "mods": mods or [], "hold": hold_ms})

    def key_down(self, code: str) -> dict:
        return self._request({"cmd": "key_down", "code": code})

    def key_up(self, code: str) -> dict:
        return self._request({"cmd": "key_up", "code": code})

    def release_all(self) -> dict:
        return self._request({"cmd": "release_all"})

    def paste(self) -> dict:
        return self.key_tap("V", ["ctrl"], hold_ms=40)

    def press_enter(self) -> dict:
        return self.key_tap("ENTER", [], hold_ms=40)

    def set_persona(self, level: str) -> dict:
        return self._request({"cmd": "persona", "level": level})

    def sync_screen(self) -> dict:
        from .capture import virtual_screen

        x, y, w, h = virtual_screen()
        return self._request({"cmd": "screen", "x": x, "y": y, "w": w, "h": h})

    @property
    def last_rtt_ms(self) -> int:
        return self._last_rtt
