"""Agent 本地控制口：给控制台做「指针校准 / 反@测试」用。

只监听 127.0.0.1，由 orchestrator 代理转发；不暴露到局域网。
端点（全部 JSON）：

  GET  /health          → 是否连上 ESP32
  GET  /state           → 自归位以来的累计计数 + 校准摘要
  POST /home            → 指针推到左上角，累计计数清零
  POST /nudge {dx,dy}   → 慢速相对移动（计数）
  POST /click           → 左键单击
  POST /press {hold}    → 长按（毫秒）
  POST /tap {px,py}     → 归位 + 插值移动 + 点击
  POST /tap_counts {dx,dy} → 归位 + 移动指定计数 + 点击（测试记录点）
"""

from __future__ import annotations

import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .calib import Calib

log = logging.getLogger("wxai.control")


class _State:
    def __init__(self, link: Any, calib_path: Path, base: str = "http://127.0.0.1:8000", device: str = "iphone12"):
        self.link = link
        self.calib_path = calib_path
        self.calib = Calib.load(calib_path)
        self.base = base.rstrip("/")
        self.device = device or "iphone12"
        self.acc_x = 0
        self.acc_y = 0
        self.lock = threading.Lock()

    def reload(self) -> None:
        self.calib = Calib.load(self.calib_path)


def _handler(state: _State):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:  # noqa: D401
            log.debug("control %s", fmt % args)

        def _send(self, code: int, payload: dict) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _body(self) -> dict:
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if n <= 0:
                    return {}
                return json.loads(self.rfile.read(n).decode("utf-8"))
            except Exception:  # noqa: BLE001
                return {}

        def do_GET(self) -> None:  # noqa: N802
            try:
                if self.path.startswith("/health"):
                    conn = getattr(state.link, "connected", False)
                    ok = bool(conn() if callable(conn) else conn)
                    return self._send(200, {"code": 0, "data": {"ok": ok}})
                if self.path.startswith("/state"):
                    state.reload()
                    return self._send(200, {
                        "code": 0,
                        "data": {
                            "dx": state.acc_x,
                            "dy": state.acc_y,
                            "calib": state.calib.summary(),
                        },
                    })
                return self._send(404, {"code": 1, "error": "not found"})
            except Exception as exc:  # noqa: BLE001
                return self._send(500, {"code": 1, "error": str(exc)})

        def do_POST(self) -> None:  # noqa: N802
            body = self._body()
            try:
                from . import activity

                path = self.path.split("?")[0]
                if path in ("/home", "/nudge", "/click", "/press", "/tap", "/tap_counts", "/wheel", "/drag"):
                    activity.note_calib(25.0)
                with state.lock:
                    if path == "/autocalib":
                        from .autocalib import auto_calibrate

                        res = auto_calibrate(
                            state.link, state.calib, state.base, state.device, busy_seconds=25.0
                        )
                        state.reload()
                        return self._send(
                            200 if res.get("ok") else 409,
                            {"code": 0 if res.get("ok") else 2, "data": res},
                        )
                    if path == "/wheel":
                        delta = int(body.get("delta") or 0)
                        state.link.wheel(delta)
                        return self._send(200, {"code": 0, "data": {"delta": delta}})
                    if path == "/drag":
                        dx = int(body.get("dx") or 0)
                        dy = int(body.get("dy") or 0)
                        state.link.drag(dx, dy)
                        return self._send(200, {"code": 0, "data": {"dx": dx, "dy": dy}})
                    if path == "/state":
                        state.reload()
                        return self._send(200, {
                            "code": 0,
                            "data": {
                                "dx": state.acc_x,
                                "dy": state.acc_y,
                                "calib": state.calib.summary(),
                            },
                        })
                    if path == "/esp32":
                        try:
                            st = state.link.status()
                        except Exception as exc:  # noqa: BLE001
                            return self._send(500, {"code": 1, "error": str(exc)[:200]})
                        return self._send(200, {"code": 0, "data": st})
                    if path == "/home":
                        state.link.home()
                        state.acc_x = 0
                        state.acc_y = 0
                        return self._send(200, {"code": 0, "data": {"dx": 0, "dy": 0}})
                    if path == "/nudge":
                        dx = int(body.get("dx") or 0)
                        dy = int(body.get("dy") or 0)
                        step = int(body.get("step") or 8)
                        delay = int(body.get("delay") or 12)
                        if dx or dy:
                            state.link.move_slow(dx, dy, step=step, delay_ms=delay)
                            state.acc_x += dx
                            state.acc_y += dy
                        return self._send(200, {"code": 0, "data": {"dx": state.acc_x, "dy": state.acc_y}})
                    if path == "/click":
                        state.link.click()
                        return self._send(200, {"code": 0, "data": {"ok": True}})
                    if path == "/press":
                        hold = int(body.get("hold") or 800)
                        state.link.press(hold_ms=hold)
                        return self._send(200, {"code": 0, "data": {"ok": True}})
                    if path == "/tap_counts":
                        dx = int(body.get("dx") or 0)
                        dy = int(body.get("dy") or 0)
                        state.link.home()
                        state.acc_x, state.acc_y = 0, 0
                        if dx or dy:
                            state.link.move_slow(dx, dy)
                            state.acc_x, state.acc_y = dx, dy
                        state.link.click()
                        return self._send(200, {"code": 0, "data": {"dx": dx, "dy": dy}})
                    if path == "/tap":
                        px = int(body.get("px") or 0)
                        py = int(body.get("py") or 0)
                        state.reload()
                        got = state.calib.counts_for(px, py)
                        if got is None:
                            return self._send(409, {"code": 2, "error": "还没有校准锚点"})
                        dx, dy = got
                        state.link.home()
                        state.acc_x, state.acc_y = 0, 0
                        if dx or dy:
                            state.link.move_slow(dx, dy)
                            state.acc_x, state.acc_y = dx, dy
                        state.link.click()
                        return self._send(200, {"code": 0, "data": {"px": px, "py": py, "dx": dx, "dy": dy}})
                return self._send(404, {"code": 1, "error": "not found"})
            except Exception as exc:  # noqa: BLE001
                log.warning("控制口执行失败 %s：%s", self.path, exc)
                return self._send(500, {"code": 1, "error": str(exc)})

    return Handler


def start(
    link: Any,
    calib_path: str | Path,
    port: int = 8011,
    base: str = "http://127.0.0.1:8000",
    device: str = "iphone12",
) -> ThreadingHTTPServer:
    state = _State(link, Path(calib_path), base=base, device=device)
    srv = ThreadingHTTPServer(("127.0.0.1", int(port)), _handler(state))
    t = threading.Thread(target=srv.serve_forever, name="wxai-control", daemon=True)
    t.start()
    log.info("本地控制口就绪：http://127.0.0.1:%d（指针校准/反@）", int(port))
    return srv
