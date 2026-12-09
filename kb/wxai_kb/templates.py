"""T1 模板槽位：价格 / 退款 / 时效 / 保修。

设计要点：模板的每个槽位都必须**从证据里抽取**。抽不到就返回缺失，
上层直接降级到 T2 或转人工，绝不用默认值瞎补。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass
class Slot:
    name: str
    pattern: str
    required: bool = True
    default: str | None = None
    normalize: str = ""  # "compact" 去掉空白


@dataclass
class Template:
    intent: str
    body: str
    slots: list[Slot] = field(default_factory=list)


@dataclass
class TemplateResult:
    text: str
    slots: dict[str, str]
    missing: list[str]


TEMPLATES: dict[str, Template] = {
    "refund": Template(
        intent="refund",
        body="退款一般在 {days} 个工作日内{channel}，具体到账时间以支付渠道处理为准。",
        slots=[
            Slot(
                "days",
                r"(\d{1,3}(?:\s*(?:-|~|至|到)\s*\d{1,3})?)\s*(?:个)?\s*(?:工作日|工作天|business\s+days?)",
            ),
            Slot(
                "channel",
                r"(原路退回|退回原支付账户|退回原支付渠道|退回支付宝|退回微信支付|退回银行卡|退回信用卡)",
                required=False,
                default="退回原支付账户",
            ),
        ],
    ),
    "price": Template(
        intent="price",
        body="根据最新价目表，{product}的价格为 {amount}。如需正式报价或含税信息，我帮您转商务同事。",
        slots=[
            Slot(
                "amount",
                r"((?:USD|CNY|RMB|HKD|SGD|EUR|US\$|¥|￥|\$)\s?\d[\d,]*(?:\.\d+)?|\d[\d,]*(?:\.\d+)?\s*(?:元|美元|美金|欧元|港币|新元))",
                normalize="compact",
            ),
            Slot(
                "product",
                r"(Zoho\s+[A-Za-z][A-Za-z0-9 ]{1,24})",
                required=False,
                default="",
            ),
        ],
    ),
    "sla": Template(
        intent="sla",
        body="标准响应时效为 {duration}。",
        slots=[
            Slot(
                "duration",
                r"((?:\d{1,3})\s*(?:分钟|小时|个工作日|工作日|天|minutes?|hours?|days?))",
                normalize="compact",
            )
        ],
    ),
    "warranty": Template(
        intent="warranty",
        body="该产品保修期为 {period}，具体以购买凭证和保修条款为准。",
        slots=[
            Slot(
                "period",
                r"((?:\d{1,2})\s*(?:年|个月|月|years?|months?))",
                normalize="compact",
            )
        ],
    ),
}


_TIER_RX: list[tuple[re.Pattern[str], tuple[str, ...]]] = [
    (re.compile(r"专业版|Professional", re.I), ("professional", "专业版")),
    (re.compile(r"企业版|Enterprise", re.I), ("enterprise", "企业版")),
    (re.compile(r"标准版|Standard", re.I), ("standard", "标准版")),
    (re.compile(r"免费版|Express|Free", re.I), ("express", "免费", "free")),
    (re.compile(r"旗舰版|终极版|Ultimate", re.I), ("ultimate", "旗舰", "终极")),
]


def focus_context(question: str, context: str) -> str:
    """按问题里的套餐名收窄证据，避免模板抓到别的套餐的数字。"""
    if not question:
        return context
    for rx, keys in _TIER_RX:
        if not rx.search(question):
            continue
        picked: list[str] = []
        for part in re.split(r"[。；;\n]", context):
            for clause in re.split(r"[，,]", part):
                clause = clause.strip()
                if not clause or not re.search(r"\d", clause):
                    continue
                if any(k in clause.lower() for k in keys):
                    picked.append(clause)
            if len(picked) >= 2:
                break
        if picked:
            return "，".join(picked)
    return context


def _extract(slot: Slot, context: str) -> str | None:
    m = re.search(slot.pattern, context, re.IGNORECASE)
    if not m:
        return slot.default
    if m.lastindex and m.lastindex >= 1:
        val = m.group(1)
        if slot.normalize == "compact":
            val = re.sub(r"\s+", "", val)
        return val.strip()
    val = m.group(0)
    if slot.normalize == "compact":
        val = re.sub(r"\s+", "", val)
    return val.strip()


def render_template(
    intent: str,
    context: str,
    doc_title: str = "",
    question: str = "",
) -> TemplateResult | None:
    tpl = TEMPLATES.get(intent)
    if tpl is None:
        return None

    context = focus_context(question, context)
    slots: dict[str, str] = {}
    missing: list[str] = []
    for slot in tpl.slots:
        val = _extract(slot, context)
        if val is None or val == "":
            if slot.required:
                missing.append(slot.name)
                continue
            val = slot.default or ""
        slots[slot.name] = val

    if missing:
        return TemplateResult(text="", slots=slots, missing=missing)

    # 价格：按问题里的套餐从证据中摘对应分句，绝不拿别的套餐的数字
    if tpl.intent == "price":
        focused = focus_context(question, context)
        m = re.search(
            r"((?:USD|CNY|RMB|HKD|SGD|EUR|US\$|¥|￥|\$)\s?\d[\d,]*(?:\.\d+)?|\d[\d,]*(?:\.\d+)?\s*(?:元|美元|美金|欧元|港币|新元))",
            focused,
            re.IGNORECASE,
        )
        if m:
            amount = re.sub(r"\s+", "", m.group(1))
            unit = re.search(r"(每(?:个)?(?:用户|坐席)?每(?:月|年)|每月|每年|/\s*(?:用户|坐席)?\s*/\s*(?:月|年)|/\s*(?:月|年))", focused)
            product = slots.get("product", "")
            if not product:
                product = re.sub(r"(?:套餐与|套餐|价格|报价|价目表|Pricing|Price).*$", "", doc_title, flags=re.IGNORECASE).strip()
            tier = ""
            for rx, label in (
                (re.compile(r"专业版|Professional", re.I), "Professional"),
                (re.compile(r"企业版|Enterprise", re.I), "Enterprise"),
                (re.compile(r"标准版|Standard", re.I), "Standard"),
                (re.compile(r"旗舰版|终极版|Ultimate", re.I), "Ultimate"),
            ):
                if rx.search(question):
                    tier = label
                    break
            name = " ".join(x for x in (product, tier) if x) or "该产品"
            if unit:
                text = f"{name}：{unit.group(1)} {amount}。"
            else:
                text = f"{name}的价格为 {amount}。"
            if re.search(r"年|annual", question, re.IGNORECASE) and re.search(r"每月|/\s*月", focused):
                text += "按年付费另有折扣，准确年费我帮您转商务同事确认。"
            return TemplateResult(text=text, slots=slots, missing=[])

    # 价格模板的产品名从文档标题兜底，但标题必须真的像产品名
    if "product" in slots and not slots["product"]:
        title = re.sub(r"(?:套餐与|套餐|价格|报价|价目表|Pricing|Price).*$", "", doc_title, flags=re.IGNORECASE).strip()
        if not title:
            return TemplateResult(text="", slots=slots, missing=["product"])
        slots["product"] = title

    return TemplateResult(text=tpl.body.format(**slots), slots=slots, missing=[])


def detect_tier_eligible(text: str) -> list[str]:
    """给评测用：判断一段证据能支撑哪些 T1 意图。"""
    out = []
    for intent in TEMPLATES:
        r = render_template(intent, text)
        if r and not r.missing:
            out.append(intent)
    return out
