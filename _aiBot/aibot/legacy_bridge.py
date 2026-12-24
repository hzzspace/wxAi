"""兼容旁路：在 8000 端口额外监听旧版 wxAi Keyboard 扩展的 WS（/ws/ios/keyboard）。

已安装的旧 iOS 包默认连 192.168.1.2:8000；新版包默认 8118。
这里作为可选旁路：8000 空闲就开；被其它程序占用则自动跳过，不影响主服务。
"""

from __future__ import annotations

import asyncio
import threading
import urllib.parse

from .logs import get_log

log = get_log("键盘")


class LegacyKeyboardBridge:
    def __init__(self, runner, host: str = "0.0.0.0", ports: tuple[int, ...] = (8000,)):
        self.runner = runner
        self.host = host
        self.ports = [int(p) for p in ports if int(p)]
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop: asyncio.Event | None = None

    def start(self) -> None:
        if not self.ports:
            return
        self._thread = threading.Thread(target=self._run, name="aibot-legacy-kb", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        loop, ev = self._loop, self._stop
        try:
            if loop is not None and ev is not None and loop.is_running():
                loop.call_soon_threadsafe(ev.set)
        except Exception:  # noqa: BLE001
            pass

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._main())
        except Exception as exc:  # noqa: BLE001
            log.debug(f"兼容键盘监听退出：{exc}")
        finally:
            try:
                loop.close()
            except Exception:  # noqa: BLE001
                pass

    async def _main(self) -> None:
        import websockets

        servers = []
        self._stop = asyncio.Event()
        for port in self.ports:
            try:
                srv = await websockets.serve(
                    self._handler,
                    self.host,
                    port,
                    ping_interval=20,
                    ping_timeout=20,
                    process_request=self._process_request,
                )
                servers.append((port, srv))
                log.ok(f"已开启 {port} 兼容端口（旧版 wxAi Keyboard / App 可连接）")
            except OSError:
                log.info(f"端口 {port} 已被占用，跳过旧版键盘兼容监听（装新版 iOS 包后走主端口即可）")
        if not servers:
            return
        await self._stop.wait()
        for _port, srv in servers:
            try:
                srv.close()
            except Exception:  # noqa: BLE001
                pass
        for _port, srv in servers:
            try:
                await srv.wait_closed()
            except Exception:  # noqa: BLE001
                pass

    async def _process_request(self, connection, request):
        """非 WebSocket 请求（旧 App 的 HTTP 轮询）转发到主端口。"""
        try:
            upgrade = str(request.headers.get("Upgrade") or "").lower()
        except Exception:  # noqa: BLE001
            upgrade = ""
        if "websocket" in upgrade:
            return None
        return await self._proxy_http(request)

    async def _proxy_http(self, request):
        import json as _json

        from websockets.datastructures import Headers
        from websockets.http11 import Response

        try:
            import httpx

            main_port = int(self.runner.cfg_store.get().get("port") or 8118)
            path = getattr(request, "path", "/") or "/"
            body = getattr(request, "body", b"") or b""
            headers = {}
            try:
                for k, v in request.headers.items():
                    kl = k.lower()
                    if kl in ("host", "connection", "content-length", "upgrade"):
                        continue
                    headers[k] = v
            except Exception:  # noqa: BLE001
                pass
            async with httpx.AsyncClient(timeout=6.0) as client:
                r = await client.get(f"http://127.0.0.1:{main_port}{path}", headers=headers)
            hdrs = []
            for k, v in r.headers.items():
                kl = k.lower()
                if kl in ("content-length", "transfer-encoding", "connection", "content-encoding"):
                    continue
                hdrs.append((k, v))
            return Response(r.status_code, r.reason_phrase or "OK", Headers(hdrs), r.content)
        except Exception as exc:  # noqa: BLE001
            data = _json.dumps({"code": 1, "data": None, "error": str(exc)}).encode("utf-8")
            return Response(200, "OK", Headers([("Content-Type", "application/json")]), data)

    async def _handler(self, ws) -> None:
        req = getattr(ws, "request", None)
        parsed = urllib.parse.urlparse(getattr(req, "path", "") or "")
        if parsed.path != "/ws/ios/keyboard":
            await ws.close(code=1008)
            return
        qs = urllib.parse.parse_qs(parsed.query)
        cfg = self.runner.cfg_store.get()
        token = (qs.get("token") or [""])[0]
        if token != str(cfg.get("token") or "wxai-local"):
            await ws.close(code=1008)
            return
        device = (qs.get("device") or [cfg.get("device") or "iphone12"])[0]
        kb = self.runner.kb
        loop = asyncio.get_running_loop()
        kb.register(ws, device, loop, lambda text, _ws=ws: _ws.send(text))
        try:
            await ws.send('{"type":"hello"}')
            async for _msg in ws:
                pass
        except Exception:  # noqa: BLE001
            pass
        finally:
            kb.unregister(ws)
