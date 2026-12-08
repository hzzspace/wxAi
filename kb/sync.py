"""Zoho KB 增量同步 CLI。

    # 不联网自检
    python sync.py --dry-run --out kb.sample.jsonl

    # 真实同步（先在环境变量配置 OAuth）
    set ZOHO_CLIENT_ID=...
    set ZOHO_CLIENT_SECRET=...
    set ZOHO_REFRESH_TOKEN=...
    set ZOHO_DESK_ORG_ID=...
    python sync.py --dc com --since 2026-11-01T00:00:00Z --out kb.jsonl
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from wxai_kb.chunk import Chunk, html_to_text, chunk_text
from wxai_kb.zoho import SAMPLE_DOCS, ZohoConfig, ZohoSync


def write_jsonl(chunks: list[Chunk], out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as f:
        for c in chunks:
            f.write(json.dumps({"id": c.id, "text": c.text, "meta": c.meta}, ensure_ascii=False) + "\n")


def dry_run_chunks() -> list[Chunk]:
    chunks: list[Chunk] = []
    for doc in SAMPLE_DOCS:
        chunks.extend(
            chunk_text(
                html_to_text(doc.html),
                doc_id=doc.id,
                meta={"doc_id": doc.id, "title": doc.title, "url": doc.url, "source": doc.source, "modified": doc.modified},
            )
        )
    return chunks


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dc", default="com", choices=["com", "eu", "in", "com.au", "jp", "ca", "com.cn"])
    ap.add_argument("--since", default="", help="ISO 时间，仅拉取该时间之后修改的文档")
    ap.add_argument("--sources", default="desk_kb,crm_solutions,crm_products")
    ap.add_argument("--out", default="kb.jsonl")
    ap.add_argument("--dry-run", action="store_true", help="使用内置样例，不联网")
    args = ap.parse_args()

    out = Path(args.out)
    if args.dry_run:
        chunks = dry_run_chunks()
        write_jsonl(chunks, out)
        print(f"[dry-run] {len(chunks)} chunks → {out}")
        return

    cfg = ZohoConfig(dc=args.dc)
    sync = ZohoSync(cfg, sources=tuple(s.strip() for s in args.sources.split(",") if s.strip()))
    report = sync.sync(since=args.since)
    write_jsonl(report.chunks, out)
    print(json.dumps(report.summary(), ensure_ascii=False, indent=2))
    for err in report.errors[:10]:
        print("ERR", err)
    print(f"→ {out}")


if __name__ == "__main__":
    main()
