"""配置：环境变量 > JSON 文件 > 默认值。"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path


def _env(key: str, default: str = "") -> str:
    return os.environ.get(key, default)


@dataclass
class AgentConfig:
    # 账号 / 身份
    account_id: str = field(default_factory=lambda: _env("WXAI_ACCOUNT_ID", "acc_1"))
    account_name: str = field(default_factory=lambda: _env("WXAI_ACCOUNT_NAME", "小助1"))
    wechat_version: str = field(default_factory=lambda: _env("WXAI_WECHAT_VERSION", "4.2.1.11"))
    window_title: str = field(default_factory=lambda: _env("WXAI_WINDOW_TITLE", "微信"))

    # 设备：pc（默认） / ios_app（iPhone 瘦客户端）
    device: str = field(default_factory=lambda: _env("WXAI_DEVICE", "ios_app"))
    ios_url: str = field(default_factory=lambda: _env("WXAI_IOS_URL", "http://127.0.0.1:8000"))
    ios_profile: str = field(default_factory=lambda: _env("WXAI_IOS_PROFILE", "profiles/ios_iphone12_app.json"))
    ios_device_name: str = field(default_factory=lambda: _env("WXAI_IOS_DEVICE", "iphone12"))

    # Brain
    brain_url: str = field(default_factory=lambda: _env("WXAI_BRAIN_URL", "http://127.0.0.1:8100"))
    brain_timeout: float = 12.0
    orchestrator_url: str = field(default_factory=lambda: _env("WXAI_ORCH_URL", "http://127.0.0.1:8000"))

    # ESP32-S3
    esp32_host: str = field(default_factory=lambda: _env("WXAI_ESP32_HOST", "auto"))
    esp32_port: int = int(_env("WXAI_ESP32_PORT", "3232"))
    esp32_discovery_port: int = int(_env("WXAI_ESP32_DISCOVERY_PORT", "3233"))
    esp32_serial: str = field(default_factory=lambda: _env("WXAI_ESP32_SERIAL", ""))
    esp32_token: str = field(default_factory=lambda: _env("WXAI_ESP32_TOKEN", ""))
    esp32_transport: str = field(default_factory=lambda: _env("WXAI_ESP32_TRANSPORT", "serial"))
    esp32_serial_port: str = field(default_factory=lambda: _env("WXAI_ESP32_COM", "COM5"))
    esp32_baud: int = int(_env("WXAI_ESP32_BAUD", "115200"))
    esp32_timeout: float = 1.5
    persona: str = field(default_factory=lambda: _env("WXAI_PERSONA", "standard"))  # safe / standard / fast

    # 感知
    poll_interval_ms: int = int(_env("WXAI_POLL_MS", "300"))
    template_threshold: float = float(_env("WXAI_TEMPLATE_THRESHOLD", "0.85"))
    ocr_min_conf: float = float(_env("WXAI_OCR_MIN_CONF", "0.85"))
    ocr_det_limit: int = int(_env("WXAI_OCR_DET_LIMIT", "640"))  # 检测长边，越小越快
    template_dir: str = field(default_factory=lambda: _env("WXAI_TEMPLATE_DIR", "templates"))
    max_messages_per_read: int = 10

    # 行为
    reply_style: str = field(default_factory=lambda: _env("WXAI_REPLY_STYLE", "quote"))  # quote / at
    read_self: bool = _env("WXAI_READ_SELF", "0") == "1"  # 是否识别自己右侧消息（默认关闭，省性能）
    chat_ocr_ratio: float = float(_env("WXAI_CHAT_OCR_RATIO", "0.80"))  # 只 OCR 聊天区底部比例
    read_left_ratio: float = float(_env("WXAI_READ_LEFT_RATIO", "0.74"))  # 只 OCR 左侧客户消息比例
    trigger_mode: str = field(default_factory=lambda: _env("WXAI_TRIGGER_MODE", "at"))  # at / at+keyword
    # 测试/值班模式：所有自动回复固定为「{time} 收到」；设为空字符串则走知识库
    ack_template: str = field(default_factory=lambda: _env("WXAI_ACK_TEMPLATE", "{time} 收到"))
    trigger_keywords: list[str] = field(
        default_factory=lambda: [k for k in _env("WXAI_TRIGGER_KEYWORDS", "客服,人工,怎么,报错,退款").split(",") if k]
    )
    groups_file: str = field(default_factory=lambda: _env("WXAI_GROUPS_FILE", "groups.json"))
    # 巡检模式：长期停在微信会话列表，发现 [有人@我]+触发词 才入队进群
    patrol_mode: bool = _env("WXAI_PATROL", "1") != "0"
    config_file: str = field(default_factory=lambda: _env("WXAI_CONFIG", "config.json"))
    per_minute: int = int(_env("WXAI_RATE_PER_MINUTE", "6"))
    per_group_seconds: int = int(_env("WXAI_GROUP_INTERVAL_SEC", "20"))
    # 多群轮巡：当前群空闲多少秒后切到下一个白名单群
    group_dwell_seconds: int = int(_env("WXAI_GROUP_DWELL", "25"))
    dry_run: bool = _env("WXAI_DRY_RUN", "1") != "0"
    # 仅 dry-run 自测：允许把自己的消息当作输入，验证 OCR→触发→Brain→护栏→模拟发送。
    # 真实发送模式（dry_run=false）下代码里强制忽略，绝不会自问自答。
    allow_self_dry_run: bool = _env("WXAI_ALLOW_SELF_DRY_RUN", "0") == "1"
    # 校准模式：只开 ESP32 串口 + 本地控制口，不轮询、不发送
    calibrate: bool = False
    respond_on_handoff: bool = _env("WXAI_SEND_HANDOFF", "0") == "1"
    log_level: str = field(default_factory=lambda: _env("WXAI_LOG_LEVEL", "INFO"))

    @classmethod
    def load(cls, path: str | Path | None = None) -> "AgentConfig":
        cfg = cls()
        if path and Path(path).exists():
            data = json.loads(Path(path).read_text("utf-8"))
            valid = {f.name for f in fields(cls)}
            for k, v in data.items():
                if k in valid:
                    setattr(cfg, k, v)
        return cfg

    def save(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), "utf-8")

    def safe_dict(self) -> dict:
        d = asdict(self)
        d["esp32_token"] = "***" if self.esp32_token else ""
        return d
