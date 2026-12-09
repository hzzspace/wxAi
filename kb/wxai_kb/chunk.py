"""Zoho KB 文本清洗与分块。纯标准库，无外部依赖。"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field


TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"[ \t\u00a0]+")


def html_to_text(raw: str) -> str:
    """把 Zoho KB 的 HTML 转成保留结构的纯文本。"""
    s = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", raw)
    s = re.sub(r"(?i)<br\s*/?>", "\n", s)
    s = re.sub(r"(?i)</t[dh]\s*>", " | ", s)
    s = re.sub(r"(?i)<li[^>]*>", "\n- ", s)
    s = re.sub(r"(?i)</li\s*>", "\n", s)
    s = re.sub(r"(?i)</?(p|div|section|article|tr|h[1-6])[^>]*>", "\n", s)
    s = TAG_RE.sub(" ", s)
    s = html.unescape(s)
    s = WS_RE.sub(" ", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return "\n".join(line.strip() for line in s.splitlines()).strip()


def split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[。！？!?；;])\s*|\n+", text)
    return [p.strip() for p in parts if p.strip()]


@dataclass
class Chunk:
    id: str
    text: str
    meta: dict = field(default_factory=dict)


def chunk_text(
    text: str,
    doc_id: str,
    meta: dict | None = None,
    max_chars: int = 600,
    overlap: int = 80,
) -> list[Chunk]:
    """按段落/句子聚合到 max_chars，保留语义边界。"""
    meta = meta or {}
    paras = [p.strip() for p in text.split("\n") if p.strip()]
    chunks: list[Chunk] = []
    buf = ""
    idx = 0

    def flush() -> None:
        nonlocal buf, idx
        if not buf.strip():
            return
        chunks.append(Chunk(id=f"{doc_id}_c{idx}", text=buf.strip(), meta=dict(meta)))
        idx += 1
        buf = buf[-overlap:] if overlap and len(buf) > overlap else ""

    for p in paras:
        if len(p) > max_chars:
            flush()
            for sent in split_sentences(p):
                if len(buf) + len(sent) + 1 > max_chars:
                    flush()
                buf += sent + "\n"
        elif len(buf) + len(p) + 1 > max_chars:
            flush()
            buf += p + "\n"
        else:
            buf += p + "\n"
    flush()
    return chunks
