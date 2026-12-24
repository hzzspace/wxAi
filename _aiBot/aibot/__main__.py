"""入口：python -m aibot（工作目录 _aiBot）。"""

from __future__ import annotations

import argparse
import threading
import time
import webbrowser

import uvicorn

from .config import BASE_DIR
from .server import create_app


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="wxAi aiBot 控制台")
    ap.add_argument("--host", default=None, help="监听地址（默认读 data/config.json，0.0.0.0）")
    ap.add_argument("--port", type=int, default=None, help="端口（默认 8118）")
    ap.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    args = ap.parse_args(argv)

    app = create_app(BASE_DIR)
    runner = app.state.runner
    cfg = runner.cfg_store.get()
    host = args.host or str(cfg.get("host") or "0.0.0.0")
    port = int(args.port or cfg.get("port") or 8118)

    if cfg.get("open_browser", True) and not args.no_browser:
        def _open() -> None:
            time.sleep(1.4)
            try:
                webbrowser.open(f"http://127.0.0.1:{port}/")
            except Exception:  # noqa: BLE001
                pass

        threading.Thread(target=_open, name="aibot-open-browser", daemon=True).start()

    uvicorn.run(app, host=host, port=port, log_config=None, access_log=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
