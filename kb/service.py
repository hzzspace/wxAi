"""Brain HTTP 服务：把 ``wxai_kb`` 暴露给 orchestrator / agent-pc。

    cd kb
    D:\\python\\python.exe -m uvicorn service:app --port 8100

默认使用内置样例知识 + 规则重排，**不联网、不调模型**，用于联调。
生产通过环境变量切换：

    WXAI_LLM_PROVIDER=anthropic|openai
    WXAI_LLM_API_KEY=...
    WXAI_LLM_MODEL=claude-sonnet-4-5
    WXAI_VERIFIER_PROVIDER=openai   # 异源校验
"""

from __future__ import annotations

import json
import os
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from wxai_kb.answer import AnswerEngine, LLMVerifier
from wxai_kb.llm import AnthropicGenerator, OpenAICompatGenerator, StaticGenerator
from wxai_kb.retrieve import HybridRetriever
from wxai_kb.tools import MockZohoTools
from wxai_kb.zoho import build_sample_chunks

state: dict[str, Any] = {}
UPLOAD_FILE = Path(__file__).resolve().parent / "data" / "uploads.jsonl"


def _load_uploaded() -> list:
    from wxai_kb.chunk import Chunk

    out = []
    if not UPLOAD_FILE.exists():
        return out
    try:
        for line in UPLOAD_FILE.read_text("utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            d = json.loads(line)
            out.append(Chunk(id=d["id"], text=d["text"], meta=d.get("meta", {})))
    except Exception:  # noqa: BLE001
        pass
    return out


def _append_uploaded(chunks) -> None:
    UPLOAD_FILE.parent.mkdir(parents=True, exist_ok=True)
    with UPLOAD_FILE.open("a", encoding="utf-8") as f:
        for c in chunks:
            f.write(json.dumps({"id": c.id, "text": c.text, "meta": c.meta}, ensure_ascii=False) + "\n")


def _build_generator():
    provider = os.environ.get("WXAI_LLM_PROVIDER", "").lower()
    if provider == "anthropic":
        return AnthropicGenerator(
            api_key=os.environ.get("WXAI_LLM_API_KEY", ""),
            model=os.environ.get("WXAI_LLM_MODEL", "claude-sonnet-4-5"),
        )
    if provider in {"openai", "deepseek", "compatible"}:
        return OpenAICompatGenerator(
            base_url=os.environ.get("WXAI_LLM_BASE_URL"),
            api_key=os.environ.get("WXAI_LLM_API_KEY", ""),
            model=os.environ.get("WXAI_LLM_MODEL", "gpt-4.1-mini"),
        )
    return StaticGenerator("需要人工确认")


def _build_verifier():
    provider = os.environ.get("WXAI_VERIFIER_PROVIDER", "").lower()
    if provider in {"openai", "anthropic", "compatible"}:
        key = os.environ.get("WXAI_VERIFIER_API_KEY", os.environ.get("WXAI_LLM_API_KEY", ""))
        if provider == "anthropic":
            gen = AnthropicGenerator(api_key=key, model=os.environ.get("WXAI_VERIFIER_MODEL", "claude-opus-4-5"))
        else:
            gen = OpenAICompatGenerator(
                base_url=os.environ.get("WXAI_VERIFIER_BASE_URL"),
                api_key=key,
                model=os.environ.get("WXAI_VERIFIER_MODEL", "gpt-4.1"),
            )
        return LLMVerifier(gen)
    return None


def reload(use_samples: bool = True) -> None:
    retriever = HybridRetriever()
    if use_samples:
        retriever.add_chunks(build_sample_chunks())
    retriever.add_chunks(_load_uploaded())
    state["retriever"] = retriever
    state["synced_at"] = datetime.now(timezone.utc)
    state["model"] = {
        "provider": os.environ.get("WXAI_LLM_PROVIDER", "static").lower() or "static",
        "model": os.environ.get("WXAI_LLM_MODEL", ""),
        "base_url": os.environ.get("WXAI_LLM_BASE_URL", ""),
        "has_key": bool(os.environ.get("WXAI_LLM_API_KEY")),
    }
    state["engine"] = AnswerEngine(
        retriever=retriever,
        generator=_build_generator(),
        verifier=_build_verifier(),
        tools=MockZohoTools(),
        kb_synced_at=state["synced_at"],
        freshness_handoff_minutes=int(os.environ.get("WXAI_FRESHNESS_MINUTES", "120")),
        ai_tag=os.environ.get("WXAI_AI_TAG", "1") != "0",
        min_evidence=float(os.environ.get("WXAI_MIN_EVIDENCE", "0.40")),
    )


@asynccontextmanager
async def lifespan(_app: FastAPI):
    reload(use_samples=os.environ.get("WXAI_KB_SAMPLES", "1") != "0")
    yield


app = FastAPI(title="wxAi Brain", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health():
    return {
        "status": "ok",
        "engine": "ready" if state.get("engine") else "init",
        "chunks": len(getattr(state.get("retriever"), "_by_id", {})),
        "syncedAt": state["synced_at"].isoformat() if state.get("synced_at") else None,
    }


class AnswerRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    conv_id: str | None = None
    group: str | None = None
    account: str | None = None
    history: list[dict] = Field(default_factory=list)


@app.post("/answer")
def answer(req: AnswerRequest):
    engine: AnswerEngine | None = state.get("engine")
    if engine is None:
        raise HTTPException(503, "engine not ready")
    res = engine.answer(req.question, conv_id=req.conv_id or req.group)
    data = res.as_dict()
    data["group"] = req.group
    data["account"] = req.account
    return data


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    k: int = Field(default=5, ge=1, le=20)


@app.post("/search")
def search(req: SearchRequest):
    retriever: HybridRetriever = state["retriever"]
    hits = retriever.search(req.query, k=req.k)
    return {
        "query": req.query,
        "hits": [
            {
                "id": h.id,
                "title": h.title,
                "url": h.url,
                "source": h.source,
                "score": round(h.score, 4),
                "snippet": h.snippet(160),
            }
            for h in hits
        ],
    }


class IngestRequest(BaseModel):
    chunks: list[dict]


@app.post("/ingest")
def ingest(req: IngestRequest):
    """接收 sync.py 的输出，热更新索引（生产应写 Qdrant 并原子切换别名）。"""
    from wxai_kb.chunk import Chunk

    retriever: HybridRetriever = state["retriever"]
    chunks = [Chunk(id=c["id"], text=c["text"], meta=c.get("meta", {})) for c in req.chunks]
    retriever.add_chunks(chunks)
    state["synced_at"] = datetime.now(timezone.utc)
    state["engine"].kb_synced_at = state["synced_at"]
    return {"ingested": len(chunks), "syncedAt": state["synced_at"].isoformat()}


# ---------------------------------------------------------------------------
# 控制台：问答测试 / 模型切换 / 知识库文件上传
# ---------------------------------------------------------------------------


class TextIngestRequest(BaseModel):
    title: str = "上传文档"
    text: str = Field(min_length=1)
    source: str = "upload"
    doc_id: str = ""


@app.post("/ingest/text")
def ingest_text(req: TextIngestRequest):
    """把一段纯文本按语义边界切块后加入索引（控制台上传 txt/md 用）。"""
    from wxai_kb.chunk import chunk_text

    retriever: HybridRetriever = state["retriever"]
    doc_id = req.doc_id.strip() or f"up_{uuid.uuid4().hex[:8]}"
    meta = {"title": req.title or doc_id, "source": req.source or "upload", "url": ""}
    chunks = chunk_text(req.text, doc_id, meta)
    retriever.add_chunks(chunks)
    _append_uploaded(chunks)
    state["synced_at"] = datetime.now(timezone.utc)
    state["engine"].kb_synced_at = state["synced_at"]
    return {
        "ingested": len(chunks),
        "docId": doc_id,
        "chunks": len(getattr(retriever, "_by_id", {})),
        "syncedAt": state["synced_at"].isoformat(),
    }


@app.post("/kb/reset")
def kb_reset():
    """清空知识库（含已上传并持久化的文档）。"""
    state["retriever"] = HybridRetriever()
    state["engine"].retriever = state["retriever"]
    try:
        UPLOAD_FILE.unlink(missing_ok=True)
    except OSError:
        pass
    state["synced_at"] = datetime.now(timezone.utc)
    state["engine"].kb_synced_at = state["synced_at"]
    return {"chunks": 0, "syncedAt": state["synced_at"].isoformat()}


class ModelRequest(BaseModel):
    provider: str = "static"  # static / openai / compatible / anthropic
    base_url: str = ""
    api_key: str = ""
    model: str = ""


@app.get("/models")
def models():
    cfg = dict(state.get("model") or {})
    return {
        "provider": cfg.get("provider", "static"),
        "model": cfg.get("model", ""),
        "baseUrl": cfg.get("base_url", ""),
        "hasKey": bool(cfg.get("has_key")),
        "chunks": len(getattr(state.get("retriever"), "_by_id", {})),
        "syncedAt": state["synced_at"].isoformat() if state.get("synced_at") else None,
        "available": [
            {"id": "static", "label": "内置提取式（不调模型，最稳）"},
            {"id": "compatible", "label": "OpenAI 兼容（DeepSeek/Ollama/vLLM）"},
            {"id": "openai", "label": "OpenAI"},
            {"id": "anthropic", "label": "Anthropic Claude"},
        ],
    }


@app.post("/model")
def set_model(req: ModelRequest):
    provider = (req.provider or "static").lower()
    if provider == "anthropic":
        gen = AnthropicGenerator(
            api_key=req.api_key or os.environ.get("WXAI_LLM_API_KEY", ""),
            model=req.model or "claude-sonnet-4-5",
        )
    elif provider in {"openai", "compatible", "deepseek"}:
        gen = OpenAICompatGenerator(
            base_url=req.base_url or os.environ.get("WXAI_LLM_BASE_URL"),
            api_key=req.api_key or os.environ.get("WXAI_LLM_API_KEY", ""),
            model=req.model or "gpt-4.1-mini",
        )
    else:
        gen = StaticGenerator("需要人工确认")
    state["engine"].generator = gen
    state["model"] = {
        "provider": provider,
        "model": req.model,
        "base_url": req.base_url,
        "has_key": bool(req.api_key or os.environ.get("WXAI_LLM_API_KEY")),
    }
    return {"provider": provider, "model": req.model, "baseUrl": req.base_url, "hasKey": state["model"]["has_key"]}
