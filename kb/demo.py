"""离线演示：不需要任何模型/网络，验证意图路由、三档回答与弃答。

    python demo.py
    python demo.py --stale      # 模拟知识库 3 小时未同步
    python demo.py --json
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta, timezone

from wxai_kb.answer import AnswerEngine
from wxai_kb.llm import StaticGenerator
from wxai_kb.retrieve import HybridRetriever
from wxai_kb.tools import MockZohoTools
from wxai_kb.zoho import build_sample_chunks

QUESTIONS = [
    "退款多久能到账？",
    "Zoho Desk 专业版多少钱？",
    "Zoho Desk 标准响应时效是多久？",
    "Zoho 产品保修多久？",
    "Zoho CRM 怎么从 Excel 导入客户？",
    "订单 ZS-2024-000123 到哪了？",
    "订单 ZS-9999-000999 什么状态？",
    "帮我查下订单",
    "SN-2023-8891 还在保修吗？",
    "Zoho CRM 的退款政策是什么？",  # 证据只有 Desk，应转人工
    "我要投诉，退款一直没到账",       # 直接转人工
    "你们公司有几个员工？",           # 证据不足，弃答
]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stale", action="store_true", help="模拟知识库超过 120 分钟未同步")
    ap.add_argument("--json", action="store_true", help="只输出 JSON")
    args = ap.parse_args()

    retriever = HybridRetriever()
    retriever.add_chunks(build_sample_chunks())

    synced_at = datetime.now(timezone.utc) - timedelta(hours=3) if args.stale else datetime.now(timezone.utc)
    engine = AnswerEngine(
        retriever=retriever,
        generator=StaticGenerator("需要人工确认"),  # demo：模型一律拒答，观察降级链路
        tools=MockZohoTools(),
        kb_synced_at=synced_at,
        ai_tag=True,
        ai_tag_style="suffix",
    )

    rows = []
    for q in QUESTIONS:
        res = engine.answer(q, conv_id="demo")
        rows.append({"q": q, **res.as_dict()})

    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return

    for row in rows:
        print(f"\nQ: {row['q']}")
        print(f"   → {row['decision']:8s} tier={row['tier']:<8s} intent={row['intent']:<10s} "
              f"evidence={row['evidenceScore']:.2f} {row['latencyMs']}ms")
        print(f"   {row['text']}")
        if row["issues"]:
            print(f"   issues: {', '.join(row['issues'])}")
        if row["citations"]:
            print(f"   cite: {', '.join(c['title'] or c['id'] for c in row['citations'][:2])}")


if __name__ == "__main__":
    main()
