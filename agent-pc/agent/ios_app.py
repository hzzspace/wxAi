"""iPhone 瘦客户端会话：PC 拉 JPEG 帧，OCR/触发/决策仍在本机。

链路：
  iPhone ReplayKit → WebSocket → orchestrator(/api/v1/ios/frame.jpg)
  agent-pc 轮询最新帧 → OCR → Pipeline → 回复文本 POST /api/v1/ios/keyboard
  ESP32 BLE HID 负责回车/点发送。
"""

from __future__ import annotations

import json
import logging
import re
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from .capture import CaptureError, Frame, crop_frame
from .config import AgentConfig
from .esp32 import Esp32Link
from .ocr import ChatLine, OcrEngine, rebuild_lines
from .perception import attach_sender_labels, merge_bubbles, strip_noise
from .vision import Rect
from .errors import SafetyAbort

log = logging.getLogger("wxai.ios_app")


@dataclass
class IosProfile:
    title: Rect
    chat: Rect
    input: Rect
    self_threshold: float = 0.55
    title_ttl: float = 4.0

    @classmethod
    def load(cls, path: str | Path) -> "IosProfile":
        p = Path(path)
        if not p.exists():
            return cls(
                title=Rect(0.0, 0.0, 1.0, 0.10),
                chat=Rect(0.0, 0.10, 0.80, 0.68),
                input=Rect(0.0, 0.78, 1.0, 0.12),
            )
        raw = json.loads(p.read_text("utf-8"))

        def r(key: str, default: tuple[float, float, float, float]) -> Rect:
            v = raw.get(key) or {}
            return Rect(
                float(v.get("x", default[0])),
                float(v.get("y", default[1])),
                float(v.get("w", default[2])),
                float(v.get("h", default[3])),
            )

        return cls(
            title=r("title", (0.0, 0.0, 1.0, 0.10)),
            chat=r("chat", (0.0, 0.10, 0.80, 0.68)),
            input=r("input", (0.0, 0.78, 1.0, 0.12)),
            self_threshold=float(raw.get("selfThreshold", 0.55)),
            title_ttl=float(raw.get("titleTtl", 4.0)),
        )

    def pixels(self, r: Rect, fw: int, fh: int) -> Rect:
        return Rect(
            int(r.x * fw),
            int(r.y * fh),
            max(1, int(r.w * fw)),
            max(1, int(r.h * fh)),
        )


class IosSession:
    """给 Pipeline 用的 session 接口；不需要微信窗口。"""

    def __init__(self, cfg: AgentConfig, link: Esp32Link, ocr: OcrEngine, profile: IosProfile):
        self.cfg = cfg
        self.link = link
        self.ocr = ocr
        self.profile = profile
        self.base = cfg.ios_url.rstrip("/")
        self._frame: Frame | None = None
        self._last_seq = -1
        self._last_read_seq = -1
        self._title = ""
        self._title_at = 0.0
        self._title_seq = -1
        self._profile_mtime = self._mtime()
        self._calib = None
        self._calib_mtime = -1.0
        self._typed_partial = False
        self._chat_sig = None
        self._chat_cache_lines: list[ChatLine] = []
        self._mention_cache: dict[str, tuple[int, int, float]] = {}
        self._entry_trigger = False
        self._auto_calib_try = 0.0
        self._list_sig = None
        self._scroll_mode = ""

    # ------------------------------------------------------------- 指针校准
    def _calib_path(self) -> Path:
        device = getattr(self.cfg, "ios_device_name", "iphone12") or "iphone12"
        return Path(self.cfg.ios_profile).parent / f"calib_{device}.json"

    def _calib_obj(self):
        from .calib import Calib

        p = self._calib_path()
        try:
            mtime = p.stat().st_mtime
        except OSError:
            mtime = 0.0
        if self._calib is None or mtime != self._calib_mtime:
            self._calib = Calib.load(p)
            self._calib_mtime = mtime
        return self._calib

    def _anchor(self, name: str):
        for a in self._calib_obj().anchors:
            if a.name == name:
                return a
        return None

    def _is_fast_calib(self) -> bool:
        return any(a.name.startswith("auto_") for a in self._calib_obj().anchors)

    def _move_counts(self, dx: int, dy: int, step: int = 0) -> None:
        """自动校准用快速移动采样，运行时也必须用同样的速度。"""
        if self._is_fast_calib():
            self.link.move_slow(dx, dy, step=step or 64, delay_ms=4)
        else:
            self.link.move_slow(dx, dy, step=step or 8, delay_ms=12)

    def _tap_counts(self, dx: int, dy: int) -> None:
        self.link.home()
        if dx or dy:
            self._move_counts(dx, dy)
        self.link.click()

    def _press_counts(self, dx: int, dy: int, hold_ms: int = 850) -> None:
        self.link.home()
        if dx or dy:
            self._move_counts(dx, dy)
        self.link.press(hold_ms=hold_ms)

    def _tap_anchor(self, name: str) -> bool:
        a = self._anchor(name)
        if not a:
            return False
        self._tap_counts(a.dx, a.dy)
        return True

    # ------------------------------------------------------------ 自动校准
    def _wheel_or_drag(self) -> bool:
        """当前固件是否支持 drag（列表滚动优先用拖拽，iPhone 上更可靠）。"""
        return hasattr(self.link, "drag")

    def ensure_pointer(self) -> bool:
        """确保有可用校准；没有就现场自动校准（不点任何 UI）。"""
        c = self._calib_obj()
        if c.anchors:
            return True
        now = time.time()
        if now - self._auto_calib_try < 20:
            return False
        self._auto_calib_try = now
        try:
            from .autocalib import auto_calibrate

            device = getattr(self.cfg, "ios_device_name", "iphone12") or "iphone12"
            res = auto_calibrate(self.link, c, self.base, device)
            log.info("自动校准结果：%s", res)
            if res.get("ok"):
                self._calib = None
                self._calib_mtime = -1.0
                return bool(self._calib_obj().anchors)
        except Exception as exc:  # noqa: BLE001
            log.warning("自动校准失败：%s", exc)
        return False

    def _cursor_at(self, px: int, py: int, tries: int = 6) -> tuple[int, int] | None:
        import urllib.request

        device = getattr(self.cfg, "ios_device_name", "iphone12") or "iphone12"
        body = json.dumps({"x": int(px), "y": int(py)}).encode("utf-8")
        for _ in range(tries):
            try:
                req = urllib.request.Request(
                    f"{self.base}/api/v1/ios/{device}/cursor",
                    data=body,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=3) as resp:
                    obj = json.loads(resp.read().decode("utf-8"))
                if obj.get("stale") or obj.get("cached"):
                    time.sleep(0.08)
                    continue
                data = obj.get("data") or {}
                if data.get("x") is not None and data.get("y") is not None:
                    return int(data["x"]), int(data["y"])
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.08)
        return None

    def _pixel_scale(self) -> tuple[float, float]:
        """从锚点估算 counts/像素，用于闭环修正（不依赖 counts_for 的局部斜率）。"""
        anchors = self._calib_obj().anchors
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

    def _tap_px_verified(self, px: int, py: int, tol: int = 7) -> bool:
        """闭环点按：home → 按映射走 → 识别红点 → 修正 1~2 次 → 点击。"""
        fx, fy = int(px), int(py)          # 当前帧像素（给 /cursor 提示）
        cx, cy = self._scaled_px(fx, fy)   # 校准时使用的像素（给 counts_for）
        c = self._calib_obj()
        got = c.counts_for(cx, cy)
        if not got:
            return False
        sx, sy = self._pixel_scale()
        self.link.home()
        self._move_counts(got[0], got[1])
        time.sleep(0.14)
        cur = self._cursor_at(fx, fy)
        for _ in range(2):
            if cur is None:
                break
            ccx, ccy = self._scaled_px(cur[0], cur[1])
            ex, ey = cx - ccx, cy - ccy
            if abs(ex) <= tol and abs(ey) <= tol:
                break
            cdx, cdy = int(round(ex * sx)), int(round(ey * sy))
            if abs(cdx) < 2 and abs(cdy) < 2:
                break
            self._move_counts(cdx, cdy, step=48)
            time.sleep(0.14)
            cur = self._cursor_at(fx, fy) or cur
        if cur is not None:
            log.debug("点按 (%d,%d) 落点 (%d,%d)", fx, fy, cur[0], cur[1])
        self.link.click()
        return True

    def _press_px_verified(self, px: int, py: int, hold_ms: int = 850) -> bool:
        fx, fy = int(px), int(py)
        cx, cy = self._scaled_px(fx, fy)
        c = self._calib_obj()
        got = c.counts_for(cx, cy)
        if not got:
            return False
        self.link.home()
        self._move_counts(got[0], got[1])
        time.sleep(0.14)
        cur = self._cursor_at(fx, fy)
        if cur is not None:
            ccx, ccy = self._scaled_px(cur[0], cur[1])
            ex, ey = cx - ccx, cy - ccy
            if abs(ex) > 7 or abs(ey) > 7:
                sx, sy = self._pixel_scale()
                self._move_counts(int(round(ex * sx)), int(round(ey * sy)), step=48)
                time.sleep(0.12)
        self.link.press(hold_ms=hold_ms)
        return True

    def _tap_px(self, px: int, py: int) -> bool:
        px, py = self._scaled_px(px, py)
        got = self._calib_obj().counts_for(int(px), int(py))
        if not got:
            return False
        self._tap_counts(got[0], got[1])
        return True

    def _press_px(self, px: int, py: int, hold_ms: int = 850) -> bool:
        px, py = self._scaled_px(px, py)
        got = self._calib_obj().counts_for(int(px), int(py))
        if not got:
            return False
        self._press_counts(got[0], got[1], hold_ms=hold_ms)
        return True

    def _scaled_px(self, px: int, py: int) -> tuple[int, int]:
        """分辨率切换后（600p/480p），把当前帧像素换算到校准时使用的像素坐标。"""
        c = self._calib_obj()
        f = self._frame
        if c.width and c.height and f is not None and f.width and f.height:
            if abs(f.width - c.width) > 2 or abs(f.height - c.height) > 2:
                return int(round(px * c.width / f.width)), int(round(py * c.height / f.height))
        return int(px), int(py)

    # ------------------------------------------------------------- 键盘扩展
    def _kb(self, body: dict) -> dict:
        device = getattr(self.cfg, "ios_device_name", "iphone12")
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base}/api/v1/ios/{device}/keyboard",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=3) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _insert(self, text: str) -> int:
        return int((self._kb({"type": "insert", "text": text}).get("data") or {}).get("sent") or 0)

    def _kb_send(self) -> None:
        try:
            self._kb({"type": "send"})
        except Exception:  # noqa: BLE001
            pass

    def _kb_clear(self, n: int = 80) -> None:
        """失败兜底：把输入框里残留的 @/半截文字删掉。"""
        try:
            self._kb({"type": "delete", "count": n})
        except Exception:  # noqa: BLE001
            pass

    def _kb_clients(self) -> int:
        device = getattr(self.cfg, "ios_device_name", "iphone12")
        try:
            with urllib.request.urlopen(f"{self.base}/api/v1/ios/{device}/status", timeout=2) as resp:
                return int((json.loads(resp.read().decode("utf-8")).get("data") or {}).get("keyboardClients") or 0)
        except Exception:  # noqa: BLE001
            return 0

    def prepare(self) -> bool:
        """确保聊天页键盘已弹出：点输入框（锚点优先，没校准就用固定位置）。"""
        if self._kb_clients() > 0:
            return True
        a = self._anchor("inputClosed") or self._anchor("chatInput")
        if a:
            self._tap_counts(a.dx, a.dy)
        else:
            if not self.ensure_pointer():
                return False
            f = self.frame()
            if not self._tap_px_verified(int(f.width * 0.42), int(f.height * 0.935)):
                return False
        for _ in range(6):
            time.sleep(0.3)
            if self._kb_clients() > 0:
                return True
        return False

    def _ensure_keyboard(self) -> bool:
        return self.prepare()

    # ------------------------------------------------------------- 反 @ / 引用
    def _ocr_region(self, frame, y0: float, y1: float):
        """OCR 屏幕纵向一段，返回 [(text, rect)]（rect 已换算成整帧坐标）。"""
        rect = Rect(0, int(frame.height * y0), frame.width, max(1, int(frame.height * (y1 - y0))))
        try:
            items = self.ocr.read(crop_frame(frame, rect))
        except Exception as exc:  # noqa: BLE001
            log.warning("区域 OCR 失败：%s", exc)
            return []
        return [
            (str(it.text or ""), Rect(it.rect.x + rect.x, it.rect.y + rect.y, it.rect.w, it.rect.h))
            for it in items
            if str(it.text or "").strip()
        ]

    def _can_quote(self) -> bool:
        """引用要点到屏幕中部的消息：校准锚点必须上下都有，否则映射不可信。"""
        c = self._calib_obj()
        if not c.anchors:
            return False
        h = float(c.height or 1384)
        ys = [a.py for a in c.anchors]
        return min(ys) < h * 0.40 and max(ys) > h * 0.60

    def _input_point(self, frame: Frame | None = None, keyboard_open: bool = True) -> tuple[int, int]:
        f = frame or self.frame()
        return int(f.width * 0.42), int(f.height * (0.70 if keyboard_open else 0.935))

    def _mention_reply(self, sender: str, text: str) -> str | None:
        """真实 @：输入 @ → 点面板搜索框 → 输入昵称 → 点结果 → 空格 → 正文 → 发送。

        不依赖固定锚点：搜索框/结果优先 OCR 定位，重要点按用红点闭环修正。
        """
        if not self.ensure_pointer():
            log.warning("没有可用指针校准，跳过真实 @")
            return None
        if not self.prepare():
            log.warning("键盘未就绪，跳过真实 @")
            return None
        frame = self.frame()
        # 键盘已弹出时，输入框在屏幕约 70% 处；点一下确保焦点
        try:
            self._tap_px_verified(*self._input_point(frame, keyboard_open=True))
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.15)
        if self._insert("@") <= 0:
            return None
        self._typed_partial = True
        time.sleep(0.5)
        frame = self.fresh_frame()
        panel = self._ocr_region(frame, 0.26, 0.74)
        search = next(((t, r) for t, r in panel if "搜索" in t and len(t) <= 8), None)
        if search is not None:
            self._tap_px_verified(search[1].cx, search[1].cy)
            fallback_x = int(search[1].cx)
            fallback_y = int(search[1].cy + 55)
        else:
            # 面板搜索框一般在面板顶部；OCR 不到就按固定比例点
            fallback_x = int(frame.width * 0.5)
            fallback_y = int(frame.height * 0.40)
            self._tap_px_verified(fallback_x, fallback_y)
        time.sleep(0.22)
        if sender:
            self._insert(sender)
            time.sleep(0.55)
            frame = self.fresh_frame()
            panel = self._ocr_region(frame, 0.26, 0.80)
            hits = [
                (t, r)
                for t, r in panel
                if sender in t and not t.strip().startswith("@") and len(t) <= 30
            ]
            if hits:
                target = min(hits, key=lambda tr: tr[1].y)
                self._tap_px_verified(target[1].cx, target[1].cy)
            else:
                log.info("@ 面板没 OCR 到「%s」，点搜索框下方第一个结果", sender)
                self._tap_px_verified(fallback_x, fallback_y)
        else:
            self._tap_px_verified(fallback_x, fallback_y)
        time.sleep(0.3)
        # 结果点完后面板应关闭；没关闭说明点偏了，不能把正文打进搜索框
        frame = self.fresh_frame()
        still_panel = any(
            "搜索" in t for t, _r in self._ocr_region(frame, 0.26, 0.74)
        )
        if still_panel:
            log.warning("@ 面板没有关闭（可能没点中结果），放弃本次发送")
            return None
        self._insert(" ")
        if self._insert(text) <= 0:
            return None
        time.sleep(0.12)
        self._kb_send()
        time.sleep(0.15)
        return f"@{sender} {text}" if sender else text

    def _quote_reply(self, line: ChatLine | None, sender: str, text: str) -> str | None:
        """高级：长按原消息 → 点「引用」→ 再真实 @ → 输入正文 → 发送。"""
        if line is None or not hasattr(line, "rect") or not self._can_quote():
            return None
        cx = line.rect.x + line.rect.w // 2
        cy = line.rect.y + line.rect.h // 2
        if not self._press_px_verified(cx, cy, hold_ms=900):
            return None
        time.sleep(0.7)
        frame = self.fresh_frame()
        found = None
        for y0, y1 in ((0.10, 0.90), (0.05, 0.98)):
            for t, r in self._ocr_region(frame, y0, y1):
                tt = t.replace(" ", "").strip()
                if "引用" in tt and len(tt) <= 6:
                    found = (tt, r)
                    break
            if found:
                break
        if found is None:
            log.warning("长按后没找到「引用」菜单项，取消本次引用")
            # 点回输入框，关掉菜单，避免影响后续纯文本回复
            if not self._tap_anchor("chatInput"):
                self._tap_px_verified(*self._input_point(frame, keyboard_open=self._kb_clients() > 0))
            time.sleep(0.3)
            return None
        if not self._tap_px_verified(found[1].cx, found[1].cy):
            return None
        time.sleep(0.45)
        return self._mention_reply(sender, text)


    def _mtime(self) -> float:
        try:
            return Path(self.cfg.ios_profile).stat().st_mtime
        except OSError:
            return 0.0

    def _reload_profile(self) -> None:
        mtime = self._mtime()
        if mtime and mtime != self._profile_mtime:
            self._profile_mtime = mtime
            self.profile = IosProfile.load(self.cfg.ios_profile)
            log.info("iPhone 校准 profile 已热加载")

    # ------------------------------------------------------------------ 网络
    def _get(self, path: str, timeout: float = 2.0) -> bytes:
        url = f"{self.base}{path}"
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return resp.read()

    def _status(self) -> dict:
        try:
            return json.loads(self._get("/api/v1/ios/status").decode("utf-8")).get("data") or {}
        except Exception as exc:  # noqa: BLE001
            raise CaptureError(f"iPhone 状态获取失败：{exc}") from exc

    def _load_frame(self, seq: int) -> Frame:
        import cv2
        import numpy as np

        try:
            data = self._get("/api/v1/ios/frame.jpg")
        except Exception as exc:  # noqa: BLE001
            raise CaptureError(f"iPhone 帧获取失败：{exc}") from exc
        img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        if img is None or img.size == 0:
            raise CaptureError("iPhone JPEG 解码失败")
        bgra = cv2.cvtColor(img, cv2.COLOR_BGR2BGRA)
        return Frame(img.shape[1], img.shape[0], bgra.tobytes(), time.time())

    # ------------------------------------------------------------------ 读
    def activate(self) -> None:
        return None

    def ensure_group(self, name: str) -> bool:
        """自动进入目标群：不要求预先校准；没有锚点就现场自动校准。"""
        title = self.title_text(force=True)
        if title and (name in title or title in name):
            self.prepare()
            return True
        if not self._to_conversation_list():
            return False
        if not self.ensure_pointer():
            log.warning("自动校准不可用（手机锁屏/指针隐藏/串口未连），无法自动进群")
            return False
        if self.navigate_to_group(name):
            return True
        # 先回到列表顶部再找，避免扫描后停在底部
        for _ in range(5):
            if not self.scroll_list(-1):
                break
        if self.navigate_to_group(name):
            return True
        pages = 0
        while pages < 3:
            if not self.scroll_list(1):
                break
            pages += 1
            if self.navigate_to_group(name):
                return True
        if pages:
            self.scroll_list(-1, pages=pages)
        return False

    def _to_conversation_list(self) -> bool:
        if self.is_list_page():
            if "微信" not in (self._title or ""):
                self._title = "微信"
                self._title_at = time.time()
            return True
        if not self.ensure_pointer():
            return False
        for _ in range(2):
            a = self._anchor("chatBack")
            if a:
                self._tap_counts(a.dx, a.dy)
            else:
                f = self.frame()
                # 微信聊天页左上角返回 <：固定特征位置
                if not self._tap_px_verified(int(f.width * 0.07), int(f.height * 0.075)):
                    return False
            time.sleep(0.5)
            if self.is_list_page():
                self._title = "微信"
                self._title_at = time.time()
                return True
        return False

    def go_list(self) -> bool:
        """回到微信会话列表；成功与否以左下角微信图标/标题为准。"""
        return self._to_conversation_list()

    # ------------------------------------------------------------ 页面/滚动
    def _tab_is_wechat(self, frame: Frame | None = None) -> bool:
        """左下角「微信」tab 是绿色图标；只要它在，就说明在会话列表页。"""
        f = frame or self.frame()
        try:
            import cv2
            import numpy as np

            x = int(f.width * 0.02)
            y = int(f.height * 0.90)
            w = max(1, int(f.width * 0.20))
            h = max(1, f.height - y)
            crop = crop_frame(f, Rect(x, y, w, h))
            arr = np.frombuffer(crop.bgra, dtype=np.uint8).reshape((crop.height, crop.width, 4))[:, :, :3]
            hsv = cv2.cvtColor(arr, cv2.COLOR_BGR2HSV)
            mask = cv2.inRange(hsv, (40, 80, 60), (90, 255, 255))
            return int(cv2.countNonZero(mask)) >= 25
        except Exception:  # noqa: BLE001
            return False

    def is_list_page(self, frame: Frame | None = None) -> bool:
        f = frame or self.frame()
        if self._tab_is_wechat(f):
            return True
        title = self.title_text(f) or ""
        return "微信" in title or "WeChat" in title

    def _list_signature(self, frame: Frame | None = None):
        f = frame or self.frame()
        try:
            import numpy as np

            rect = Rect(0, int(f.height * 0.06), f.width, max(1, int(f.height * 0.93)))
            crop = crop_frame(f, rect)
            arr = np.frombuffer(crop.bgra, dtype=np.uint8).reshape((crop.height, crop.width, 4))
            return arr[::8, ::8, 0].astype(np.int16)
        except Exception:  # noqa: BLE001
            return None

    def page_changed(self) -> tuple[bool, bool]:
        """返回 (是否在列表页, 画面是否变化)；用于只在变化时跑整页 OCR。"""
        f = self.frame()
        if not self.is_list_page(f):
            return False, False
        sig = self._list_signature(f)
        if sig is None:
            return True, True
        changed = self._list_sig is None or not self._sig_same(sig, self._list_sig)
        self._list_sig = sig
        return True, changed

    def _move_to_px(self, px: int, py: int) -> bool:
        got = self._calib_obj().counts_for(int(px), int(py))
        if not got:
            return False
        self.link.home()
        self._move_counts(got[0], got[1])
        return True

    def scroll_list(self, direction: int = 1, pages: int = 1) -> bool:
        """滚动会话列表（direction=1 向下看更早/更多的会话）。

        优先滚轮；滚轮无效果时自动退回拖拽。每一步都用画面签名确认真的滚动了。
        """
        if not self.is_list_page():
            return False
        direction = 1 if direction >= 0 else -1
        moved = False
        for _ in range(max(1, pages)):
            f = self.frame()
            before = self._list_signature(f)
            if before is None:
                return moved
            changed = False
            if self._scroll_mode != "drag":
                try:
                    self.link.wheel(-10 * direction)
                    time.sleep(0.22)
                    after = self._list_signature(self.fresh_frame())
                    changed = after is not None and not self._sig_same(before, after)
                    if changed:
                        self._scroll_mode = "wheel"
                except Exception:  # noqa: BLE001
                    changed = False
            if not changed:
                try:
                    if self._move_to_px(int(f.width * 0.5), int(f.height * 0.60)):
                        self.link.drag(0, -460 * direction, step=32, delay_ms=6)
                        time.sleep(0.28)
                        after = self._list_signature(self.fresh_frame())
                        changed = after is not None and not self._sig_same(before, after)
                        if changed:
                            self._scroll_mode = "drag"
                        self.link.home()
                except Exception:  # noqa: BLE001
                    changed = False
            if not changed:
                break
            moved = True
            time.sleep(0.08)
        if moved:
            log.info("列表已滚动 %s（方式：%s）", "下" if direction > 0 else "上", self._scroll_mode or "?")
        return moved

    def _parse_list_items(self, names: list[str], rows: list[tuple[str, Rect]]) -> list[dict]:
        found: list[dict] = []
        for name in names:
            for text, rect in rows:
                t = text.strip()
                if name not in t or len(t) > 32:
                    continue
                below = [
                    tt.strip()
                    for tt, rr in rows
                    if 0 <= rr.y - (rect.y + rect.h) <= 90 and tt.strip()
                ]
                preview = " ".join(below[:3])
                if (
                    "@" not in preview.replace("＠", "@")
                    and "有人@" not in preview
                    and "有人" not in preview
                ):
                    continue
                body = re.sub(r"^[\[\(【]?\s*有人@我\s*[\]\)】]?", "", preview).strip()
                sender = ""
                m = re.match(r"^([^:：]{1,24})[:：]\s*(.*)$", body)
                if m:
                    sender = m.group(1).strip()
                    body = m.group(2).strip()
                found.append(
                    {
                        "group": name,
                        "sender": sender,
                        "preview": preview,
                        "text": body or preview,
                        "rect": rect,
                    }
                )
                break
        return found

    def scan_list_mentions(self, names: list[str]) -> list[dict]:
        """巡检会话列表（必要时上下滚动）：返回带 @ 的群、发送人、预览文本。"""
        names = [n for n in names if n]
        if not names:
            return []
        if not self.go_list():
            return []
        out: list[dict] = []
        seen: set[str] = set()
        pages = 0
        for page in range(3):
            frame = self.fresh_frame()
            rows = sorted(self._ocr_region(frame, 0.04, 0.90), key=lambda tr: tr[1].y)
            for item in self._parse_list_items(names, rows):
                if item["group"] in seen:
                    continue
                seen.add(item["group"])
                out.append(item)
            if page >= 2 or not self.scroll_list(1):
                break
            pages += 1
        if pages:
            self.scroll_list(-1, pages=pages)
        return out

    def navigate_to_mention(self, names: list[str]) -> str | None:
        """在会话列表里扫描带 @ 的群，优先进入。返回进入的群名。"""
        names = [n for n in names if n]
        if not names:
            return None
        items = self.scan_list_mentions(names)
        for item in sorted(items, key=lambda it: it["rect"].y):
            name = str(item.get("group") or "")
            if self.ensure_group(name):
                self._entry_trigger = True
                log.info("列表页检测到 @，优先进入「%s」", name)
                return name
        return None

    def navigate_to_group(self, name: str) -> bool:
        self._entry_trigger = False
        if not self.is_list_page():
            if not self._to_conversation_list():
                return False
        if not self.ensure_pointer():
            return False
        frame = self.fresh_frame()
        rows = self._ocr_region(frame, 0.04, 0.92)
        target: tuple[str, Rect] | None = None
        for text, rect in rows:
            t = text.strip()
            if t and (t == name or t.startswith(name)) and len(t) <= 24:
                target = (t, rect)
                break
        if target is None:
            log.info("当前列表页没找到群「%s」，尝试滚动", name)
            return False
        rect = target[1]
        for i in range(2):
            ok = self._tap_px_verified(rect.cx, rect.cy) if i else self._tap_px(rect.cx, rect.cy)
            if not ok:
                continue
            time.sleep(0.5)
            actual = self.title_text(force=True) or ""
            if name in actual or actual in name:
                preview = " ".join(
                    x for x, r in rows if rect.y + rect.h - 8 <= r.y <= rect.y + rect.h + 95
                )
                self._entry_trigger = "@" in preview or "有人@" in preview
                log.info("已进入群「%s」%s", name, "（有新 @，进群后处理）" if self._entry_trigger else "")
                self.prepare()
                return True
            if not self.is_list_page():
                self._to_conversation_list()
        return False

    def verify_group(self, expected: str) -> None:
        actual = self.title_text()
        if not actual:
            raise SafetyAbort("无法读取 iPhone 群标题，拒绝发送")
        if expected not in actual and actual not in expected:
            raise SafetyAbort(f"iPhone 群不一致：期望「{expected}」，实际「{actual}」")

    def frame(self) -> Frame:
        status = self._status()
        seq = int(status.get("seq") or 0)
        if self._frame is None or seq != self._last_seq:
            self._frame = self._load_frame(seq)
            self._last_seq = seq
        return self._frame

    def fresh_frame(self, timeout: float = 2.5) -> Frame:
        """等下一帧（界面刚变化时，避免 OCR 到旧画面）。"""
        last = self._last_seq
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                seq = int((self._status() or {}).get("seq") or 0)
            except Exception:  # noqa: BLE001
                break
            if self._frame is None or seq != last:
                return self.frame()
            time.sleep(0.1)
        return self.frame()

    def title_text(self, frame: Frame | None = None, force: bool = False) -> str:
        frame = frame or self.frame()
        self._reload_profile()
        now = time.time()
        if (
            not force
            and self._title
            and now - self._title_at < min(1.2, self.profile.title_ttl)
        ):
            return self._title
        rect = self.profile.pixels(self.profile.title, frame.width, frame.height)
        crop = crop_frame(frame, rect)
        items = self.ocr.read(crop)
        text = " ".join(i.text for i in items if i.text).strip()
        if text:
            self._title = text
            self._title_at = now
            self._title_seq = self._last_seq
        return self._title

    def read_lines(self, frame: Frame | None = None) -> list[ChatLine]:
        frame = frame or self.frame()
        self._reload_profile()

        rect = self.profile.pixels(self.profile.chat, frame.width, frame.height)
        crop = crop_frame(frame, rect)
        # 画面没变就不跑 OCR：直接复用上一次的结果（同时让 pipeline 续期 seen，避免误判新消息）
        sig = self._chat_signature(crop)
        if sig is not None and self._chat_sig is not None and self._chat_cache_lines and self._sig_same(sig, self._chat_sig):
            return self._chat_cache_lines
        items = self.ocr.read(crop)
        lines = rebuild_lines(items, crop.width, crop.height, min_conf=self.cfg.ocr_min_conf)
        split = self.profile.self_threshold * frame.width
        for line in lines:
            line.is_self = (line.rect.cx + rect.x) > split
        lines = merge_bubbles(attach_sender_labels(strip_noise(lines)))

        include_self = bool(getattr(self.cfg, "read_self", False) or (
            getattr(self.cfg, "dry_run", False) and getattr(self.cfg, "allow_self_dry_run", False)
        ))
        out: list[ChatLine] = []
        for line in lines:
            if line.is_self and not include_self:
                continue
            out.append(
                ChatLine(
                    line.text,
                    Rect(line.rect.x + rect.x, line.rect.y + rect.y, line.rect.w, line.rect.h),
                    line.is_self,
                    line.conf,
                    line.sender,
                )
            )
        self._chat_sig = sig
        self._chat_cache_lines = out
        return out

    @staticmethod
    def _chat_signature(crop) -> "object | None":
        try:
            import numpy as np

            arr = np.frombuffer(crop.bgra, dtype=np.uint8).reshape((crop.height, crop.width, 4))
            return arr[::10, ::10, 0].astype(np.int16)
        except Exception:  # noqa: BLE001
            return None

    @staticmethod
    def _sig_same(a, b) -> bool:
        try:
            import numpy as np

            if getattr(a, "shape", None) != getattr(b, "shape", None):
                return False
            return float(np.abs(a - b).mean()) < 1.2
        except Exception:  # noqa: BLE001
            return False

    # ------------------------------------------------------------------ 写
    def send_answer(self, answer: dict, group: str, quote_line=None, style: str | None = None) -> dict:
        text = str(answer.get("text") or "").strip()
        if not text:
            raise SafetyAbort("空回复，拒绝发送")
        if getattr(self.cfg, "dry_run", False):
            log.warning("[DRY-iOS] 将发送：%s", text)
            return {"ok": True, "dryRun": True, "chars": len(text), "text": text}

        style = (style or getattr(self.cfg, "reply_style", "quote") or "quote").lower()
        sender = str(getattr(quote_line, "sender", "") or "").strip().strip("：:").strip()
        if len(sender) > 20 or "\n" in sender:
            sender = ""

        if not self._ensure_keyboard():
            log.info("键盘扩展未就绪；若已校准 chatInput 会自动点开，否则请手动切到 wxAi Keyboard")

        # 真实 @：优先用校准锚点；没有就现场自动校准（四点红点采样）
        rich = False
        actual = None
        self._typed_partial = False
        if style in ("at", "quote") and sender and self.ensure_pointer():
            fn = self._quote_reply if style == "quote" else (lambda line, s, t: self._mention_reply(s, t))
            try:
                actual = fn(quote_line, sender, text)
            except Exception as exc:  # noqa: BLE001
                log.warning("反@/引用流程异常：%s", exc)
                actual = None
            if not actual and style == "quote" and not self._typed_partial:
                # 找不到可引用的那条消息时，仍然真实 @ 发送者，不要退回纯文本
                try:
                    actual = self._mention_reply(sender, text)
                except Exception as exc:  # noqa: BLE001
                    log.warning("引用失败后的真实 @ 也失败：%s", exc)
                    actual = None
            if actual:
                rich = True
                sent = 1
            else:
                if self._typed_partial:
                    log.warning("反@/引用未完成，先点回输入框再清理，避免残留在搜索框里")
                    # 失败时焦点可能停在 @ 面板的搜索框；先点回主输入框，再删残留
                    if not self._tap_anchor("inputOpen") and not self._tap_anchor("chatInput"):
                        try:
                            self._tap_px_verified(*self._input_point(keyboard_open=self._kb_clients() > 0))
                        except Exception:  # noqa: BLE001
                            pass
                    time.sleep(0.3)
                    self._kb_clear(48)
                    time.sleep(0.3)
                else:
                    log.warning("反@/引用未开始（锚点或界面不满足），直接发纯文本")
        if not rich:
            try:
                sent = self._insert(text)
            except Exception as exc:  # noqa: BLE001
                raise SafetyAbort(f"键盘扩展发送失败：{exc}") from exc
            if sent <= 0:
                raise SafetyAbort("键盘扩展未连接；请在微信里切换到 wxAi Keyboard")
            time.sleep(0.12)
            self._kb_send()
            time.sleep(0.2)

        return {"ok": True, "sent": sent, "chars": len(text), "text": (actual if rich else text), "via": style if rich else "plain"}
