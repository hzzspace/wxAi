"""模型/检索供应商配置：Embedding、Rerank、LLM。

设计目标：**只要填 Key 就能用**。配置文件在 ``kb/data/providers.json``（本地、
已 gitignore），也可以在服务环境变量里覆盖。

支持的供应商（都走 OpenAI 兼容 / 官方 HTTP，无需装 SDK）：

- Embedding
  - dashscope: text-embedding-v3（阿里云百炼兼容模式）
  - siliconflow: BAAI/bge-m3
  - openai: text-embedding-3-large 等
  - compatible: 任意 OpenAI 兼容 /v1/embeddings
- Rerank
  - dashscope: gte-rerank-v2
  - siliconflow: BAAI/bge-reranker-v2-m3
  - compatible: 任意 POST {base}/rerank
- LLM
  - compatible/openai/anthropic（复用 wxai_kb.llm）
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Sequence

log = logging.getLogger("wxai.providers")

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
CONFIG_FILE = DATA_DIR / "providers.json"

DASHSCOPE_EMBED = "https://dashscope.aliyuncs.com/compatible-mode/v1"
DASHSCOPE_RERANK = "https://dashscope.aliyuncs.com/api/v1/services/rerank/text-rerank/text-rerank"
SILICON_EMBED = "https://api.siliconflow.cn/v1"
SILICON_RERANK = "https://api.siliconflow.cn/v1/rerank"


@dataclass
class ProviderConfig:
    embed_provider: str = "dashscope"  # dashscope / siliconflow / openai / compatible / none
    embed_base_url: str = ""
    embed_api_key: str = ""
    embed_model: str = "text-embedding-v3"

    rerank_provider: str = "dashscope"  # dashscope / siliconflow / compatible / none
    rerank_base_url: str = ""
    rerank_api_key: str = ""
    rerank_model: str = "gte-rerank-v2"

    llm_provider: str = "static"  # static / compatible / openai / anthropic
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""

    @classmethod
    def load(cls) -> "ProviderConfig":
        cfg = cls()
        if CONFIG_FILE.exists():
            try:
                raw = json.loads(CONFIG_FILE.read_text("utf-8"))
                for k, v in raw.items():
                    if hasattr(cfg, k) and v is not None:
                        setattr(cfg, k, v)
            except Exception as exc:  # noqa: BLE001
                log.warning("providers.json 读取失败：%s", exc)
        return cfg

    def save(self) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=1), "utf-8")

    def masked(self) -> dict:
        d = asdict(self)
        for k in ("embed_api_key", "rerank_api_key", "llm_api_key"):
            v = d.get(k) or ""
            d[k] = ("***" + v[-4:]) if len(v) > 4 else ("***" if v else "")
        return d

    def embed_ready(self) -> bool:
        return self.embed_provider not in ("", "none") and bool(self.embed_api_key or self.embed_base_url)

    def rerank_ready(self) -> bool:
        return self.rerank_provider not in ("", "none") and bool(self.rerank_api_key or self.rerank_base_url)


def _post_json(url: str, payload: dict, api_key: str, timeout: float = 30.0) -> dict:
    import httpx

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    resp = httpx.post(url, json=payload, headers=headers, timeout=timeout)
    resp.raise_for_status()
    return resp.json()


class OpenAIEmbedder:
    """OpenAI 兼容的 /embeddings（DashScope 兼容模式、SiliconFlow、OpenAI 都适用）。"""

    def __init__(self, base_url: str, api_key: str, model: str, batch: int = 10):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.batch = max(1, batch)
        self.dimension = 0

    def _embed(self, texts: Sequence[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), self.batch):
            chunk = list(texts[i : i + self.batch])
            data = _post_json(
                f"{self.base_url}/embeddings",
                {"model": self.model, "input": chunk, "encoding_format": "float"},
                self.api_key,
            )
            rows = sorted(data.get("data") or [], key=lambda r: int(r.get("index", 0)))
            if len(rows) != len(chunk):
                raise RuntimeError(f"embedding 返回 {len(rows)} 条，期望 {len(chunk)}")
            for r in rows:
                vec = [float(x) for x in r.get("embedding") or []]
                if not vec:
                    raise RuntimeError("embedding 为空")
                if not self.dimension:
                    self.dimension = len(vec)
                out.append(vec)
        return out

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return self._embed(texts)

    def embed_query(self, text: str) -> list[float]:
        return self._embed([text])[0]


class ApiReranker:
    """百炼 / SiliconFlow 的 rerank HTTP 接口，返回与 docs 对齐的分数。"""

    def __init__(self, provider: str, base_url: str, api_key: str, model: str, timeout: float = 20.0):
        self.provider = provider
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    def rerank(self, query: str, docs: Sequence) -> list[float]:
        texts = [d.text for d in docs]
        if not texts:
            return []
        if self.provider == "dashscope":
            url = self.base_url or DASHSCOPE_RERANK
            data = _post_json(
                url,
                {
                    "model": self.model or "gte-rerank-v2",
                    "input": {"query": query, "documents": texts},
                    "parameters": {"return_documents": False, "top_n": len(texts)},
                },
                self.api_key,
                self.timeout,
            )
            rows = ((data.get("output") or {}).get("results")) or []
        else:
            url = (self.base_url or SILICON_RERANK).rstrip("/")
            if not url.endswith("/rerank"):
                url = f"{url}/rerank"
            data = _post_json(
                url,
                {"model": self.model or "BAAI/bge-reranker-v2-m3", "query": query, "documents": texts, "top_n": len(texts)},
                self.api_key,
                self.timeout,
            )
            rows = data.get("results") or []
        scores = [0.0] * len(texts)
        for row in rows:
            try:
                idx = int(row.get("index", row.get("document_index", 0)))
            except (TypeError, ValueError):
                continue
            if 0 <= idx < len(scores):
                scores[idx] = float(row.get("relevance_score", row.get("score", 0.0)))
        return scores


def build_embedder(cfg: ProviderConfig) -> OpenAIEmbedder | None:
    if not cfg.embed_ready():
        return None
    provider = cfg.embed_provider.lower()
    if provider == "dashscope":
        base = cfg.embed_base_url or DASHSCOPE_EMBED
        model = cfg.embed_model or "text-embedding-v3"
    elif provider == "siliconflow":
        base = cfg.embed_base_url or SILICON_EMBED
        model = cfg.embed_model or "BAAI/bge-m3"
    else:
        base = cfg.embed_base_url or "https://api.openai.com/v1"
        model = cfg.embed_model or "text-embedding-3-large"
    return OpenAIEmbedder(base, cfg.embed_api_key, model)


def build_reranker(cfg: ProviderConfig):
    if not cfg.rerank_ready():
        return None
    provider = cfg.rerank_provider.lower()
    if provider == "dashscope":
        return ApiReranker("dashscope", cfg.rerank_base_url or DASHSCOPE_RERANK, cfg.rerank_api_key, cfg.rerank_model or "gte-rerank-v2")
    if provider == "siliconflow":
        return ApiReranker("siliconflow", cfg.rerank_base_url or SILICON_RERANK, cfg.rerank_api_key, cfg.rerank_model or "BAAI/bge-reranker-v2-m3")
    return ApiReranker("compatible", cfg.rerank_base_url, cfg.rerank_api_key, cfg.rerank_model)


def build_generator(cfg: ProviderConfig):
    from .llm import AnthropicGenerator, OpenAICompatGenerator, StaticGenerator

    provider = (cfg.llm_provider or "static").lower()
    if provider == "anthropic":
        return AnthropicGenerator(api_key=cfg.llm_api_key, model=cfg.llm_model or "claude-sonnet-4-5")
    if provider in {"openai", "compatible", "deepseek"}:
        return OpenAICompatGenerator(
            base_url=cfg.llm_base_url or None,
            api_key=cfg.llm_api_key,
            model=cfg.llm_model or "gpt-4.1-mini",
        )
    return StaticGenerator("需要人工确认")
