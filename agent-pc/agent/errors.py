"""中性异常类型（不再依赖 PC 微信窗口模块）。"""

from __future__ import annotations


class SafetyAbort(RuntimeError):
    """任何不安全/不确定的情况都中止本轮，不猜、不重试危险动作。"""
