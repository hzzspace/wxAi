"""意图路由 + 三档回答 + 弃答/转人工。

这是防幻觉的「大脑」，刻意把**生成**与**判断**分开：

    问题
     ├─ 投诉/要人工 ──────────────────────────▶ 固定话术 + 转人工
     ├─ 订单/工单/库存/保修 ──▶ 实时工具 ──────▶ 查不到就转人工（绝不生成）
     ├─ 价格/退款/时效/保修 ──▶ T1 模板槽位 ───▶ 槽位不全则降级
     ├─ 步骤/FAQ ─────────────▶ T2 抽取式 ─────▶ 原文句子，天然有据
     └─ 解释/寒暄 ────────────▶ T3 受控生成 ───▶ 护栏 → 异源校验 → 失败重写一次 → 仍失败转人工

弃答不是失败，是产品能力。
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from enum import Enum
from typing import Protocol, Sequence

from .guard import Violation, check_answer
from .prompts import (
    ABSTAIN_TEXT,
    CLARIFY_PROMPTS,
    COMPLAINT_TEXT,
    HANDOFF_TEXT,
    REPAIR_PROMPT,
    SYSTEM_ANSWER,
    SYSTEM_VERIFY,
)
from .retrieve import RetrievedChunk
from .templates import TEMPLATES, render_template
from .tools import (
    ToolResult,
    format_order,
    format_stock,
    format_ticket,
    format_warranty,
)

AI_SUFFIX = "（本消息由 AI 助手生成）"
AI_PREFIX = "【AI 助手】"


class Intent(str, Enum):
    COMPLAINT = "complaint"
    ORDER = "order"
    TICKET = "ticket"
    STOCK = "stock"
    WARRANTY = "warranty"
    REFUND = "refund"
    PRICE = "price"
    SLA = "sla"
    HOWTO = "howto"
    OTHER = "other"


CRITICAL_INTENTS = {Intent.REFUND, Intent.PRICE, Intent.SLA, Intent.WARRANTY}

ZOHO_PRODUCTS = [
    "Zoho Desk", "Zoho CRM", "Zoho Books", "Zoho Invoice", "Zoho People",
    "Zoho Recruit", "Zoho Analytics", "Zoho Creator", "Zoho Flow", "Zoho Payroll",
    "Zoho Inventory", "Zoho Campaigns", "Zoho SalesIQ", "Zoho Projects",
    "Zoho Sprints", "Zoho TeamInbox", "Zoho Mail", "Zoho Workplace", "Zoho Learn",
    "Zoho Survey", "Zoho Forms", "Zoho Sign", "Zoho Meeting", "Zoho Assist",
    "Zoho Lens", "Zoho Social", "Zoho Commerce", "Zoho Subscription", "Zoho Billing",
    "Zoho Marketing Hub", "Zoho Marketing Automation", "Zoho DataPrep", "Zoho Catalyst",
]

_PRODUCT_RX = re.compile(
    "(" + "|".join(re.escape(p) for p in sorted(ZOHO_PRODUCTS, key=len, reverse=True)) + ")",
    re.IGNORECASE,
)


def product_entities(question: str) -> list[str]:
    """问题里提到的 Zoho 产品。回答若把 Desk 的政策套到 CRM 上会被校验拦住。"""
    return _PRODUCT_RX.findall(question)


@dataclass
class RouteResult:
    intent: Intent
    entity_id: str = ""
    matched: str = ""


class IntentRouter:
    COMPLAINT = re.compile(
        r"(投诉|举报|差评|起诉|律师函|曝光|维权|消协|12315|欺诈|骗子|垃圾|"
        r"转人工|找人工|人工客服|scam|fraud|lawyer|sue|complaint)",
        re.IGNORECASE,
    )
    REFUND = re.compile(r"(退款|退钱|退费|能退|退多少|退货|申请退|refund|money\s+back)", re.IGNORECASE)
    PRICE = re.compile(r"(价格|多少钱|报价|费用|年费|订阅费|pricing|price|cost|quote|license\s+fee)", re.IGNORECASE)
    SLA = re.compile(r"(时效|响应时间|多久|多长时间|几个工作日|SLA|response\s+time|how\s+long)", re.IGNORECASE)
    WARRANTY = re.compile(r"(保修|质保|warranty|序列号|serial)", re.IGNORECASE)
    STOCK = re.compile(r"(库存|有货|缺货|现货|stock|availability|in\s+stock)", re.IGNORECASE)
    ORDER = re.compile(r"(订单|物流|快递|发货|运单|order|shipment|tracking|delivery)", re.IGNORECASE)
    TICKET = re.compile(r"(工单|ticket|case\s*(?:no|id|#)|case\s+#)", re.IGNORECASE)
    HOWTO = re.compile(
        r"(怎么|如何|报错|失败|设置|配置|导入|导出|同步|权限|API|error|how\s+to|setup|configure|integrat|"
        r"有哪些|是什么|什么是|什么意思|区别|介绍|支持哪些|能不能|可以吗)",
        re.IGNORECASE,
    )

    ORDER_ID = re.compile(
        r"(?:订单|order)\s*(?:号|id|编号|no\.?|#)?\s*[:：#]?\s*([A-Za-z]{1,8}[-_]?\d{4}[-_]?\d{3,10})",
        re.IGNORECASE,
    )
    GENERIC_ORDER_ID = re.compile(r"\b([A-Z]{2,8}-\d{4}-\d{3,10})\b", re.IGNORECASE)
    TICKET_ID = re.compile(r"(?:工单|ticket|case)\s*(?:号|id|no\.?|#)?\s*[:：#]?\s*#?(\d{3,10})", re.IGNORECASE)
    SERIAL = re.compile(r"\b(SN[-_]?[A-Za-z0-9-]{4,24})\b", re.IGNORECASE)
    SKU = re.compile(r"\b([A-Z]{2,12}(?:-[A-Z0-9]{2,12}){1,4})\b")

    def route(self, question: str) -> RouteResult:
        q = question.strip()

        if self.COMPLAINT.search(q):
            return RouteResult(Intent.COMPLAINT, matched=self.COMPLAINT.search(q).group(0))

        m = self.SERIAL.search(q)
        if m and self.WARRANTY.search(q):
            return RouteResult(Intent.WARRANTY, entity_id=m.group(1), matched="serial")

        m = self.ORDER_ID.search(q) or self.GENERIC_ORDER_ID.search(q)
        if m:
            return RouteResult(Intent.ORDER, entity_id=m.group(1), matched="order_id")

        m = self.TICKET_ID.search(q)
        if m:
            return RouteResult(Intent.TICKET, entity_id=m.group(1), matched="ticket_id")

        for intent, rx in (
            (Intent.REFUND, self.REFUND),
            (Intent.PRICE, self.PRICE),
            (Intent.WARRANTY, self.WARRANTY),
            (Intent.SLA, self.SLA),
        ):
            m = rx.search(q)
            if m:
                return RouteResult(intent, matched=m.group(0))

        m = self.STOCK.search(q)
        if m:
            sku = self.SKU.search(q)
            return RouteResult(Intent.STOCK, entity_id=sku.group(1) if sku else "", matched=m.group(0))

        # 「怎么合并工单 / 如何配置分配规则」是知识问答，不是查单号
        if self.HOWTO.search(q) and not self.ORDER_ID.search(q) and not self.TICKET_ID.search(q):
            return RouteResult(Intent.HOWTO, matched="howto")

        m = self.ORDER.search(q)
        if m:
            return RouteResult(Intent.ORDER, matched=m.group(0))

        m = self.TICKET.search(q)
        if m:
            return RouteResult(Intent.TICKET, matched=m.group(0))

        m = self.HOWTO.search(q)
        if m:
            return RouteResult(Intent.HOWTO, matched=m.group(0))

        return RouteResult(Intent.OTHER)


@dataclass
class VerifyResult:
    ok: bool
    score: float = 1.0
    issues: list[str] = field(default_factory=list)


class Verifier(Protocol):
    def verify(self, question: str, answer: str, context: str) -> VerifyResult: ...


class RuleVerifier:
    """确定性校验：护栏 + 产品实体 + 证据覆盖。可作为 LLM 校验器之前的快筛。"""

    def __init__(self, min_length: int = 4, max_length: int = 300):
        self.min_length = min_length
        self.max_length = max_length

    def verify(self, question: str, answer: str, context: str) -> VerifyResult:
        issues: list[str] = []
        if len(answer.strip()) < self.min_length:
            issues.append("回答过短")
        entities = product_entities(question)
        violations = check_answer(answer, context, entities=entities, max_len=self.max_length)
        issues.extend(f"{v.rule}: {v.detail}" for v in violations)
        score = max(0.0, 1.0 - 0.2 * len(violations))
        return VerifyResult(not issues, score, issues)


class LLMVerifier:
    """异源模型校验器。期望模型输出 ``{"ok":..,"score":..,"issues":[..]}``。"""

    def __init__(self, generator):
        self.generator = generator

    def verify(self, question: str, answer: str, context: str) -> VerifyResult:
        user = f"问题：{question}\n\n回答：{answer}\n\n证据：\n{context}"
        raw = self.generator.generate(SYSTEM_VERIFY, user)
        try:
            start, end = raw.find("{"), raw.rfind("}")
            if start < 0 or end <= start:
                raise ValueError("no json")
            data = json.loads(raw[start : end + 1])
            return VerifyResult(
                bool(data.get("ok")),
                float(data.get("score", 0.0)),
                [str(x) for x in data.get("issues", [])],
            )
        except Exception:
            # 校验器不可解析时按失败处理：宁可转人工
            return VerifyResult(False, 0.0, ["校验器输出无法解析"])


@dataclass
class AnswerResult:
    decision: str  # answer / handoff / clarify / abstain
    text: str
    intent: str
    tier: str
    citations: list[dict] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    evidence_score: float = 0.0
    latency_ms: int = 0
    route: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "decision": self.decision,
            "text": self.text,
            "intent": self.intent,
            "tier": self.tier,
            "citations": self.citations,
            "issues": self.issues,
            "evidenceScore": round(self.evidence_score, 4),
            "latencyMs": self.latency_ms,
            "route": self.route,
        }


def apply_ai_tag(
    text: str,
    enabled: bool = True,
    style: str = "suffix",
    already_tagged: bool = False,
) -> str:
    """确定性注入 AI 标识。与提示词无关，开关只在这个函数里生效。"""
    if not enabled or not text.strip():
        return text
    if already_tagged or text.startswith(AI_PREFIX) or text.endswith(AI_SUFFIX):
        return text
    if style == "prefix":
        return AI_PREFIX + text
    return text + AI_SUFFIX


def _split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[。！？!?；;])\s*|\n+", text)
    return [p.strip(" -•\t") for p in parts if len(p.strip(" -•\t")) >= 8]


# 问「专业版」时，只摘该套餐对应的分句，避免把四个套餐一起发出去。
_TIER_RULES: list[tuple[re.Pattern[str], tuple[str, ...]]] = [
    (re.compile(r"专业版|Professional", re.I), ("Professional", "专业版")),
    (re.compile(r"企业版|Enterprise", re.I), ("Enterprise", "企业版")),
    (re.compile(r"标准版|Standard", re.I), ("Standard", "标准版")),
    (re.compile(r"免费版|Express|Free", re.I), ("Express", "免费", "Free")),
    (re.compile(r"旗舰版|终极版|Ultimate", re.I), ("Ultimate", "旗舰", "终极")),
]


def _focus_clause(question: str, sentence: str) -> str:
    """把「四套餐并列」的长句收敛到问题问到的那一档。"""
    for rx, keys in _TIER_RULES:
        if not rx.search(question):
            continue
        clauses = [c.strip() for c in re.split(r"[，,；;]", sentence) if c.strip()]
        with_num = [c for c in clauses if any(k.lower() in c.lower() for k in keys) and re.search(r"\d", c)]
        if with_num:
            return with_num[0]
        hit = [c for c in clauses if any(k.lower() in c.lower() for k in keys)]
        if hit:
            return hit[0]
    return sentence


def _query_units(query: str) -> set[str]:
    """中文字 + 英文词，用于抽取式打分（比 bigram 稳）。"""
    return {t for t in re.findall(r"[a-zA-Z0-9]{2,}|[\u4e00-\u9fff]", query.lower())}


_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def _needs_translation(question: str, text: str) -> bool:
    """中文问题 + 纯英文证据时，跳过抽取式，交给模型翻译后回答。"""
    if not _CJK_RE.search(question):
        return False
    cjk = len(_CJK_RE.findall(text))
    return cjk / max(1, len(text)) < 0.15


def extractive_answer(
    question: str,
    hits: Sequence[RetrievedChunk],
    max_chars: int = 180,
) -> tuple[str, RetrievedChunk | None]:
    """T2：只从证据里摘原句，不改写、不总结。"""
    q = _query_units(question)
    if not q or not hits:
        return "", None

    best: tuple[float, str, RetrievedChunk] | None = None
    for rank, hit in enumerate(hits[:3]):
        for sent in _split_sentences(hit.text):
            sent = _focus_clause(question, sent)
            units = _query_units(sent)
            if not units:
                continue
            overlap = len(q & units) / len(q)
            score = overlap - rank * 0.05 + (0.05 if re.search(r"\d", sent) else 0)
            if best is None or score > best[0]:
                best = (score, sent, hit)

    if best is None or best[0] <= 0:
        return "", None
    text = best[1]
    if len(text) > max_chars:
        text = text[:max_chars].rstrip("，,、 ") + "…"
    return text, best[2]


class AnswerEngine:
    def __init__(
        self,
        retriever,
        generator=None,
        verifier: Verifier | None = None,
        tools=None,
        router: IntentRouter | None = None,
        top_k: int = 5,
        min_evidence: float = 0.22,
        max_answer_chars: int = 300,
        kb_synced_at: datetime | None = None,
        freshness_handoff_minutes: int = 120,
        ai_tag: bool = True,
        ai_tag_style: str = "suffix",
        expander=None,
        expand_below: float | None = None,
    ):
        self.retriever = retriever
        self.generator = generator
        self.verifier = verifier or RuleVerifier(max_length=max_answer_chars)
        self.tools = tools
        self.router = router or IntentRouter()
        self.top_k = top_k
        self.min_evidence = min_evidence
        self.max_answer_chars = max_answer_chars
        self.kb_synced_at = kb_synced_at
        self.freshness_handoff_minutes = freshness_handoff_minutes
        self.ai_tag = ai_tag
        self.ai_tag_style = ai_tag_style
        self.expander = expander
        # 只在「直接检索不够自信」时才改写，避免每个问题都多一次模型调用
        default_below = max(min_evidence, 0.35) * 1.25
        self.expand_below = round(expand_below if expand_below is not None else default_below, 2)
        self._tagged_convs: set[str] = set()

    # ------------------------------------------------------------------ 检索
    def _rerank(self, question: str, docs: list[RetrievedChunk]) -> list[RetrievedChunk]:
        if not docs:
            return []
        reranker = getattr(self.retriever, "reranker", None)
        if reranker is not None:
            try:
                scores = reranker.rerank(question, docs)
                docs = [replace(d, score=float(s)) for d, s in zip(docs, scores)]
            except Exception:  # noqa: BLE001
                pass
        docs.sort(key=lambda d: d.score, reverse=True)
        return docs

    def _search(self, question: str) -> list[RetrievedChunk]:
        from .expand import RuleExpander

        # 规则扩展零成本，先并进检索词；口语问法（专业版/时效/多少钱）直接命中
        rules = getattr(self.expander, "rules", None) or RuleExpander()
        rule_terms = ""
        try:
            rule_terms = rules.expand(question)
        except Exception:  # noqa: BLE001
            pass
        depth = max(self.top_k * 2, 10)
        q1 = f"{question} {rule_terms}".strip()
        base = self.retriever.search(q1, k=depth, rerank=False)
        docs = self._rerank(question, base)
        if self.expander is None or (docs and docs[0].score >= self.expand_below):
            return docs[: self.top_k]

        # 还不自信时才让模型改写一次，再融合两路候选、统一重排
        try:
            expanded = self.expander.expand(question)
        except Exception:  # noqa: BLE001
            return docs[: self.top_k]
        if not expanded.strip() or expanded.strip() == question.strip():
            return docs[: self.top_k]

        try:
            more = self.retriever.search(expanded, k=depth, rerank=False)
        except Exception:  # noqa: BLE001
            return docs[: self.top_k]

        merged: dict[str, RetrievedChunk] = {}
        for doc in base:
            merged[doc.id] = doc
        for doc in more:
            cur = merged.get(doc.id)
            if cur is None or doc.score > cur.score:
                merged[doc.id] = doc
        return self._rerank(question, list(merged.values()))[: self.top_k]

    # ------------------------------------------------------------------ 主入口
    def answer(self, question: str, conv_id: str | None = None) -> AnswerResult:
        started = time.perf_counter()
        route = self.router.route(question)
        result = self._answer(question, route, conv_id)
        result.latency_ms = int((time.perf_counter() - started) * 1000)
        return result

    def _answer(self, question: str, route: RouteResult, conv_id: str | None) -> AnswerResult:
        intent = route.intent
        base_route = {"intent": intent.value, "entityId": route.entity_id, "matched": route.matched}

        if intent == Intent.COMPLAINT:
            return self._simple("handoff", COMPLAINT_TEXT, intent, "T0", route=base_route, tag=False)

        # 实时工具类：只查不生成
        tool_result = self._handle_tool(route)
        if tool_result is not None:
            return tool_result

        # 知识库新鲜度：高风险意图在同步过期时一律转人工
        if intent in CRITICAL_INTENTS and self._kb_is_stale():
            return self._simple(
                "handoff",
                HANDOFF_TEXT,
                intent,
                "T0",
                route=base_route,
                issues=["kb_stale"],
                tag=False,
            )

        hits = self._search(question)

        # 产品实体隔离：问 CRM 时优先只用提到 CRM 的文档；
        # 若没有任何一篇显式提到产品名（官方文档常用「Desk」简称），
        # 保留原检索结果，避免误转人工。
        entities = product_entities(question)
        if entities:
            filtered = [h for h in hits if all(self._mentions(h, e) for e in entities)]
            if filtered:
                hits = filtered

        if not hits or hits[0].score < self.min_evidence:
            return self._simple(
                "abstain",
                ABSTAIN_TEXT,
                intent,
                "ABSTAIN",
                route=base_route,
                issues=["insufficient_evidence"],
                evidence_score=hits[0].score if hits else 0.0,
                tag=False,
            )

        evidence = "\n\n".join(h.text for h in hits[:3])
        # 官方文档常省略产品名；把元数据里的产品补进证据，
        # 避免「Zoho Desk 怎么合并工单」被实体校验误判。
        prods = {str((h.meta or {}).get("product") or "").lower() for h in hits[:3]}
        if len(prods) == 1:
            only = next(iter(prods))
            if only in ("desk", "crm", "books", "invoice", "people", "projects", "mail"):
                evidence = f"产品：Zoho {only.title()}\n\n{evidence}"
        top_score = hits[0].score
        citations = self._dedupe_citations([h.citation() for h in hits[:3]])

        # T1：模板槽位（价格/退款/时效/保修）
        if intent in TEMPLATES:
            t1 = render_template(intent.value, evidence, doc_title=hits[0].title, question=question)
            if t1 and not t1.missing:
                verdict1 = self.verifier.verify(question, t1.text, evidence)
            else:
                verdict1 = VerifyResult(False, 0.0, ["template_slots_missing"])
            if t1 and not t1.missing and verdict1.ok:
                text = apply_ai_tag(
                    t1.text,
                    enabled=self.ai_tag,
                    style=self.ai_tag_style,
                    already_tagged=self._is_tagged(conv_id),
                )
                self._mark_tagged(conv_id)
                return AnswerResult(
                    "answer",
                    text,
                    intent.value,
                    "T1",
                    citations=self._supporting_citations(t1.slots.values(), hits),
                    evidence_score=top_score,
                    route=base_route,
                )

        # T2：抽取式（步骤/FAQ）
        extracted, hit = extractive_answer(question, hits)
        if extracted and not _needs_translation(question, extracted):
            verdict = self.verifier.verify(question, extracted, evidence)
            if verdict.ok:
                text = apply_ai_tag(
                    extracted,
                    enabled=self.ai_tag,
                    style=self.ai_tag_style,
                    already_tagged=self._is_tagged(conv_id),
                )
                self._mark_tagged(conv_id)
                return AnswerResult(
                    "answer",
                    text,
                    intent.value,
                    "T2",
                    citations=[hit.citation()] if hit else citations,
                    evidence_score=top_score,
                    route=base_route,
                )

        # T3：受控生成 + 护栏 + 校验 + 一次重写
        if self.generator is None:
            return self._simple(
                "handoff",
                HANDOFF_TEXT,
                intent,
                "T3",
                route=base_route,
                issues=["no_generator"],
                evidence_score=top_score,
                tag=False,
            )

        try:
            draft = self.generator.generate(
                SYSTEM_ANSWER.format(evidence=evidence),
                f"客户问题：{question}",
            ).strip()
        except Exception as exc:  # 网络/额度/超时
            return self._simple(
                "handoff",
                HANDOFF_TEXT,
                intent,
                "T3",
                route=base_route,
                issues=[f"generator_error: {type(exc).__name__}"],
                evidence_score=top_score,
                tag=False,
            )

        if self._is_refusal(draft):
            return self._simple(
                "handoff",
                HANDOFF_TEXT,
                intent,
                "T3",
                route=base_route,
                issues=["model_refused"],
                evidence_score=top_score,
                tag=False,
            )

        verdict = self.verifier.verify(question, draft, evidence)
        if not verdict.ok:
            try:
                draft2 = self.generator.generate(
                    SYSTEM_ANSWER.format(evidence=evidence),
                    REPAIR_PROMPT.format(issues="；".join(verdict.issues), evidence=evidence)
                    + f"\n\n客户问题：{question}",
                ).strip()
            except Exception:
                draft2 = ""
            if draft2 and not self._is_refusal(draft2):
                verdict2 = self.verifier.verify(question, draft2, evidence)
                if verdict2.ok:
                    draft, verdict = draft2, verdict2
                else:
                    verdict.issues.extend(verdict2.issues)
            if not verdict.ok:
                return self._simple(
                    "handoff",
                    HANDOFF_TEXT,
                    intent,
                    "T3",
                    route=base_route,
                    issues=verdict.issues,
                    evidence_score=top_score,
                    tag=False,
                )

        draft = draft[: self.max_answer_chars].rstrip()
        text = apply_ai_tag(
            draft,
            enabled=self.ai_tag,
            style=self.ai_tag_style,
            already_tagged=self._is_tagged(conv_id),
        )
        self._mark_tagged(conv_id)
        return AnswerResult(
            "answer",
            text,
            intent.value,
            "T3",
            citations=citations,
            issues=verdict.issues,
            evidence_score=top_score,
            route=base_route,
        )

    # ------------------------------------------------------------------ 工具
    def _handle_tool(self, route: RouteResult) -> AnswerResult | None:
        intent = route.intent
        base_route = {"intent": intent.value, "entityId": route.entity_id, "matched": route.matched}
        if intent not in {Intent.ORDER, Intent.TICKET, Intent.STOCK, Intent.WARRANTY}:
            return None

        # 保修问题没有序列号时，按「政策问题」走知识库模板，而不是查工具
        if intent == Intent.WARRANTY and not route.entity_id:
            return None

        if self.tools is None:
            return self._simple("handoff", HANDOFF_TEXT, intent, "T0", route=base_route, issues=["tools_unavailable"], tag=False)

        if not route.entity_id:
            return self._simple(
                "clarify",
                CLARIFY_PROMPTS[intent.value],
                intent,
                "T0",
                route=base_route,
                tag=False,
            )

        try:
            if intent == Intent.ORDER:
                res: ToolResult = self.tools.order_status(route.entity_id)
                text = format_order(route.entity_id, res.data) if res.ok else ""
            elif intent == Intent.TICKET:
                res = self.tools.ticket_status(route.entity_id)
                text = format_ticket(route.entity_id, res.data) if res.ok else ""
            elif intent == Intent.STOCK:
                res = self.tools.stock(route.entity_id)
                text = format_stock(route.entity_id, res.data) if res.ok else ""
            else:
                res = self.tools.warranty(route.entity_id)
                text = format_warranty(route.entity_id, res.data) if res.ok else ""
        except Exception as exc:
            return self._simple(
                "handoff", HANDOFF_TEXT, intent, "T0", route=base_route,
                issues=[f"tool_error: {type(exc).__name__}"], tag=False,
            )

        if not res.ok:
            return self._simple(
                "handoff",
                HANDOFF_TEXT,
                intent,
                "T0",
                route=base_route,
                issues=[res.message or "not_found"],
                tag=False,
            )

        # 工具返回的是结构化事实，AI 标识仍然按产品开关执行
        text = apply_ai_tag(
            text,
            enabled=self.ai_tag,
            style=self.ai_tag_style,
        )
        return AnswerResult(
            "answer",
            text,
            intent.value,
            "T0",
            citations=[{"id": f"tool:{intent.value}:{route.entity_id}", "title": "Zoho 实时数据", "url": "", "source": "zoho_api"}],
            route=base_route,
        )

    # ------------------------------------------------------------------ 辅助
    def _kb_is_stale(self) -> bool:
        if self.kb_synced_at is None or self.freshness_handoff_minutes <= 0:
            return False
        synced = self.kb_synced_at
        if synced.tzinfo is None:
            synced = synced.replace(tzinfo=timezone.utc)
        age = (datetime.now(timezone.utc) - synced).total_seconds() / 60
        return age > self.freshness_handoff_minutes

    def _is_tagged(self, conv_id: str | None) -> bool:
        return bool(conv_id) and conv_id in self._tagged_convs

    def _mark_tagged(self, conv_id: str | None) -> None:
        if conv_id:
            self._tagged_convs.add(conv_id)

    @staticmethod
    def _dedupe_citations(items: list[dict]) -> list[dict]:
        out: list[dict] = []
        seen: set[str] = set()
        for c in items:
            key = (c.get("url") or "") + "|" + (c.get("title") or "")
            if key in seen:
                continue
            seen.add(key)
            out.append(c)
        return out

    @staticmethod
    def _mentions(hit: RetrievedChunk, entity: str) -> bool:
        e = entity.casefold()
        hay = (hit.text + "\n" + hit.title).casefold()
        if e in hay:
            return True
        short = e.replace("zoho ", "").strip()
        if short and short != e:
            return re.search(rf"(?<![a-z0-9]){re.escape(short)}(?![a-z0-9])", hay) is not None
        return False

    @staticmethod
    def _is_refusal(text: str) -> bool:
        t = text.strip()
        return not t or "需要人工确认" in t or t in {"无法回答", "不知道"}

    @staticmethod
    def _supporting_citations(slot_values, hits: Sequence[RetrievedChunk]) -> list[dict]:
        out: list[dict] = []
        seen: set[str] = set()
        for val in slot_values:
            v = str(val).casefold()
            if not v:
                continue
            for h in hits:
                if h.id not in seen and v in h.text.casefold():
                    out.append(h.citation())
                    seen.add(h.id)
                    break
        return out or [hits[0].citation()]

    def _simple(
        self,
        decision: str,
        text: str,
        intent: Intent,
        tier: str,
        route: dict | None = None,
        issues: list[str] | None = None,
        evidence_score: float = 0.0,
        tag: bool = False,
    ) -> AnswerResult:
        if tag:
            text = apply_ai_tag(text, enabled=self.ai_tag, style=self.ai_tag_style)
        return AnswerResult(
            decision,
            text,
            intent.value,
            tier,
            issues=issues or [],
            evidence_score=evidence_score,
            route=route or {"intent": intent.value},
        )


__all__ = [
    "AnswerEngine",
    "AnswerResult",
    "Intent",
    "IntentRouter",
    "RuleVerifier",
    "LLMVerifier",
    "VerifyResult",
    "apply_ai_tag",
    "extractive_answer",
    "AI_SUFFIX",
    "AI_PREFIX",
]
