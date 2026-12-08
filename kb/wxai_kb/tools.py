"""实时事实工具：订单 / 工单 / 库存 / 保修。

铁律：这四类数据**只能查，不能让模型生成**。工具不可用或查不到时，
上层必须转人工或要求补充信息，不允许回退到「根据知识库推测」。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass
class ToolResult:
    ok: bool
    data: dict = field(default_factory=dict)
    message: str = ""


class ZohoTools(Protocol):
    def order_status(self, order_id: str) -> ToolResult: ...

    def ticket_status(self, ticket_id: str) -> ToolResult: ...

    def stock(self, sku: str) -> ToolResult: ...

    def warranty(self, serial: str) -> ToolResult: ...


class MockZohoTools:
    """演示用内存实现。生产替换为 Zoho CRM / Desk / Inventory API 客户端。"""

    def __init__(self) -> None:
        self.orders = {
            "ZS-2024-000123": {"status": "已发货", "carrier": "顺丰", "tracking": "SF1234567890", "eta": "2 个工作日"},
            "ZS-2024-000456": {"status": "待付款", "carrier": "", "tracking": "", "eta": ""},
        }
        self.tickets = {
            "10245": {"status": "处理中", "owner": "李工", "updated": "今天 10:24"},
            "10246": {"status": "已解决", "owner": "王工", "updated": "昨天 18:02"},
        }
        self.stocks = {
            "ZOHO-DESK-PRO": {"available": 128, "warehouse": "上海"},
            "ZOHO-CRM-ENT": {"available": 0, "warehouse": "上海"},
        }
        self.warranties = {
            "SN-2023-8891": {"status": "在保", "until": "2027-03-01", "type": "Standard"},
            "SN-2021-1024": {"status": "已过保", "until": "2024-01-01", "type": "Standard"},
        }

    def order_status(self, order_id: str) -> ToolResult:
        d = self.orders.get(order_id.upper())
        return ToolResult(bool(d), d or {}, "" if d else "未找到该订单")

    def ticket_status(self, ticket_id: str) -> ToolResult:
        d = self.tickets.get(ticket_id.lstrip("#"))
        return ToolResult(bool(d), d or {}, "" if d else "未找到该工单")

    def stock(self, sku: str) -> ToolResult:
        d = self.stocks.get(sku.upper())
        return ToolResult(bool(d), d or {}, "" if d else "未找到该 SKU")

    def warranty(self, serial: str) -> ToolResult:
        d = self.warranties.get(serial.upper())
        return ToolResult(bool(d), d or {}, "" if d else "未找到该序列号")


def format_order(order_id: str, data: dict) -> str:
    parts = [f"订单 {order_id} 当前状态：{data.get('status', '未知')}。"]
    if data.get("carrier") and data.get("tracking"):
        parts.append(f"承运商 {data['carrier']}，运单号 {data['tracking']}。")
    if data.get("eta"):
        parts.append(f"预计 {data['eta']} 送达。")
    return "".join(parts)


def format_ticket(ticket_id: str, data: dict) -> str:
    return (
        f"工单 #{ticket_id.lstrip('#')} 当前状态：{data.get('status', '未知')}，"
        f"负责人 {data.get('owner', '待分配')}，最近更新 {data.get('updated', '—')}。"
    )


def format_stock(sku: str, data: dict) -> str:
    n = data.get("available", 0)
    if n > 0:
        return f"{sku} 当前可用库存 {n} 件（{data.get('warehouse', '—')}仓）。"
    return f"{sku} 当前无可用库存，需要调货或预订，我帮您转销售同事确认交期。"


def format_warranty(serial: str, data: dict) -> str:
    return (
        f"序列号 {serial} 当前状态：{data.get('status', '未知')}，"
        f"保修类型 {data.get('type', '—')}，到期日 {data.get('until', '—')}。"
    )
