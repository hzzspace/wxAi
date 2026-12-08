"""极简内存检索（字符 bigram + 英文词），用于本地 demo / 单测。

生产替换为：bge-m3 dense + sparse → Qdrant 混合检索 → bge-reranker-v2-m3。
接口保持不变（add / search）。
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

TOKEN_RE = re.compile(r"[a-zA-Z0-9_]+|[\u4e00-\u9fff]")


def tokens(text: str) -> list[str]:
    text = text.lower()
    parts = TOKEN_RE.findall(text)
    out: list[str] = []
    for p in parts:
        if p.isascii():
            out.append(p)
        else:
            out.append(p)
    # 中文 bigram
    zh = [p for p in parts if not p.isascii()]
    for a, b in zip(zh, zh[1:]):
        out.append(a + b)
    return out


@dataclass
class Hit:
    id: str
    text: str
    meta: dict
    score: float


class InMemoryIndex:
    def __init__(self) -> None:
        self.docs: list[dict] = []
        self.df: dict[str, int] = {}
        self._n = 0

    def add(self, doc_id: str, text: str, meta: dict | None = None) -> None:
        toks = tokens(text)
        tf: dict[str, int] = {}
        for t in toks:
            tf[t] = tf.get(t, 0) + 1
        entry = {"id": doc_id, "text": text, "meta": meta or {}, "tf": tf, "len": len(toks)}

        # 同 id 覆盖：先扣掉旧的 df 计数，保证增量更新不产生重复文档
        for i, d in enumerate(self.docs):
            if d["id"] == doc_id:
                for t in d["tf"]:
                    self.df[t] -= 1
                    if self.df[t] <= 0:
                        del self.df[t]
                self.docs[i] = entry
                for t in tf:
                    self.df[t] = self.df.get(t, 0) + 1
                return

        self.docs.append(entry)
        for t in tf:
            self.df[t] = self.df.get(t, 0) + 1
        self._n += 1

    def search(self, query: str, k: int = 5) -> list[Hit]:
        if not self.docs:
            return []
        q = tokens(query)
        if not q:
            return []
        n = self._n or 1
        avg = sum(d["len"] for d in self.docs) / n or 1
        hits: list[Hit] = []
        for d in self.docs:
            score = 0.0
            for t in q:
                if t not in d["tf"]:
                    continue
                df = self.df.get(t, 1)
                idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
                f = d["tf"][t]
                denom = f + 1.5 * (1 - 0.75 + 0.75 * d["len"] / avg)
                score += idf * (f * 2.5) / denom
            norm = score / math.sqrt(len(q))
            if norm > 0:
                hits.append(Hit(d["id"], d["text"], d["meta"], round(norm, 4)))
        hits.sort(key=lambda x: x.score, reverse=True)
        return hits[:k]
