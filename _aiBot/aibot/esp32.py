"""ESP32-S3 USB 串口链路（PC ↔ ESP32 BLE HID）。

协议沿用固件：一行一个 JSON，前缀 "WXAI "；PC 发命令也带 token。
命令：hello / status / ping / home / move / move_rel / move_slow / click / press / drag / wheel / key / release_all ...
"""

from __future__ import annotations

import json
import threading
import time
from typing import Any

import serial
import serial.tools.list_ports

from .logs import get_log

log = get_log("ESP32")


class SerialLinkError(RuntimeError):
    pass


def find_serial_port(preferred: str = "auto") -> str:
    if preferred and preferred.strip().lower() not in ("", "auto"):
        return preferred.strip()
    try:
        ports = list(serial.tools.list_ports.comports())
    except Exception:  # noqa: BLE001
        ports = []
    for p in ports:
        text = f"{p.device} {p.description or ''} {p.hwid or ''}".upper()
        if any(k in text for k in ("1A86", "CH340", "CH341", "CP210", "ESP32")):
            return p.device
    for p in ports:
        if p.device.upper() == "COM5":
            return p.device
    return "COM5"


class SerialLink:
    def __init__(self, cfg_store):
        self.cfg_store = cfg_store
        self._ser: serial.Serial | None = None
        self._port = ""
        self._baud = 115200
        self._lock = threading.RLock()
        self._cond = threading.Condition()
        self._ack: dict | None = None
        self._closed = False
        self._reader: threading.Thread | None = None
        self._last_rtt = 0
        self._token = ""
        self.port = ""

    # ------------------------------------------------------------------ config
    def _cfg(self, key: str, default: Any) -> Any:
        try:
            return self.cfg_store.get().get(key, default)
        except Exception:  # noqa: BLE001
            return default

    @property
    def connected(self) -> bool:
        try:
            return self._ser is not None and self._ser.is_open
        except Exception:  # noqa: BLE001
            return False

    @property
    def physical(self) -> bool:
        return self.connected

    @property
    def last_rtt_ms(self) -> int:
        return self._last_rtt

    def info(self) -> dict:
        return {
            "connected": self.connected,
            "port": self._port or self.port,
            "baud": self._baud,
            "rtt_ms": self._last_rtt,
        }

    # ------------------------------------------------------------------ 连接
    def connect(self, attempts: int = 1) -> bool:
        cfg = {}
        try:
            cfg = self.cfg_store.get()
        except Exception:  # noqa: BLE001
            pass
        self._baud = int(cfg.get("serial_baud") or 115200)
        self._token = str(cfg.get("esp32_token") or "")
        port = find_serial_port(str(cfg.get("serial_port") or "auto"))
        self.port = port
        for i in range(max(1, attempts)):
            if self._closed:
                # 新一次连接请求：重置关闭标记
                pass
            try:
                self._ser = serial.Serial(port, self._baud, timeout=0.2, write_timeout=1)
                self._port = port
                self._ser.reset_input_buffer()
                self._ser.reset_output_buffer()
                self._closed = False
                self._ack = None
                self._reader = threading.Thread(target=self._read_loop, name="aibot-serial", daemon=True)
                self._reader.start()
                ack = self._request({"cmd": "hello"}, timeout=2.0)
                if ack and ack.get("ok"):
                    log.ok(f"ESP32 已连接 {port} @ {self._baud}")
                    return True
                log.warn(f"ESP32 hello 无响应：{ack}")
            except Exception as exc:  # noqa: BLE001
                log.debug(f"串口 {port} 连接失败（第 {i + 1} 次）：{exc}")
            self.close()
            if i + 1 < attempts:
                time.sleep(0.5 * (i + 1))
        return False

    def close(self) -> None:
        self._closed = True
        try:
            if self._ser is not None:
                self._ser.close()
        except Exception:  # noqa: BLE001
            pass
        self._ser = None
        with self._cond:
            self._cond.notify_all()

    def _read_loop(self) -> None:
        buf = b""
        ser = self._ser
        while not self._closed and ser is not None:
            try:
                data = ser.read(4096)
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
                if not isinstance(obj, dict):
                    continue
                with self._cond:
                    self._ack = obj
                    self._cond.notify_all()

    # ------------------------------------------------------------------ 收发
    def _request(self, cmd: dict, timeout: float = 1.5) -> dict:
        with self._lock:
            if self._ser is None or not self._ser.is_open:
                raise SerialLinkError(f"ESP32 串口未连接（{self.port or '未找到 COM 口'}）")
            with self._cond:
                self._ack = None
            payload = dict(cmd)
            payload.setdefault("token", self._token)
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

    def home(self) -> dict:
        return self._request({"cmd": "home"}, timeout=2.5)

    def move_abs(self, x: int, y: int, duration_ms: int = 180) -> dict:
        return self._request({"cmd": "move", "x": int(x), "y": int(y), "abs": True, "dur": int(duration_ms)})

    def move_rel(self, dx: int, dy: int) -> dict:
        return self._request({"cmd": "move_rel", "dx": int(dx), "dy": int(dy)})

    def move_slow(self, dx: int, dy: int, step: int = 8, delay_ms: int = 12) -> dict:
        return self._request(
            {"cmd": "move_slow", "dx": int(dx), "dy": int(dy), "step": int(step), "delay": int(delay_ms)},
            timeout=max(1.5, abs(dx + dy) / 400 + 1.0),
        )

    def click(self, button: str = "left", count: int = 1) -> dict:
        return self._request({"cmd": "click", "button": button, "count": int(count)})

    def press(self, hold_ms: int = 850) -> dict:
        return self._request({"cmd": "press", "hold": int(hold_ms)}, timeout=hold_ms / 1000 + 1.2)

    def drag(self, dx: int, dy: int, step: int = 32, delay_ms: int = 8) -> dict:
        return self._request(
            {"cmd": "drag", "dx": int(dx), "dy": int(dy), "step": int(step), "delay": int(delay_ms)},
            timeout=max(1.5, (abs(dx) + abs(dy)) / 300 + 1.0),
        )

    def wheel(self, delta: int) -> dict:
        return self._request({"cmd": "wheel", "delta": int(delta)})

    def key_tap(self, code: str, mods: list[str] | None = None, hold_ms: int = 60) -> dict:
        return self._request({"cmd": "key", "code": code, "mods": mods or [], "hold": int(hold_ms)})

    def release_all(self) -> dict:
        return self._request({"cmd": "release_all"})
