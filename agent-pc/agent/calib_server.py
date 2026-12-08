"""本地校准服务：把微信真实截图、布局 ROI 和桌面叠加框提供给控制台。

启动（独立进程，和控制台/agent 互不影响）：

    cd agent-pc
    D:\\python\\python.exe -m agent.calib_server --config config.json

接口（仅监听 127.0.0.1:8765）：

    GET  /health          存活
    GET  /calibration     窗口/屏幕/布局框/群识别结果
    GET  /screenshot      当前微信客户区 PNG
    POST /overlay/show    在微信窗口上显示方框（带“关闭方框”按钮）
    POST /overlay/hide    关闭方框

设计取舍：
- 方框用 Tk 的 ``-transparentcolor`` 做只在边框/文字处可见的叠加层，
  不遮挡微信正文；背景像素可穿透点击。
- Tk 必须在主线程跑，HTTP 在后台线程；两者通过 queue 通信，避免跨线程操作 Tk。
"""

from __future__ import annotations

import argparse
import io
import json
import queue
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .capture import (
    Win32Capture,
    enable_dpi_awareness,
    ensure_visible,
    find_window,
    virtual_screen,
)
from .config import AgentConfig
from .groups import Registry, parse_title
from .wechat import Layout

HOST = "127.0.0.1"
PORT = 8765


# ---------------------------------------------------------------------------
# 采集与布局
# ---------------------------------------------------------------------------


class CalibrationState:
    def __init__(self, cfg: AgentConfig):
        self.cfg = cfg
        self.capture = Win32Capture()
        self.layout = Layout.load("calibration.json")
        self._ocr = None
        self._reader = None
        self._lock = threading.Lock()
        self._last: tuple[float, dict] | None = None
        self._last_png: tuple[float, bytes] | None = None

    def ocr(self):
        if self._ocr is None:
            from .ocr import RapidOcr

            self._ocr = RapidOcr(self.cfg.ocr_min_conf, self.cfg.ocr_det_limit)
        return self._ocr

    def reader(self):
        if self._reader is None:
            from .perception import ChatReader

            self._reader = ChatReader(ocr=self.ocr(), layout=self.layout, min_conf=self.cfg.ocr_min_conf)
        return self._reader

    def snapshot(self, fresh: bool = False) -> dict:
        with self._lock:
            now = time.time()
            if not fresh and self._last and now - self._last[0] < 1.5:
                return self._last[1]

            win = find_window(self.cfg.window_title)
            if win is None:
                raise RuntimeError(f"未找到微信窗口「{self.cfg.window_title}」")
            ensure_visible(win)
            frame = self.capture.grab(win)

            # 群标题走 OCR（窗口标题只是「微信」）；用 ChatReader 做 ROI+缓存，
            # 避免控制台每 4 秒轮询都整窗 OCR 一次。
            title = ""
            try:
                title = self.reader().title(frame)
            except Exception:  # noqa: BLE001
                title = ""

            regions = self._regions(frame, win)
            registry = Registry.load(self.cfg.groups_file)
            spec = registry.resolve_group(title) if title else None
            name, members = parse_title(title)

            data = {
                "window": {
                    "hwnd": win.hwnd,
                    "className": win.class_name,
                    "title": title or win.title,
                    "x": win.x,
                    "y": win.y,
                    "width": win.width,
                    "height": win.height,
                },
                "frame": {"width": frame.width, "height": frame.height},
                "screen": dict(zip(("x", "y", "width", "height"), virtual_screen())),
                "group": {
                    "title": title,
                    "name": name,
                    "members": members,
                    "matched": bool(spec),
                    "matchedName": spec.name if spec else "",
                    "triggers": list(spec.triggers) if spec else [],
                },
                "regions": regions,
                "layout": {k: v for k, v in self.layout.__dict__.items() if isinstance(v, int)},
                "settings": {
                    "read_self": bool(getattr(self.cfg, "read_self", False)),
                    "allow_self_dry_run": bool(getattr(self.cfg, "allow_self_dry_run", False)),
                },
                "capturedAt": int(now * 1000),
            }
            self._last = (now, data)
            return data

    def _regions(self, frame, win) -> list[dict]:
        fw, fh = frame.width, frame.height
        ox, oy = frame.origin_x, frame.origin_y

        def box(rid, label, rect, kind="region", score=None):
            return {
                "id": rid,
                "label": label,
                "kind": kind,
                "x": rect.x,
                "y": rect.y,
                "w": rect.w,
                "h": rect.h,
                "sx": ox + rect.x,
                "sy": oy + rect.y,
                "score": score,
            }

        out = [
            box("conv_list", "会话列表", self.layout.conv_rect(fw, fh)),
            box("chat_area", "聊天区", self.layout.chat_rect(fw, fh)),
            box("input_box", "输入框", self.layout.input_rect(fw, fh)),
            box("title", "群标题", self.layout.title_rect(fw, fh)),
        ]
        sx, sy = self.layout.send_point(fw, fh)
        from .vision import Rect

        out.append(box("send_btn", "发送按钮", Rect(sx - 16, sy - 16, 32, 32), "point"))

        # 模板类特征：只上报模板是否存在；匹配分数由后续校准采集补齐
        for rid, label, name in (
            ("send_btn_tpl", "发送按钮模板", "send_btn.png"),
            ("quote_menu", "引用菜单", "quote_menu.png"),
            ("at_popup", "@ 成员弹层", "at_popup.png"),
        ):
            if not (Path(self.cfg.template_dir) / name).exists():
                continue
            out.append(
                {
                    "id": rid,
                    "label": label,
                    "kind": "template",
                    "x": 0,
                    "y": 0,
                    "w": 0,
                    "h": 0,
                    "sx": 0,
                    "sy": 0,
                    "score": None,
                    "exists": True,
                }
            )
        return out

    def save_layout(self, raw: dict) -> dict:
        """把控制台改的布局参数写回 calibration.json（像素值）。"""
        for k, v in (raw or {}).items():
            if k in self.layout.__dict__ and isinstance(v, (int, float)):
                setattr(self.layout, k, int(v))
        self.layout.save("calibration.json")
        if self._reader is not None:
            self._reader.layout = self.layout
            self._reader.invalidate()
        self._last = None
        self._last_png = None
        return {k: v for k, v in self.layout.__dict__.items() if isinstance(v, int)}

    def perception(self) -> dict:
        """一次性结构化识别：标题、聊天区左右消息、会话列表。"""
        with self._lock:
            win = find_window(self.cfg.window_title)
            if win is None:
                raise RuntimeError("未找到微信窗口")
            ensure_visible(win)
            frame = self.capture.grab(win)
            reader = self.reader()
            reader.invalidate()
            title = reader.title(frame)
            chat = reader.chat(frame, include_self=True)
            convs = reader.conversations(frame)
            chat_rect = self.layout.chat_rect(frame.width, frame.height)
            near_bottom = any(
                (c.rect.y + c.rect.h) >= (chat_rect.y + chat_rect.h - 6) for c in chat
            )
            return {
                "title": title,
                "ocrMs": reader.last_ocr_ms,
                "nearBottom": near_bottom,
                "chat": [
                    {
                        "text": c.text,
                        "side": "self" if c.is_self else "other",
                        "x": c.rect.x,
                        "y": c.rect.y,
                        "w": c.rect.w,
                        "h": c.rect.h,
                        "conf": round(c.conf, 3),
                    }
                    for c in chat
                ],
                "conversations": [
                    {
                        "name": c.name,
                        "snippet": c.snippet,
                        "time": c.time,
                        "x": c.rect.x,
                        "y": c.rect.y,
                        "w": c.rect.w,
                        "h": c.rect.h,
                    }
                    for c in convs
                ],
            }

    def update_settings(self, raw: dict) -> dict:
        """把 read_self 等显示开关写回 config.json（agent 下次轮询热加载）。"""
        p = Path("config.json")
        data = json.loads(p.read_text("utf-8")) if p.exists() else {}
        if "read_self" in raw:
            data["read_self"] = bool(raw["read_self"])
            self.cfg.read_self = bool(raw["read_self"])
        if "allow_self_dry_run" in raw:
            data["allow_self_dry_run"] = bool(raw["allow_self_dry_run"])
            self.cfg.allow_self_dry_run = bool(raw["allow_self_dry_run"])
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
        return {"read_self": bool(self.cfg.read_self), "allow_self_dry_run": bool(self.cfg.allow_self_dry_run)}

    def png(self, fresh: bool = False) -> bytes:
        with self._lock:
            now = time.time()
            if not fresh and self._last_png and now - self._last_png[0] < 1.0:
                return self._last_png[1]
            win = find_window(self.cfg.window_title)
            if win is None:
                raise RuntimeError("未找到微信窗口")
            ensure_visible(win)
            frame = self.capture.grab(win)
            import numpy as np
            from PIL import Image

            img = np.frombuffer(frame.bgra, dtype=np.uint8).reshape((frame.height, frame.width, 4))
            buf = io.BytesIO()
            Image.fromarray(img[:, :, 2::-1]).save(buf, format="PNG", optimize=False)
            data = buf.getvalue()
            self._last_png = (now, data)
            return data


# ---------------------------------------------------------------------------
# 桌面叠加层
# ---------------------------------------------------------------------------


class Overlay:
    """Tk 叠加层，只在主线程操作。"""

    def __init__(self) -> None:
        import tkinter as tk

        self.tk = tk
        self.root = tk.Tk()
        self.root.withdraw()
        self.win = None
        self.q: queue.Queue[tuple[str, Any]] = queue.Queue()
        self.root.after(80, self._poll)

    def post(self, cmd: str, data: Any = None) -> None:
        self.q.put((cmd, data))

    def run(self) -> None:
        self.root.mainloop()

    def _poll(self) -> None:
        try:
            while True:
                cmd, data = self.q.get_nowait()
                if cmd == "show":
                    self._show(data)
                elif cmd == "hide":
                    self._hide()
                elif cmd == "quit":
                    self.root.quit()
        except queue.Empty:
            pass
        self.root.after(80, self._poll)

    def _hide(self) -> None:
        if self.win is not None:
            try:
                self.win.destroy()
            except Exception:  # noqa: BLE001
                pass
            self.win = None

    def _show(self, data: dict) -> None:
        self._hide()
        tk = self.tk
        win = data["window"]
        regions = data.get("regions") or []
        w, h = int(win["width"]), int(win["height"])
        x, y = int(win["x"]), int(win["y"])

        top = tk.Toplevel(self.root)
        top.overrideredirect(True)
        top.attributes("-topmost", True)
        top.geometry(f"{w}x{h}+{x}+{y}")
        bg = "#010203"
        top.configure(bg=bg)
        try:
            top.attributes("-transparentcolor", bg)
        except Exception:  # noqa: BLE001
            top.attributes("-alpha", 0.35)

        canvas = tk.Canvas(top, width=w, height=h, bg=bg, highlightthickness=0)
        canvas.pack(fill="both", expand=True)

        colors = {
            "conv_list": "#3370ff",
            "chat_area": "#00b42a",
            "input_box": "#ff7d00",
            "title": "#722ed1",
            "send_btn": "#f53f3f",
            "send_btn_tpl": "#f53f3f",
            "quote_menu": "#ff7d00",
            "at_popup": "#eb2f96",
        }
        for r in regions:
            if r.get("kind") == "template" and not r.get("w"):
                continue
            x0, y0, x1, y1 = r["x"], r["y"], r["x"] + r["w"], r["y"] + r["h"]
            color = colors.get(r["id"], "#3370ff")
            canvas.create_rectangle(x0, y0, x1, y1, outline=color, width=3)
            label = r["label"]
            ty = max(12, y0 - 16)
            canvas.create_rectangle(
                x0, ty - 12, x0 + 12 * len(label) + 14, ty + 6, fill=color, outline=color
            )
            canvas.create_text(x0 + 6, ty - 3, text=label, anchor="w", fill="#ffffff", font=("Microsoft YaHei", 10, "bold"))

        title = data.get("group", {}).get("title") or "微信"
        canvas.create_text(
            w // 2,
            22,
            text=f"校准方框 · {title} · 点右上角关闭 / Esc",
            fill="#ffffff",
            font=("Microsoft YaHei", 11, "bold"),
        )

        btn = tk.Button(
            top,
            text="关闭方框 ✕",
            command=self._hide,
            bg="#f53f3f",
            fg="#ffffff",
            activebackground="#d32020",
            activeforeground="#ffffff",
            relief="flat",
            font=("Microsoft YaHei", 10, "bold"),
            cursor="hand2",
        )
        btn.place(x=max(8, w - 120), y=8, width=110, height=28)
        top.bind("<Escape>", lambda _e: self._hide())
        self.win = top


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------


class Handler(BaseHTTPRequestHandler):
    state: CalibrationState
    overlay: Overlay

    def log_message(self, fmt: str, *args) -> None:  # noqa: A003
        return

    def _cors(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _json(self, code: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        if self.path.startswith("/health"):
            return self._json(200, {"ok": True, "ts": int(time.time() * 1000)})
        if self.path.startswith("/calibration"):
            try:
                data = self.state.snapshot(fresh="fresh=1" in self.path)
            except Exception as exc:  # noqa: BLE001
                return self._json(503, {"ok": False, "error": str(exc)})
            return self._json(200, {"ok": True, "data": data})
        if self.path.startswith("/screenshot"):
            try:
                data = self.state.png(fresh="fresh=1" in self.path)
            except Exception as exc:  # noqa: BLE001
                return self._json(503, {"ok": False, "error": str(exc)})
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self._cors()
            self.end_headers()
            self.wfile.write(data)
            return
        return self._json(404, {"ok": False, "error": "not found"})

    def _body(self) -> dict:
        try:
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if n else b"{}"
            return json.loads(raw.decode("utf-8") or "{}")
        except (ValueError, json.JSONDecodeError):
            return {}

    def do_POST(self) -> None:  # noqa: N802
        if self.path.startswith("/overlay/show"):
            try:
                data = self.state.snapshot(fresh=True)
            except Exception as exc:  # noqa: BLE001
                return self._json(503, {"ok": False, "error": str(exc)})
            self.overlay.post("show", data)
            return self._json(200, {"ok": True})
        if self.path.startswith("/overlay/hide"):
            self.overlay.post("hide")
            return self._json(200, {"ok": True})
        if self.path.startswith("/calibration/save"):
            try:
                layout = self.state.save_layout(self._body().get("layout") or {})
            except Exception as exc:  # noqa: BLE001
                return self._json(500, {"ok": False, "error": str(exc)})
            return self._json(200, {"ok": True, "layout": layout})
        if self.path.startswith("/perception/settings"):
            try:
                cfg = self.state.update_settings(self._body())
            except Exception as exc:  # noqa: BLE001
                return self._json(500, {"ok": False, "error": str(exc)})
            return self._json(200, {"ok": True, "config": cfg})
        if self.path.startswith("/perception"):
            try:
                data = self.state.perception()
            except Exception as exc:  # noqa: BLE001
                return self._json(503, {"ok": False, "error": str(exc)})
            return self._json(200, {"ok": True, "data": data})
        return self._json(404, {"ok": False, "error": "not found"})


def serve(cfg: AgentConfig, host: str = HOST, port: int = PORT) -> None:
    enable_dpi_awareness()
    state = CalibrationState(cfg)
    overlay = Overlay()
    handler = type("BoundHandler", (Handler,), {"state": state, "overlay": overlay})
    httpd = ThreadingHTTPServer((host, port), handler)
    thread = threading.Thread(target=httpd.serve_forever, name="calib-http", daemon=True)
    thread.start()
    print(f"校准服务: http://{host}:{port}  (Ctrl+C 退出)")
    try:
        overlay.run()
    finally:
        httpd.shutdown()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="wxAi 校准服务")
    ap.add_argument("--config", default="config.json")
    ap.add_argument("--host", default=HOST)
    ap.add_argument("--port", type=int, default=PORT)
    args = ap.parse_args(argv)
    cfg = AgentConfig.load(args.config)
    serve(cfg, args.host, args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
