"""iPhone 瘦客户端会话：PC 拉 JPEG 帧，OCR/触发/决策仍在本机。

链路：
  iPhone ReplayKit → WebSocket → orchestrator(/api/v1/ios/frame.jpg)
  agent-pc 轮询最新帧 → OCR → Pipeline → 回复文本 POST /api/v1/ios/keyboard
  ESP32 BLE HID 负责回车/点发送。
"""

from __future__ import annotations

import json
import logging
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from .capture import CaptureError, Frame, crop_frame
from .config import AgentConfig
from .esp32 import Esp32Link
from .ocr import ChatLine, OcrEngine, rebuild_lines
from .perception import merge_bubbles, strip_noise, strip_sender_labels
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
        # iPhone 由人工停在目标群；PC 只校验标题
        return True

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
        # 帧序号没变：不重复 OCR
        if self._last_seq >= 0 and getattr(self, "_last_read_seq", -1) == self._last_seq:
            return []
        self._last_read_seq = self._last_seq

        rect = self.profile.pixels(self.profile.chat, frame.width, frame.height)
        crop = crop_frame(frame, rect)
        items = self.ocr.read(crop)
        lines = rebuild_lines(items, crop.width, crop.height, min_conf=self.cfg.ocr_min_conf)
        split = self.profile.self_threshold * frame.width
        for line in lines:
            line.is_self = (line.rect.cx + rect.x) > split
        lines = merge_bubbles(strip_sender_labels(strip_noise(lines)))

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
                )
            )
        return out

    # ------------------------------------------------------------------ 写
    def send_answer(self, answer: dict, group: str, quote_line=None, style: str | None = None) -> dict:
        text = str(answer.get("text") or "").strip()
        if not text:
            raise SafetyAbort("空回复，拒绝发送")
        if getattr(self.cfg, "dry_run", False):
            log.warning("[DRY-iOS] 将发送：%s", text)
            return {"ok": True, "dryRun": True, "chars": len(text)}

        payload = json.dumps({"text": text}, ensure_ascii=False).encode("utf-8")
        device = getattr(self.cfg, "ios_device_name", "iphone12")
        path = f"/api/v1/ios/{device}/keyboard"

        def post(body: dict) -> dict:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            req = urllib.request.Request(
                f"{self.base}{path}",
                data=data,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=3) as resp:
                return json.loads(resp.read().decode("utf-8"))

        try:
            data = post({"type": "insert", "text": text})
        except Exception as exc:  # noqa: BLE001
            raise SafetyAbort(f"键盘扩展发送失败：{exc}") from exc
        sent = int((data.get("data") or {}).get("sent") or 0)
        if sent <= 0:
            raise SafetyAbort("键盘扩展未连接；请在微信里切换到 wxAi Keyboard")

        # 用自定义键盘直接回车发送（不再依赖 ESP32 回车；ESP32 只负责点按）
        time.sleep(0.12)
        try:
            post({"type": "send"})
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.2)
        return {"ok": True, "sent": sent, "chars": len(text)}
