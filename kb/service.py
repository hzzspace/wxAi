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
import logging
import os
import threading
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from wxai_kb.answer import AnswerEngine, LLMVerifier
from wxai_kb.dense import NumpyDenseIndex
from wxai_kb.llm import AnthropicGenerator, OpenAICompatGenerator, StaticGenerator
from wxai_kb.providers import ProviderConfig, build_embedder, build_generator, build_reranker
from wxai_kb.retrieve import HybridRetriever, LexicalReranker
from wxai_kb.tools import MockZohoTools
from wxai_kb.zoho import build_sample_chunks

state: dict[str, Any] = {}
log = logging.getLogger("wxai.kb")
UPLOAD_FILE = Path(__file__).resolve().parent / "data" / "uploads.jsonl"
WEB_FILE = Path(__file__).resolve().parent / "data" / "webdocs.jsonl"
WEB_STATE = Path(__file__).resolve().parent / "data" / "webdocs_state.json"
ZOHO_FILE = Path(__file__).resolve().parent / "data" / "zoho.json"


def _zoho_saved() -> dict:
    try:
        return json.loads(ZOHO_FILE.read_text("utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def _zoho_save(data: dict) -> None:
    ZOHO_FILE.parent.mkdir(parents=True, exist_ok=True)
    ZOHO_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
    try:
        import os as _os

        _os.chmod(ZOHO_FILE, 0o600)
    except OSError:
        pass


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


def _load_web() -> list:
    from wxai_kb.chunk import Chunk

    out = []
    if not WEB_FILE.exists():
        return out
    try:
        for line in WEB_FILE.read_text("utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            d = json.loads(line)
            out.append(Chunk(id=d["id"], text=d["text"], meta=d.get("meta", {})))
    except Exception:  # noqa: BLE001
        pass
    return out


def _append_web(chunks) -> None:
    WEB_FILE.parent.mkdir(parents=True, exist_ok=True)
    with WEB_FILE.open("a", encoding="utf-8") as f:
        for c in chunks:
            f.write(json.dumps({"id": c.id, "text": c.text, "meta": c.meta}, ensure_ascii=False) + "\n")


def _rewrite_web(retriever) -> None:
    """把内存里所有官方文档块重写回文件，避免重复追加导致无限膨胀。"""
    try:
        rows = [
            c
            for c in getattr(retriever, "_by_id", {}).values()
            if (c.meta or {}).get("source") == "zoho-docs"
        ]
        WEB_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = WEB_FILE.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as f:
            for c in rows:
                f.write(json.dumps({"id": c.id, "text": c.text, "meta": c.meta}, ensure_ascii=False) + "\n")
        tmp.replace(WEB_FILE)
    except Exception as exc:  # noqa: BLE001
        log.warning("官方文档索引重写失败：%s", exc)


def _load_web_state() -> dict:
    try:
        return json.loads(WEB_STATE.read_text("utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def _save_web_state(state_json: dict) -> None:
    WEB_STATE.parent.mkdir(parents=True, exist_ok=True)
    WEB_STATE.write_text(json.dumps(state_json, ensure_ascii=False), "utf-8")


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


DENSE_FILE = Path(__file__).resolve().parent / "data" / "dense.npz"


def reload(use_samples: bool = True) -> None:
    from wxai_kb.chunk import Chunk

    providers = state.get("providers") or ProviderConfig.load()
    state["providers"] = providers
    state["use_samples"] = use_samples

    generator = build_generator(providers)
    reranker = build_reranker(providers, generator) or LexicalReranker()
    retriever = HybridRetriever(reranker=reranker)
    if use_samples:
        retriever.add_chunks(build_sample_chunks())
    retriever.add_chunks(_load_uploaded())
    retriever.add_chunks(_load_web())
    state["retriever"] = retriever
    state["synced_at"] = datetime.now(timezone.utc)
    state["model"] = {
        "provider": providers.llm_provider,
        "model": providers.llm_model,
        "base_url": providers.llm_base_url,
        "has_key": bool(providers.llm_api_key),
    }

    expander = None
    if providers.expand_query and (providers.llm_provider or "static").lower() not in ("", "static"):
        from wxai_kb.expand import LLMExpander

        expander = LLMExpander(generator)

    state["engine"] = AnswerEngine(
        retriever=retriever,
        generator=generator,
        verifier=_build_verifier(),
        tools=MockZohoTools(),
        kb_synced_at=state["synced_at"],
        freshness_handoff_minutes=int(os.environ.get("WXAI_FRESHNESS_MINUTES", "1440")),
        ai_tag=os.environ.get("WXAI_AI_TAG", "1") != "0",
        min_evidence=float(os.environ.get("WXAI_MIN_EVIDENCE", "0.40")),
        expander=expander,
    )
    state["rerank"] = {
        "provider": providers.rerank_provider,
        "model": providers.rerank_model if providers.rerank_provider != "llm" else providers.llm_model,
        "llm": providers.rerank_provider == "llm",
        "expand": bool(expander),
    }

    state["dense"] = None
    if providers.embed_ready():
        embedder = build_embedder(providers)
        if embedder is not None:
            fingerprint = f"{providers.embed_provider}|{providers.embed_model}|{providers.embed_base_url}"
            dense = NumpyDenseIndex(embedder, DENSE_FILE, fingerprint)
            state["dense"] = dense
            state["embedding"] = {"status": "building", "count": dense.count()}
            snapshot = [
                Chunk(id=r.id, text=r.text, meta=r.meta) for r in retriever._by_id.values()
            ]

            def _build() -> None:
                try:
                    added = dense.ensure(snapshot)
                    if state.get("dense") is dense:
                        retriever.dense = dense
                    state["embedding"] = {
                        "status": "ready",
                        "count": dense.count(),
                        "added": added,
                        "model": providers.embed_model,
                    }
                    log.info("向量索引就绪：%d 条（新增 %d）", dense.count(), added)
                except Exception as exc:  # noqa: BLE001
                    log.warning("向量索引构建失败（降级为词面检索）：%s", exc)
                    state["embedding"] = {"status": "error", "error": str(exc)[:300]}

            threading.Thread(target=_build, name="wxai-embed", daemon=True).start()
    else:
        state["embedding"] = {"status": "disabled"}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    reload(use_samples=os.environ.get("WXAI_KB_SAMPLES", "1") != "0")
    threading.Thread(target=_web_scheduler, name="wxai-web-scheduler", daemon=True).start()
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
    dense = state.get("dense")
    if dense is not None and retriever.dense is None:
        try:
            from wxai_kb.chunk import Chunk

            snapshot = [Chunk(id=r.id, text=r.text, meta=r.meta) for r in retriever._by_id.values()]
            dense.ensure(snapshot)
            retriever.dense = dense
            state["embedding"] = {"status": "ready", "count": dense.count()}
        except Exception as exc:  # noqa: BLE001
            log.warning("上传后向量化失败：%s", exc)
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
    """清空知识库（含已上传并持久化的文档与向量）。"""
    try:
        UPLOAD_FILE.unlink(missing_ok=True)
    except OSError:
        pass
    dense = state.get("dense")
    if dense is not None:
        dense.reset()
    reload(use_samples=False)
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
    providers = state.get("providers") or ProviderConfig.load()
    providers.llm_provider = provider
    providers.llm_base_url = req.base_url or ""
    if req.api_key:
        providers.llm_api_key = req.api_key
    providers.llm_model = req.model or ""
    providers.save()
    state["providers"] = providers
    # 切换模型后重排/改写也要跟着换（都复用同一个 generator）
    reload(use_samples=bool(state.get("use_samples", False)))
    state["model"] = {
        "provider": provider,
        "model": req.model,
        "base_url": req.base_url,
        "has_key": bool(req.api_key or providers.llm_api_key),
    }
    return {"provider": provider, "model": req.model, "baseUrl": req.base_url, "hasKey": state["model"]["has_key"]}


# ---------------------------------------------------------------------------
# 供应商配置（Embedding / Rerank / LLM）与 Zoho 同步
# ---------------------------------------------------------------------------


class ProvidersRequest(BaseModel):
    embed_provider: str | None = None
    embed_base_url: str | None = None
    embed_api_key: str | None = None
    embed_model: str | None = None
    rerank_provider: str | None = None
    rerank_base_url: str | None = None
    rerank_api_key: str | None = None
    rerank_model: str | None = None
    llm_provider: str | None = None
    llm_base_url: str | None = None
    llm_api_key: str | None = None
    llm_model: str | None = None
    expand_query: bool | None = None


@app.get("/providers")
def get_providers():
    cfg: ProviderConfig = state.get("providers") or ProviderConfig.load()
    return {
        "config": cfg.masked(),
        "embedding": state.get("embedding", {"status": "disabled"}),
        "rerank": state.get("rerank", {}),
        "chunks": len(getattr(state.get("retriever"), "_by_id", {})),
        "dense": getattr(state.get("dense"), "count", lambda: 0)(),
    }


@app.post("/providers")
def set_providers(req: ProvidersRequest):
    cfg: ProviderConfig = state.get("providers") or ProviderConfig.load()
    for key, val in req.model_dump(exclude_none=True).items():
        setattr(cfg, key, val)
    cfg.save()
    state["providers"] = cfg
    reload(use_samples=bool(state.get("use_samples", False)))
    return {"config": cfg.masked(), "embedding": state.get("embedding")}


class ZohoSyncRequest(BaseModel):
    dc: str = "com"
    since: str = ""
    sources: str = "desk_kb,crm_solutions,crm_products"
    client_id: str = ""
    client_secret: str = ""
    refresh_token: str = ""
    org_id: str = ""


@app.get("/sync/status")
def sync_status():
    return state.get("sync") or {"running": False, "result": None}


@app.post("/sync/zoho")
def sync_zoho(req: ZohoSyncRequest):
    if (state.get("sync") or {}).get("running"):
        raise HTTPException(409, "同步进行中")
    from wxai_kb.zoho import ZohoConfig, ZohoSync

    saved = _zoho_saved()
    cfg = ZohoConfig(
        dc=req.dc or saved.get("dc", "com"),
        client_id=req.client_id or saved.get("client_id") or os.environ.get("ZOHO_CLIENT_ID", ""),
        client_secret=req.client_secret or saved.get("client_secret") or os.environ.get("ZOHO_CLIENT_SECRET", ""),
        refresh_token=req.refresh_token or saved.get("refresh_token") or os.environ.get("ZOHO_REFRESH_TOKEN", ""),
        org_id=req.org_id or saved.get("org_id") or os.environ.get("ZOHO_DESK_ORG_ID", ""),
    )
    if not (cfg.client_id and cfg.client_secret and cfg.refresh_token):
        raise HTTPException(400, "缺少 Zoho OAuth（client_id/client_secret/refresh_token）")
    _zoho_save(
        {
            "dc": cfg.dc,
            "client_id": cfg.client_id,
            "client_secret": cfg.client_secret,
            "refresh_token": cfg.refresh_token,
            "org_id": cfg.org_id,
            "redirect_uri": cfg.redirect_uri,
        }
    )
    sources = tuple(s.strip() for s in req.sources.split(",") if s.strip())
    state["sync"] = {"running": True, "startedAt": time.time(), "result": None}

    def _run() -> None:
        try:
            report = ZohoSync(cfg, sources=sources).sync(since=req.since)
            retriever: HybridRetriever = state["retriever"]
            retriever.add_chunks(report.chunks)
            _append_uploaded(report.chunks)
            dense = state.get("dense")
            if dense is not None and retriever.dense is None:
                from wxai_kb.chunk import Chunk

                snapshot = [Chunk(id=r.id, text=r.text, meta=r.meta) for r in retriever._by_id.values()]
                dense.ensure(snapshot)
                retriever.dense = dense
            state["synced_at"] = datetime.now(timezone.utc)
            state["engine"].kb_synced_at = state["synced_at"]
            state["sync"] = {
                "running": False,
                "finishedAt": time.time(),
                "result": {
                    "docs": len(report.docs),
                    "chunks": len(report.chunks),
                    "chunksTotal": len(getattr(retriever, "_by_id", {})),
                    "errors": report.errors[:10],
                    "summary": report.summary(),
                },
            }
        except Exception as exc:  # noqa: BLE001
            log.exception("Zoho 同步失败")
            state["sync"] = {"running": False, "finishedAt": time.time(), "error": str(exc)[:500]}

    threading.Thread(target=_run, name="wxai-zoho-sync", daemon=True).start()
    return {"started": True}


# ---------------------------------------------------------------------------
# Zoho 官方公开文档同步（无需 OAuth，推荐）
# ---------------------------------------------------------------------------


class WebSyncRequest(BaseModel):
    products: list[str] = Field(default_factory=lambda: ["desk", "crm"])
    locale: str = "auto"  # auto / zh / en
    limit: int = 300
    refresh_days: int = 0  # >0 时重新抓取 N 天前的文档，用于发现更新


@app.get("/sync/web/status")
def web_status():
    retriever = state.get("retriever")
    chunk_total = sum(
        1
        for c in getattr(retriever, "_by_id", {}).values()
        if (c.meta or {}).get("source") == "zoho-docs"
    )
    return state.get("websync") or {
        "running": False,
        "result": None,
        "docs": len(_load_web_state()),
        "chunks": chunk_total,
    }


WEB_META = Path(__file__).resolve().parent / "data" / "websync_meta.json"


def _web_meta() -> dict:
    try:
        return json.loads(WEB_META.read_text("utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def _save_web_meta(data: dict) -> None:
    try:
        WEB_META.parent.mkdir(parents=True, exist_ok=True)
        WEB_META.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
    except OSError:
        pass


def _start_web_sync(products: list[str], locale: str, limit: int, refresh_days: int) -> list:
    from wxai_kb.webdocs import ZohoDocsCrawler, docs_to_chunks, seeds_for

    products = [p.strip().lower() for p in products if p.strip()]
    seeds = seeds_for(products, locale)
    if not seeds:
        raise ValueError("这些产品没有可用的文档源")

    state["websync"] = {
        "running": True,
        "startedAt": time.time(),
        "products": products,
        "locale": locale,
        "progress": {"done": 0, "total": 0},
        "result": None,
    }
    # 记录本次尝试，避免进程重启后在间隔内反复触发全量抓取
    _save_web_meta({**_web_meta(), "lastAttemptAt": time.time()})

    def _progress(prog: dict) -> None:
        cur = state.get("websync") or {}
        cur["progress"] = prog
        state["websync"] = cur

    def _run() -> None:
        try:
            crawler = ZohoDocsCrawler()
            state_json = _load_web_state()
            acc = {"chunks": 0, "docs": 0}

            def _on_doc(doc) -> None:
                chunks = docs_to_chunks([doc])
                state["retriever"].add_chunks(chunks)
                _append_web(chunks)
                acc["chunks"] += len(chunks)
                acc["docs"] += 1
                # 每 10 篇落一次状态，进程中断也能续跑
                if acc["docs"] % 10 == 0:
                    _save_web_state(state_json)

            docs, report = crawler.sync(
                seeds,
                state_json,
                limit=max(1, min(limit, 5000)),
                refresh_days=max(0, refresh_days),
                progress=_progress,
                on_doc=_on_doc,
            )
            report.chunks = acc["chunks"]
            retriever: HybridRetriever = state["retriever"]
            _rewrite_web(retriever)
            _save_web_state(state_json)
            state["synced_at"] = datetime.now(timezone.utc)
            state["engine"].kb_synced_at = state["synced_at"]
            total_chunks = sum(
                1
                for c in getattr(retriever, "_by_id", {}).values()
                if (c.meta or {}).get("source") == "zoho-docs"
            )
            result = {**report.as_dict(), "chunksTotal": total_chunks, "docsTotal": len(state_json)}
            state["websync"] = {
                "running": False,
                "finishedAt": time.time(),
                "products": products,
                "locale": locale,
                "progress": {"done": report.fetched, "total": report.fetched},
                "result": result,
            }
            _save_web_meta({"finishedAt": time.time(), "products": products, "locale": locale, "result": result})
            log.info("官方文档同步完成：%s", report.as_dict())
        except Exception as exc:  # noqa: BLE001
            log.exception("官方文档同步失败")
            state["websync"] = {
                "running": False,
                "finishedAt": time.time(),
                "error": str(exc)[:500],
            }
            _save_web_meta({"finishedAt": time.time(), "error": str(exc)[:300]})

    threading.Thread(target=_run, name="wxai-web-sync", daemon=True).start()
    return seeds


def _web_scheduler() -> None:
    """后台定时增量同步，默认 24 小时一次（WXAI_WEB_AUTOSYNC=0 可关闭）。"""
    if os.environ.get("WXAI_WEB_AUTOSYNC", "1") == "0":
        return
    interval = float(os.environ.get("WXAI_WEB_INTERVAL_HOURS", "24"))
    products = [p.strip() for p in os.environ.get("WXAI_WEB_PRODUCTS", "desk,crm").split(",") if p.strip()]
    locale = os.environ.get("WXAI_WEB_LOCALE", "en")
    limit = int(os.environ.get("WXAI_WEB_LIMIT", "300"))
    while True:
        try:
            if not products:
                time.sleep(1800)
                continue
            meta = _web_meta()
            last = max(float(meta.get("finishedAt", 0)), float(meta.get("lastAttemptAt", 0)))
            running = bool((state.get("websync") or {}).get("running"))
            if not running and time.time() - last >= interval * 3600:
                log.info("自动同步官方文档：%s", products)
                _start_web_sync(products, locale, limit, int(interval))
        except Exception:  # noqa: BLE001
            log.exception("自动同步调度失败")
        time.sleep(1800)


@app.post("/sync/web")
def sync_web(req: WebSyncRequest):
    if (state.get("websync") or {}).get("running"):
        raise HTTPException(409, "官方文档同步进行中")
    products = [p.strip().lower() for p in req.products if p.strip()]
    if not products:
        raise HTTPException(400, "至少选择一个产品")
    try:
        seeds = _start_web_sync(products, req.locale, req.limit, req.refresh_days)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"started": True, "seeds": seeds}


@app.post("/sync/web/reset")
def web_reset():
    for p in (WEB_FILE, WEB_STATE):
        try:
            p.unlink(missing_ok=True)
        except OSError:
            pass
    reload(use_samples=bool(state.get("use_samples", False)))
    return {"ok": True}


# ---------------------------------------------------------------------------
# Zoho OAuth 向导：授权链接 -> 回调自动换 refresh_token
# ---------------------------------------------------------------------------


class ZohoAuthUrlRequest(BaseModel):
    dc: str = "com"
    client_id: str = ""
    client_secret: str = ""
    redirect_uri: str = "http://localhost:8100/sync/zoho/callback"


@app.get("/sync/zoho/config")
def zoho_config():
    saved = _zoho_saved()
    return {
        "dc": saved.get("dc", "com"),
        "client_id": saved.get("client_id", ""),
        "org_id": saved.get("org_id", ""),
        "redirect_uri": saved.get("redirect_uri", "http://localhost:8100/sync/zoho/callback"),
        "has_secret": bool(saved.get("client_secret")),
        "has_refresh": bool(saved.get("refresh_token")),
    }


@app.post("/sync/zoho/auth-url")
def zoho_auth_url(req: ZohoAuthUrlRequest):
    from wxai_kb.zoho import ZohoAuth, ZohoConfig

    saved = _zoho_saved()
    cfg = ZohoConfig(
        dc=req.dc or saved.get("dc", "com"),
        client_id=req.client_id or saved.get("client_id", ""),
        client_secret=req.client_secret or saved.get("client_secret", ""),
        redirect_uri=req.redirect_uri or saved.get("redirect_uri", ""),
    )
    if not (cfg.client_id and cfg.client_secret):
        raise HTTPException(400, "先填 Client ID / Client Secret")
    _zoho_save({**saved, "dc": cfg.dc, "client_id": cfg.client_id, "client_secret": cfg.client_secret, "redirect_uri": cfg.redirect_uri})
    return {"url": ZohoAuth(cfg).authorization_url(state="wxai")}


@app.get("/sync/zoho/callback")
def zoho_callback(code: str = "", error: str = ""):
    from fastapi.responses import HTMLResponse
    from wxai_kb.zoho import ZohoAuth, ZohoConfig

    if error or not code:
        return HTMLResponse(f"<h3>授权失败</h3><p>{error or '缺少 code'}</p>", status_code=400)
    saved = _zoho_saved()
    cfg = ZohoConfig(
        dc=saved.get("dc", "com"),
        client_id=saved.get("client_id", ""),
        client_secret=saved.get("client_secret", ""),
        redirect_uri=saved.get("redirect_uri", "http://localhost:8100/sync/zoho/callback"),
    )
    try:
        payload = ZohoAuth(cfg).exchange_code_payload(code)
    except Exception as exc:  # noqa: BLE001
        return HTMLResponse(f"<h3>换取 token 失败</h3><p>{exc}</p>", status_code=400)
    refresh = payload.get("refresh_token", "")
    if refresh:
        _zoho_save({**saved, "refresh_token": refresh})
    return HTMLResponse(
        "<h3>Zoho 授权成功</h3><p>可以关闭此页面，回到控制台点击「开始同步 Zoho 知识」。</p>"
        + ("" if refresh else "<p>未返回 refresh_token，请确认 access_type=offline 且使用了 prompt=consent。</p>")
    )


class ZohoTokenRequest(BaseModel):
    dc: str = "com"
    client_id: str = ""
    client_secret: str = ""
    redirect_uri: str = "http://localhost:8100/sync/zoho/callback"
    code: str = ""


@app.post("/sync/zoho/token")
def zoho_token(req: ZohoTokenRequest):
    from wxai_kb.zoho import ZohoAuth, ZohoConfig

    saved = _zoho_saved()
    cfg = ZohoConfig(
        dc=req.dc or saved.get("dc", "com"),
        client_id=req.client_id or saved.get("client_id", ""),
        client_secret=req.client_secret or saved.get("client_secret", ""),
        redirect_uri=req.redirect_uri or saved.get("redirect_uri", ""),
    )
    payload = ZohoAuth(cfg).exchange_code_payload(req.code.strip())
    refresh = payload.get("refresh_token", "")
    _zoho_save(
        {
            **saved,
            "dc": cfg.dc,
            "client_id": cfg.client_id,
            "client_secret": cfg.client_secret,
            "redirect_uri": cfg.redirect_uri,
            "refresh_token": refresh or saved.get("refresh_token", ""),
        }
    )
    return {"ok": True, "hasRefresh": bool(refresh or saved.get("refresh_token"))}
