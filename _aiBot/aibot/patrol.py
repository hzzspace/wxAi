"""巡检引擎：顶部快扫（画面变化才 OCR）+ 周期全量翻页巡检 + 队列处理。"""

from __future__ import annotations

import threading
import time

from .logs import get_log
from .phone import PhoneError


def _short(s: str, n: int = 40) -> str:
    t = (s or "").replace("\n", " ").strip()
    return t if len(t) <= n else t[: n - 1] + "…"


class Patrol:
    def __init__(self, runner):
        self.runner = runner
        self.phone = runner.phone
        self.queue = runner.queue
        self.groups = runner.groups
        self.cfg_store = runner.cfg_store
        self.automation = runner.automation
        self.log = get_log("巡检")

        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.running = False
        self.paused = False
        self.auto_pending = True  # 启动后等画面+ESP32 就绪自动开始
        self.state = "idle"
        self.detail = ""
        self.current: dict | None = None

        self._last_sweep = 0.0
        self._sweeps = 0
        self._found = 0
        self._replied = 0
        self._failed = 0
        self._fail_streak = 0
        self.force_sweep = True
        self._top_sig = None
        self._last_top_ocr = 0.0

    # ------------------------------------------------------------------ 控制
    def start_thread(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._loop, name="aibot-patrol", daemon=True)
        self._thread.start()

    def start(self) -> None:
        self.auto_pending = False
        self.running = True
        self.paused = False
        self.force_sweep = True
        self._fail_streak = 0
        self.log.ok("巡检已开始")

    def pause(self) -> None:
        self.auto_pending = False
        self.paused = True
        self.log.warn("巡检已暂停")

    def resume(self) -> None:
        self.auto_pending = False
        self.running = True
        self.paused = False
        self._fail_streak = 0
        self.log.ok("巡检已继续")

    def ensure_running(self) -> None:
        if not self.running or self.paused:
            self.start()

    def stop_thread(self) -> None:
        self._stop.set()

    def status(self) -> dict:
        return {
            "running": self.running,
            "paused": self.paused,
            "autoPending": self.auto_pending,
            "state": self.state,
            "detail": self.detail,
            "sweeps": self._sweeps,
            "found": self._found,
            "replied": self._replied,
            "failed": self._failed,
            "lastSweepAt": self._last_sweep,
            "current": self.current,
        }

    def _cfg(self, key, default=None):
        try:
            return self.cfg_store.get().get(key, default)
        except Exception:  # noqa: BLE001
            return default

    # ------------------------------------------------------------------ 循环
    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                if not self.running:
                    if self.auto_pending and self.runner.hub.has_fresh() and self.runner.link.connected:
                        self.running = True
                        self.paused = False
                        self.auto_pending = False
                        self.force_sweep = True
                        self.log.ok("画面与 ESP32 已就绪，自动开始巡检")
                    else:
                        self.state = "idle"
                        self.detail = "等待画面/ESP32" if self.auto_pending else "未开始"
                        time.sleep(0.2)
                        continue
                if self.paused:
                    self.state = "paused"
                    self.detail = "已暂停"
                    time.sleep(0.18)
                    continue
                if self.runner.calibrating:
                    self.state = "calibrating"
                    self.detail = "自动校准中"
                    time.sleep(0.15)
                    continue

                # 1) 优先处理队列
                task = self.queue.next_pending()
                if task is not None:
                    self.state = "handling"
                    self.detail = f"{task.group} ← {task.sender or '?'}"
                    self.current = task.to_dict()
                    self._top_sig = None
                    try:
                        with self.runner.op_lock:
                            ok = self.automation.handle(task)
                    finally:
                        self.current = None
                    if ok:
                        self._replied += 1
                        self._fail_streak = 0
                    else:
                        t = self.queue.get(task.id)
                        if t is not None and t.status == "failed":
                            self._failed += 1
                            self._fail_streak += 1
                        else:
                            self._fail_streak = 0
                    max_fail = int(self._cfg("max_fail_streak", 3) or 3)
                    if self._fail_streak >= max_fail:
                        self.log.error(f"连续 {self._fail_streak} 次失败，自动暂停巡检（请检查手机/串口/键盘后点「继续」）")
                        self.paused = True
                        self._fail_streak = 0
                        try:
                            self.runner.link.release_all()
                        except Exception:  # noqa: BLE001
                            pass
                    self.force_sweep = False
                    self._last_sweep = time.time()
                    continue

                # 2) 串口
                if not self.runner.link.connected:
                    self.state = "waiting_serial"
                    self.detail = "等待 ESP32 串口"
                    time.sleep(0.4)
                    continue

                # 3) 必须在列表页
                try:
                    frame = self.phone.frame()
                except PhoneError:
                    self.state = "waiting_frame"
                    self.detail = "等待手机画面"
                    time.sleep(0.4)
                    continue
                if not self.phone.is_list_page(frame):
                    self.state = "to_list"
                    self.detail = "返回会话列表"
                    try:
                        with self.runner.op_lock:
                            self.phone.to_list()
                    except Exception as exc:  # noqa: BLE001
                        self.log.debug(f"回列表失败：{exc}")
                    self._top_sig = None
                    time.sleep(0.35)
                    continue

                # 4) 顶部快扫
                self.state = "patrolling"
                self.detail = "顶部快扫"
                try:
                    with self.runner.op_lock:
                        self._fast_top_scan(frame)
                except Exception as exc:  # noqa: BLE001
                    self.log.debug(f"顶部快扫异常：{exc}")
                if self.queue.next_pending():
                    continue

                # 5) 周期全量巡检
                sweep_sec = float(self._cfg("full_sweep_sec", 20) or 20)
                if self.force_sweep or (time.time() - self._last_sweep) >= sweep_sec:
                    self.state = "sweeping"
                    self.detail = "全量巡检"
                    self.log.step("开始全量翻页巡检…")
                    try:
                        with self.runner.op_lock:
                            found = self._full_sweep()
                    except Exception as exc:  # noqa: BLE001
                        self.log.warn(f"全量巡检异常：{exc}")
                        found = 0
                    self._sweeps += 1
                    self._found += found
                    self._last_sweep = time.time()
                    self.force_sweep = False
                    continue

                time.sleep(0.1)
            except Exception as exc:  # noqa: BLE001
                self.log.warn(f"巡检循环异常：{exc}")
                time.sleep(0.5)

    # ------------------------------------------------------------------ 顶部快扫
    def _enqueue_hit(self, hit: dict, source: str) -> bool:
        preview = str(hit.get("preview") or "")
        key = f"{hit.get('group')}|{hit.get('sender') or ''}|{preview[:60]}"
        task = self.queue.enqueue(
            hit.get("group") or "",
            hit.get("sender") or "",
            preview,
            hit.get("trigger") or "",
            source=source,
            dedupe_key=key,
            text=str(hit.get("text") or ""),
        )
        if task is None:
            return False
        self.log.ok(
            f"{'顶部' if source == 'top' else '全量'}巡检命中：{hit.get('group')} ← {hit.get('sender') or '?'}"
            f"「{_short(preview, 40)}」→ 入队 {task.id}"
        )
        return True

    def _fast_top_scan(self, frame) -> int:
        phone = self.phone
        sig = phone.list_signature(frame, 0.0, 0.42)
        now = time.time()
        interval = float(self._cfg("top_scan_interval_sec", 2.0) or 2.0)
        if (
            sig is not None
            and self._top_sig is not None
            and phone.sig_same(sig, self._top_sig)
            and now - self._last_top_ocr < max(0.5, interval)
        ):
            return 0
        self._top_sig = sig
        self._last_top_ocr = now
        rows = phone.scan_rows(frame, 0.04, 0.42)
        names = [g["name"] for g in self.groups.enabled()]
        universal = self._cfg("universal_triggers", []) or []
        hits = phone.parse_mentions(rows, names, universal)
        n = 0
        for h in hits:
            if self._enqueue_hit(h, "top"):
                n += 1
        if n:
            self.force_sweep = False
        return n

    # ------------------------------------------------------------------ 全量巡检
    def _full_sweep(self) -> int:
        phone = self.phone
        # 先滚到顶部
        for _ in range(14):
            if not phone.scroll_list(-1):
                break
        names = [g["name"] for g in self.groups.enabled()]
        universal = self._cfg("universal_triggers", []) or []
        max_pages = int(self._cfg("max_sweep_pages", 14) or 14)
        pages = 0
        found = 0
        seen_sigs = []
        for _page in range(max_pages):
            frame = phone.fresh_frame(phone.hub.seq(), 0.6)
            sig = phone.list_signature(frame, 0.04, 0.92)
            if sig is not None and any(phone.sig_same(sig, s, tol=0.8) for s in seen_sigs):
                break
            if sig is not None:
                seen_sigs.append(sig)
            rows = phone.scan_rows(frame, 0.04, 0.92)
            hits = phone.parse_mentions(rows, names, universal)
            for h in hits:
                if self._enqueue_hit(h, "sweep"):
                    found += 1
            pages += 1
            self.detail = f"全量巡检 第 {pages} 屏"
            if not phone.scroll_list(1):
                break
            time.sleep(0.08)
        # 回到顶部
        for _ in range(max(2, pages + 2)):
            if not phone.scroll_list(-1):
                break
        if found:
            self.log.ok(f"全量巡检完成：{pages} 屏，命中 {found} 个已入队")
        else:
            self.log.info(f"全量巡检完成：{pages} 屏，无命中")
        self._top_sig = None
        return found
