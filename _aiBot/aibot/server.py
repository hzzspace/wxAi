"""FastAPI 服务：控制台（仅本机）+ 业务 API + iOS 键盘 WS / App 兼容接口。"""

from __future__ import annotations

import asyncio
import json
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Body, Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import logs as logmod
from .config import BASE_DIR, WEB_DIR
from .runner import Runner

# 已安装 iOS App 读取的默认 profile/features（仅用于让 App 页面正常显示）
_IOS_PROFILE = {
    "title": {"x": 0.22, "y": 0.035, "w": 0.56, "h": 0.07},
    "chat": {"x": 0.0, "y": 0.10, "w": 0.82, "h": 0.70},
    "input": {"x": 0.0, "y": 0.80, "w": 1.0, "h": 0.10},
    "selfThreshold": 0.55,
    "titleTtl": 4.0,
}
_IOS_FEATURES = {
    "listBack": {"x": 0.08, "y": 0.07},
    "listItem": {"x": 0.35, "y": 0.30},
    "listSearch": {"x": 0.5, "y": 0.07},
    "chatBack": {"x": 0.07, "y": 0.07},
    "chatInput": {"x": 0.40, "y": 0.93},
    "chatSend": {"x": 0.92, "y": 0.93},
    "chatInputKb": {"x": 0.40, "y": 0.70},
    "chatSendKb": {"x": 0.92, "y": 0.70},
    "atBadge": {"x": 0.85, "y": 0.30},
}


def local_only(request: Request) -> None:
    host = request.client.host if request.client else ""
    if host not in ("127.0.0.1", "::1"):
        raise HTTPException(status_code=403, detail="控制台仅限本机访问（127.0.0.1）")


def create_app(base_dir: Path = BASE_DIR) -> FastAPI:
    runner = Runner(base_dir)
    web_dir = Path(base_dir) / "web"

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        runner.kb.set_loop(asyncio.get_running_loop())
        runner.start_background()
        try:
            yield
        finally:
            runner.shutdown()

    app = FastAPI(title="aiBot", version="1.0.0", lifespan=lifespan)
    app.state.runner = runner

    if web_dir.exists():
        app.mount("/static", StaticFiles(directory=str(web_dir)), name="static")

    # ================================================================== 控制台页面
    @app.get("/")
    async def index():
        p = web_dir / "index.html"
        if not p.exists():
            raise HTTPException(404, "控制台页面缺失")
        return FileResponse(str(p), headers={"Cache-Control": "no-store"})

    # ================================================================== 控制台 API
    @app.get("/api/console/poll")
    async def console_poll(since: int = 0, dep=Depends(local_only)):
        logs, seq = logmod.bus.since(since, limit=400)
        return {"code": 0, "data": {"status": runner.snapshot(), "logs": logs, "logSeq": seq}}

    @app.post("/api/console/patrol/{action}")
    async def console_patrol(action: str, dep=Depends(local_only)):
        if action not in ("start", "pause", "resume"):
            raise HTTPException(400, "未知动作")
        await asyncio.to_thread(runner.patrol_action, action)
        return {"code": 0, "data": runner.snapshot()}

    @app.post("/api/console/emergency-stop")
    async def console_emergency(dep=Depends(local_only)):
        res = await asyncio.to_thread(runner.emergency_stop)
        return {"code": 0, "data": res}

    @app.post("/api/console/pointer/test")
    async def console_pointer_test(body: dict = Body(default={}), dep=Depends(local_only)):
        res = await asyncio.to_thread(
            runner.pointer_test, int(body.get("x") or 0), int(body.get("y") or 0), bool(body.get("click"))
        )
        return {"code": 0 if res.get("ok") else 1, "data": res}

    @app.post("/api/console/calibrate")
    async def console_calibrate(dep=Depends(local_only)):
        res = await asyncio.to_thread(runner.calibrate)
        return {"code": 0 if res.get("ok") else 1, "data": res}

    @app.post("/api/console/queue/test")
    async def console_queue_test(body: dict = Body(default={}), dep=Depends(local_only)):
        res = await asyncio.to_thread(
            runner.enqueue_test,
            str(body.get("group") or ""),
            str(body.get("sender") or ""),
            str(body.get("text") or ""),
        )
        return {"code": 0 if res.get("ok") else 1, "data": res}

    @app.post("/api/console/queue/clear")
    async def console_queue_clear(dep=Depends(local_only)):
        res = await asyncio.to_thread(runner.clear_queue)
        return {"code": 0, "data": res}

    @app.post("/api/console/capture/restart")
    async def console_capture_restart(dep=Depends(local_only)):
        res = await asyncio.to_thread(runner.capture_restart)
        return {"code": 0 if res.get("ok") else 1, "data": res}

    @app.get("/api/console/config")
    async def console_get_config(dep=Depends(local_only)):
        return {"code": 0, "data": runner.public_config()}

    @app.put("/api/console/config")
    async def console_put_config(body: dict = Body(default={}), dep=Depends(local_only)):
        cfg = await asyncio.to_thread(runner.update_config, body or {})
        return {"code": 0, "data": cfg}

    @app.put("/api/console/groups")
    async def console_put_groups(body: dict = Body(default={}), dep=Depends(local_only)):
        groups = body.get("groups") if isinstance(body, dict) else body
        if not isinstance(groups, list):
            raise HTTPException(400, "groups 必须是数组")
        data = await asyncio.to_thread(runner.update_groups, groups)
        return {"code": 0, "data": data}

    @app.get("/api/console/frame.jpg")
    async def console_frame_jpg(dep=Depends(local_only)):
        jpeg = runner.hub.latest_jpeg()
        if not jpeg:
            raise HTTPException(404, "no frame")
        return Response(content=jpeg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.get("/api/console/frame.mjpg")
    async def console_frame_mjpg(request: Request, dep=Depends(local_only)):
        async def gen():
            last = -1
            while True:
                if await request.is_disconnected():
                    break
                jpeg, meta = runner.hub.latest()
                seq = int(meta.get("seq") or 0)
                if jpeg and seq != last:
                    last = seq
                    yield (
                        b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                        + str(len(jpeg)).encode()
                        + b"\r\n\r\n"
                        + jpeg
                        + b"\r\n"
                    )
                await asyncio.sleep(0.11)

        return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=frame")

    # ================================================================== iOS 兼容接口
    def _ios_status() -> dict:
        cfg = runner.cfg_store.get()
        jpeg, meta = runner.hub.latest()
        age = runner.hub.age()
        connected = runner.hub.has_fresh(3.0)
        return {
            "frameConnected": bool(connected),
            "keyboardClients": runner.kb.count(str(cfg.get("device") or "iphone12")),
            "device": cfg.get("device") or "iphone12",
            "seq": meta.get("seq"),
            "width": meta.get("width"),
            "height": meta.get("height"),
            "age": age,
            "ts": meta.get("ts"),
            "receivedAt": meta.get("receivedAt"),
            "jpegBytes": len(jpeg),
            "subs": 0,
            "latencyMs": None,
            "queueDelayMs": None,
            "adaptive": {},
            "applied": {},
            "h264Unsupported": False,
            "src": meta.get("src") or "usb",
            "extVersion": "",
            "capsH264": False,
            "videoAgeMs": None,
            "transport": "lan",
        }

    def _token_ok(token: str | None) -> bool:
        cfg = runner.cfg_store.get()
        return str(token or "") == str(cfg.get("token") or "wxai-local")

    def _local_or_token(request: Request, token: str | None = None) -> bool:
        host = request.client.host if request.client else ""
        return host in ("127.0.0.1", "::1") or _token_ok(token)

    @app.get("/api/v1/health")
    async def compat_health():
        return {
            "code": 0,
            "data": {
                "status": "ok",
                "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "version": "1.0.0",
                "service": "aiBot",
                "capture": runner.hub.has_fresh(3.0),
                "patrol": runner.patrol.running and not runner.patrol.paused,
            },
        }

    @app.get("/api/v1/ios/status")
    async def compat_ios_status_legacy():
        st = _ios_status()
        return {
            "code": 0,
            "data": {
                "frameConnected": st["frameConnected"],
                "keyboardClients": st["keyboardClients"],
                "device": st["device"],
                "src": st["src"],
                "seq": st["seq"],
                "width": st["width"],
                "height": st["height"],
                "bytes": st["jpegBytes"],
                "age": st["age"],
                "receivedAt": st["receivedAt"],
            },
        }

    @app.get("/api/v1/ios/{device}/status")
    async def compat_ios_status(device: str):
        return {"code": 0, "data": _ios_status()}

    @app.get("/api/v1/control/status")
    async def compat_control_status():
        return {
            "code": 0,
            "data": {
                "services": {
                    "orchestrator": True,
                    "kb": False,
                    "stream": runner.hub.has_fresh(3.0),
                    "console": True,
                },
                "agent": {
                    "online": bool(runner.patrol.running and not runner.patrol.paused),
                    "age": 0,
                    "device": runner.cfg_store.get().get("device") or "iphone12",
                    "dryRun": False,
                },
                "ios": _ios_status(),
            },
        }

    @app.get("/api/v1/ios/frame.jpg")
    async def compat_frame():
        jpeg = runner.hub.latest_jpeg()
        if not jpeg:
            raise HTTPException(404, "no frame")
        return Response(content=jpeg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.get("/api/v1/ios/{device}/frame.jpg")
    async def compat_frame_device(device: str):
        return await compat_frame()

    @app.get("/api/v1/ios/profile")
    async def compat_profile_get():
        return {"code": 0, "data": _IOS_PROFILE}

    @app.put("/api/v1/ios/profile")
    async def compat_profile_put(body: dict = Body(default={})):
        return {"code": 0, "data": body}

    @app.get("/api/v1/ios/features")
    async def compat_features_get():
        return {"code": 0, "data": _IOS_FEATURES}

    @app.put("/api/v1/ios/features")
    async def compat_features_put(body: dict = Body(default={})):
        return {"code": 0, "data": body}

    @app.post("/api/v1/ios/autofit")
    @app.post("/api/v1/ios/{device}/autofit")
    async def compat_autofit(device: str = "", body: dict = Body(default={})):
        return {"code": 0, "data": {"ok": True, "note": "aiBot 使用自动追踪 + 自动校准"}}

    @app.post("/api/v1/ios/{device}/config")
    async def compat_ios_config(device: str, body: dict = Body(default={})):
        return {"code": 0, "data": {"ok": True}}

    @app.get("/api/v1/logs")
    async def compat_logs(limit: int = 120):
        items = logmod.bus.tail(max(1, min(500, int(limit or 120))))
        lvmap = {"info": "INFO", "ok": "OK", "warn": "WARN", "error": "ERROR", "step": "STEP", "debug": "DEBUG"}
        out = [
            {
                "id": str(it["seq"]),
                "ts": int(it["ts"] * 1000),
                "level": lvmap.get(it["level"], "INFO"),
                "node": it["module"],
                "msg": it["text"],
            }
            for it in items
        ]
        return {"code": 0, "data": out}

    @app.get("/api/v1/inspect/queue")
    async def compat_queue():
        snap = runner.queue.snapshot(50)
        return {"code": 0, "data": snap["items"], "summary": snap["summary"]}

    async def _keyboard_post(request: Request, device: str, body: dict) -> dict:
        if not _local_or_token(request, request.headers.get("x-token") or (body or {}).get("token")):
            raise HTTPException(403, "token 无效")
        typ = str((body or {}).get("type") or "")
        text = str((body or {}).get("text") or "")
        count = int((body or {}).get("count") or 1)
        if typ == "send":
            sent = await asyncio.to_thread(runner.kb.send, device or None)
        elif typ == "delete":
            sent = await asyncio.to_thread(runner.kb.delete, count, device or None)
        else:
            sent = await asyncio.to_thread(runner.kb.insert, text, device or None)
        return {"code": 0, "data": {"sent": sent}}

    @app.post("/api/v1/ios/keyboard")
    async def compat_keyboard_legacy(request: Request, body: dict = Body(default={})):
        return await _keyboard_post(request, "", body)

    @app.post("/api/v1/ios/{device}/keyboard")
    async def compat_keyboard(request: Request, device: str, body: dict = Body(default={})):
        return await _keyboard_post(request, device, body)

    @app.websocket("/ws/ios/keyboard")
    async def ws_keyboard(ws: WebSocket):
        await ws.accept()
        if not _token_ok(ws.query_params.get("token")):
            await ws.close(code=1008)
            return
        cfg = runner.cfg_store.get()
        device = ws.query_params.get("device") or str(cfg.get("device") or "iphone12")
        kb = runner.kb
        loop = asyncio.get_running_loop()
        kb.register(ws, device, loop, lambda text, _ws=ws: _ws.send_text(text))
        try:
            await ws.send_text(json.dumps({"type": "hello"}, ensure_ascii=False))
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            pass
        except Exception:  # noqa: BLE001
            pass
        finally:
            kb.unregister(ws)

    return app
