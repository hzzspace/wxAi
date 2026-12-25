"""配置读写：data/config.json 与 data/groups.json。

- 所有可调项都有默认值；文件不存在时自动生成。
- 写入使用临时文件 + 替换，避免半截 JSON。
"""

from __future__ import annotations

import copy
import json
import threading
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = BASE_DIR / "web"
DATA_DIR = BASE_DIR / "data"

DEFAULTS: dict[str, Any] = {
    # 服务
    "host": "0.0.0.0",
    "port": 8118,
    "token": "wxai-local",
    "device": "iphone12",
    "open_browser": True,
    # 画面采集（Mirrorfox 窗口，WGC）
    "window_title": "Mirrorfox",
    "capture_fps": 60,
    "capture_quality": 88,
    "capture_max_side": 1600,
    "min_phone_width": 340,          # 手机画面宽度低于此值：暂停巡检并自动放大 Mirrorfox 窗口
    "full_list_min_rows": 7,         # 会话列表满屏最少可见行数（不满不许向下滑）
    "full_list_bottom_ratio": 0.80,  # 最后一行底部到达屏幕这个比例才算满屏（下方可能还有更多）
    # ESP32 串口
    "serial_port": "auto",          # auto: 自动找 CH340/COM5
    "serial_baud": 115200,
    "esp32_token": "598beedcf73c1a5e800935b3bb3f5fed",
    # 巡检
    "universal_triggers": ["@胡了"],  # 通用触发词：群没有单独设置触发词时使用
    "ack_template": "{time} 收到",
    "reply_style": "quote",          # quote: 长按引用 + @；at: 仅 @
    "group_entry_mode": "auto",      # auto: 搜索直达优先、滚动回退；scroll: 只滚动
    "full_sweep_sec": 20,            # 空闲多久做一次全量翻页巡检
    "top_scan_interval_sec": 2.0,    # 顶部快扫最慢多久重识别一次（画面没变时）
    "max_sweep_pages": 14,
    "per_minute": 30,
    "per_group_seconds": 2,
    "dedupe_ttl_sec": 300,
    "max_fail_streak": 3,            # 连续失败几次自动暂停巡检
    # OCR
    "ocr_det_limit": 960,
    "ocr_min_conf": 0.80,
    # 步骤等待（毫秒）
    "timing": {
        "after_back_ms": 450,
        "after_tap_ms": 420,
        "after_quote_ms": 450,
        "after_at_ms": 350,
        "after_mention_pick_ms": 300,
        "after_send_ms": 700,
        "after_scroll_ms": 260,
        "after_search_ms": 550,
        "after_input_ms": 500,
    },
}

DEFAULT_GROUPS: dict[str, Any] = {
    "account": {"nickname": "胡了"},
    "groups": [
        {
            "id": "g_firmware",
            "name": "固件群",
            "enabled": True,
            "triggers": [],
            "requireAt": True,
            "replyStyle": "quote",
            "note": "触发词留空 = 使用通用触发词",
        }
    ],
}


def _deep_merge(base: dict, patch: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (patch or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
    tmp.replace(path)


class ConfigStore:
    """线程安全配置（data/config.json）。"""

    def __init__(self, base_dir: Path = BASE_DIR):
        self.base_dir = Path(base_dir)
        self.data_dir = self.base_dir / "data"
        self.path = self.data_dir / "config.json"
        self._lock = threading.RLock()
        self.data: dict[str, Any] = {}
        self.load(create=True)

    def load(self, create: bool = False) -> dict:
        with self._lock:
            raw: dict = {}
            if self.path.exists():
                try:
                    raw = json.loads(self.path.read_text("utf-8"))
                except Exception:  # noqa: BLE001
                    raw = {}
            self.data = _deep_merge(DEFAULTS, raw if isinstance(raw, dict) else {})
            if create or not self.path.exists():
                _atomic_write_json(self.path, self.data)
            return self.data

    def get(self) -> dict:
        with self._lock:
            return copy.deepcopy(self.data)

    def update(self, patch: dict) -> dict:
        with self._lock:
            patch = patch or {}
            allowed = set(DEFAULTS.keys())
            filtered = {k: v for k, v in patch.items() if k in allowed}
            self.data = _deep_merge(self.data, filtered)
            # 类型与范围收敛
            c = self.data
            c["port"] = max(1024, min(65535, int(c.get("port") or 8118)))
            c["capture_fps"] = max(5, min(60, int(c.get("capture_fps") or 60)))
            c["capture_quality"] = max(40, min(95, int(c.get("capture_quality") or 88)))
            c["full_sweep_sec"] = max(5, min(600, int(c.get("full_sweep_sec") or 20)))
            c["max_sweep_pages"] = max(1, min(40, int(c.get("max_sweep_pages") or 14)))
            c["per_minute"] = max(1, min(120, int(c.get("per_minute") or 30)))
            c["per_group_seconds"] = max(0, min(60, int(c.get("per_group_seconds") or 2)))
            c["dedupe_ttl_sec"] = max(10, min(3600, int(c.get("dedupe_ttl_sec") or 300)))
            c["max_fail_streak"] = max(1, min(20, int(c.get("max_fail_streak") or 3)))
            trig = c.get("universal_triggers")
            if isinstance(trig, str):
                trig = [s.strip() for s in trig.replace("，", ",").split(",") if s.strip()]
            c["universal_triggers"] = [str(t).strip() for t in (trig or []) if str(t).strip()]
            if c.get("reply_style") not in ("quote", "at"):
                c["reply_style"] = "quote"
            if c.get("group_entry_mode") not in ("auto", "scroll"):
                c["group_entry_mode"] = "auto"
            _atomic_write_json(self.path, self.data)
            return copy.deepcopy(self.data)


class GroupStore:
    """群白名单：data/groups.json。"""

    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else DATA_DIR / "groups.json"
        self._lock = threading.RLock()
        self.data: dict[str, Any] = {}
        self.load(create=True)

    def load(self, create: bool = False) -> dict:
        with self._lock:
            raw: dict = {}
            if self.path.exists():
                try:
                    raw = json.loads(self.path.read_text("utf-8"))
                except Exception:  # noqa: BLE001
                    raw = {}
            if not isinstance(raw, dict) or not isinstance(raw.get("groups"), list):
                raw = copy.deepcopy(DEFAULT_GROUPS)
                if create:
                    _atomic_write_json(self.path, raw)
            self.data = raw
            if create and not self.path.exists():
                _atomic_write_json(self.path, self.data)
            return self.snapshot()

    def _clean(self, groups: list[dict]) -> list[dict]:
        out = []
        seen = set()
        for g in groups or []:
            if not isinstance(g, dict):
                continue
            name = str(g.get("name") or "").strip()
            if not name or name in seen:
                continue
            seen.add(name)
            trig = g.get("triggers")
            if isinstance(trig, str):
                trig = [s.strip() for s in trig.replace("，", ",").split(",") if s.strip()]
            trig = [str(t).strip() for t in (trig or []) if str(t).strip()]
            out.append(
                {
                    "id": str(g.get("id") or f"g_{len(out) + 1}"),
                    "name": name,
                    "enabled": bool(g.get("enabled", True)),
                    "triggers": trig,
                    "requireAt": bool(g.get("requireAt", True)),
                    "replyStyle": "at" if str(g.get("replyStyle") or "quote") == "at" else "quote",
                    "note": str(g.get("note") or ""),
                }
            )
        return out

    def save(self, groups: list[dict], account: dict | None = None) -> dict:
        with self._lock:
            old_acc = self.data.get("account") or {"nickname": "胡了"}
            self.data = {
                "account": account if isinstance(account, dict) else old_acc,
                "groups": self._clean(groups),
            }
            _atomic_write_json(self.path, self.data)
            return self.snapshot()

    def snapshot(self) -> dict:
        with self._lock:
            return copy.deepcopy(self.data)

    def all(self) -> list[dict]:
        return self.snapshot().get("groups") or []

    def enabled(self) -> list[dict]:
        return [g for g in self.all() if g.get("enabled", True)]

    def resolve(self, name_or_title: str) -> dict | None:
        """按群名宽松匹配（标题里可能带 (3) 成员数后缀）。"""
        t = (name_or_title or "").strip()
        if not t:
            return None
        for g in self.all():
            n = g["name"]
            if n and (n == t or n in t or t in n):
                return g
        return None
