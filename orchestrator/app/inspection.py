"""巡检队列 / 特征坐标 / 时序配置 / 功能开关。

设计目标（对应需求点 3）：
- 白名单里的每个群都是巡检目标；命中 [有人@我] + 触发词才入队。
- 队列有序、可标记 pending / running / done / failed / skipped。
- 每一步的等待时间都可单独配置（毫秒），现场可快可慢。
- 功能开关集中管理，并在使用时累计「使用次数」，避免出现「配置了却没人用」的死功能。

纯内存 + 原子落盘，便于 orchestrator 单进程运行，也方便单测。
"""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
PROFILE_FILE = ROOT / "agent-pc" / "profiles" / "ios_iphone12_app.json"
FEATURES_FILE = ROOT / "agent-pc" / "profiles" / "ios_iphone12_features.json"
QUEUE_FILE = ROOT / "runtime" / "inspect_queue.json"

# 与 Swift 端 IosFeatures 默认值保持一致（归一化 0~1）。
DEFAULT_FEATURES: dict[str, dict[str, float]] = {
    "listBack": {"x": 0.08, "y": 0.07},
    "listItem": {"x": 0.35, "y": 0.30},
    "listSearch": {"x": 0.50, "y": 0.07},
    "chatBack": {"x": 0.07, "y": 0.07},
    "chatInput": {"x": 0.40, "y": 0.93},
    "chatSend": {"x": 0.92, "y": 0.93},
    "chatInputKb": {"x": 0.40, "y": 0.70},
    "chatSendKb": {"x": 0.92, "y": 0.70},
    "atBadge": {"x": 0.85, "y": 0.30},
}

# 每个步骤的默认等待（毫秒）。现场调快/调慢都改这里。
DEFAULT_TIMING: dict[str, int] = {
    "enterGroupMs": 350,
    "waitChatMs": 600,
    "openInputMs": 300,
    "typeReplyMs": 200,
    "submitMs": 350,
    "backToListMs": 400,
    "swipeMs": 450,
    "maxSwipe": 6,
}

# 功能开关：enabled 表示是否启用；usage 由 orchestrator 在真实调用时累加。
DEFAULT_FLAGS: dict[str, dict[str, Any]] = {
    "reverseAtSender": {"enabled": True, "usage": 0, "label": "反 @ 发送者"},
    "hideKeyboardWhenIdle": {"enabled": True, "usage": 0, "label": "空闲不弹键盘", "implemented": False},
    "autoScrollFind": {"enabled": False, "usage": 0, "label": "列表上下滑动找群", "implemented": False},
    "quickReplies": {"enabled": True, "usage": 0, "label": "固定快捷回复优先"},
    "aiReply": {"enabled": True, "usage": 0, "label": "知识库 AI 回复"},
    "backToList": {"enabled": False, "usage": 0, "label": "处理完返回列表", "implemented": False},
}

STATUSES = ("pending", "running", "done", "failed", "skipped")


# --------------------------------------------------------------------------- #
# 文件读写
# --------------------------------------------------------------------------- #

def _load_json(path: Path, default: Any) -> Any:
    try:
        if path.exists():
            return json.loads(path.read_text("utf-8"))
    except (OSError, json.JSONDecodeError):
        pass
    return default


def _save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
    tmp.replace(path)


# --------------------------------------------------------------------------- #
# 特征坐标
# --------------------------------------------------------------------------- #

def load_features() -> dict[str, dict[str, float]]:
    raw = _load_json(FEATURES_FILE, {})
    out = {k: dict(v) for k, v in DEFAULT_FEATURES.items()}
    for key, point in (raw or {}).items():
        if key in out and isinstance(point, dict):
            out[key] = {"x": float(point.get("x", out[key]["x"])), "y": float(point.get("y", out[key]["y"]))}
    return out


def save_features(features: dict[str, dict[str, float]]) -> dict[str, dict[str, float]]:
    clean = {k: dict(v) for k, v in DEFAULT_FEATURES.items()}
    for key, point in (features or {}).items():
        if key in clean and isinstance(point, dict):
            clean[key] = {"x": _clamp(point.get("x", 0)), "y": _clamp(point.get("y", 0))}
    _save_json(FEATURES_FILE, clean)
    return clean


def _clamp(v: Any) -> float:
    try:
        return max(0.0, min(1.0, float(v)))
    except (TypeError, ValueError):
        return 0.0


# --------------------------------------------------------------------------- #
# 时序 + 开关
# --------------------------------------------------------------------------- #

def load_timing() -> dict[str, int]:
    raw = _load_json(ROOT / "runtime" / "inspect_config.json", {})
    timing = dict(DEFAULT_TIMING)
    for k, v in (raw.get("timing") or {}).items():
        if k in timing:
            try:
                timing[k] = max(0, int(v))
            except (TypeError, ValueError):
                pass
    return timing


def load_flags() -> dict[str, dict[str, Any]]:
    raw = _load_json(ROOT / "runtime" / "inspect_config.json", {})
    flags = {k: dict(v) for k, v in DEFAULT_FLAGS.items()}
    for k, v in (raw.get("flags") or {}).items():
        if k in flags and isinstance(v, dict):
            flags[k]["enabled"] = bool(v.get("enabled", flags[k]["enabled"]))
    return flags


def save_config(timing: dict[str, int], flags: dict[str, dict[str, Any]]) -> None:
    path = ROOT / "runtime" / "inspect_config.json"
    raw = _load_json(path, {})
    existing = raw.get("flags") or {}

    merged_timing = dict(DEFAULT_TIMING)
    for k, v in (timing or {}).items():
        if k in merged_timing:
            merged_timing[k] = max(0, int(v))

    merged_flags: dict[str, dict[str, Any]] = {}
    for k, meta in DEFAULT_FLAGS.items():
        usage = int((existing.get(k) or {}).get("usage", 0))
        enabled = bool(meta["enabled"])
        if k in (flags or {}) and isinstance(flags[k], dict):
            enabled = bool(flags[k].get("enabled", enabled))
        merged_flags[k] = {"enabled": enabled, "usage": usage}

    _save_json(path, {"timing": merged_timing, "flags": merged_flags})


def bump_usage(name: str) -> None:
    if name not in DEFAULT_FLAGS:
        return
    path = ROOT / "runtime" / "inspect_config.json"
    raw = _load_json(path, {})
    flags = raw.get("flags") or {}
    for k, meta in DEFAULT_FLAGS.items():
        flags.setdefault(k, {"enabled": bool(meta["enabled"]), "usage": 0})
    flags[name]["usage"] = int(flags[name].get("usage", 0)) + 1
    raw["flags"] = flags
    raw.setdefault("timing", dict(DEFAULT_TIMING))
    _save_json(path, raw)


def feature_flags() -> list[dict[str, Any]]:
    saved = load_flags()
    raw_flags = _load_json(ROOT / "runtime" / "inspect_config.json", {}).get("flags", {})
    out = []
    for name, meta in DEFAULT_FLAGS.items():
        usage = int((raw_flags.get(name) or {}).get("usage", 0))
        out.append(
            {
                "name": name,
                "label": meta["label"],
                "enabled": saved[name]["enabled"],
                "usage": usage,
                "implemented": bool(meta.get("implemented", True)),
            }
        )
    return out


# --------------------------------------------------------------------------- #
# 队列
# --------------------------------------------------------------------------- #

_QUEUE: list[dict[str, Any]] = []
_LOADED = False


def _ensure_loaded() -> None:
    global _LOADED
    if _LOADED:
        return
    raw = _load_json(QUEUE_FILE, [])
    if isinstance(raw, list):
        _QUEUE.clear()
        _QUEUE.extend(raw)
        # 进程重启后，running 的项恢复成 pending，避免卡死
        for item in _QUEUE:
            if item.get("status") == "running":
                item["status"] = "pending"
    _LOADED = True


def _persist() -> None:
    _save_json(QUEUE_FILE, _QUEUE)


def queue_list() -> list[dict[str, Any]]:
    _ensure_loaded()
    return list(_QUEUE)


def enqueue(
    group_id: str,
    group_title: str,
    sender: str,
    text: str,
    matched: str = "",
    priority: int = 0,
    dedupe_key: str = "",
    seen_at: float = 0.0,
) -> dict[str, Any]:
    """命中触发词时入队。

    - 有 dedupe_key：按 key 永久去重（同一条消息只入队一次，不重复）。
    - 无 key：退回 30s 同群+发送者+文本去重。
    - createdAt 用「首次看到的时间」(seen_at)，保证按先后排序。
    """
    _ensure_loaded()
    now = time.time()
    if dedupe_key:
        # 同一条消息（签名）在 5 分钟内只入队一次：既防重复入队，也允许同一句话隔一段时间再发。
        for item in _QUEUE:
            if item.get("dedupeKey") == dedupe_key and now - item.get("createdAt", 0) < 300:
                return item
    else:
        key = (group_id, sender, text)
        for item in _QUEUE:
            if (item.get("groupId"), item.get("sender"), item.get("text")) == key and now - item.get("createdAt", 0) < 30:
                return item
    item = {
        "id": f"q_{uuid.uuid4().hex[:8]}",
        "groupId": group_id,
        "groupTitle": group_title,
        "sender": sender,
        "text": text,
        "matched": matched,
        "status": "pending",
        "priority": int(priority),
        "createdAt": float(seen_at) if seen_at else now,
        "dedupeKey": dedupe_key,
        "startedAt": None,
        "finishedAt": None,
        "steps": [],
        "error": "",
        "reply": "",
        "attempts": 0,
    }
    _QUEUE.append(item)
    _QUEUE.sort(key=lambda x: (-int(x.get("priority", 0)), x.get("createdAt", 0)))
    _persist()
    return item


def get_item(qid: str) -> dict[str, Any] | None:
    _ensure_loaded()
    return next((x for x in _QUEUE if x["id"] == qid), None)


def next_pending() -> dict[str, Any] | None:
    _ensure_loaded()
    return next((x for x in _QUEUE if x.get("status") == "pending"), None)


def set_status(qid: str, status: str, *, error: str = "", reply: str = "") -> dict[str, Any] | None:
    _ensure_loaded()
    if status not in STATUSES:
        raise ValueError(f"bad status {status}")
    item = get_item(qid)
    if not item:
        return None
    now = time.time()
    item["status"] = status
    if status == "running":
        item["startedAt"] = now
        item["attempts"] = int(item.get("attempts", 0)) + 1
    if status in ("done", "failed", "skipped"):
        item["finishedAt"] = now
    if error:
        item["error"] = error
    if reply:
        item["reply"] = reply
    _persist()
    return item


def add_step(qid: str, name: str, note: str = "", wait_ms: int = 0) -> dict[str, Any] | None:
    _ensure_loaded()
    item = get_item(qid)
    if not item:
        return None
    item["steps"].append({"name": name, "note": note, "waitMs": int(wait_ms), "at": time.time()})
    _persist()
    return item


def clear_finished() -> int:
    _ensure_loaded()
    before = len(_QUEUE)
    _QUEUE[:] = [x for x in _QUEUE if x.get("status") in ("pending", "running")]
    _persist()
    return before - len(_QUEUE)


def clear_all() -> int:
    _ensure_loaded()
    n = len(_QUEUE)
    _QUEUE.clear()
    _persist()
    return n


def queue_summary() -> dict[str, int]:
    _ensure_loaded()
    out = {s: 0 for s in STATUSES}
    for item in _QUEUE:
        out[item.get("status", "pending")] = out.get(item.get("status", "pending"), 0) + 1
    out["total"] = len(_QUEUE)
    return out


# --------------------------------------------------------------------------- #
# 自动适配（基于当前帧，尽力而为；结果仅作初值，仍可手动微调）
# --------------------------------------------------------------------------- #

def autofit_from_frame(jpeg: bytes | None) -> dict[str, Any]:
    width, height = 1170, 2532
    input_top = 0.80
    if jpeg:
        try:
            import cv2
            import numpy as np

            img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_GRAYSCALE)
            if img is not None and img.size:
                height, width = img.shape[:2]
                # 行亮度均值：找底部 15%~40% 区间的最大跳变，作为输入框/键盘上沿
                rows = img.mean(axis=1)
                h = len(rows)
                lo, hi = int(h * 0.55), int(h * 0.98)
                best_idx, best_jump = None, 0.0
                for y in range(lo, hi - 1):
                    jump = abs(float(rows[y + 1]) - float(rows[y]))
                    if jump > best_jump:
                        best_jump, best_idx = jump, y
                if best_idx and best_jump > 12:
                    input_top = max(0.55, min(0.90, best_idx / h))
        except Exception:  # noqa: BLE001
            pass

    input_top = round(input_top, 3)
    profile = {
        "title": {"x": 0.22, "y": 0.035, "w": 0.56, "h": 0.07},
        "chat": {"x": 0.0, "y": 0.10, "w": 0.82, "h": round(max(0.3, input_top - 0.10), 3)},
        "input": {"x": 0.0, "y": input_top, "w": 1.0, "h": round(min(0.20, 1.0 - input_top), 3)},
        "selfThreshold": 0.55,
        "titleTtl": 4.0,
    }
    features = load_features()
    features["chatInput"] = {"x": 0.40, "y": round(input_top + 0.03, 3)}
    features["chatSend"] = {"x": 0.92, "y": round(input_top + 0.03, 3)}
    features["chatInputKb"] = {"x": 0.40, "y": round(input_top - 0.18, 3)}
    features["chatSendKb"] = {"x": 0.92, "y": round(input_top - 0.18, 3)}
    return {"profile": profile, "features": features, "frame": {"width": width, "height": height}}
