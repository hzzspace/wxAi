"""iPhone 高层操作：画面/OCR、页面判定、回列表、滚动、闭环点按/长按、进群（搜索/滚动）、键盘输入。"""

from __future__ import annotations

import re
import time
from pathlib import Path

from . import cursor
from .calib import Calib, auto_calibrate
from .capture import WindowCapture  # noqa: F401  (保持导入顺序/类型提示)
from .logs import get_log
from .vision import (
    ChatLine,
    Frame,
    OcrItem,
    RapidOcrEngine,
    Rect,
    attach_sender_labels,
    crop_frame,
    frame_from_jpeg,
    merge_bubbles,
    rebuild_lines,
    strip_noise,
)

AUTO_PREFIX = "auto_"


class PhoneError(RuntimeError):
    pass


class Phone:
    def __init__(self, runner):
        self.runner = runner
        self.cfg_store = runner.cfg_store
        self.hub = runner.hub
        self.link = runner.link
        self.kb = runner.kb
        self.groups = runner.groups
        self.calib_path = runner.calib_path
        self.log = get_log("手机")

        self._frame: Frame | None = None
        self._frame_seq = -1
        self._ocr_engine: RapidOcrEngine | None = None
        self._ocr_params: tuple | None = None
        self._ocr_cache: dict[tuple, list[OcrItem]] = {}
        self._calib: Calib | None = None
        self._calib_mtime = -1.0
        self._title = ""
        self._title_at = 0.0
        self._title_seq = -1
        self._title_sig = None
        self._chat_sig = None
        self._chat_cache: list[ChatLine] = []
        self._scroll_mode = ""
        self._scroll_speed = "wheel"
        self.typed_partial = False

    # ------------------------------------------------------------------ config
    def _cfg(self, key: str, default=None):
        try:
            return self.cfg_store.get().get(key, default)
        except Exception:  # noqa: BLE001
            return default

    def _ms(self, key: str, default_ms: int) -> float:
        timing = self._cfg("timing", {}) or {}
        try:
            return max(0.0, float(timing.get(key, default_ms)) / 1000.0)
        except (TypeError, ValueError):
            return default_ms / 1000.0

    def _device(self) -> str:
        return str(self._cfg("device", "iphone12") or "iphone12")

    # ------------------------------------------------------------------ frame
    def frame(self) -> Frame:
        jpeg, meta = self.hub.latest()
        if not jpeg:
            raise PhoneError("没有画面（Mirrorfox 未打开或未投屏）")
        seq = int(meta.get("seq") or 0)
        if self._frame is None or seq != self._frame_seq:
            self._frame = frame_from_jpeg(jpeg, seq, float(meta.get("receivedAt") or time.time()))
            self._frame_seq = seq
            if len(self._ocr_cache) > 40:
                self._ocr_cache.clear()
        return self._frame

    def fresh_frame(self, after_seq: int | None = None, timeout: float = 0.9) -> Frame:
        base = self.hub.seq() if after_seq is None else int(after_seq)
        jpeg, meta = self.hub.wait_new(base, timeout)
        if not jpeg:
            raise PhoneError("没有画面（Mirrorfox 未打开或未投屏）")
        seq = int(meta.get("seq") or 0)
        if self._frame is None or seq != self._frame_seq:
            self._frame = frame_from_jpeg(jpeg, seq, float(meta.get("receivedAt") or time.time()))
            self._frame_seq = seq
        return self._frame

    # ------------------------------------------------------------------ OCR
    def _engine(self) -> RapidOcrEngine:
        det = int(self._cfg("ocr_det_limit", 960) or 960)
        conf = float(self._cfg("ocr_min_conf", 0.80) or 0.80)
        if self._ocr_engine is None or self._ocr_params != (det, conf):
            self._ocr_engine = RapidOcrEngine(det_limit=det, min_conf=conf)
            self._ocr_params = (det, conf)
            self._ocr_cache.clear()
        return self._ocr_engine

    def ocr_region(
        self,
        frame: Frame | None = None,
        y0: float = 0.0,
        y1: float = 1.0,
        x0: float = 0.0,
        x1: float = 1.0,
        cache: bool = True,
    ) -> list[OcrItem]:
        f = frame or self.frame()
        key = (f.seq, round(y0, 3), round(y1, 3), round(x0, 3), round(x1, 3))
        if cache and key in self._ocr_cache:
            return self._ocr_cache[key]
        rx = int(f.width * x0)
        ry = int(f.height * y0)
        rw = max(1, int(f.width * (x1 - x0)))
        rh = max(1, int(f.height * (y1 - y0)))
        crop = crop_frame(f, Rect(rx, ry, rw, rh))
        items = self._engine().read(crop)
        out = [OcrItem(it.text, Rect(it.rect.x + rx, it.rect.y + ry, it.rect.w, it.rect.h), it.conf) for it in items]
        if cache:
            self._ocr_cache[key] = out
        return out

    def _region_pairs(self, frame: Frame | None, y0: float, y1: float, x0: float = 0.0, x1: float = 1.0):
        return [(it.text, it.rect) for it in self.ocr_region(frame, y0, y1, x0, x1)]

    def title_text(self, frame: Frame | None = None, force: bool = False) -> str:
        f = frame or self.frame()
        now = time.time()
        sig = None
        try:
            import numpy as np

            region = Rect(int(f.width * 0.16), int(f.height * 0.032), max(1, int(f.width * 0.72)), max(1, int(f.height * 0.08)))
            crop = crop_frame(f, region)
            arr = np.frombuffer(crop.bgra, dtype=np.uint8).reshape((crop.height, crop.width, 4))
            sig = arr[::4, ::4, 0].astype(np.int16)
        except Exception:  # noqa: BLE001
            sig = None
        if (
            not force
            and self._title
            and sig is not None
            and self._title_sig is not None
            and getattr(sig, "shape", None) == getattr(self._title_sig, "shape", None)
        ):
            try:
                import numpy as np

                if float(np.abs(sig - self._title_sig).mean()) < 1.5:
                    return self._title
            except Exception:  # noqa: BLE001
                pass
        items = self.ocr_region(f, 0.032, 0.112, 0.16, 0.88)
        text = " ".join(it.text for it in sorted(items, key=lambda i: (i.rect.y, i.rect.x)) if it.text).strip()
        text = re.sub(r"\s+", " ", text)
        if text or force:
            self._title = text
            self._title_at = now
            self._title_seq = f.seq
            self._title_sig = sig
        return text or self._title

    # ------------------------------------------------------------------ page
    def _tab_is_wechat(self, frame: Frame | None = None) -> bool:
        f = frame or self.frame()
        try:
            import cv2
            import numpy as np

            rect = Rect(int(f.width * 0.02), int(f.height * 0.90), max(1, int(f.width * 0.20)), max(1, f.height - int(f.height * 0.90)))
            crop = crop_frame(f, rect)
            arr = np.frombuffer(crop.bgra, dtype=np.uint8).reshape((crop.height, crop.width, 4))[:, :, :3]
            hsv = cv2.cvtColor(arr, cv2.COLOR_BGR2HSV)
            mask = cv2.inRange(hsv, (40, 80, 60), (90, 255, 255))
            return int(cv2.countNonZero(mask)) >= 25
        except Exception:  # noqa: BLE001
            return False

    def is_list_page(self, frame: Frame | None = None) -> bool:
        """是否在微信会话列表页：必须有左下角绿色微信 tab，且标题=微信/或顶部有搜索占位。"""
        f = frame or self.frame()
        if not self._tab_is_wechat(f):
            return False
        title = self.title_text(f) or ""
        if "微信" in title or "WeChat" in title:
            return True
        try:
            rows = self._region_pairs(f, 0.10, 0.20)
            return any("搜索" in t.strip() and len(t.strip()) <= 4 for t, _r in rows)
        except Exception:  # noqa: BLE001
            return False

    def list_row_stats(self, frame: Frame | None = None) -> tuple[int, float]:
        """统计会话列表可见会话行数与最后一行底部比例（判断下方是否还有更多会话）。"""
        f = frame or self.frame()
        try:
            rows = self.scan_rows(f, 0.12, 0.92)
        except Exception:  # noqa: BLE001
            return 0, 0.0
        left = [
            (t.strip(), r)
            for t, r in rows
            if f.width * 0.10 <= r.x <= f.width * 0.62 and t.strip()
        ]
        gap_max = max(12, int(f.height * 0.038))
        titles = 0
        for t, r in left:
            if len(t) > 26:
                continue
            for _t2, r2 in left:
                if 0 < (r2.y - (r.y + r.h)) <= gap_max and abs(r2.x - r.x) <= f.width * 0.08:
                    titles += 1
                    break
        bottom = max((r.y + r.h for _t, r in left), default=0) / max(1, f.height)
        return titles, round(bottom, 3)

    def list_is_full(self, frame: Frame | None = None) -> bool:
        """会话列表是否满屏（下方可能还有更多会话，才允许向上翻页）。"""
        f = frame or self.frame()
        n, bottom = self.list_row_stats(f)
        try:
            min_rows = int(self._cfg("full_list_min_rows", 7) or 7)
            min_bottom = float(self._cfg("full_list_bottom_ratio", 0.80) or 0.80)
        except (TypeError, ValueError):
            min_rows, min_bottom = 7, 0.80
        return n >= min_rows and bottom >= min_bottom

    def _tap_back(self, wait: float = 0.45) -> bool:
        self.tap_px(self.frame().width * 0.07, self.frame().height * 0.075)
        time.sleep(wait)
        try:
            return self.is_list_page(self.fresh_frame(self.hub.seq(), 0.7))
        except Exception:  # noqa: BLE001
            return False

    def to_list(self, max_tries: int = 4) -> bool:
        """回到微信会话列表：兼容聊天页返回箭头 / 搜索页「取消」或左上返回箭头，多次尝试并验证。"""
        try:
            if self.is_list_page():
                return True
        except Exception:  # noqa: BLE001
            return False
        points = [(0.06, 0.082), (0.045, 0.10), (0.052, 0.115), (0.07, 0.075)]
        for attempt in range(max(1, max_tries)):
            try:
                f = self.frame()
                cancel = None
                try:
                    rows = self._region_pairs(f, 0.02, 0.17)
                    cancel = next(
                        (r for t, r in rows if "取消" in t.strip() and len(t.strip()) <= 4 and r.cx > f.width * 0.6),
                        None,
                    )
                except Exception:  # noqa: BLE001
                    cancel = None
                seq = self.hub.seq()
                if cancel is not None:
                    self.tap_px_verified(cancel.cx, cancel.cy)
                else:
                    rx, ry = points[attempt % len(points)]
                    self.tap_px_verified(int(f.width * rx), int(f.height * ry))
                time.sleep(self._ms("after_back_ms", 450))
                if self.is_list_page(self.fresh_frame(seq, 0.9)):
                    self._title = "微信"
                    self._title_at = time.time()
                    return True
            except Exception as exc:  # noqa: BLE001
                self.log.debug(f"返回列表失败：{exc}")
                time.sleep(0.25)
        return False

    # ------------------------------------------------------------------ calib
    def calib(self) -> Calib:
        try:
            mtime = Path(self.calib_path).stat().st_mtime
        except OSError:
            mtime = 0.0
        if self._calib is None or mtime != self._calib_mtime:
            self._calib = Calib.load(self.calib_path)
            self._calib_mtime = mtime
        return self._calib

    def invalidate_calib(self) -> None:
        self._calib = None
        self._calib_mtime = -1.0

    def ensure_pointer(self) -> bool:
        c = self.calib()
        if c.anchors:
            return True
        self.log.info("尚无指针校准，开始自动校准…")
        res = auto_calibrate(self.link, self.hub, self.calib_path, self.log)
        if res.get("ok"):
            self.invalidate_calib()
            return bool(self.calib().anchors)
        self.log.warn(f"自动校准失败：{res.get('error')}")
        return False

    def _pixel_scale(self) -> tuple[float, float]:
        anchors = self.calib().anchors
        if not anchors:
            return (1.0, 1.0)
        xs = sorted((a.px, a.dx) for a in anchors)
        ys = sorted((a.py, a.dy) for a in anchors)
        sx = (xs[-1][1] - xs[0][1]) / max(1.0, float(xs[-1][0] - xs[0][0]))
        sy = (ys[-1][1] - ys[0][1]) / max(1.0, float(ys[-1][0] - ys[0][0]))
        if abs(sx) < 0.05 or abs(sx) > 5:
            sx = 1.0
        if abs(sy) < 0.05 or abs(sy) > 5:
            sy = 1.0
        return sx, sy

    def scaled_px(self, frame: Frame | None, px: float, py: float) -> tuple[int, int]:
        c = self.calib()
        f = frame or self.frame()
        if c.width and c.height and f.width and f.height:
            if abs(f.width - c.width) > 2 or abs(f.height - c.height) > 2:
                return int(round(px * c.width / f.width)), int(round(py * c.height / f.height))
        return int(round(px)), int(round(py))

    def _move_counts(self, dx: int, dy: int, step: int = 0) -> None:
        # 小步慢速（16 计数 / 8ms）在 iOS 上近似线性（≈0.93 像素/计数），不会因高速触发乱飘
        self.link.move_slow(int(dx), int(dy), step=step or 16, delay_ms=8)

    def move_to_px(self, px: float, py: float) -> bool:
        got = self.calib().counts_for(*self.scaled_px(None, px, py))
        if not got:
            return False
        self.link.home()
        time.sleep(0.12)
        # 先 X 后 Y 单轴移动：iOS 斜向移动会叠加加速度而乱飘
        if got[0]:
            self._move_counts(got[0], 0)
            time.sleep(0.08)
        if got[1]:
            self._move_counts(0, got[1])
        time.sleep(0.22)
        return True

    def _cursor_at(self, hint: tuple[float, float], settle: float = 0.24, tries: int = 12) -> tuple[int, int] | None:
        """等指针停稳并识别红点：连续两帧位置一致才返回。"""
        time.sleep(settle)
        last = None
        same = 0
        found = None
        for _ in range(tries):
            got = cursor.detect(self.hub.latest_jpeg(), hint)
            if got:
                p = (int(got["x"]), int(got["y"]))
                found = p
                if last is not None and abs(p[0] - last[0]) <= 1 and abs(p[1] - last[1]) <= 1:
                    same += 1
                    if same >= 2:
                        return p
                else:
                    same = 0
                last = p
            time.sleep(0.06)
        return found

    def _tap_counts(self, dx: int, dy: int) -> None:
        self.link.home()
        time.sleep(0.12)
        if dx or dy:
            self._move_counts(dx, dy)
        time.sleep(0.22)
        self.link.click()

    def tap_px(self, px: float, py: float) -> bool:
        got = self.calib().counts_for(*self.scaled_px(None, px, py))
        if not got:
            return False
        self._tap_counts(got[0], got[1])
        return True

    def _closed_loop_move(self, fx: int, fy: int, cx: int, cy: int, tol: int = 9, max_iter: int = 5, settle: float = 0.22):
        """按校准映射走到目标像素，并用红点位置闭环修正；返回 (是否可信, 指针位置)。

        移动策略：home 后先 X 轴再 Y 轴（单轴移动线性稳定）；修正每次只动一个轴。
        """
        f = self.frame()
        got = self.calib().counts_for(cx, cy)
        if not got:
            return False, None
        sx, sy = self._pixel_scale()
        self.link.home()
        time.sleep(0.11)
        if got[0]:
            self._move_counts(got[0], 0)
            time.sleep(0.06)
        if got[1]:
            self._move_counts(0, got[1])
        cur = self._cursor_at((fx, fy), settle=settle)
        for _ in range(max_iter):
            if cur is None:
                break
            ccx, ccy = self.scaled_px(f, cur[0], cur[1])
            ex, ey = cx - ccx, cy - ccy
            if abs(ex) <= tol and abs(ey) <= tol:
                break
            # 优先修正误差较大的轴；一次只动一个轴
            if abs(ex) >= abs(ey) and abs(ex) > tol:
                cdx = int(round(ex * sx))
                cdx = max(-160, min(160, cdx))
                if cdx == 0:
                    break
                self._move_counts(cdx, 0)
            elif abs(ey) > tol:
                cdy = int(round(ey * sy))
                cdy = max(-160, min(160, cdy))
                if cdy == 0:
                    break
                self._move_counts(0, cdy)
            else:
                break
            cur = self._cursor_at((fx, fy), settle=settle)
        if cur is None:
            return True, None
        ccx, ccy = self.scaled_px(f, cur[0], cur[1])
        if abs(cx - ccx) > 42 or abs(cy - ccy) > 42:
            self.log.warn(f"闭环落点偏差过大：目标({cx},{cy}) 实际({ccx},{ccy})，放弃点击")
            return False, cur
        return True, cur

    def tap_px_verified(self, px: float, py: float, tol: int = 9) -> bool:
        """闭环点按：home → 校准映射走 → 红点修正 1~3 次 → 点击。"""
        f = self.frame()
        fx, fy = int(px), int(py)
        cx, cy = self.scaled_px(f, fx, fy)
        ok, _cur = self._closed_loop_move(fx, fy, cx, cy, tol=tol)
        if not ok:
            return False
        self.link.click()
        return True

    def press_px_verified(self, px: float, py: float, hold_ms: int = 900, tol: int = 9) -> bool:
        f = self.frame()
        fx, fy = int(px), int(py)
        cx, cy = self.scaled_px(f, fx, fy)
        ok, _cur = self._closed_loop_move(fx, fy, cx, cy, tol=tol)
        if not ok:
            return False
        self.link.press(hold_ms=hold_ms)
        return True

    # ------------------------------------------------------------------ 键盘桥
    def kb_clients(self) -> int:
        return self.kb.count(self._device())

    def insert(self, text: str) -> int:
        return self.kb.insert(text, self._device())

    def kb_send(self) -> int:
        return self.kb.send(self._device())

    def kb_clear(self, n: int = 48) -> None:
        try:
            self.kb.delete(n, self._device())
        except Exception:  # noqa: BLE001
            pass

    def prepare_keyboard(self, timeout: float = 1.6) -> bool:
        """确保聊天页键盘已弹出（键盘扩展已连上）。"""
        if self.kb_clients() > 0:
            return True
        f = self.frame()
        for y_ratio in (0.935, 0.905):
            try:
                self.tap_px_verified(int(f.width * 0.42), int(f.height * y_ratio))
            except Exception as exc:  # noqa: BLE001
                self.log.debug(f"点输入框异常：{exc}")
            deadline = time.time() + timeout
            while time.time() < deadline:
                time.sleep(0.18)
                if self.kb_clients() > 0:
                    return True
        return False

    def _input_point(self, frame: Frame | None = None, keyboard_open: bool = True) -> tuple[int, int]:
        f = frame or self.frame()
        return int(f.width * 0.42), int(f.height * (0.70 if keyboard_open else 0.935))

    # ------------------------------------------------------------------ 列表
    def list_signature(self, frame: Frame | None = None, y0: float = 0.06, y1: float = 0.93):
        f = frame or self.frame()
        try:
            import numpy as np

            rect = Rect(0, int(f.height * y0), f.width, max(1, int(f.height * (y1 - y0))))
            crop = crop_frame(f, rect)
            arr = np.frombuffer(crop.bgra, dtype=np.uint8).reshape((crop.height, crop.width, 4))
            return arr[::8, ::8, 0].astype(np.int16)
        except Exception:  # noqa: BLE001
            return None

    @staticmethod
    def sig_same(a, b, tol: float = 1.2) -> bool:
        try:
            import numpy as np

            if a is None or b is None or getattr(a, "shape", None) != getattr(b, "shape", None):
                return False
            return float(np.abs(a - b).mean()) < tol
        except Exception:  # noqa: BLE001
            return False

    def scroll_list(self, direction: int = 1, pages: int = 1) -> bool:
        """滚动会话列表（direction=1 向下看更早的会话；-1 向上）。滚轮优先，无效回退拖拽。"""
        try:
            if not self.is_list_page():
                return False
        except Exception:  # noqa: BLE001
            return False
        direction = 1 if direction >= 0 else -1
        if direction > 0:
            # 铁律：只有当前会话列表满屏（下方可能还有更多会话）才允许向下滑
            try:
                f0 = self.frame()
                if not self.list_is_full(f0):
                    self.log.debug(f"会话列表未满屏 {self.list_row_stats(f0)}，不向下滑动")
                    return False
            except Exception:  # noqa: BLE001
                return False
        moved = False
        for _ in range(max(1, pages)):
            try:
                f = self.frame()
                before = self.list_signature(f)
                if before is None:
                    return moved
                changed = False
                if self._scroll_mode != "drag":
                    try:
                        self.link.wheel(-10 * direction)
                        time.sleep(0.22)
                        after = self.list_signature(self.fresh_frame(self.hub.seq(), 0.6))
                        changed = after is not None and not self.sig_same(before, after)
                        if changed:
                            self._scroll_mode = "wheel"
                    except Exception:  # noqa: BLE001
                        changed = False
                if not changed:
                    try:
                        tx, ty = int(f.width * 0.5), int(f.height * 0.60)
                        cx, cy = self.scaled_px(f, tx, ty)
                        okp, _cur = self._closed_loop_move(tx, ty, cx, cy, tol=10, max_iter=3, settle=0.20)
                        if okp:
                            self.link.drag(0, -400 * direction, step=24, delay_ms=8)
                            time.sleep(0.30)
                            nf = self.fresh_frame(self.hub.seq(), 0.7)
                            after = self.list_signature(nf)
                            changed = after is not None and not self.sig_same(before, after)
                            if changed:
                                self._scroll_mode = "drag"
                            self.link.home()
                            if changed and not self.is_list_page(nf):
                                # 拖拽误触打开了别的页面：立刻回列表并停止滚动
                                self.to_list()
                                return False
                    except Exception:  # noqa: BLE001
                        changed = False
                if not changed:
                    return moved
                try:
                    if not self.is_list_page(self.frame()):
                        self.log.warn("滑动后离开了会话列表页，停止滑动并尝试返回")
                        self.to_list(max_tries=2)
                        return False
                except Exception:  # noqa: BLE001
                    pass
                moved = True
                time.sleep(0.06)
            except Exception as exc:  # noqa: BLE001
                self.log.debug(f"列表滚动异常：{exc}")
                break
        if moved:
            self.log.debug(f"列表滚动 {'下' if direction > 0 else '上'}（{self._scroll_mode or '?'}）")
        return moved

    def scan_rows(self, frame: Frame | None = None, y0: float = 0.04, y1: float = 0.92) -> list[tuple[str, Rect]]:
        f = frame or self.frame()
        rows = self._region_pairs(f, y0, y1)
        rows.sort(key=lambda tr: (tr[1].y, tr[1].x))
        return rows

    def parse_mentions(self, rows: list[tuple[str, Rect]], names: list[str], universal_triggers: list[str]) -> list[dict]:
        hits: list[dict] = []
        group_by_name = {g["name"]: g for g in self.groups.all()}
        for name in names:
            if not name:
                continue
            g = group_by_name.get(name) or {}
            trigs = g.get("triggers") or universal_triggers or []
            for text, rect in rows:
                t = text.strip()
                if name not in t or len(t) > 32:
                    continue
                gap_limit = max(18, int(rect.h * 2.3))
                below = [
                    tt.strip()
                    for tt, rr in rows
                    if 0 <= rr.y - (rect.y + rect.h) <= gap_limit and tt.strip()
                ]
                preview = " ".join(below[:3])
                norm = preview.replace("＠", "@")
                at_marker = ("有人@我" in norm) or ("有人@" in norm)
                trigger = ""
                for tr in trigs:
                    if tr and (tr in norm or tr.replace("@", "＠") in preview):
                        trigger = tr
                        break
                # requireAt 群必须以「有人@我」未读标记为准（避免旧消息预览含 @胡了 被误触发）
                if bool(g.get("requireAt", True)):
                    if not at_marker:
                        continue
                elif not (trigger or at_marker):
                    continue
                body = re.sub(r"^[\[\(【]?\s*有人@我\s*[\]\)】]?", "", norm).strip()
                sender = ""
                m = re.match(r"^([^:：]{1,24}?)[:：]\s*(.*)$", body)
                if m:
                    sender = m.group(1).strip()
                    body = m.group(2).strip()
                hits.append(
                    {
                        "group": name,
                        "sender": sender,
                        "preview": preview,
                        "text": body or preview,
                        "trigger": trigger or (trigs[0] if trigs else ""),
                        "at_marker": at_marker,
                        "rect": rect,
                    }
                )
                break
        return hits

    def _group_row(self, rows: list[tuple[str, Rect]], name: str) -> Rect | None:
        for text, rect in rows:
            t = text.strip()
            if not t or len(t) > 24:
                continue
            if t == name or t.startswith(name):
                return rect
        return None

    def navigate_to_group(self, name: str) -> bool:
        """在当前（或滚动后的）列表页找到群并点进去。"""
        self.entry_trigger = False
        try:
            if not self.is_list_page():
                if not self.to_list():
                    return False
            if not self.ensure_pointer():
                return False
            frame = self.frame()
            rows = self.scan_rows(frame)
            rect = self._group_row(rows, name)
            if rect is None:
                return False
            for i in range(2):
                ok = self.tap_px_verified(rect.cx, rect.cy) if i else self.tap_px(rect.cx, rect.cy)
                if not ok:
                    continue
                time.sleep(0.5)
                actual = self.title_text(force=True) or ""
                if name in actual or actual in name:
                    preview = " ".join(
                        x for x, r in rows if rect.y + rect.h - 8 <= r.y <= rect.y + rect.h + 95
                    )
                    self.entry_trigger = ("@" in preview) or ("有人@" in preview)
                    self.log.ok(f"已进入群「{name}」（标题：{actual}）")
                    return True
                if not self.is_list_page():
                    self.to_list()
            return False
        except Exception as exc:  # noqa: BLE001
            self.log.debug(f"navigate_to_group 异常：{exc}")
            return False

    def _back_from_search(self) -> None:
        try:
            self.to_list(max_tries=3)
        except Exception:  # noqa: BLE001
            pass

    def enter_group_by_search(self, name: str) -> bool:
        """会话列表搜索框 → 输入群名 → 点结果进入群。"""
        try:
            if not self.is_list_page():
                return False
            frame = self.frame()
            rows = self.scan_rows(frame, 0.02, 0.30)
            hit = None
            for text, rect in rows:
                if "搜索" in text.strip() and len(text.strip()) <= 8:
                    hit = rect
                    break
            if hit is not None:
                sx, sy = hit.cx, hit.cy
            else:
                sx, sy = int(frame.width * 0.5), int(frame.height * 0.12)
            self.log.step(f"进群（搜索直达）：点搜索框 ({sx},{sy})")
            seq = self.hub.seq()
            if not self.tap_px_verified(sx, sy):
                return False
            time.sleep(self._ms("after_search_ms", 550))
            # 搜索页可能自动弹键盘；没弹则点一下搜索输入框
            if self.kb_clients() <= 0:
                frame = self.fresh_frame(seq, 0.8)
                self.tap_px_verified(int(frame.width * 0.42), int(frame.height * 0.115))
                time.sleep(0.4)
            for _ in range(8):
                if self.kb_clients() > 0:
                    break
                time.sleep(0.15)
            if self.kb_clients() <= 0:
                self.log.warn("搜索框没唤起 wxAi Keyboard，回退列表滚动找群")
                self._back_from_search()
                return False
            self.kb_clear(40)
            time.sleep(0.15)
            if self.insert(name) <= 0:
                self._back_from_search()
                return False
            time.sleep(self._ms("after_search_ms", 550) + 0.15)
            frame = self.fresh_frame(self.hub.seq(), 0.9)
            rows = self.scan_rows(frame, 0.05, 0.90)
            cands = [
                (t, r)
                for t, r in rows
                if name in t.strip() and len(t.strip()) <= 30 and r.y > frame.height * 0.13
            ]
            if not cands:
                cands = [
                    (t, r)
                    for t, r in rows
                    if name in t.strip() and len(t.strip()) <= 30 and r.y > frame.height * 0.10
                ]
            if not cands:
                self.log.warn(f"搜索结果没找到群「{name}」，回退列表滚动找群")
                self.kb_clear(40)
                time.sleep(0.15)
                self._back_from_search()
                return False
            t, r = min(cands, key=lambda x: x[1].y)
            self.log.info(f"点搜索结果「{t.strip()[:20]}」({r.cx},{r.cy})")
            seq = self.hub.seq()
            if not self.tap_px_verified(r.cx, r.cy):
                self._back_from_search()
                return False
            time.sleep(self._ms("after_tap_ms", 420) + 0.15)
            frame = self.fresh_frame(seq, 0.9)
            title = self.title_text(frame, force=True) or ""
            if title and (name in title or title in name):
                self.log.ok(f"搜索直达进入群「{name}」（标题：{title}）")
                self.entry_trigger = ("@" in t) or ("有人@" in t)
                return True
            self.log.warn(f"点击搜索结果后标题不是目标群：{title!r}")
            if not self.is_list_page(frame):
                self.to_list()
            return False
        except Exception as exc:  # noqa: BLE001
            self.log.warn(f"搜索直达进群异常：{exc}")
            try:
                if not self.is_list_page():
                    self.to_list()
            except Exception:  # noqa: BLE001
                pass
            return False

    def enter_group(self, name: str) -> bool:
        """进入目标群：已在群里直接成功；搜索直达优先（可配置），失败回退列表滚动查找。"""
        try:
            title = self.title_text(force=True) or ""
            if title and (name in title or title in name) and not self.is_list_page():
                return True
            if not self.to_list():
                self.log.warn("无法回到会话列表，进群失败")
                return False
            if not self.ensure_pointer():
                self.log.warn("指针未校准且自动校准失败，无法进群")
                return False
            self.log.step(f"进入目标群「{name}」")
            mode = str(self._cfg("group_entry_mode", "auto") or "auto")
            if mode != "scroll":
                if self.enter_group_by_search(name):
                    return True
                if not self.to_list():
                    return False
            if self.navigate_to_group(name):
                return True
            # 先滚回顶部
            for _ in range(8):
                if not self.scroll_list(-1):
                    break
            if self.navigate_to_group(name):
                return True
            pages = 0
            max_pages = int(self._cfg("max_sweep_pages", 12) or 12)
            while pages < max_pages:
                if not self.scroll_list(1):
                    break
                pages += 1
                if self.navigate_to_group(name):
                    return True
            if pages:
                self.scroll_list(-1, pages=pages)
            return False
        except Exception as exc:  # noqa: BLE001
            self.log.warn(f"进群异常：{exc}")
            return False

    # ------------------------------------------------------------------ 聊天读取
    def read_lines(self, frame: Frame | None = None, include_self: bool = False) -> list[ChatLine]:
        f = frame or self.frame()
        kb_open = False
        try:
            kb_open = self.kb_clients() > 0
        except Exception:  # noqa: BLE001
            kb_open = False
        y0, y1 = 0.085, (0.68 if kb_open else 0.80)
        rect = Rect(0, int(f.height * y0), int(f.width * 0.88), max(1, int(f.height * (y1 - y0))))
        crop = crop_frame(f, rect)
        try:
            import numpy as np

            arr = np.frombuffer(crop.bgra, dtype=np.uint8).reshape((crop.height, crop.width, 4))
            sig = arr[::10, ::10, 0].astype(np.int16)
        except Exception:  # noqa: BLE001
            sig = None
        sig_key = (f.width, f.height, round(y0, 2), round(y1, 2))
        if (
            sig is not None
            and self._chat_sig is not None
            and self._chat_cache
            and self._sig_cached_key == sig_key
            and self.sig_same(sig, self._chat_sig)
        ):
            lines = self._chat_cache
        else:
            items = self.ocr_region(f, y0, y1, 0.0, 0.88)
            lines = rebuild_lines(items, f.width, f.height, self_ratio=0.56)
            lines = strip_noise(lines)
            lines = attach_sender_labels(lines)
            lines = merge_bubbles(lines)
            self._chat_sig = sig
            self._chat_cache = lines
            self._sig_cached_key = sig_key
        if include_self:
            return list(lines)
        return [ln for ln in lines if not ln.is_self]

    _sig_cached_key = None


# 兼容常量导出
__all__ = ["Phone", "PhoneError", "AUTO_PREFIX"]
