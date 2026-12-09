"""混合检索：稀疏 + 稠密 + RRF 融合 + 可选重排。

设计目标：
1. **离线可跑**：没有任何模型/服务时，稀疏索引 + 词面重排也能工作。
2. **生产可换**：dense 用 bge-m3（1024 维），重排用 bge-reranker-v2-m3，
   通过 ``Embedder`` / ``DenseIndex`` / ``Reranker`` 三个协议替换，不改调用方。
3. **可解释**：每个结果保留来源、标题、URL、融合分与重排分。

Qdrant 采用 REST 调用，避免强制安装 qdrant-client。生产建议：

    chunks ──bge-m3──▶ Qdrant(dense) ─┐
           └─BM25/sparse─────────────┼─▶ RRF ─▶ bge-reranker ─▶ top_k
"""

from __future__ import annotations

import math
import re
import uuid
from dataclasses import dataclass, field, replace
from typing import Iterable, Protocol, Sequence

from .chunk import Chunk
from .store import InMemoryIndex, tokens

RRF_K = 60
_TOKEN_RE = re.compile(r"[a-zA-Z0-9_]+|[\u4e00-\u9fff]")


@dataclass
class RetrievedChunk:
    id: str
    text: str
    score: float = 0.0
    title: str = ""
    source: str = ""
    url: str = ""
    modified: str = ""
    meta: dict = field(default_factory=dict)

    def snippet(self, limit: int = 120) -> str:
        t = self.text.strip().replace("\n", " ")
        return t if len(t) <= limit else t[:limit] + "…"

    def citation(self) -> dict:
        return {
            "id": self.id,
            "title": self.title or self.id,
            "url": self.url,
            "source": self.source,
            "score": round(self.score, 4),
        }


class Embedder(Protocol):
    dimension: int

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


class DenseIndex(Protocol):
    def upsert(self, chunks: Iterable[Chunk]) -> None: ...

    def search(self, query: str, k: int) -> list[RetrievedChunk]: ...


class Reranker(Protocol):
    def rerank(self, query: str, docs: Sequence[RetrievedChunk]) -> list[float]: ...


class LexicalReranker:
    """无模型的词面重排。返回 0~1 覆盖率，作为弱证据分数。

    中文按「字覆盖率 + 二元组覆盖率」加权：短问句改写（退款几天到账 vs
    退款将在 7 个工作日内退回）也能命中。生产换成 bge-reranker-v2-m3。
    """

    _UNIT_RE = re.compile(r"[a-zA-Z0-9]{2,}|[\u4e00-\u9fff]")
    _ZH_RE = re.compile(r"[\u4e00-\u9fff]+")

    @classmethod
    def _units(cls, text: str) -> set[str]:
        return set(cls._UNIT_RE.findall(text.lower()))

    @classmethod
    def _bigrams(cls, text: str) -> set[str]:
        out: set[str] = set()
        for run in cls._ZH_RE.findall(text.lower()):
            out.update(run[i : i + 2] for i in range(len(run) - 1))
        return out

    def rerank(self, query: str, docs: Sequence[RetrievedChunk]) -> list[float]:
        q_units = self._units(query)
        q_bigrams = self._bigrams(query)
        if not q_units:
            return [0.0 for _ in docs]
        out: list[float] = []
        for d in docs:
            sample = d.text[:2000]
            unit_cov = len(q_units & self._units(sample)) / len(q_units)
            bigram_cov = (
                len(q_bigrams & self._bigrams(sample)) / len(q_bigrams) if q_bigrams else 0.0
            )
            out.append(round(min(1.0, unit_cov * 0.7 + bigram_cov * 0.3), 4))
        return out


class HttpReranker:
    """调用本地 bge-reranker 服务（POST /rerank）。

    请求：``{"query": "...", "documents": ["...", ...]}``
    响应：``{"scores": [0.91, 0.42, ...]}``（sigmoid 后的 0~1）
    """

    def __init__(self, url: str = "http://127.0.0.1:8102/rerank", timeout: float = 5.0):
        self.url = url
        self.timeout = timeout

    def rerank(self, query: str, docs: Sequence[RetrievedChunk]) -> list[float]:
        import httpx

        if not docs:
            return []
        resp = httpx.post(
            self.url,
            json={"query": query, "documents": [d.text for d in docs]},
            timeout=self.timeout,
        )
        resp.raise_for_status()
        scores = resp.json().get("scores", [])
        if len(scores) != len(docs):
            raise ValueError(f"reranker returned {len(scores)} scores for {len(docs)} docs")
        return [float(s) for s in scores]


class QdrantDenseIndex:
    """Qdrant REST 适配器（bge-m3）。

    ``collection`` 需预先创建，向量维度 = embedder.dimension，距离 Cosine。
    """

    def __init__(
        self,
        embedder: Embedder,
        base_url: str = "http://127.0.0.1:6333",
        collection: str = "zoho_kb",
        api_key: str | None = None,
        timeout: float = 10.0,
    ):
        self.embedder = embedder
        self.base_url = base_url.rstrip("/")
        self.collection = collection
        self.api_key = api_key
        self.timeout = timeout

    def _headers(self) -> dict:
        return {"api-key": self.api_key} if self.api_key else {}

    def upsert(self, chunks: Iterable[Chunk]) -> None:
        import httpx

        chunks = list(chunks)
        if not chunks:
            return
        vectors = self.embedder.embed_documents([c.text for c in chunks])
        points = []
        for c, vec in zip(chunks, vectors):
            pid = str(uuid.uuid5(uuid.NAMESPACE_URL, c.id))
            payload = {
                "text": c.text,
                "doc_id": c.meta.get("doc_id", ""),
                "title": c.meta.get("title", ""),
                "url": c.meta.get("url", ""),
                "source": c.meta.get("source", ""),
                "modified": c.meta.get("modified", ""),
                **{k: v for k, v in c.meta.items() if isinstance(v, (str, int, float, bool))},
            }
            points.append({"id": pid, "vector": vec, "payload": payload})
        resp = httpx.put(
            f"{self.base_url}/collections/{self.collection}/points?wait=true",
            json={"points": points},
            headers=self._headers(),
            timeout=self.timeout,
        )
        resp.raise_for_status()

    def search(self, query: str, k: int) -> list[RetrievedChunk]:
        import httpx

        resp = httpx.post(
            f"{self.base_url}/collections/{self.collection}/points/search",
            json={
                "vector": self.embedder.embed_query(query),
                "limit": k,
                "with_payload": True,
            },
            headers=self._headers(),
            timeout=self.timeout,
        )
        resp.raise_for_status()
        out: list[RetrievedChunk] = []
        for p in resp.json().get("result", []):
            pl = p.get("payload") or {}
            out.append(
                RetrievedChunk(
                    id=str(p.get("id")),
                    text=pl.get("text", ""),
                    score=float(p.get("score", 0.0)),
                    title=pl.get("title", ""),
                    source=pl.get("source", ""),
                    url=pl.get("url", ""),
                    modified=pl.get("modified", ""),
                    meta={k: v for k, v in pl.items() if k != "text"},
                )
            )
        return out


class HybridRetriever:
    """混合检索器。

    用法::

        r = HybridRetriever()
        r.add_chunks([Chunk(id="a", text="退款 7 个工作日原路退回", meta={...})])
        hits = r.search("退款多久到账", k=5)
    """

    def __init__(
        self,
        dense: DenseIndex | None = None,
        reranker: Reranker | None = None,
        candidate_k: int = 20,
        sparse_weight: float = 1.0,
        dense_weight: float = 1.0,
        rrf_k: int = RRF_K,
    ):
        self.dense = dense
        self.reranker = reranker or LexicalReranker()
        self.candidate_k = candidate_k
        self.sparse_weight = sparse_weight
        self.dense_weight = dense_weight
        self.rrf_k = rrf_k
        self._sparse = InMemoryIndex()
        self._by_id: dict[str, RetrievedChunk] = {}

    # -- 写入 ---------------------------------------------------------------
    def add_chunks(self, chunks: Iterable[Chunk]) -> None:
        chunks = list(chunks)
        for c in chunks:
            meta = c.meta or {}
            rc = RetrievedChunk(
                id=c.id,
                text=c.text,
                title=str(meta.get("title", "")),
                source=str(meta.get("source", "")),
                url=str(meta.get("url", "")),
                modified=str(meta.get("modified", "")),
                meta=meta,
            )
            if c.id in self._by_id:
                # 幂等更新：稀疏索引内部按 id 覆盖
                self._by_id[c.id] = rc
            else:
                self._by_id[c.id] = rc
            self._sparse.add(c.id, f"{rc.title}\n{c.text}", meta)
        if self.dense is not None:
            self.dense.upsert(chunks)

    # -- 检索 ---------------------------------------------------------------
    def search(self, query: str, k: int = 5, min_score: float = 0.0, rerank: bool = True) -> list[RetrievedChunk]:
        if not self._by_id:
            return []
        cand = self.candidate_k

        fused: dict[str, float] = {}
        sparse_hits = self._sparse.search(query, k=cand)
        for rank, h in enumerate(sparse_hits):
            fused[h.id] = fused.get(h.id, 0.0) + self.sparse_weight / (self.rrf_k + rank + 1)

        if self.dense is not None:
            try:
                dense_hits = self.dense.search(query, k=cand)
            except Exception:
                dense_hits = []
            for rank, d in enumerate(dense_hits):
                fused[d.id] = fused.get(d.id, 0.0) + self.dense_weight / (self.rrf_k + rank + 1)
                if d.id not in self._by_id:
                    self._by_id[d.id] = d
                    self._sparse.add(d.id, f"{d.title}\n{d.text}", d.meta)

        if not fused:
            return []

        ordered = sorted(fused.items(), key=lambda kv: kv[1], reverse=True)[:cand]
        docs: list[RetrievedChunk] = []
        for cid, score in ordered:
            base = self._by_id.get(cid)
            if base is None:
                continue
            docs.append(replace(base, score=score))

        if self.reranker is not None and rerank:
            try:
                scores = self.reranker.rerank(query, docs)
                docs = [replace(d, score=float(s)) for d, s in zip(docs, scores)]
                docs.sort(key=lambda d: d.score, reverse=True)
            except Exception:
                # 重排失败时保留 RRF 顺序，但分数归一到 0~1，便于阈值判断
                top = docs[0].score or 1.0
                docs = [replace(d, score=d.score / top) for d in docs]

        if min_score > 0:
            docs = [d for d in docs if d.score >= min_score]
        return docs[:k]


def token_overlap(query: str, text: str) -> float:
    q = set(tokens(query))
    if not q:
        return 0.0
    return len(q & set(tokens(text))) / len(q)
