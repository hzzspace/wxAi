"""确定性护栏：数字 / 实体 / 承诺 / 链接 / 隐私 / 长度。

这些规则便宜、可解释、能抓住绝大多数幻觉，是"异源模型校验"之前的第一道闸。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

NUM_RE = re.compile(r"\d+(?:\.\d+)?")
URL_RE = re.compile(r"https?://[^\s，。；）)]+")
PHONE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
ID_RE = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")
PROMISE_WORDS = ["一定", "保证", "100%", "绝对", "当天", "马上", "立刻", "无条件", "包退", "包赔"]


@dataclass
class Violation:
    rule: str
    detail: str
    severity: str = "hard"  # hard → 直接转人工；soft → 重写一次


def extract_numbers(text: str) -> set[str]:
    return set(NUM_RE.findall(text))


def check_answer(
    answer: str,
    context: str,
    entities: list[str] | None = None,
    max_len: int = 300,
    allowed_urls: list[str] | None = None,
) -> list[Violation]:
    v: list[Violation] = []
    entities = entities or []
    allowed_urls = allowed_urls or []

    # 1) 数字白名单
    ctx_nums = extract_numbers(context)
    for n in extract_numbers(answer):
        if n not in ctx_nums:
            v.append(Violation("numbers", f"数字 {n} 不在上下文中"))

    # 2) 实体必须出现在上下文（允许官方文档常用简称：Zoho Desk -> Desk）
    ctx_fold = context.casefold()
    for e in entities:
        if not e:
            continue
        full = e.casefold()
        short = full.replace("zoho ", "").strip()
        if full in ctx_fold:
            continue
        if short and short != full:
            if re.search(rf"(?<![a-z0-9]){re.escape(short)}(?![a-z0-9])", ctx_fold):
                continue
        v.append(Violation("entities", f"实体 {e} 不在上下文中"))

    # 3) 承诺词
    for w in PROMISE_WORDS:
        if w in answer and w not in context:
            v.append(Violation("promise", f"承诺词「{w}」上下文未承诺"))

    # 4) 链接白名单
    ctx_urls = set(URL_RE.findall(context)) | set(allowed_urls)
    for u in URL_RE.findall(answer):
        if u not in ctx_urls:
            v.append(Violation("links", f"链接 {u} 不在上下文中"))

    # 5) 隐私
    for m in PHONE_RE.findall(answer):
        v.append(Violation("pii_phone", f"手机号 {m[:3]}****{m[-4:]}", "hard"))
    for m in ID_RE.findall(answer):
        v.append(Violation("pii_id", "身份证号", "hard"))

    # 6) 长度
    if len(answer) > max_len:
        v.append(Violation("length", f"长度 {len(answer)} > {max_len}", "soft"))

    return v


def redact(text: str) -> str:
    text = PHONE_RE.sub(lambda m: f"{m.group(0)[:3]}****{m.group(0)[-4:]}", text)
    text = ID_RE.sub("****", text)
    return text
