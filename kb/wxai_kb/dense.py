"""本地稠密向量索引（numpy），持久化到 kb/data。

不依赖 Qdrant/FAISS：几万条以内 cosine 暴力检索足够快（毫秒级），
同时把向量落盘，重启后不用重新花钱 embedding。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Iterable, Sequence

from .chunk import Chunk
from .retrieve import RetrievedChunk

log = logging.getLogger("wxai.dense")


class NumpyDenseIndex:
    def __init__(self, embedder, path: Path, fingerprint: str = ""):
        self.embedder = embedder
        self.path = Path(path)
        self.fingerprint = fingerprint
        self.ids: list[str] = []
        self.by_id: dict[str, int] = {}
        self.mat = None
        self._load()

    # ------------------------------------------------------------------ 持久化
    def _meta_path(self) -> Path:
        return self.path.with_suffix(".json")

    def _load(self) -> None:
        import numpy as np

        if not self.path.exists() or not self._meta_path().exists():
            return
        try:
            meta = json.loads(self._meta_path().read_text("utf-8"))
            if self.fingerprint and meta.get("fingerprint") not in ("", self.fingerprint):
                log.info("向量模型变化，忽略旧索引")
                return
            data = np.load(self.path, allow_pickle=True)
            ids = list(data["ids"])
            mat = np.asarray(data["mat"], dtype="float32")
            if len(ids) != mat.shape[0]:
                return
            self.ids = [str(i) for i in ids]
            self.mat = mat
            self.by_id = {cid: i for i, cid in enumerate(self.ids)}
            log.info("已加载向量索引 %d 条", len(self.ids))
        except Exception as exc:  # noqa: BLE001
            log.warning("向量索引加载失败：%s", exc)
            self.ids, self.by_id, self.mat = [], {}, None

    def _save(self) -> None:
        import numpy as np

        if not self.ids or self.mat is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(self.path, ids=np.array(self.ids), mat=self.mat)
        self._meta_path().write_text(
            json.dumps({"fingerprint": self.fingerprint, "count": len(self.ids), "dim": int(self.mat.shape[1])}, ensure_ascii=False),
            "utf-8",
        )

    # ------------------------------------------------------------------ 写入
    def reset(self) -> None:
        self.ids, self.by_id, self.mat = [], {}, None
        for p in (self.path, self._meta_path()):
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass

    def ensure(self, chunks: Iterable[Chunk]) -> int:
        """确保 chunks 都有向量；删除已不存在的 chunk；返回新嵌入数量。"""
        import numpy as np

        chunks = list(chunks)
        alive = {c.id for c in chunks}
        if self.ids and any(i not in alive for i in self.ids):
            keep = [i for i, cid in enumerate(self.ids) if cid in alive]
            self.mat = self.mat[keep] if self.mat is not None and len(keep) else None
            self.ids = [self.ids[i] for i in keep]
            self.by_id = {cid: i for i, cid in enumerate(self.ids)}

        missing = [c for c in chunks if c.id not in self.by_id]
        if not missing:
            return 0
        added = 0
        step = 32
        for start in range(0, len(missing), step):
            batch = missing[start : start + step]
            vecs = self.embedder.embed_documents([c.text for c in batch])
            arr = np.asarray(vecs, dtype="float32")
            norms = np.linalg.norm(arr, axis=1, keepdims=True)
            arr = arr / np.maximum(norms, 1e-8)
            if self.mat is None:
                self.mat = arr
            else:
                self.mat = np.vstack([self.mat, arr])
            for c in batch:
                self.by_id[c.id] = len(self.ids)
                self.ids.append(c.id)
            added += len(batch)
            self._save()
        return added

    def upsert(self, chunks: Iterable[Chunk]) -> None:
        # HybridRetriever.add_chunks 会调用；增量补向量
        try:
            self.ensure(chunks)
        except Exception as exc:  # noqa: BLE001
            log.warning("向量写入失败（继续用词面检索）：%s", exc)

    # ------------------------------------------------------------------ 检索
    def search(self, query: str, k: int) -> list[RetrievedChunk]:
        import numpy as np

        if self.mat is None or not self.ids:
            return []
        vec = np.asarray(self.embedder.embed_query(query), dtype="float32")
        norm = float(np.linalg.norm(vec))
        if norm <= 0:
            return []
        sims = self.mat @ (vec / norm)
        idx = np.argsort(-sims)[: max(1, k)]
        return [RetrievedChunk(id=self.ids[int(i)], text="", score=float(sims[int(i)])) for i in idx]

    def count(self) -> int:
        return len(self.ids)
