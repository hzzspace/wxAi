"""业务总装：组件初始化、后台线程（采集/串口重连/巡检）、控制台动作与状态快照。"""

from __future__ import annotations

import threading
import time
from pathlib import Path

from .automation import Automation
from .calib import Calib, auto_calibrate
from .capture import WindowCapture
from .config import BASE_DIR, DATA_DIR, ConfigStore, GroupStore
from .esp32 import SerialLink, SerialLinkError
from .frames import FrameHub
from .keyboard import KeyboardBridge
from .legacy_bridge import LegacyKeyboardBridge
from .logs import get_log, setup_logging
from .patrol import Patrol
from .phone import Phone, PhoneError
from .queue import TaskQueue


class Runner:
    def __init__(self, base_dir: Path = BASE_DIR):
        self.base_dir = Path(base_dir)
        self.data_dir = self.base_dir / "data"
        setup_logging(self.data_dir)
        self.log = get_log("系统")
        self.cfg_store = ConfigStore(self.base_dir)
        self.groups = GroupStore(self.data_dir / "groups.json")
        self.calib_path = self.data_dir / "calib.json"
        self.hub = FrameHub()
        self.capture = WindowCapture(self.cfg_store, self.hub)
        self.link = SerialLink(self.cfg_store)
        self.kb = KeyboardBridge()
        cfg = self.cfg_store.get()
        self.queue = TaskQueue(ttl_sec=float(cfg.get("dedupe_ttl_sec") or 300))
        self.op_lock = threading.RLock()
        self.calibrating = False
        self._serial_error = ""
        self._esp_status: dict = {}
        self._serial_was_connected = False
        self._serial_last_warn = 0.0
        self._stop_evt = threading.Event()

        self.phone = Phone(self)
        self.automation = Automation(self)
        self.patrol = Patrol(self)
        self.legacy_kb = LegacyKeyboardBridge(self)

        self._serial_thread: threading.Thread | None = None
        self._started = False

    # ------------------------------------------------------------------ 启动
    def start_background(self) -> None:
        if self._started:
            return
        self._started = True
        self.log.ok("aiBot 启动中…")
        self.capture.start()
        self.legacy_kb.start()
        self._serial_thread = threading.Thread(target=self._serial_loop, name="aibot-serial-mon", daemon=True)
        self._serial_thread.start()
        self.patrol.start_thread()

    def shutdown(self) -> None:
        self._stop_evt.set()
        self.patrol.stop_thread()
        try:
            self.legacy_kb.stop()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.capture.stop()
        except Exception:  # noqa: BLE001
            pass
        try:
            if self.link.connected:
                self.link.release_all()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.link.close()
        except Exception:  # noqa: BLE001
            pass

    def _serial_loop(self) -> None:
        while not self._stop_evt.is_set():
            try:
                if not self.link.connected:
                    ok = self.link.connect(attempts=1)
                    if ok:
                        self._serial_error = ""
                        self._esp_status = {}
                        self._serial_was_connected = True
                        self.log.ok(f"ESP32 串口在线：{self.link.port}")
                    elif self._serial_was_connected or time.time() - self._serial_last_warn > 15:
                        self._serial_was_connected = False
                        self._serial_last_warn = time.time()
                        self._serial_error = f"ESP32 串口未连接（{self.link.port or '未找到 COM 口'}）"
                        self.log.warn(self._serial_error)
                    time.sleep(1.5)
                    continue
                try:
                    self.link.ping()
                    try:
                        self._esp_status = self.link.status()
                    except Exception:  # noqa: BLE001
                        pass
                except Exception as exc:  # noqa: BLE001
                    self.log.warn(f"ESP32 心跳失败：{exc}，正在重连…")
                    self._serial_error = f"ESP32 心跳失败：{exc}"
                    self.link.close()
                    self._esp_status = {}
                    self._serial_was_connected = False
                    time.sleep(0.6)
                    continue
                time.sleep(3.0)
            except Exception as exc:  # noqa: BLE001
                self._serial_error = str(exc)[:160]
                time.sleep(1.0)

    # ------------------------------------------------------------------ 配置
    def public_config(self) -> dict:
        c = self.cfg_store.get()
        keep = (
            "port", "device", "window_title", "capture_fps", "capture_quality",
            "serial_port", "serial_baud", "universal_triggers", "ack_template",
            "reply_style", "group_entry_mode", "full_sweep_sec", "top_scan_interval_sec",
            "max_sweep_pages", "per_minute", "per_group_seconds", "dedupe_ttl_sec",
            "max_fail_streak", "ocr_det_limit", "ocr_min_conf", "timing",
        )
        return {k: c.get(k) for k in keep}

    def update_config(self, patch: dict) -> dict:
        before = self.cfg_store.get()
        after = self.cfg_store.update(patch)
        self.queue.set_ttl(float(after.get("dedupe_ttl_sec") or 300))
        if str(before.get("serial_port")) != str(after.get("serial_port")):
            self.log.info(f"串口配置变更：{after.get('serial_port')}，重连中…")
            self.link.close()
        if str(before.get("window_title")) != str(after.get("window_title")):
            self.log.info(f"窗口标题变更：{after.get('window_title')}")
        self.log.ok("配置已保存并生效")
        return self.public_config()

    def update_groups(self, groups: list[dict]) -> dict:
        data = self.groups.save(groups)
        names = [g["name"] for g in data.get("groups") or [] if g.get("enabled", True)]
        self.log.ok(f"群名单已保存：{len(names)} 个启用（{', '.join(names[:6])}{'…' if len(names) > 6 else ''}）")
        self.patrol._top_sig = None
        return data

    # ------------------------------------------------------------------ 控制台动作
    def patrol_action(self, action: str) -> dict:
        if action == "start":
            self.patrol.start()
        elif action == "pause":
            self.patrol.pause()
        elif action == "resume":
            self.patrol.resume()
        else:
            raise ValueError(f"未知动作：{action}")
        return self.snapshot()

    def emergency_stop(self) -> dict:
        self.patrol.pause()
        released = False
        err = ""
        try:
            if self.link.connected:
                self.link.release_all()
                released = True
        except Exception as exc:  # noqa: BLE001
            err = str(exc)
        if released:
            self.log.ok("急停：已暂停巡检并释放所有按键")
        else:
            self.log.warn(f"急停：已暂停巡检（释放按键未执行：{err or '串口未连接'}）")
        return {"released": released, "error": err}

    def pointer_test(self, x: int, y: int, click: bool = False) -> dict:
        """调试：闭环移动到 (x,y)（当前帧像素），可选点击；返回实际落点。"""
        with self.op_lock:
            try:
                if not self.link.connected:
                    raise SerialLinkError("ESP32 串口未连接")
                if not self.phone.ensure_pointer():
                    raise PhoneError("未校准且自动校准失败")
                f = self.phone.frame()
                cx, cy = self.phone.scaled_px(f, int(x), int(y))
                ok, cur = self.phone._closed_loop_move(int(x), int(y), int(cx), int(cy), tol=8, max_iter=4)
                if ok and click:
                    self.link.click()
                return {
                    "ok": ok,
                    "target": [int(x), int(y)],
                    "cursor": [int(cur[0]), int(cur[1])] if cur else None,
                    "clicked": bool(ok and click),
                }
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": str(exc)}

    def calibrate(self) -> dict:
        was_paused = self.patrol.paused
        self.patrol.pause()
        self.log.step("控制台触发自动校准（暂停巡检）")
        res: dict
        try:
            with self.op_lock:
                self.calibrating = True
                try:
                    if not self.link.connected:
                        raise SerialLinkError("ESP32 串口未连接")
                    if not self.hub.has_fresh(3.0):
                        raise PhoneError("没有手机画面（等待 Mirrorfox 投屏）")
                    res = auto_calibrate(self.link, self.hub, self.calib_path, get_log("校准"))
                    self.phone.invalidate_calib()
                finally:
                    self.calibrating = False
        except Exception as exc:  # noqa: BLE001
            self.log.error(f"自动校准失败：{exc}")
            res = {"ok": False, "error": str(exc)}
        if not was_paused:
            self.patrol.resume()
        return res

    def enqueue_test(self, group: str, sender: str = "", text: str = "") -> dict:
        group = (group or "").strip()
        if not group:
            return {"ok": False, "error": "群名不能为空"}
        task = self.queue.enqueue(
            group, (sender or "").strip(), (text or "").strip(), "", source="manual",
            dedupe_key=f"manual|{time.time_ns()}", text=(text or "").strip(),
        )
        if task is None:
            return {"ok": False, "error": "入队失败（队列已满）"}
        self.log.step(f"测试入队 {task.id}：{group} ← {sender or '?'}「{text[:40]}」")
        self.patrol.ensure_running()
        self.patrol.force_sweep = False
        return {"ok": True, "task": task.to_dict()}

    def clear_queue(self) -> dict:
        self.queue.clear()
        self.log.info("队列已清空（保留正在执行的任务）")
        return {"ok": True}

    def capture_restart(self) -> dict:
        ok = self.capture.restart()
        if ok:
            self.log.info("画面采集已重启")
        else:
            self.log.warn(f"画面采集启动失败：{self.capture.error}")
        return {"ok": ok, "error": self.capture.error}

    # ------------------------------------------------------------------ 快照
    def snapshot(self) -> dict:
        try:
            cap = self.capture.status()
        except Exception:  # noqa: BLE001
            cap = {"running": False, "error": "status error"}
        hs = self.hub.status()
        cap.update({"connected": hs["connected"], "fps": hs["fps"], "age": hs["age"]})
        cfg = self.public_config()
        try:
            cal = self.phone.calib()
            cal_info = {
                "ready": cal.ready(),
                "points": len(cal.anchors),
                "width": cal.width,
                "height": cal.height,
            }
        except Exception:  # noqa: BLE001
            cal_info = {"ready": False, "points": 0, "width": 0, "height": 0}
        return {
            "time": time.strftime("%H:%M:%S"),
            "capture": cap,
            "esp32": {**self.link.info(), "error": self._serial_error, "mounted": bool(self._esp_status.get("mounted")), "active": bool(self._esp_status.get("active"))},
            "keyboard": {"clients": self.kb.count(str(cfg.get("device") or "iphone12"))},
            "patrol": self.patrol.status(),
            "queue": self.queue.snapshot(30),
            "calib": cal_info,
            "config": cfg,
            "groups": self.groups.snapshot().get("groups") or [],
            "account": self.groups.snapshot().get("account") or {},
        }


__all__ = ["Runner"]
