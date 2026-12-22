"""wxAi Orchestrator — 账号池 / 群组 / 流程 / 日志 / 指标 的最小可运行实现。

仅使用内存存储，便于 M0/M1 联调。生产替换为 PostgreSQL + Redis 即可，
接口契约与 docs/08 保持一致。
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import socket
import struct
import subprocess
import sys
import time
import uuid
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel

from . import inspection as insp
from . import esp32_probe
from . import discovery as disc

# ESP32 直连探测状态（后台每 3s 更新）
ESP32_STATE: dict[str, Any] = {"connected": False, "ble": None, "ip": None, "reason": "init"}

# ----------------------------------------------------------------------------
# 内存数据
# ----------------------------------------------------------------------------

ACCOUNTS = [
    {"id": "acc_1", "name": "胡了", "wxNick": "胡了", "version": "4.2.1.11", "status": "offline",
     "risk": 0, "weight": 100, "sentToday": 0, "quota": 800, "device": "WXAI-ESP32S3", "groups": 1,
     "dryRun": True},
]

GROUPS = [
    {"id": "g_firmware", "title": "固件群", "account": "胡了", "trigger": "仅 @",
     "keywords": ["@胡了"], "policy": "Zoho KB · 白名单", "rate": "6/分",
     "status": "online", "convKey": "firmware", "aiTag": True, "quickReplies": []},
]

# 群白名单的唯一事实源：agent-pc/groups.json。
# 控制台改群 → 写回该文件 → agent-pc 热加载，避免「控制台改了但机器人没变」。
GROUPS_FILE = Path(__file__).resolve().parents[2] / "agent-pc" / "groups.json"


def _group_from_raw(g: dict, account: str, index: int) -> dict:
    title = str(g.get("name") or g.get("title") or f"群{index}")
    require_at = bool(g.get("requireAt", True))
    return {
        "id": str(g.get("id") or f"g_{index}"),
        "title": title,
        "account": str(g.get("account") or account),
        "trigger": "仅 @" if require_at else "全部消息",
        "keywords": list(g.get("triggers") or g.get("keywords") or []),
        "policy": str(g.get("policy") or "Zoho KB · 白名单"),
        "rate": str(g.get("rate") or "6/分"),
        "status": "online" if bool(g.get("enabled", True)) else "paused",
        "convKey": str(g.get("convKey") or g.get("id") or index),
        "aiTag": bool(g.get("aiTag", True)),
        "quickReplies": list(g.get("quickReplies") or []),
        "replyStyle": str(g.get("replyStyle") or "quote"),
    }


def _load_groups() -> list[dict]:
    if not GROUPS_FILE.exists():
        return GROUPS
    try:
        raw = json.loads(GROUPS_FILE.read_text("utf-8"))
        account = str((raw.get("account") or {}).get("nickname") or "胡了")
        items = raw.get("groups") or []
        return [_group_from_raw(g, account, i) for i, g in enumerate(items)]
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[groups] 读取 {GROUPS_FILE} 失败，使用内存默认值：{exc}")
        return GROUPS


def _save_groups() -> None:
    """把控制台的群配置写回 agent-pc/groups.json，保留采集到的三重特征。"""
    try:
        raw = json.loads(GROUPS_FILE.read_text("utf-8")) if GROUPS_FILE.exists() else {}
    except (OSError, json.JSONDecodeError):
        raw = {}
    raw.setdefault("version", 1)
    raw.setdefault("strict", True)
    account = str((raw.get("account") or {}).get("nickname") or "胡了")
    raw["account"] = {"nickname": account}
    existing = {str(g.get("id")): g for g in (raw.get("groups") or [])}
    out = []
    for g in GROUPS:
        item = dict(existing.get(str(g["id"]), {}))
        item.update(
            {
                "id": g["id"],
                "name": g["title"],
                "enabled": g["status"] == "online",
                "triggers": list(g.get("keywords") or []),
                "requireAt": g.get("trigger") != "全部消息",
                "policy": g.get("policy"),
                "rate": g.get("rate"),
                "aiTag": bool(g.get("aiTag", True)),
                "quickReplies": list(g.get("quickReplies") or []),
                "convKey": g.get("convKey"),
                "replyStyle": str(g.get("replyStyle") or "quote"),
            }
        )
        item.setdefault("aliases", [])
        item.setdefault("memberCount", None)
        item.setdefault("avatarHash", "")
        item.setdefault("replyStyle", "quote")
        item.setdefault("note", "由控制台创建；建议先校准头像 dHash 与成员数")
        out.append(item)
    raw["groups"] = out
    GROUPS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = GROUPS_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(raw, ensure_ascii=False, indent=2), "utf-8")
    tmp.replace(GROUPS_FILE)


GROUPS = _load_groups()

DEVICES = [
    {"id": "WXAI-ESP32S3", "serial": "cc:ba:97:0d:ad:40", "account": "胡了", "fw": "未烧录",
     "online": False, "rtt": 0, "cpu": 0, "model": "ESP32-S3 (QFN56, 8MB PSRAM, COM5)"},
]

ALERTS: list[dict[str, Any]] = []

RUNS: dict[str, dict[str, Any]] = {}
LOGS: deque[dict] = deque(maxlen=1000)

# ---- iPhone 瘦客户端桥接 ----
IOS_TOKEN = os.environ.get("WXAI_IOS_TOKEN", "wxai-local")
IOS_LATEST: dict[str, Any] = {}
IOS_FRAME_CONNECTED = False
IOS_KEYBOARD: set[WebSocket] = set()

# 多 iPhone：按 device 名分槽保存帧/状态/键盘客户端
IOS_DEVICES: dict[str, dict[str, Any]] = {}

# HDMI/UVC 采集（iPhone 投屏线 + USB 采集卡）；没有采集卡时保持关闭
HDMI = None
HDMI_DEVICE = os.environ.get("WXAI_HDMI_DEVICE", "iphone12")

# H.264 解码：iPhone 只发一路 H.264；这里解出 BGR，按低帧率转 JPEG 给 agent OCR
H264_DECODERS: dict[str, Any] = {}
H264_JPEG_INTERVAL = float(os.environ.get("WXAI_H264_JPEG_INTERVAL", "0.15"))
H264_JPEG_QUALITY = int(os.environ.get("WXAI_H264_JPEG_QUALITY", "82"))


def _on_h264_frame(device: str, arr, seq: int, width: int, height: int) -> None:
    global IOS_FRAME_CONNECTED
    slot = _ios_slot(device)
    now = time.time()
    last = float(slot.get("h264JpegAt") or 0.0)
    if now - last < H264_JPEG_INTERVAL:
        return
    try:
        import cv2

        ok, enc = cv2.imencode(".jpg", arr, [int(cv2.IMWRITE_JPEG_QUALITY), H264_JPEG_QUALITY])
        if not ok:
            return
        jpeg = enc.tobytes()
    except Exception as exc:  # noqa: BLE001
        slot["h264Error"] = str(exc)[:200]
        return
    now_ms = int(now * 1000)
    raw_ts = int(slot.get("videoSendTs") or 0)
    # 0.5.1 发的是 CMTime（不是 epoch）；不合法的旧时间戳一律用服务端时间
    ts = raw_ts if raw_ts > 1_000_000_000_000 else now_ms
    meta = {
        "seq": seq,
        "ts": ts,
        "width": int(width),
        "height": int(height),
        "src": "h264",
        "receivedAt": now,
    }
    IOS_FRAME_CONNECTED = True
    IOS_LATEST.clear()
    IOS_LATEST.update({"device": device, "jpeg": jpeg, "meta": meta, "receivedAt": now})
    slot["jpeg"] = jpeg
    slot["meta"] = meta
    slot["receivedAt"] = now
    slot["frameConnected"] = True
    slot["h264JpegAt"] = now
    slot["h264Seq"] = seq
    slot["h264Error"] = ""
    slot["source"] = "ios"
    slot["codecProbe"] = {}
    _push_preview(slot, jpeg, "jpeg")


def _decoder_for(device: str):
    from .h264_decode import H264Decoder

    dec = H264_DECODERS.get(device)
    if dec is None:
        dec = H264Decoder(lambda arr, seq, w, h: _on_h264_frame(device, arr, seq, w, h), name=device)
        H264_DECODERS[device] = dec
    return dec


def _hdmi_on_frame(jpeg: bytes, meta: dict) -> None:
    global IOS_FRAME_CONNECTED
    device = str(meta.get("device") or HDMI_DEVICE)
    ts = float(meta.get("receivedAt") or time.time())
    slot = _ios_slot(device)
    IOS_FRAME_CONNECTED = True
    IOS_LATEST.clear()
    IOS_LATEST.update({"device": device, "jpeg": jpeg, "meta": meta, "receivedAt": ts})
    slot["jpeg"] = jpeg
    slot["meta"] = meta
    slot["receivedAt"] = ts
    slot["frameConnected"] = True
    slot["source"] = "hdmi"
    _push_preview(slot, jpeg, "jpeg")


def _pack_preview(jpeg: bytes, capture_ms: int | None) -> bytes:
    """WXP2 + 服务器时间(u64) + 手机拍摄时间(u64) + JPEG。

    captureMs 必须是 epoch 毫秒；旧版/CMTime 等异常值一律写 0，控制台会忽略，
    避免出现 1.79e12 ms 这种假延迟。
    """
    cap = int(capture_ms or 0)
    if cap < 1_000_000_000_000:
        cap = 0
    return b"WXP2" + struct.pack("<QQ", int(time.time() * 1000), cap) + jpeg


def _ios_slot(device: str) -> dict[str, Any]:
    slot = IOS_DEVICES.get(device)
    if slot is None:
        slot = {
            "device": device,
            "jpeg": b"",
            "meta": {},
            "receivedAt": 0.0,
            "frameConnected": False,
            "keyboards": set(),
            "subs": set(),
            "conns": set(),
            "ws": None,
            "sendLock": asyncio.Lock(),
            "config": {},
            "effective": {},
            "adaptive": {},
            "transitBase": None,
            "caps": {},
            "source": "ios",
            "video": b"",
            "videoMeta": {},
            "videoConfig": "",
            "videoAt": 0.0,
        }
        IOS_DEVICES[device] = slot
    return slot


def _push_preview(slot: dict[str, Any], item: Any, kind: str = "video", key: bool = False) -> None:
    """把预览数据推给控制台。JPEG/配置只保留最新，视频帧满队列时丢非关键帧。"""
    if kind == "jpeg":
        item = _pack_preview(item, (slot.get("meta") or {}).get("ts"))
    for q in list(slot.get("subs") or ()):
        if kind in ("jpeg", "config"):
            try:
                while True:
                    q.get_nowait()
            except asyncio.QueueEmpty:
                pass
            try:
                q.put_nowait(item)
            except asyncio.QueueFull:
                pass
            continue
        try:
            q.put_nowait(item)
        except asyncio.QueueFull:
            if key:
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
                try:
                    q.put_nowait(item)
                except asyncio.QueueFull:
                    pass

# ----------------------------------------------------------------------------
# 画面自动码率：延迟高就降档，稳定就升档
# ----------------------------------------------------------------------------

DEFAULT_FRAME_CFG = {"fps": 30, "maxWidth": 720, "jpegQuality": 0.45, "codec": "auto", "bitrate": 0}

# level 0 = 用户目标；越大越省带宽。最高 720p30 / 4M，最差 440p15。
ADAPT_LEVELS = [
    (1.00, 1.00, 1.00),
    (0.90, 0.92, 0.90),
    (0.80, 0.84, 0.80),
    (0.65, 0.72, 0.70),
    (0.50, 0.62, 0.60),
]
ADAPT_HIGH_MS = 600.0
ADAPT_LOW_MS = 250.0
ADAPT_MIN_FPS = 14
ADAPT_MIN_WIDTH = 440
ADAPT_MIN_QUALITY = 0.38

def _ios_config(device: str) -> dict[str, Any]:
    slot = _ios_slot(device)
    target = dict(DEFAULT_FRAME_CFG)
    target.update(slot.get("config") or {})
    applied = slot.get("effective") or _effective_config(slot)
    return {"code": 0, "data": {**target, "applied": applied, "adaptive": slot.get("adaptive") or {}}}


def _ext_is_new(slot: dict[str, Any]) -> bool:
    version = str((slot.get("caps") or {}).get("version") or "")
    return version.startswith("0.5.2") or version.startswith("0.6")


def _effective_config(slot: dict[str, Any]) -> dict[str, Any]:
    target = dict(DEFAULT_FRAME_CFG)
    target.update(slot.get("config") or {})
    level = max(0, min(int(slot.get("adaptLevel") or 0), len(ADAPT_LEVELS) - 1))
    if not _ext_is_new(slot):
        # 旧版没有 epoch 时间戳，服务端测不到积压；保守压在 L2 / 2M
        level = max(level, 2)
    f, w, q = ADAPT_LEVELS[level]
    caps = slot.get("caps") or {}
    codec = str(target.get("codec") or "auto").lower()
    if codec == "auto":
        codec = "h264" if caps.get("h264") and not slot.get("h264Unsupported") else "jpeg"
    elif codec == "h264" and slot.get("h264Unsupported"):
        codec = "jpeg"
    fps = max(ADAPT_MIN_FPS, min(60, round(int(target.get("fps") or 30) * f)))
    max_width = max(ADAPT_MIN_WIDTH, min(720, round(int(target.get("maxWidth") or 720) * w / 10) * 10))
    usb = slot.get("transport") == "usb"
    # H.264 码率按实际分辨率/帧率自动算；USB 直连可以给到 6 Mbps
    est_height = max_width * 2.16
    auto_bitrate = int(max_width * est_height * fps * 0.14)
    target_bitrate = int(target.get("bitrate") or 0)
    bitrate = target_bitrate if target_bitrate > 0 else auto_bitrate
    ceiling = 6_000_000 if usb else 4_000_000
    bitrate = max(1_000_000, min(bitrate, ceiling if codec == "h264" else ceiling + 1_000_000))
    if not _ext_is_new(slot):
        bitrate = min(bitrate, 2_000_000)
    return {
        "fps": fps,
        "maxWidth": max_width,
        "jpegQuality": max(ADAPT_MIN_QUALITY, min(0.9, round(float(target.get("jpegQuality") or 0.45) * q, 2))),
        "codec": codec,
        "bitrate": bitrate,
    }


async def _push_frame_config(device: str, slot: dict[str, Any], eff: dict[str, Any], reason: str = "") -> None:
    slot["effective"] = eff
    ws = slot.get("ws")
    if ws is not None:
        try:
            lock = slot.setdefault("sendLock", asyncio.Lock())
            async with lock:
                await ws.send_text(json.dumps({"type": "config", **eff}, ensure_ascii=False))
        except Exception:  # noqa: BLE001
            pass
    if reason:
        log = make_log("INFO", "画面", f"[{device}] {reason} → {eff['fps']}fps / {eff['maxWidth']}p / q{eff['jpegQuality']} / {eff['codec']}", device=device)
        await hub.broadcast("log", log)


async def _adaptive_tick(device: str, slot: dict[str, Any], now: float) -> None:
    if slot.get("source") == "hdmi":
        return
    if not slot.get("receivedAt") or now - float(slot["receivedAt"]) > 5.0:
        return  # 没画面时不要凭旧数据继续降档

    caps = slot.get("caps") or {}
    video_at = float(slot.get("videoAt") or 0)
    decoded_at = float(slot.get("receivedAt") or 0)
    if caps.get("h264") and now - video_at < 2.0 and now - decoded_at > 2.5:
        # 手机在出帧但 PC 解码没有新画面：请求关键帧，避免控制台/OCR 卡在旧帧
        if now - float(slot.get("keyframeReqAt") or 0) > 3.0:
            ws = slot.get("ws")
            if ws is not None:
                try:
                    await ws.send_text('{"type":"keyframe"}')
                    slot["keyframeReqAt"] = now
                    make_log("WARN", "画面", f"[{device}] 解码画面卡住，已请求关键帧", device=device)
                except Exception:  # noqa: BLE001
                    pass

    meta = slot.get("meta") or {}
    ts = meta.get("ts")
    seq = meta.get("seq")
    fresh = slot.get("receivedAt") and now - float(slot["receivedAt"]) < 3.0
    transit = None
    if fresh and ts and float(ts) > 1e12 and seq != slot.get("adaptSeq"):
        slot["adaptSeq"] = seq
        transit = now * 1000.0 - float(ts)
        base = slot.get("transitBase")
        if base is None or transit < base:
            base = transit
        else:
            base = base + (transit - base) * 0.002  # 缓慢跟随手机/PC 时钟漂移
        slot["transitBase"] = base
        qdelay = max(0.0, transit - base)
    else:
        prev = slot.get("adaptive") or {}
        transit = prev.get("transitMs")
        qdelay = float(prev.get("queueDelayMs") or 0.0)

    level = int(slot.get("adaptLevel") or 0)
    # 探测「装了旧版广播扩展、不支持 H.264」：4 秒内没收到 video-config/视频帧就回退
    probe = slot.get("codecProbe") or {}
    if probe.get("codec") == "h264" and not slot.get("h264Unsupported"):
        if slot.get("videoConfig") or slot.get("videoAt"):
            slot["codecProbe"] = {}
        elif now - float(probe.get("at") or 0) > 4:
            slot["h264Unsupported"] = True
            slot["codecProbe"] = {}
            level = max(level, 1)
            slot["adaptLevel"] = level
            await _push_frame_config(device, slot, _effective_config(slot), "广播扩展不支持 H.264，已回退 JPEG")

    high = int(slot.get("adaptHigh") or 0)
    low = int(slot.get("adaptLow") or 0)
    if qdelay > ADAPT_HIGH_MS:
        high += 1
        low = 0
    elif qdelay < ADAPT_LOW_MS:
        low += 1
        high = 0
    else:
        high = 0
        low = 0
    slot["adaptHigh"], slot["adaptLow"] = high, low

    changed = ""
    if high >= 2 and level < len(ADAPT_LEVELS) - 1:
        level += 1
        slot["adaptHigh"] = slot["adaptLow"] = 0
        changed = f"延迟 {round(qdelay)}ms 偏高，自动降码率 L{level}"
    elif low >= 20 and level > 0:
        level -= 1
        slot["adaptHigh"] = slot["adaptLow"] = 0
        changed = f"延迟稳定 {round(qdelay)}ms，自动升码率 L{level}"
    slot["adaptLevel"] = level

    eff = _effective_config(slot)
    slot["adaptive"] = {
        "level": level,
        "transitMs": round(transit) if transit is not None else None,
        "queueDelayMs": round(qdelay),
        "transitBaseMs": round(slot.get("transitBase") or 0),
        "fps": eff["fps"],
        "maxWidth": eff["maxWidth"],
        "jpegQuality": eff["jpegQuality"],
        "codec": eff["codec"],
        "h264Unsupported": bool(slot.get("h264Unsupported")),
    }
    if changed:
        await _push_frame_config(device, slot, eff, changed)
    elif eff != slot.get("effective"):
        await _push_frame_config(device, slot, eff)


async def _adaptive_loop() -> None:
    while True:
        await asyncio.sleep(1.0)
        now = time.time()
        for device, slot in list(IOS_DEVICES.items()):
            try:
                await _adaptive_tick(device, slot, now)
            except Exception as exc:  # noqa: BLE001
                slot["adaptiveError"] = str(exc)[:200]


async def _ack_frame(ws: WebSocket, seq: int, slot: dict[str, Any] | None = None) -> None:
    """帧回执：默认仅统计。0.5.1 曾依赖它做流控，回执异常时反而把画面卡死。"""
    if slot is not None:
        slot["ackSentAt"] = time.time()
    if os.environ.get("WXAI_FRAME_ACK", "0") != "1":
        return
    try:
        if slot is not None:
            async with slot.setdefault("sendLock", asyncio.Lock()):
                await ws.send_text(json.dumps({"type": "frame-ack", "seq": int(seq)}))
        else:
            await ws.send_text(json.dumps({"type": "frame-ack", "seq": int(seq)}))
    except Exception:  # noqa: BLE001
        pass


async def _legacy_ack_pulse(slot: dict[str, Any], ws: WebSocket) -> None:
    """给 0.5.1 的旧流控续命：它等回执才发下一帧，回执一旦丢/慢就卡成 0.x fps。

    只对 0.5.2 以下的扩展生效；0.5.2 已经不需要回执。
    """
    while True:
        await asyncio.sleep(0.05)
        if slot.get("ws") is not ws:
            return
        version = str((slot.get("caps") or {}).get("version") or "")
        if version.startswith("0.5.2") or version.startswith("0.6"):
            return
        last = float(slot.get("receivedAt") or 0)
        if time.time() - last < 0.2:
            continue
        try:
            async with slot.setdefault("sendLock", asyncio.Lock()):
                await ws.send_text('{"type":"frame-ack","seq":0}')
        except Exception:  # noqa: BLE001
            return


ROOT = Path(__file__).resolve().parents[2]
AGENT_DIR = ROOT / "agent-pc"
RUNTIME = ROOT / "runtime"
RUNTIME.mkdir(parents=True, exist_ok=True)
IOS_PROFILE = AGENT_DIR / "profiles" / "ios_iphone12_app.json"
AGENT_CONTROL = "http://127.0.0.1:8011"


def _calib_file(device: str) -> Path:
    safe = "".join(c for c in (device or "iphone12") if c.isalnum() or c in "-_") or "iphone12"
    return AGENT_DIR / "profiles" / f"calib_{safe}.json"
CONTROL_PIDS: dict[str, int] = {}

# 流程节点（与前端 workflowData.ts 对齐）
WF_NODES = [
    ("n1", "trigger.atBadge", "监听 @ 角标", "每 300ms · 会话列表"),
    ("n2", "perceive.locateLayout", "定位窗口布局", "锚点模板 · 阈值 0.85"),
    ("n3", "perceive.readConversation", "读取会话新消息", "OCR · 最多 10 条"),
    ("n4", "logic.if", "是否 @我 / 触发词", "isAtMe || keyword"),
    ("n5", "ai.callAgent", "调用知识库 Agent", "Zoho · 8s · 强制引用"),
    ("n6", "ai.guard", "输出护栏", "数字/实体/承诺/隐私"),
    ("n7", "act.findAnchor", "定位输入框", "feature=input_box"),
    ("n8", "act.click", "点击输入框", "绝对坐标 · 校验"),
    ("n9", "act.paste", "粘贴回复", "剪贴板 · Ctrl+V"),
    ("n10", "act.mention", "引用/@ 发送者", "弹层识别 · 二次校验"),
    ("n11", "act.send", "发送并校验", "Enter · inputEmpty"),
]


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ----------------------------------------------------------------------------
# WebSocket hub
# ----------------------------------------------------------------------------

class Hub:
    """控制台事件广播。

    每个客户端一条独立发送队列：任何慢浏览器/卡住的标签页都不会阻塞收帧循环。
    队列满时丢最旧消息（画面状态类事件本来就只关心最新值）。
    """

    def __init__(self) -> None:
        self.clients: dict[WebSocket, asyncio.Queue] = {}
        self.tasks: dict[WebSocket, asyncio.Task] = {}
        self.lock = asyncio.Lock()
        self.dropped = 0

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        q: asyncio.Queue = asyncio.Queue(maxsize=256)
        async with self.lock:
            self.clients[ws] = q
        self.tasks[ws] = asyncio.create_task(self._writer(ws, q))

    async def _writer(self, ws: WebSocket, q: asyncio.Queue) -> None:
        try:
            while True:
                msg = await q.get()
                await ws.send_text(msg)
        except Exception:  # noqa: BLE001
            await self.disconnect(ws)

    async def disconnect(self, ws: WebSocket) -> None:
        async with self.lock:
            self.clients.pop(ws, None)
        task = self.tasks.pop(ws, None)
        if task is not None and task is not asyncio.current_task():
            task.cancel()

    async def broadcast(self, channel: str, data: Any) -> None:
        msg = json.dumps({"ch": channel, "ts": int(time.time() * 1000), "data": data},
                         ensure_ascii=False)
        async with self.lock:
            pairs = list(self.clients.items())
        for ws, q in pairs:
            if q.full():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
                self.dropped += 1
            try:
                q.put_nowait(msg)
            except asyncio.QueueFull:
                self.dropped += 1


hub = Hub()

def make_log(level: str, node: str, msg: str, account: str = "胡了", device: str = "") -> dict:
    log = {
        "id": f"log_{uuid.uuid4().hex[:12]}",
        "ts": int(time.time() * 1000),
        "level": level,
        "account": account,
        "device": device,
        "node": node,
        "msg": msg,
        "traceId": uuid.uuid4().hex[:8],
    }
    LOGS.append(log)
    return log


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 不再生成任何模拟日志：日志只来自真实 agent 事件 / 人工操作
    task = asyncio.create_task(_esp32_loop())
    adaptive = asyncio.create_task(_adaptive_loop())
    window_task = asyncio.create_task(_window_auto())
    asyncio.create_task(asyncio.to_thread(_hdmi_auto_start))
    disco = await disc.start(int(os.environ.get("WXAI_API_PORT", "8000")))
    try:
        yield
    finally:
        task.cancel()
        adaptive.cancel()
        window_task.cancel()
        if WINDOW is not None:
            try:
                WINDOW.stop()
            except Exception:  # noqa: BLE001
                pass
        if disco is not None:
            disco.close()
        if HDMI is not None:
            try:
                HDMI.stop()
            except Exception:  # noqa: BLE001
                pass


def _hdmi_auto_start() -> None:
    global HDMI
    if os.environ.get("WXAI_HDMI_AUTO", "0") == "0":
        return
    try:
        from .hdmi_capture import from_env

        cap = from_env(_hdmi_on_frame)
        HDMI = cap
        if cap.start():
            print(f"[hdmi] 采集已启动：{cap.status()}", flush=True)
        else:
            print(f"[hdmi] 未找到采集设备：{cap.status().get('error')}", flush=True)
    except Exception as exc:  # noqa: BLE001
        print(f"[hdmi] 启动失败：{exc}", flush=True)


async def _esp32_loop() -> None:
    while True:
        try:
            state = await asyncio.to_thread(esp32_probe.probe)
            ESP32_STATE.update(state)
        except Exception:  # noqa: BLE001
            ESP32_STATE.update({"connected": False, "ble": None, "reason": "probe_error"})
        await asyncio.sleep(3)


async def _window_auto() -> None:
    """检测到 Mirrorfox 窗口就自动接管 USB 投屏画面。"""
    if os.environ.get("WXAI_WINDOW_AUTO", "1") == "0":
        return
    while True:
        try:
            if WINDOW is None or not WINDOW.running:
                from .window_capture import WindowCapture

                probe = WindowCapture(on_frame=_hdmi_on_frame)
                if probe._find():
                    await asyncio.to_thread(_window_start, WindowStartBody())
        except Exception:  # noqa: BLE001
            pass
        await asyncio.sleep(2.0)


app = FastAPI(title="wxAi Orchestrator", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ----------------------------------------------------------------------------
# 基础
# ----------------------------------------------------------------------------

@app.get("/api/v1/debug/stacks")
def debug_stacks():
    """临时诊断：打印所有线程当前栈，定位事件循环卡住的位置。"""
    import sys
    import traceback

    out = {}
    for tid, frame in sys._current_frames().items():
        out[str(tid)] = traceback.format_stack(frame)[-6:]
    return {"code": 0, "data": out}


@app.get("/api/v1/health")
async def health():
    return {"code": 0, "data": {"status": "ok", "ts": now_iso(), "version": "0.1.0"}}


@app.get("/api/v1/accounts")
async def list_accounts():
    return {"code": 0, "data": ACCOUNTS}


@app.post("/api/v1/accounts/{acc_id}/{action}")
async def account_action(acc_id: str, action: str):
    acc = next((a for a in ACCOUNTS if a["id"] == acc_id), None)
    if not acc:
        raise HTTPException(404, "account not found")
    if action == "pause":
        acc["status"] = "paused"
    elif action == "resume":
        acc["status"] = "online"
    else:
        raise HTTPException(400, "unknown action")
    await hub.broadcast("account", {"id": acc_id, "status": acc["status"]})
    return {"code": 0, "data": acc}


@app.get("/api/v1/groups")
async def list_groups():
    return {"code": 0, "data": GROUPS}


class GroupPatch(BaseModel):
    keywords: list[str] | None = None
    trigger: str | None = None
    rate: str | None = None
    status: str | None = None
    aiTag: bool | None = None
    policy: str | None = None
    quickReplies: list[dict] | None = None
    replyStyle: str | None = None


class GroupCreate(BaseModel):
    title: str
    account: str = "胡了"
    trigger: str = "仅 @"
    keywords: list[str] = []
    policy: str = "Zoho KB · 白名单"
    rate: str = "6/分"
    status: str = "online"
    aiTag: bool = True
    quickReplies: list[dict] = []


@app.post("/api/v1/groups")
async def create_group(body: GroupCreate):
    g = {
        "id": f"g_{uuid.uuid4().hex[:6]}",
        "convKey": f"new_{uuid.uuid4().hex[:4]}",
        **body.model_dump(),
    }
    GROUPS.append(g)
    _save_groups()
    await hub.broadcast("group", g)
    return {"code": 0, "data": g}


@app.patch("/api/v1/groups/{gid}")
async def patch_group(gid: str, body: GroupPatch):
    g = next((x for x in GROUPS if x["id"] == gid), None)
    if not g:
        raise HTTPException(404, "group not found")
    for k, v in body.model_dump(exclude_none=True).items():
        g[k] = v
    _save_groups()
    await hub.broadcast("group", g)
    return {"code": 0, "data": g}


@app.delete("/api/v1/groups/{gid}")
async def delete_group(gid: str):
    g = next((x for x in GROUPS if x["id"] == gid), None)
    if not g:
        raise HTTPException(404, "group not found")
    GROUPS.remove(g)
    _save_groups()
    await hub.broadcast("group", {"id": gid, "deleted": True})
    return {"code": 0, "data": {"id": gid}}


@app.get("/api/v1/devices")
async def list_devices():
    return {"code": 0, "data": DEVICES}


@app.post("/api/v1/devices/{did}/{action}")
async def device_action(did: str, action: str):
    d = next((x for x in DEVICES if x["id"] == did), None)
    if not d:
        raise HTTPException(404, "device not found")
    # 重启/OTA 必须由 ESP32 实机执行，后端不伪造结果
    raise HTTPException(409, f"{action} 需通过 agent-pc/ESP32 实机执行")


@app.get("/api/v1/alerts")
async def list_alerts(acked: bool | None = None):
    data = [a for a in ALERTS if acked is None or a["acked"] == acked]
    return {"code": 0, "data": data}


@app.post("/api/v1/alerts/{aid}/ack")
async def ack_alert(aid: int):
    a = next((x for x in ALERTS if x["id"] == aid), None)
    if not a:
        raise HTTPException(404, "alert not found")
    a["acked"] = True
    return {"code": 0, "data": a}


# ----------------------------------------------------------------------------
# 流程与运行
# ----------------------------------------------------------------------------

WORKFLOW = {
    "id": "wf_at_reply",
    "name": "@触发-知识库自动回复",
    "version": 7,
    "status": "published",
    "nodes": [{"id": i, "kind": k, "name": n, "summary": s} for i, k, n, s in WF_NODES],
    "edges": [
        {"from": "n1", "to": "n2"}, {"from": "n2", "to": "n3"}, {"from": "n3", "to": "n4"},
        {"from": "n4", "to": "n5", "label": "true"}, {"from": "n4", "to": "n12", "label": "false"},
        {"from": "n5", "to": "n6"}, {"from": "n6", "to": "n7"}, {"from": "n7", "to": "n8"},
        {"from": "n8", "to": "n9"}, {"from": "n9", "to": "n10"}, {"from": "n10", "to": "n11"},
    ],
}


@app.get("/api/v1/workflows")
async def list_workflows():
    return {"code": 0, "data": [WORKFLOW]}


@app.get("/api/v1/workflows/{wid}")
async def get_workflow(wid: str):
    if wid != WORKFLOW["id"]:
        raise HTTPException(404, "workflow not found")
    return {"code": 0, "data": WORKFLOW}


class WorkflowDraft(BaseModel):
    dsl: dict[str, Any]


@app.put("/api/v1/workflows/{wid}/draft")
async def save_draft(wid: str, body: WorkflowDraft):
    WORKFLOW["draft"] = body.dsl
    return {"code": 0, "data": {"saved": True}}


@app.post("/api/v1/workflows/{wid}/publish")
async def publish(wid: str):
    WORKFLOW["version"] += 1
    WORKFLOW["status"] = "published"
    return {"code": 0, "data": {"version": WORKFLOW["version"]}}


@app.post("/api/v1/runs")
async def start_run():
    """真实运行只能由 agent-pc 触发；控制台不允许凭空模拟一次「成功运行」。"""
    raise HTTPException(
        409,
        "没有可用的真实执行通道：请用 agent-pc run --once 触发一次真实链路（日志会实时回传）",
    )


@app.get("/api/v1/runs/{run_id}")
async def get_run(run_id: str):
    if run_id not in RUNS:
        raise HTTPException(404, "run not found")
    return {"code": 0, "data": RUNS[run_id]}


# ----------------------------------------------------------------------------
# 日志 / 指标
# ----------------------------------------------------------------------------

@app.get("/api/v1/logs")
async def list_logs(limit: int = 200, device: str = "", level: str = ""):
    items = list(LOGS)
    if device:
        items = [x for x in items if x.get("device") == device or x.get("account") == device]
    if level:
        items = [x for x in items if x.get("level") == level]
    items = items[-limit:]
    items.reverse()
    return {"code": 0, "data": items, "next": None, "limit": limit}


@app.get("/api/v1/logs/stats")
async def log_stats():
    items = list(LOGS)
    by_level: dict[str, int] = {}
    by_device: dict[str, int] = {}
    for x in items:
        by_level[x.get("level", "INFO")] = by_level.get(x.get("level", "INFO"), 0) + 1
        d = x.get("device") or x.get("account") or "unknown"
        by_device[d] = by_device.get(d, 0) + 1
    recent = [x for x in items if x.get("level") in ("ERROR", "CRITICAL")][-20:]
    return {
        "code": 0,
        "data": {"total": len(items), "byLevel": by_level, "byDevice": by_device, "recentErrors": recent},
    }


@app.get("/api/v1/metrics/overview")
async def metrics():
    """指标全部从真实日志聚合；没有真实事件时就是 0，不造假数据。"""
    answered = sum(1 for l in LOGS if "发送成功" in str(l.get("msg", "")))
    triggers = sum(1 for l in LOGS if l.get("node") == "触发")
    handoff = sum(1 for l in LOGS if str(l.get("msg", "")).startswith("handoff"))
    errors = sum(1 for l in LOGS if l.get("level") in ("ERROR", "CRITICAL"))
    ai_rate = round(answered / triggers * 100, 1) if triggers else 0.0
    hours = [f"{i:02d}:00" for i in range(24)]
    return {
        "code": 0,
        "data": {
            "online": sum(1 for a in ACCOUNTS if a["status"] == "online"),
            "total": len(ACCOUNTS),
            "replies": answered,
            "aiRate": ai_rate,
            "human": handoff,
            "p95": 0,
            "errors": errors,
            "triggers": triggers,
            "traffic24h": {
                "hours": hours,
                "received": [0] * 24,
                "replied": [0] * 24,
                "p95": [0] * 24,
            },
        },
    }


# ----------------------------------------------------------------------------
# Agent 事件（agent-pc → orchestrator，用于控制台实时日志）
# ----------------------------------------------------------------------------

@app.post("/api/v1/agent/heartbeat")
async def agent_heartbeat(body: dict):
    """agent-pc 存活上报：只有真实进程在跑，账号才显示在线。"""
    account = body.get("account") or "胡了"
    online = bool(body.get("online", True))
    for a in ACCOUNTS:
        if a["name"] == account or a["wxNick"] == account:
            a["status"] = "online" if online else "offline"
            a["lastSeen"] = now_iso()
            a["dryRun"] = bool(body.get("dryRun", True))
            a["adapter"] = body.get("adapter") or a.get("adapter") or "pc"
            a["esp32"] = bool(body.get("esp32", a.get("esp32", False)))
            if "ble" in body:
                a["ble"] = body.get("ble")
    for d in DEVICES:
        if d.get("account") == account and "device" in body:
            d["online"] = bool(body.get("device"))
            d["fw"] = body.get("fw") or d.get("fw")
            d["rtt"] = int(body.get("rtt") or 0)
            d["cpu"] = int(body.get("cpu") or 0)
    await hub.broadcast("account", {"name": account, "status": "online" if online else "offline"})
    return {"code": 0, "data": {"account": account, "online": online}}


class AgentEvent(BaseModel):
    level: str = "INFO"
    node: str = "执行"
    msg: str = ""
    account: str | None = None
    device: str | None = None
    traceId: str | None = None
    group: str | None = None
    tier: str | None = None
    citations: int | None = None


@app.post("/api/v1/agent/event")
async def agent_event(body: AgentEvent):
    log = make_log(body.level.upper(), body.node, body.msg, body.account or "胡了", body.device or "")
    if body.traceId:
        log["traceId"] = body.traceId
    if body.group:
        log["group"] = body.group
    if body.tier:
        log["tier"] = body.tier
    if body.citations is not None:
        log["citations"] = body.citations
    await hub.broadcast("log", log)
    return {"code": 0, "data": {"id": log["id"]}}


class KeyboardSend(BaseModel):
    text: str = ""
    type: str = "insert"
    count: int = 1


@app.websocket("/ws/ios/frame")
async def ios_frame_ws(ws: WebSocket):
    global IOS_FRAME_CONNECTED
    await ws.accept()
    if ws.query_params.get("token", "") != IOS_TOKEN:
        await ws.close(code=1008)
        return
    device = ws.query_params.get("device", "iphone")
    slot = _ios_slot(device)
    peer = ""
    try:
        peer = str(ws.client.host or "") if ws.client else ""
    except Exception:  # noqa: BLE001
        peer = ""
    # iPhone USB 个人热点网段：172.20.10.x；走 USB 时可以给更高画质
    slot["transport"] = "usb" if peer.startswith("172.20.10.") else "lan"
    slot.setdefault("conns", set()).add(ws)
    slot["frameConnected"] = True
    slot["ws"] = ws
    slot["source"] = "ios"
    slot["transitBase"] = None  # 新连接重新估计手机/PC 时钟基线
    slot["adaptSeq"] = None
    slot["videoConfig"] = ""
    slot["videoAt"] = 0.0
    if not slot.get("receivedAt"):
        slot["adaptLevel"] = 1  # 首次先保守一档，稳定后再升
    IOS_FRAME_CONNECTED = True
    pulse_task = asyncio.create_task(_legacy_ack_pulse(slot, ws))
    try:
        try:
            eff = _effective_config(slot)
            slot["effective"] = eff
            if eff.get("codec") == "h264" and not slot.get("h264Unsupported"):
                slot["codecProbe"] = {"codec": "h264", "at": time.time()}
            lock = slot.setdefault("sendLock", asyncio.Lock())
            async with lock:
                await ws.send_text(json.dumps({"type": "config", **eff}, ensure_ascii=False))
        except Exception:  # noqa: BLE001
            pass
        while True:
            packet = await ws.receive()
            if packet.get("type") == "websocket.disconnect":
                break
            jpeg = b""
            meta: dict[str, Any] = {}
            raw_bytes = packet.get("bytes")
            if raw_bytes:
                # H.264: WXH1 + seq(u32) + ts(u64) + w(u32) + h(u32) + flags(u32) + AVCC
                if len(raw_bytes) > 28 and raw_bytes[:4] == b"WXH1":
                    vseq, vts, vw, vh, vflags = struct.unpack_from("<IQIII", raw_bytes, 4)
                    key = bool(vflags & 1)
                    prev_ack = slot.get("ackSentAt")
                    if prev_ack:
                        slot["ackRttMs"] = round((time.time() - float(prev_ack)) * 1000)
                    await _ack_frame(ws, vseq, slot)
                    caps = dict(slot.get("caps") or {})
                    caps["h264"] = True
                    slot["caps"] = caps
                    slot["h264Unsupported"] = False
                    slot["videoSendTs"] = vts
                    slot["video"] = raw_bytes
                    slot["videoMeta"] = {
                        "seq": vseq, "ts": vts, "width": vw, "height": vh, "key": key, "codec": "h264"
                    }
                    slot["videoAt"] = time.time()
                    slot["codecProbe"] = {}
                    _push_preview(slot, raw_bytes, "video", key=key)
                    try:
                        _decoder_for(device).feed(raw_bytes[28:], key=key)
                    except Exception as exc:  # noqa: BLE001
                        slot["h264Error"] = str(exc)[:200]
                    continue
                # JPEG: WXF1 + seq(u32) + ts(u64) + w(u32) + h(u32) + JPEG
                if len(raw_bytes) > 24 and raw_bytes[:4] == b"WXF1":
                    seq, ts, w, h = struct.unpack_from("<IQII", raw_bytes, 4)
                    meta = {"seq": seq, "ts": ts, "width": w, "height": h}
                    jpeg = raw_bytes[24:]
                    prev_ack = slot.get("ackSentAt")
                    if prev_ack:
                        slot["ackRttMs"] = round((time.time() - float(prev_ack)) * 1000)
                    await _ack_frame(ws, seq, slot)
            elif packet.get("text"):
                try:
                    msg = json.loads(packet["text"])
                except json.JSONDecodeError:
                    continue
                if msg.get("type") == "hello":
                    # 新版扩展优先：同一台手机若还有旧的推流连接，直接关掉
                    for other in [w for w in list(slot.get("conns") or ()) if w is not ws]:
                        try:
                            await other.close(code=4002, reason="replaced by new app version")
                        except Exception:  # noqa: BLE001
                            pass
                        slot.setdefault("conns", set()).discard(other)
                    slot["ws"] = ws
                    make_log(
                        "INFO", "画面",
                        f"[{device}] 新扩展已接管推流：v{msg.get('version') or '?'}",
                        device=device,
                    )
                    slot["caps"] = {
                        "h264": bool(msg.get("h264", True)),
                        "version": str(msg.get("version") or ""),
                    }
                    slot["h264Unsupported"] = False if msg.get("h264") else True
                    slot["codecProbe"] = {}
                    eff = _effective_config(slot)
                    if eff != slot.get("effective"):
                        await _push_frame_config(device, slot, eff)
                    continue
                if msg.get("type") == "video-config":
                    slot["videoConfig"] = packet["text"]
                    desc = str(msg.get("description") or "")
                    if desc:
                        try:
                            ok = _decoder_for(device).configure(
                                desc, int(msg.get("width") or 0), int(msg.get("height") or 0)
                            )
                            if not ok:
                                slot["h264Error"] = "解码器不可用，已请求 JPEG 兜底"
                                await ws.send_text(json.dumps({"type": "config", "codec": "jpeg"}))
                        except Exception as exc:  # noqa: BLE001
                            slot["h264Error"] = str(exc)[:200]
                            try:
                                await ws.send_text(json.dumps({"type": "config", "codec": "jpeg"}))
                            except Exception:  # noqa: BLE001
                                pass
                    _push_preview(slot, packet["text"], "config")
                    continue
                if msg.get("type") != "frame":
                    continue
                try:
                    jpeg = base64.b64decode(msg.get("jpeg", ""))
                except (ValueError, TypeError):
                    continue
                meta = {
                    key: msg.get(key)
                    for key in ("seq", "ts", "width", "height", "cropX", "cropY", "cropW", "cropH", "note")
                }
            if not jpeg:
                continue
            IOS_LATEST.clear()
            IOS_LATEST.update(
                {"device": device, "jpeg": jpeg, "meta": meta, "receivedAt": time.time()}
            )
            slot["jpeg"] = jpeg
            slot["meta"] = meta
            slot["receivedAt"] = time.time()
            _push_preview(slot, jpeg, "jpeg")
            # 控制台状态事件最多 2 次/秒，避免每帧都给浏览器制造无谓负担
            if slot["receivedAt"] - float(slot.get("lastIosEvent") or 0) >= 0.5:
                slot["lastIosEvent"] = slot["receivedAt"]
                await hub.broadcast(
                    "ios",
                    {"device": device, **meta, "bytes": len(jpeg), "receivedAt": slot["receivedAt"]},
                )
    except WebSocketDisconnect:
        pass
    finally:
        pulse_task.cancel()
        slot.setdefault("conns", set()).discard(ws)
        if slot.get("ws") is ws:
            slot["ws"] = next(iter(slot.get("conns") or ()), None)
        slot["frameConnected"] = bool(slot.get("conns"))
        IOS_FRAME_CONNECTED = any(s.get("frameConnected") for s in IOS_DEVICES.values())


@app.websocket("/ws/ios/preview")
async def ios_preview_ws(ws: WebSocket):
    """控制台预览：只推最新帧（WXP2 带手机拍摄时间），慢客户端不会拖住收帧。"""
    await ws.accept()
    device = ws.query_params.get("device", "iphone12")
    slot = _ios_slot(device)
    q: asyncio.Queue = asyncio.Queue(maxsize=16)
    slot.setdefault("subs", set()).add(q)

    try:
        if slot.get("videoConfig"):
            await ws.send_text(slot["videoConfig"])
        if slot.get("jpeg"):
            await ws.send_bytes(_pack_preview(slot["jpeg"], (slot.get("meta") or {}).get("ts")))
        while True:
            item = await q.get()
            if isinstance(item, str):
                await ws.send_text(item)
            else:
                await ws.send_bytes(bytes(item))
    except (WebSocketDisconnect, RuntimeError):
        pass
    except Exception:  # noqa: BLE001
        pass
    finally:
        slot.setdefault("subs", set()).discard(q)


class FrameConfig(BaseModel):
    fps: int | None = None
    maxWidth: int | None = None
    jpegQuality: float | None = None
    codec: str | None = None
    bitrate: int | None = None


@app.get("/api/v1/ios/{device}/config")
async def ios_config_get(device: str):
    return _ios_config(device)


@app.post("/api/v1/ios/{device}/config")
async def ios_config_set(device: str, body: FrameConfig):
    slot = _ios_slot(device)
    cfg = dict(slot.get("config") or {})
    for key, val in body.model_dump(exclude_none=True).items():
        if key == "fps":
            cfg["fps"] = max(1, min(int(val), 60))
        elif key == "maxWidth":
            cfg["maxWidth"] = max(320, min(int(val), 720))
        elif key == "jpegQuality":
            cfg["jpegQuality"] = max(0.2, min(float(val), 0.9))
        elif key == "codec":
            v = str(val).lower()
            cfg["codec"] = v if v in ("auto", "jpeg", "h264") else "auto"
            if cfg["codec"] == "h264":
                slot["h264Unsupported"] = False
                slot["codecProbe"] = {"codec": "h264", "at": time.time()}
            else:
                slot["codecProbe"] = {}
        elif key == "bitrate":
            iv = int(val)
            cfg["bitrate"] = 0 if iv <= 0 else max(800_000, min(iv, 12_000_000))
    slot["config"] = cfg
    # 用户刚改了目标：先按用户目标跑，稳定后再由自动码率调
    slot["adaptLevel"] = 0
    slot["adaptHigh"] = slot["adaptLow"] = 0
    eff = _effective_config(slot)
    await _push_frame_config(device, slot, eff, f"{device} 参数已应用")
    return {"code": 0, "data": {**cfg, "applied": eff, "adaptive": slot.get("adaptive") or {}}}


class HdmiStartBody(BaseModel):
    source: str = ""
    device: str = ""
    fps: float = 0
    quality: int = 0
    max_side: int = 0


# Mirrorfox（USB 投屏）窗口采集：不依赖局域网/WiFi
WINDOW = None


class WindowStartBody(BaseModel):
    title: str = "Mirrorfox"
    device: str = ""
    fps: float = 60
    quality: int = 90
    max_side: int = 1600


def _window_start(body: WindowStartBody) -> dict:
    global WINDOW
    if WINDOW is not None and WINDOW.running:
        return {"code": 0, "data": WINDOW.status()}
    if HDMI is not None and HDMI.running:
        try:
            HDMI.stop()
        except Exception:  # noqa: BLE001
            pass
    from .window_capture import WindowCapture

    device = body.device or HDMI_DEVICE
    cap = WindowCapture(
        title=body.title or "Mirrorfox",
        device=device,
        fps=body.fps or 60,
        quality=body.quality or 90,
        max_side=body.max_side or 1600,
        on_frame=_hdmi_on_frame,
    )
    ok = cap.start()
    if ok:
        WINDOW = cap
        make_log("INFO", "画面", f"[{device}] 已接管 USB 投屏窗口「{cap.title}」{int(cap.fps)}fps", device=device)
    return {"code": 0 if ok else 1, "data": cap.status()}


@app.post("/api/v1/window/start")
def window_start(body: WindowStartBody):
    return _window_start(body)


@app.post("/api/v1/window/stop")
def window_stop():
    global WINDOW
    if WINDOW is not None:
        WINDOW.stop()
        WINDOW = None
    return {"code": 0, "data": {"running": False}}


@app.get("/api/v1/window/status")
def window_status():
    if WINDOW is None:
        return {"code": 0, "data": {"running": False, "title": "Mirrorfox"}}
    return {"code": 0, "data": WINDOW.status()}


@app.get("/api/v1/hdmi/status")
def hdmi_status():
    data = HDMI.status() if HDMI is not None else {
        "running": False,
        "source": None,
        "device": HDMI_DEVICE,
        "seq": 0,
        "error": "未启动",
    }
    return {"code": 0, "data": data}


@app.post("/api/v1/hdmi/start")
def hdmi_start(body: HdmiStartBody):
    global HDMI
    from .hdmi_capture import HdmiCapture

    if HDMI is not None and HDMI.running:
        return {"code": 0, "data": HDMI.status()}
    source = body.source or os.environ.get("WXAI_HDMI_SOURCE", "auto")
    cap = HdmiCapture(
        source=int(source) if str(source).isdigit() else source,
        device=body.device or HDMI_DEVICE,
        fps=body.fps or float(os.environ.get("WXAI_HDMI_FPS", "30")),
        quality=body.quality or int(os.environ.get("WXAI_HDMI_QUALITY", "88")),
        max_side=body.max_side or int(os.environ.get("WXAI_HDMI_MAX_SIDE", "1600")),
        on_frame=_hdmi_on_frame,
    )
    ok = cap.start()
    if ok:
        HDMI = cap
    return {"code": 0 if ok else 1, "data": cap.status()}


@app.post("/api/v1/hdmi/stop")
def hdmi_stop():
    global HDMI, IOS_FRAME_CONNECTED
    if HDMI is not None:
        HDMI.stop()
        HDMI = None
    IOS_FRAME_CONNECTED = False
    return {"code": 0, "data": {"running": False}}


@app.post("/api/v1/hdmi/scan")
def hdmi_scan():
    try:
        import cv2

        from .hdmi_capture import _open_capture
    except Exception as exc:  # noqa: BLE001
        return {"code": 1, "error": f"缺少 opencv：{exc}"}
    found = []
    for idx in range(6):
        cap, frame = _open_capture(cv2, idx)
        if cap is not None and frame is not None:
            found.append({"index": idx, "width": int(frame.shape[1]), "height": int(frame.shape[0])})
        if cap is not None:
            cap.release()
    return {"code": 0, "data": found}


@app.get("/api/v1/ios/status")
async def ios_status():
    meta = IOS_LATEST.get("meta") or {}
    age = time.time() - IOS_LATEST["receivedAt"] if IOS_LATEST else None
    dec = H264_DECODERS.get(str(IOS_LATEST.get("device") or ""))
    return {
        "code": 0,
        "data": {
            "frameConnected": IOS_FRAME_CONNECTED,
            "keyboardClients": len(IOS_KEYBOARD),
            "device": IOS_LATEST.get("device"),
            "src": meta.get("src"),
            "seq": meta.get("seq"),
            "width": meta.get("width"),
            "height": meta.get("height"),
            "bytes": len(IOS_LATEST.get("jpeg") or b""),
            "age": round(age, 2) if age is not None else None,
            "receivedAt": IOS_LATEST.get("receivedAt"),
            "decode": dec.status() if dec else None,
        },
    }


@app.get("/api/v1/ios/frame.jpg")
async def ios_frame_jpg():
    jpeg = IOS_LATEST.get("jpeg")
    if not jpeg:
        raise HTTPException(404, "no frame")
    return Response(
        content=jpeg,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/v1/ios/keyboard")
async def ios_keyboard_send(body: KeyboardSend):
    if body.type == "send":
        payload = json.dumps({"type": "send"}, ensure_ascii=False)
        times = 1
    elif body.type == "delete":
        payload = json.dumps({"type": "delete"}, ensure_ascii=False)
        times = max(1, min(int(body.count or 1), 400))
    else:
        payload = json.dumps({"type": "insert", "text": body.text}, ensure_ascii=False)
        times = 1
    sent = 0
    dead = []
    for ws in list(IOS_KEYBOARD):
        try:
            for _ in range(times):
                await ws.send_text(payload)
            sent += 1
        except Exception:  # noqa: BLE001
            dead.append(ws)
    for ws in dead:
        IOS_KEYBOARD.discard(ws)
    return {"code": 0, "data": {"sent": sent}}


@app.websocket("/ws/ios/keyboard")
async def ios_keyboard_ws(ws: WebSocket):
    await ws.accept()
    if ws.query_params.get("token", "") != IOS_TOKEN:
        await ws.close(code=1008)
        return
    device = ws.query_params.get("device", "iphone")
    slot = _ios_slot(device)
    slot["keyboards"].add(ws)
    IOS_KEYBOARD.add(ws)
    try:
        await ws.send_text(json.dumps({"type": "hello"}, ensure_ascii=False))
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        slot["keyboards"].discard(ws)
        IOS_KEYBOARD.discard(ws)


# ----------------------------------------------------------------------------
# 多 iPhone 设备（按 device 名分槽）
# ----------------------------------------------------------------------------

def _slot_summary(device: str, slot: dict[str, Any]) -> dict[str, Any]:
    meta = slot.get("meta") or {}
    now = time.time()
    age = round(now - slot["receivedAt"], 2) if slot.get("receivedAt") else None
    adaptive = slot.get("adaptive") or {}
    return {
        "id": device,
        "frameConnected": bool(slot.get("frameConnected")),
        "keyboardClients": len(slot.get("keyboards") or []),
        "src": meta.get("src"),
        "seq": meta.get("seq"),
        "width": meta.get("width"),
        "height": meta.get("height"),
        "age": age,
        "ts": meta.get("ts"),
        "receivedAt": slot.get("receivedAt") or None,
        "jpegBytes": len(slot.get("jpeg") or b""),
        "subs": len(slot.get("subs") or ()),
        "lastSeen": slot.get("receivedAt") or None,
        "decode": (H264_DECODERS.get(device).status() if H264_DECODERS.get(device) else None),
        "latencyMs": adaptive.get("transitMs"),
        "queueDelayMs": adaptive.get("queueDelayMs"),
        "adaptive": adaptive,
        "applied": slot.get("effective") or {},
        "h264Unsupported": bool(slot.get("h264Unsupported")),
        "extVersion": (slot.get("caps") or {}).get("version") or "",
        "capsH264": bool((slot.get("caps") or {}).get("h264")),
        "videoAgeMs": round((now - float(slot.get("videoAt") or 0)) * 1000) if slot.get("videoAt") else None,
        "videoSeq": (slot.get("videoMeta") or {}).get("seq"),
        "videoKB": round(len(slot.get("video") or b"") / 1024, 1),
        "ackRttMs": slot.get("ackRttMs"),
        "transport": slot.get("transport") or "lan",
    }


@app.get("/api/v1/ios/devices")
async def ios_devices_list():
    return {"code": 0, "data": [_slot_summary(d, s) for d, s in IOS_DEVICES.items()]}


@app.get("/api/v1/ios/{device}/status")
async def ios_device_status(device: str):
    slot = IOS_DEVICES.get(device)
    if not slot:
        return {"code": 0, "data": {"id": device, "frameConnected": False, "keyboardClients": 0, "age": None}}
    return {"code": 0, "data": _slot_summary(device, slot)}


@app.get("/api/v1/ios/{device}/frame.jpg")
async def ios_device_frame(device: str):
    slot = IOS_DEVICES.get(device)
    jpeg = slot.get("jpeg") if slot else None
    if not jpeg:
        raise HTTPException(404, "no frame")
    return Response(content=jpeg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.get("/api/v1/ios/{device}/stream.mjpg")
async def ios_device_stream(device: str):
    """MJPEG 连续推流：一次请求持续出帧，控制台不再轮询图片，延迟更低、不闪。"""

    async def gen():
        last_seq = None
        try:
            while True:
                slot = IOS_DEVICES.get(device)
                jpeg = slot.get("jpeg") if slot else None
                if not jpeg:
                    await asyncio.sleep(0.3)
                    continue
                seq = (slot.get("meta") or {}).get("seq")
                if seq != last_seq:
                    last_seq = seq
                    yield (
                        b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                        + str(len(jpeg)).encode()
                        + b"\r\n\r\n"
                        + jpeg
                        + b"\r\n"
                    )
                    await asyncio.sleep(0.03)
                else:
                    # 空闲时保留最后一帧（保活），避免浏览器清空画面
                    yield (
                        b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                        + str(len(jpeg)).encode()
                        + b"\r\n\r\n"
                        + jpeg
                        + b"\r\n"
                    )
                    await asyncio.sleep(0.8)
        except asyncio.CancelledError:
            return

    return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=frame")


@app.post("/api/v1/ios/{device}/keyboard")
async def ios_device_keyboard(device: str, body: KeyboardSend):
    slot = IOS_DEVICES.get(device)
    targets = list(slot["keyboards"]) if slot else []
    if body.type == "send":
        payload = json.dumps({"type": "send"}, ensure_ascii=False)
    else:
        payload = json.dumps({"type": "insert", "text": body.text}, ensure_ascii=False)
    sent = 0
    dead = []
    for ws in targets:
        try:
            await ws.send_text(payload)
            sent += 1
        except Exception:  # noqa: BLE001
            dead.append(ws)
    if slot:
        for ws in dead:
            slot["keyboards"].discard(ws)
    return {"code": 0, "data": {"sent": sent}}


@app.post("/api/v1/ios/{device}/autofit")
async def ios_device_autofit(device: str):
    slot = IOS_DEVICES.get(device)
    result = insp.autofit_from_frame(slot.get("jpeg") if slot else None)
    if result.get("profile"):
        _write_profile(result["profile"])
    insp.save_features(result["features"])
    make_log("INFO", "校准", f"[{device}] 自动适配完成", device=device)
    return {"code": 0, "data": result}


def _is_local(request: Request) -> None:
    host = request.client.host if request.client else ""
    if host not in ("127.0.0.1", "::1"):
        raise HTTPException(403, "localhost only")


def _port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.3) -> bool:
    # Vite 等开发服务器可能只监听 ::1（IPv6），所以两个 loopback 都试一下。
    for candidate in (host, "::1"):
        try:
            with socket.create_connection((candidate, port), timeout=timeout):
                return True
        except OSError:
            continue
    return False


def _pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        out = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
            capture_output=True,
            text=True,
            timeout=3,
        )
        return str(pid) in (out.stdout or "")
    except Exception:  # noqa: BLE001
        return False


def _spawn(name: str, args: list[str], cwd: Path, log: Path) -> int:
    if _pid_alive(CONTROL_PIDS.get(name)):
        return CONTROL_PIDS[name]
    flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "ab", buffering=0) as fh:
        proc = subprocess.Popen(
            args,
            cwd=str(cwd),
            stdout=fh,
            stderr=subprocess.STDOUT,
            creationflags=flags,
        )
    CONTROL_PIDS[name] = proc.pid
    return proc.pid


def _stop(name: str) -> bool:
    pid = CONTROL_PIDS.pop(name, None)
    if not pid:
        return False
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
    return True


def _seen_age(value: str | None) -> float | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
        return max(0.0, (datetime.now(timezone.utc) - dt.astimezone(timezone.utc)).total_seconds())
    except ValueError:
        return None


class ControlStart(BaseModel):
    device: str = "ios_app"


@app.get("/api/v1/control/status")
async def control_status(request: Request):
    acc = ACCOUNTS[0]
    age = _seen_age(acc.get("lastSeen"))
    meta = IOS_LATEST.get("meta") or {}
    return {
        "code": 0,
        "data": {
            "services": {
                "orchestrator": True,
                "kb": _port_open(8100),
                "stream": _port_open(1935),
                "console": _port_open(5173),
            },
            "agent": {
                "online": age is not None and age < 90,
                "age": round(age, 1) if age is not None else None,
                "device": acc.get("adapter") or "pc",
                "dryRun": acc.get("dryRun", True),
                "pid": CONTROL_PIDS.get("ios_agent"),
            },
            "ios": {
                "frameConnected": IOS_FRAME_CONNECTED,
                "keyboardClients": len(IOS_KEYBOARD),
                "seq": meta.get("seq"),
                "width": meta.get("width"),
                "height": meta.get("height"),
                "age": round(time.time() - IOS_LATEST["receivedAt"], 2) if IOS_LATEST else None,
            },
            "esp32": {
                **ESP32_STATE,
                "connected": bool(acc.get("esp32")) or bool(ESP32_STATE.get("connected")),
                "ble": acc.get("ble") if acc.get("ble") is not None else ESP32_STATE.get("ble"),
            },
            "pids": dict(CONTROL_PIDS),
        },
    }


@app.post("/api/v1/control/ios/start")
async def control_ios_start(request: Request, body: ControlStart | None = None):
    _is_local(request)
    device = (body.device if body else "ios_app") or "ios_app"
    args = [
        sys.executable,
        "-m",
        "agent.main",
        "--config",
        "config.json",
        "run",
        "--device",
        device,
    ]
    pid = _spawn("ios_agent", args, AGENT_DIR, RUNTIME / "ios-agent.log")
    return {"code": 0, "data": {"pid": pid, "device": device}}


@app.post("/api/v1/control/ios/stop")
async def control_ios_stop(request: Request):
    _is_local(request)
    return {"code": 0, "data": {"stopped": _stop("ios_agent")}}


@app.post("/api/v1/control/stream/start")
async def control_stream_start(request: Request):
    _is_local(request)
    if _port_open(1935):
        return {"code": 0, "data": {"already": True}}
    exe = ROOT / "tools" / "mediamtx" / "mediamtx.exe"
    if not exe.exists():
        raise HTTPException(404, "MediaMTX not installed")
    pid = _spawn("stream", [str(exe)], exe.parent, RUNTIME / "mediamtx.log")
    return {"code": 0, "data": {"pid": pid}}


@app.post("/api/v1/control/stream/stop")
async def control_stream_stop(request: Request):
    _is_local(request)
    return {"code": 0, "data": {"stopped": _stop("stream")}}


@app.get("/api/v1/ios/profile")
async def ios_profile_get():
    if not IOS_PROFILE.exists():
        return {"code": 0, "data": {}}
    return {"code": 0, "data": json.loads(IOS_PROFILE.read_text("utf-8"))}


@app.put("/api/v1/ios/profile")
async def ios_profile_put(request: Request):
    data = await request.json()
    for key in ("title", "chat", "input"):
        rect = data.get(key) or {}
        for k in ("x", "y", "w", "h"):
            v = float(rect.get(k, -1))
            if v < 0 or v > 1:
                raise HTTPException(400, f"{key}.{k} must be 0..1")
    IOS_PROFILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = IOS_PROFILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
    tmp.replace(IOS_PROFILE)
    return {"code": 0, "data": data}


# ----------------------------------------------------------------------------
# iPhone 特征坐标（校准用，LAN 可访问，App 直接用）
# ----------------------------------------------------------------------------

def _write_profile(data: dict) -> dict:
    IOS_PROFILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = IOS_PROFILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
    tmp.replace(IOS_PROFILE)
    return data


@app.get("/api/v1/ios/features")
async def ios_features_get():
    return {"code": 0, "data": insp.load_features()}


@app.put("/api/v1/ios/features")
async def ios_features_put(request: Request):
    data = await request.json()
    return {"code": 0, "data": insp.save_features(data)}


@app.post("/api/v1/ios/autofit")
async def ios_autofit():
    """基于当前 iPhone 帧给出 ROI/特征坐标初值（ESP32 辅助适配）。"""
    result = insp.autofit_from_frame(IOS_LATEST.get("jpeg"))
    if result.get("profile"):
        _write_profile(result["profile"])
    insp.save_features(result["features"])
    make_log("INFO", "校准", "自动适配完成，已写入 ROI 与特征坐标初值")
    return {"code": 0, "data": result}


# ----------------------------------------------------------------------------
# 巡检队列（白名单里所有群都是巡检目标）
# ----------------------------------------------------------------------------

class EnqueueBody(BaseModel):
    groupId: str = ""
    groupTitle: str = ""
    sender: str = ""
    text: str = ""
    matched: str = ""
    priority: int = 0
    dedupeKey: str = ""
    seenAt: float = 0.0


@app.post("/api/v1/inspect/enqueue")
async def inspect_enqueue(body: EnqueueBody):
    item = insp.enqueue(
        group_id=body.groupId or body.groupTitle,
        group_title=body.groupTitle,
        sender=body.sender,
        text=body.text,
        matched=body.matched,
        priority=body.priority,
        dedupe_key=body.dedupeKey,
        seen_at=body.seenAt,
    )
    await hub.broadcast("inspect", {"event": "enqueue", "item": item})
    return {"code": 0, "data": item}


@app.get("/api/v1/inspect/queue")
async def inspect_queue(limit: int = 200):
    items = insp.queue_list()
    return {"code": 0, "data": items[-limit:], "summary": insp.queue_summary()}


class StatusBody(BaseModel):
    status: str
    error: str = ""
    reply: str = ""


@app.post("/api/v1/inspect/queue/{qid}/status")
async def inspect_set_status(qid: str, body: StatusBody):
    try:
        item = insp.set_status(qid, body.status, error=body.error, reply=body.reply)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not item:
        raise HTTPException(404, "queue item not found")
    await hub.broadcast("inspect", {"event": "status", "item": item})
    return {"code": 0, "data": item}


class StepBody(BaseModel):
    name: str
    note: str = ""
    waitMs: int = 0


@app.post("/api/v1/inspect/queue/{qid}/step")
async def inspect_step(qid: str, body: StepBody):
    item = insp.add_step(qid, body.name, body.note, body.waitMs)
    if not item:
        raise HTTPException(404, "queue item not found")
    await hub.broadcast("inspect", {"event": "step", "item": item})
    return {"code": 0, "data": item}


@app.delete("/api/v1/inspect/queue")
async def inspect_clear(all: bool = False):
    removed = insp.clear_all() if all else insp.clear_finished()
    return {"code": 0, "data": {"removed": removed}}


@app.get("/api/v1/inspect/summary")
async def inspect_summary():
    return {"code": 0, "data": insp.queue_summary()}


@app.get("/api/v1/inspect/config")
async def inspect_config_get():
    return {"code": 0, "data": {"timing": insp.load_timing(), "flags": insp.feature_flags()}}


class ConfigBody(BaseModel):
    timing: dict[str, int] = {}
    flags: dict[str, dict] = {}


@app.put("/api/v1/inspect/config")
async def inspect_config_put(body: ConfigBody):
    insp.save_config(body.timing, body.flags)
    return {"code": 0, "data": {"timing": insp.load_timing(), "flags": insp.feature_flags()}}


class FlagToggle(BaseModel):
    enabled: bool


@app.post("/api/v1/inspect/flags/{name}/toggle")
async def inspect_flag_toggle(name: str, body: FlagToggle):
    flags = insp.load_flags()
    if name not in flags:
        raise HTTPException(404, "flag not found")
    flags[name] = {**flags[name], "enabled": body.enabled}
    insp.save_config(insp.load_timing(), flags)
    return {"code": 0, "data": insp.feature_flags()}


@app.post("/api/v1/inspect/flags/{name}/usage")
async def inspect_flag_usage(name: str):
    if name not in insp.DEFAULT_FLAGS:
        raise HTTPException(404, "flag not found")
    insp.bump_usage(name)
    return {"code": 0, "data": insp.feature_flags()}


@app.websocket("/ws")
async def websocket(ws: WebSocket):
    await hub.connect(ws)
    try:
        await ws.send_text(json.dumps({"ch": "hello", "data": {"ok": True}}, ensure_ascii=False))
        while True:
            raw = await ws.receive_text()
            if raw == "ping":
                await ws.send_text('{"ch":"pong"}')
    except WebSocketDisconnect:
        pass
    finally:
        await hub.disconnect(ws)


# ----------------------------------------------------------------------------
# 指针校准（反 @ / 引用需要精确点按）：数据落在 agent-pc/profiles/calib_*.json，
# 实时动作转发给 agent 的本地控制口 127.0.0.1:8011。
# ----------------------------------------------------------------------------

def _forward_control(action: str, payload: dict[str, Any] | None = None, timeout: float = 8.0) -> dict:
    import urllib.error
    import urllib.request

    url = f"{AGENT_CONTROL}/{action}"
    body = json.dumps(payload or {}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return {"code": 1, "error": f"HTTP {exc.code}: {raw[:200]}"}


@app.get("/api/v1/ios/{device}/calib")
async def ios_calib_get(device: str):
    p = _calib_file(device)
    if not p.exists():
        return {"code": 0, "data": {"width": 0, "height": 0, "anchors": [], "ready": False}}
    data = json.loads(p.read_text("utf-8"))
    data["ready"] = bool(data.get("anchors"))
    return {"code": 0, "data": data}


@app.put("/api/v1/ios/{device}/calib")
async def ios_calib_put(device: str, request: Request):
    body = await request.json()
    anchors = []
    for a in body.get("anchors") or []:
        try:
            anchors.append({
                "name": str(a.get("name") or ""),
                "px": int(a.get("px", 0)),
                "py": int(a.get("py", 0)),
                "dx": int(a.get("dx", 0)),
                "dy": int(a.get("dy", 0)),
            })
        except (TypeError, ValueError):
            continue
    data = {"width": int(body.get("width", 0)), "height": int(body.get("height", 0)), "anchors": anchors}
    p = _calib_file(device)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
    make_log("INFO", "校准", f"[{device}] 指针锚点已保存 {len(anchors)} 个", device=device)
    return {"code": 0, "data": {**data, "ready": bool(anchors)}}


@app.delete("/api/v1/ios/{device}/calib/anchor/{name}")
async def ios_calib_delete(device: str, name: str):
    p = _calib_file(device)
    if not p.exists():
        return {"code": 0, "data": {"removed": False}}
    data = json.loads(p.read_text("utf-8"))
    before = len(data.get("anchors") or [])
    data["anchors"] = [a for a in (data.get("anchors") or []) if a.get("name") != name]
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
    return {"code": 0, "data": {"removed": before != len(data["anchors"])}}


@app.post("/api/v1/ios/{device}/pointer/{action}")
async def ios_pointer(device: str, action: str, request: Request):
    if action not in ("home", "nudge", "click", "press", "tap", "tap_counts", "state", "wheel", "drag"):
        raise HTTPException(404, "unknown action")
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    name = action
    try:
        result = await asyncio.to_thread(_forward_control, name, body)
        return result
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(503, f"agent 控制口不可用：{exc}") from exc


@app.post("/api/v1/ios/{device}/autocalib")
async def ios_autocalib(device: str):
    """一键自动校准：home + 4 个已知移动 + 红色指针识别，写入 auto_* 锚点。"""
    try:
        result = await asyncio.to_thread(_forward_control, "autocalib", {}, 25.0)
        ok = bool((result.get("data") or {}).get("ok"))
        make_log(
            "INFO" if ok else "WARN",
            "校准",
            f"[{device}] 自动校准{'成功' if ok else '失败'}：{(result.get('data') or {}).get('error') or ''}",
            device=device,
        )
        return result
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(503, f"agent 控制口不可用：{exc}") from exc


@app.post("/api/v1/ios/{device}/ackpulse")
async def ios_ack_pulse(device: str):
    """兼容 0.5.1 的临时回执脉冲：它把「收到回执」当作继续发帧的条件。"""
    slot = IOS_DEVICES.get(device)
    ws = (slot or {}).get("ws")
    if ws is None:
        return {"code": 1, "error": "no frame connection"}

    async def pulse() -> None:
        try:
            for _ in range(60):
                await ws.send_text('{"type":"frame-ack","seq":0}')
                await asyncio.sleep(0.04)
        except Exception:  # noqa: BLE001
            pass

    asyncio.create_task(pulse())
    return {"code": 0, "data": {"pulsing": True}}


@app.post("/api/v1/ios/{device}/cursor")
async def ios_pointer_cursor(device: str, body: dict | None = None):
    """从最新画面里找红色鼠标指针，返回像素坐标；找不到返回 None。

    body 可带 {x,y} 作为预期位置提示：同时有多个红色圆点时选最近的那个。
    画面超过 1.2s 没更新则视为过期，返回 stale，避免闭环校准用到旧帧。
    """
    slot = IOS_DEVICES.get(device)
    jpeg = (slot or {}).get("jpeg") or IOS_LATEST.get("jpeg")
    if not jpeg:
        return {"code": 0, "data": None}
    received = float((slot or {}).get("receivedAt") or 0.0)
    if received and time.time() - received > 1.2:
        return {"code": 0, "data": None, "stale": True}

    hint = None
    if isinstance(body, dict):
        hx = body.get("x", body.get("hintX"))
        hy = body.get("y", body.get("hintY"))
        if isinstance(hx, (int, float)) and isinstance(hy, (int, float)):
            hint = (float(hx), float(hy))

    def detect():
        import cv2
        import numpy as np

        img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            return None
        fw = img.shape[1]
        min_side = max(5, int(round(fw * 0.013)))
        max_side = max(14, int(round(fw * 0.09)))
        min_area = max(24, int(round(fw * fw * 0.00022)))
        max_area = max(400, int(round(fw * fw * 0.0075)))
        hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
        mask = cv2.inRange(hsv, (0, 140, 90), (10, 255, 255)) | cv2.inRange(
            hsv, (170, 140, 90), (180, 255, 255)
        )
        n, _labels, stats, cents = cv2.connectedComponentsWithStats(mask, 8)
        cands = []
        for i in range(1, n):
            area = int(stats[i, 4])
            w = int(stats[i, 2])
            h = int(stats[i, 3])
            if area < min_area or area > max_area or w < min_side or h < min_side or w > max_side or h > max_side:
                continue
            ratio = w / max(1, h)
            if ratio < 0.55 or ratio > 1.8:
                continue
            cands.append((int(cents[i][0]), int(cents[i][1]), area))
        if not cands:
            return None
        best = max(cands, key=lambda c: c[2])
        if hint is not None:
            nearest = min(cands, key=lambda c: (c[0] - hint[0]) ** 2 + (c[1] - hint[1]) ** 2)
            dist2 = (nearest[0] - hint[0]) ** 2 + (nearest[1] - hint[1]) ** 2
            if dist2 <= (fw * 0.4) ** 2:
                best = nearest
        return {
            "x": best[0],
            "y": best[1],
            "area": best[2],
            "width": img.shape[1],
            "height": img.shape[0],
        }

    data = await asyncio.to_thread(detect)
    if data is not None:
        slot["cursor"] = {**data, "at": time.time()}
        return {"code": 0, "data": data}
    cached = (slot or {}).get("cursor")
    if cached and time.time() - float(cached.get("at") or 0) < 0.8:
        return {"code": 0, "data": cached, "cached": True}
    return {"code": 0, "data": None}
