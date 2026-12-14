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

    def _tap_counts(self, dx: int, dy: int) -> None:
        self.link.home()
        if dx or dy:
            self.link.move_slow(dx, dy)
        self.link.click()

    def _press_counts(self, dx: int, dy: int, hold_ms: int = 850) -> None:
        self.link.home()
        if dx or dy:
            self.link.move_slow(dx, dy)
        self.link.press(hold_ms=hold_ms)

    def _tap_anchor(self, name: str) -> bool:
        a = self._anchor(name)
        if not a:
            return False
        self._tap_counts(a.dx, a.dy)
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
        """确保聊天页键盘已弹出：点一下「键盘未弹出时的输入框」固定锚点。"""
        if self._kb_clients() > 0:
            return True
        a = self._anchor("inputClosed") or self._anchor("chatInput")
        if not a:
            return False
        self._tap_counts(a.dx, a.dy)
        for _ in range(6):
            time.sleep(0.35)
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
        """引用要点到屏幕中部的消息：锚点必须上下都有，否则映射不可信。"""
        c = self._calib_obj()
        if not c.anchors or (self._anchor("chatInput") is None and self._anchor("inputOpen") is None):
            return False
        h = float(c.height or 1384)
        ys = [a.py for a in c.anchors]
        return min(ys) < h * 0.40 and max(ys) > h * 0.60

    def _mention_reply(self, sender: str, text: str) -> str | None:
        """真实 @：输入 @ → 点面板搜索框 → 输入昵称 → 点结果 → 空格 → 正文 → 发送。

        每一步都先 OCR 验证面板/结果，验证失败就放弃（由上层回退），避免点到聊天区乱发。
        """
        search_anchor = self._anchor("mentionSearch")
        first_anchor = self._anchor("mentionFirst")
        if not search_anchor or not first_anchor or (not self._anchor("chatInput") and not self._anchor("inputOpen")):
            log.warning("未校准反@锚点 inputOpen/chatInput / mentionSearch / mentionFirst，跳过真实 @")
            return None
        if self._insert("@") <= 0:
            return None
        self._typed_partial = True
        time.sleep(0.6)
        frame = self.fresh_frame()
        h = float(frame.height or 1384)
        y0 = max(0.0, (search_anchor.py - 70) / h)
        y1 = min(1.0, (search_anchor.py + 70) / h)
        panel = self._ocr_region(frame, y0, y1)
        search = next(((t, r) for t, r in panel if "搜索" in t and len(t) <= 6), None)
        if search is None:
            log.warning("输入 @ 后没检测到提醒人搜索框，放弃真实 @")
            return None
        sr = search[1]
        if not self._tap_px(sr.cx, sr.cy):
            self._tap_counts(search_anchor.dx, search_anchor.dy)
        time.sleep(0.3)
        if sender:
            self._insert(sender)
            time.sleep(0.65)
            cached = self._mention_cache.get(sender)
            if cached and time.time() - cached[2] < 600:
                if not self._tap_px(cached[0], cached[1]):
                    self._tap_counts(first_anchor.dx, first_anchor.dy)
            else:
                frame = self.fresh_frame()
                h = float(frame.height or 1384)
                y0 = max(0.0, (first_anchor.py - 120) / h)
                y1 = min(1.0, (first_anchor.py + 200) / h)
                panel = self._ocr_region(frame, y0, y1)
                hits = [
                    (t, r)
                    for t, r in panel
                    if sender in t and not t.strip().startswith("@") and len(t) <= 30
                ]
                target = min(hits, key=lambda tr: tr[1].y) if hits else None
                if target is not None:
                    if not self._tap_px(target[1].cx, target[1].cy):
                        self._tap_counts(first_anchor.dx, first_anchor.dy)
                    else:
                        self._mention_cache[sender] = (target[1].cx, target[1].cy, time.time())
                else:
                    log.warning("@ 面板里没 OCR 到「%s」，按校准的第一个结果点按", sender)
                    self._tap_counts(first_anchor.dx, first_anchor.dy)
        else:
            self._tap_counts(first_anchor.dx, first_anchor.dy)
        time.sleep(0.35)
        self._insert(" ")
        if self._insert(text) <= 0:
            return None
        time.sleep(0.15)
        self._kb_send()
        time.sleep(0.2)
        return f"@{sender} {text}" if sender else text

    def _quote_reply(self, line: ChatLine | None, sender: str, text: str) -> str | None:
        """高级：长按原消息 → 点「引用」→ 再真实 @ → 输入正文 → 发送。"""
        if line is None or not self._can_quote():
            return None
        cx = line.rect.x + line.rect.w // 2
        cy = line.rect.y + line.rect.h // 2
        if not self._press_px(cx, cy, hold_ms=900):
            return None
        time.sleep(0.8)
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
                self.link.click()
            time.sleep(0.3)
            return None
        if not self._tap_px(found[1].cx, found[1].cy):
            return None
        time.sleep(0.55)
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
        """尽量自动进入目标群；没校准指针时退化为「只校验、不操作」。"""
        title = self.title_text()
        if title and (name in title or title in name):
            self.prepare()
            return True
        if not self._calib_obj().ready() or not self._anchor("chatBack"):
            return False
        return self.navigate_to_group(name)

    def _to_conversation_list(self) -> bool:
        title = self.title_text() or ""
        if "微信" in title or "WeChat" in title:
            return True
        if not self._anchor("chatBack"):
            return False
        self._tap_anchor("chatBack")
        time.sleep(0.7)
        return True

    def go_list(self) -> bool:
        """回到微信会话列表；成功与否以标题为准。"""
        if not self._to_conversation_list():
            return False
        title = self.title_text() or ""
        return "微信" in title or "WeChat" in title

    def scan_list_mentions(self, names: list[str]) -> list[dict]:
        """巡检会话列表：返回带 @ 的群、发送人、预览文本。

        不需要指针锚点（只 OCR），但必须先停在会话列表。
        """
        names = [n for n in names if n]
        if not names:
            return []
        if not self.go_list():
            return []
        frame = self.fresh_frame()
        rows = sorted(self._ocr_region(frame, 0.05, 0.92), key=lambda tr: tr[1].y)
        found: list[dict] = []
        for name in names:
            for text, rect in rows:
                t = text.strip()
                if name not in t or len(t) > 32:
                    continue
                below = [
                    tt.strip()
                    for tt, rr in rows
                    if 0 <= rr.y - (rect.y + rect.h) <= 80 and tt.strip()
                ]
                preview = " ".join(below[:3])
                if "@" not in preview and "＠" not in preview and "有人@" not in preview:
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
        seen: set[str] = set()
        out: list[dict] = []
        for item in found:
            if item["group"] in seen:
                continue
            seen.add(item["group"])
            out.append(item)
        return out

    def navigate_to_mention(self, names: list[str]) -> str | None:
        """在会话列表里扫描带 @ 的群，优先进入。返回进入的群名。"""
        names = [n for n in names if n]
        if not names or not self._calib_obj().ready() or not self._anchor("chatBack"):
            return None
        if not self._to_conversation_list():
            return None
        frame = self.fresh_frame()
        rows = sorted(self._ocr_region(frame, 0.05, 0.92), key=lambda tr: tr[1].y)

        candidates: list[tuple[float, Rect, str]] = []
        for name in names:
            for text, rect in rows:
                t = text.strip()
                if name not in t or len(t) > 32:
                    continue
                preview = " ".join(
                    tt
                    for tt, rr in rows
                    if 0 <= rr.y - (rect.y + rect.h) <= 110 and ("@" in tt or "＠" in tt)
                )
                if preview:
                    candidates.append((rect.y, rect, name))
        for _, rect, name in sorted(candidates, key=lambda x: x[0]):
            if not self._tap_px(rect.cx, rect.cy):
                continue
            time.sleep(0.8)
            actual = self.title_text() or ""
            if name in actual or actual in name:
                self._entry_trigger = True
                self.prepare()
                log.info("列表页检测到 @，优先进入「%s」", name)
                return name
            if self._anchor("chatBack"):
                self._tap_anchor("chatBack")
                time.sleep(0.6)
        return None

    def navigate_to_group(self, name: str) -> bool:
        if not self._calib_obj().ready() or not self._anchor("chatBack"):
            return False
        self._entry_trigger = False
        title = (self.title_text() or "").strip()
        # 不在会话列表就先返回列表
        if title and "微信" not in title and "WeChat" not in title:
            if self._tap_anchor("chatBack"):
                time.sleep(0.7)
        frame = self.fresh_frame()
        rows = self._ocr_region(frame, 0.08, 0.88)
        for text, rect in rows:
            t = text.strip()
            if t and (t == name or t.startswith(name)) and len(t) <= 24:
                if self._tap_px(rect.cx, rect.cy):
                    time.sleep(0.8)
                    actual = self.title_text() or ""
                    if name in actual or actual in name:
                        # 该行下面 90px 内是消息预览；带 @ 说明进群后要处理最新那条
                        preview = " ".join(
                            x for x, r in rows if rect.y + rect.h - 8 <= r.y <= rect.y + rect.h + 95
                        )
                        self._entry_trigger = "@" in preview or "有人@" in preview
                        log.info("已进入群「%s」%s", name, "（有新 @，进群后处理）" if self._entry_trigger else "")
                        self.prepare()
                        return True
        log.info("会话列表里没找到群「%s」（需要校准 chatBack / 列表区域锚点）", name)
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

    def title_text(self, frame: Frame | None = None) -> str:
        frame = frame or self.frame()
        self._reload_profile()
        now = time.time()
        if self._title and self._title_seq == self._last_seq and now - self._title_at < self.profile.title_ttl:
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

        # 真实 @ 需要先校准指针锚点（mentionSearch / mentionFirst）；没校准就退回纯文本。
        rich = False
        actual = None
        self._typed_partial = False
        if style in ("at", "quote") and sender and self._calib_obj().ready():
            fn = self._quote_reply if style == "quote" else (lambda line, s, t: self._mention_reply(s, t))
            try:
                actual = fn(quote_line, sender, text)
            except Exception as exc:  # noqa: BLE001
                log.warning("反@/引用流程异常：%s", exc)
                actual = None
            if actual:
                rich = True
                sent = 1
            else:
                if self._typed_partial:
                    log.warning("反@/引用未完成，先点回输入框再清理，避免残留在搜索框里")
                    # 失败时焦点可能停在 @ 面板的搜索框；先点回主输入框，再删残留
                    self._tap_anchor("inputOpen") or self._tap_anchor("chatInput")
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
