"""共享活动标记：控制台在指针校准期间，暂停 agent 的自动回复/导航，避免互相抢鼠标。"""

from __future__ import annotations

import time

_until = 0.0


def note_calib(seconds: float = 20.0) -> None:
    global _until
    _until = max(_until, time.time() + seconds)


def busy() -> bool:
    return time.time() < _until
