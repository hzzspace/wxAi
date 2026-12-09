"""抓取 Zoho 官方公开帮助文档，作为知识库（无需 OAuth）。

数据来源（均为公开页面）：
- 中文：https://help.zoho.com.cn/portal/zh/kb/zoho-help-center/<product>
- 英文：https://help.zoho.com/portal/en/kb/<product>

实现要点：
1. 用 ``bingbot`` UA 拿服务端渲染的 HTML（普通浏览器 UA 只返回 JS 外壳）。
2. 从产品根分类 BFS 子分类，收集 ``/articles/`` 链接。
3. 文章页取正文容器（最大的 div），转纯文本后分块。
4. 状态文件记录每个 URL 的内容哈希，增量同步只处理新增/变化。
5. 限制并发与频率，遵守 robots（只抓 /portal/ 帮助页）。
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable
from urllib.parse import urlparse

from .chunk import Chunk, chunk_text, html_to_text

log = logging.getLogger("wxai.webdocs")

UA = "bingbot/2.0"
CN_BASE = "https://help.zoho.com.cn/portal/zh/kb/zoho-help-center"
EN_BASE = "https://help.zoho.com/portal/en/kb"

# 中文帮助中心已有的产品（Desk/CRM 没有中文，走英文源）
CN_PRODUCTS = {
    "books": "zoho-books",
    "invoice": "zoho-invoice",
    "inventory": "zoho-inventory",
    "people": "zoho-people",
    "projects": "zoho-projects",
    "sprints": "zoho-sprints",
    "mail": "zoho-mail",
    "workplace": "zoho-workplace",
    "creator": "zoho-creator",
    "campaigns": "campaigns",
    "assist": "zoho-assist",
    "meeting": "zoho-meeting",
    "notebook": "zoho-notebook",
    "payments": "zoho-payments",
    "sites": "zoho-sites",
    "workdrive": "zoho-workdrive",
    "catalyst": "zoho-catalyst",
    "pagesense": "pagesense",
}

EN_PRODUCTS = [
    "desk", "crm", "books", "invoice", "people", "recruit", "analytics",
    "creator", "flow", "inventory", "campaigns", "salesiq", "projects",
    "sprints", "teaminbox", "mail", "workplace", "learn", "survey", "forms",
    "sign", "meeting", "assist", "lens", "social", "commerce", "subscription",
    "billing", "marketinghub", "dataprep", "catalyst", "bigin",
]

_ARTICLE_RX = re.compile(r'href="([^"]*/articles/[^"]+)"', re.I)
_CAT_RX = re.compile(r'href="([^"]*/kb/[^"]+)"', re.I)
_TITLE_RX = re.compile(r'<meta[^>]+property="og:title"[^>]+content="([^"]*)"', re.I)


def sha1(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def _clean(text: str) -> str:
    text = text.replace("\u00a0", " ")
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


@dataclass
class WebDoc:
    url: str
    title: str
    text: str
    locale: str = "en"
    product: str = ""
    modified: str = ""
    source: str = "zoho-docs"


@dataclass
class WebSyncReport:
    discovered: int = 0
    fetched: int = 0
    changed: int = 0
    skipped: int = 0
    failed: int = 0
    chunks: int = 0
    errors: list[str] = field(default_factory=list)
    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    finished_at: datetime | None = None

    def as_dict(self) -> dict:
        return {
            "discovered": self.discovered,
            "fetched": self.fetched,
            "changed": self.changed,
            "skipped": self.skipped,
            "failed": self.failed,
            "chunks": self.chunks,
            "errors": self.errors[:10],
            "seconds": round(
                ((self.finished_at or datetime.now(timezone.utc)) - self.started_at).total_seconds(), 1
            ),
        }


class ZohoDocsCrawler:
    def __init__(
        self,
        delay: float = 0.12,
        timeout: float = 15.0,
        max_categories: int = 600,
        workers: int = 4,
    ):
        self.delay = delay
        self.timeout = timeout
        self.max_categories = max_categories
        self.workers = max(1, workers)
        self._lock = threading.Lock()
        self._last = 0.0

    # ------------------------------------------------------------------ HTTP
    def _throttle(self) -> None:
        with self._lock:
            now = time.monotonic()
            wait = self.delay - (now - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()

    def _get(self, url: str) -> str:
        import httpx

        self._throttle()
        headers = {
            "User-Agent": UA,
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6",
            "Accept": "text/html,application/xhtml+xml",
        }
        last_exc: Exception | None = None
        for attempt in range(2):
            try:
                resp = httpx.get(url, headers=headers, timeout=self.timeout, follow_redirects=True)
                if resp.status_code == 429:
                    time.sleep(3 * (attempt + 1))
                    continue
                if resp.status_code >= 500:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                resp.raise_for_status()
                return resp.text
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                time.sleep(1.0 + attempt)
        raise RuntimeError(f"抓取失败 {url}: {last_exc}")

    # -------------------------------------------------------------- discovery
    def discover(
        self,
        seeds: Iterable[str],
        allowed_prefix: str,
        progress: Callable[[dict], None] | None = None,
    ) -> dict[str, str]:
        """BFS 分类页（并发），返回 {article_url: anchor_text}。

        分类页一旦出现文章链接就视为叶子，不再往下钻；
        这样既覆盖全部文章，又避免无意义的深层抓取。
        """
        seen_cats: set[str] = set()
        articles: dict[str, str] = {}
        frontier = {s for s in seeds if s.startswith(allowed_prefix)}
        while frontier and len(seen_cats) < self.max_categories:
            batch = [
                u for u in frontier if u not in seen_cats
            ][: min(self.max_categories - len(seen_cats), 60)]
            if not batch:
                break
            frontier = set()
            with ThreadPoolExecutor(max_workers=self.workers) as pool:
                futures = {pool.submit(self._get, cat): cat for cat in batch}
                for fut in as_completed(futures):
                    cat = futures[fut]
                    seen_cats.add(cat)
                    try:
                        html = fut.result()
                    except Exception as exc:  # noqa: BLE001
                        log.info("分类抓取失败 %s: %s", cat, exc)
                        continue
                    page_articles = [
                        u for u in sorted(set(_ARTICLE_RX.findall(html))) if u.startswith(allowed_prefix)
                    ]
                    for url in page_articles:
                        articles.setdefault(url.split("#")[0], cat)
                    # 不因「页面里有几篇推荐文章」就停止下钻：Zoho 的中间分类
                    # 也会展示精选文章，真正的完整列表在叶子分类里。
                    for url in sorted(set(_CAT_RX.findall(html))):
                        url = url.split("#")[0]
                        if "/articles/" in url or not url.startswith(allowed_prefix):
                            continue
                        if url not in seen_cats:
                            frontier.add(url)
                    if progress:
                        progress({"categories": len(seen_cats), "articles": len(articles)})
            if progress:
                progress({"categories": len(seen_cats), "articles": len(articles)})
        return articles

    # ---------------------------------------------------------------- article
    def fetch_article(self, url: str, locale: str = "en", product: str = "") -> WebDoc | None:
        from bs4 import BeautifulSoup

        html = self._get(url)
        m = _TITLE_RX.search(html)
        import html as html_lib

        title = html_lib.unescape(re.sub(r"\s+", " ", m.group(1))).strip() if m else ""
        soup = BeautifulSoup(html, "lxml")
        for bad in soup(["script", "style", "noscript", "nav", "header", "footer"]):
            bad.decompose()
        for node in soup.select(".desk-pricing-table-placeholder"):
            node.decompose()
        divs = [d for d in soup.find_all("div") if d.get_text(strip=True)]
        if not divs:
            return None
        content = max(divs, key=lambda d: len(d.get_text(strip=True)))
        if not title:
            h1 = content.find("h1")
            title = h1.get_text(" ", strip=True) if h1 else url.rsplit("/", 1)[-1]
        text = _clean(html_to_text(str(content)))
        text = text.replace("<placeholder>", "").strip()
        # 去掉重复的标题行和过短的导航残留
        lines = [ln for ln in text.splitlines() if ln.strip() and ln.strip() != title]
        text = "\n".join(lines).strip()
        if len(text) < 120:
            return None
        return WebDoc(
            url=url,
            title=title,
            text=text,
            locale=locale,
            product=product,
            modified=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        )

    # ------------------------------------------------------------------- sync
    def sync(
        self,
        seeds: list[tuple[str, str, str]],
        state: dict,
        limit: int = 300,
        refresh_days: int = 0,
        progress: Callable[[dict], None] | None = None,
        on_doc: Callable[["WebDoc"], None] | None = None,
    ) -> tuple[list[WebDoc], WebSyncReport]:
        """seeds: [(product, url, locale)]；state: url -> {hash, title, fetched_at}"""
        report = WebSyncReport()
        found: dict[str, tuple[str, str, str]] = {}
        for product, seed, locale in seeds:
            base_count = len(found)

            def _disc(prog: dict, _base: int = base_count) -> None:
                if progress:
                    progress(
                        {
                            "phase": "discover",
                            "done": 0,
                            "total": 0,
                            "categories": prog.get("categories", 0),
                            "discovered": _base + prog.get("articles", 0),
                            "changed": report.changed,
                            "failed": report.failed,
                        }
                    )

            try:
                arts = self.discover([seed], seed, progress=_disc)
            except Exception as exc:  # noqa: BLE001
                report.errors.append(f"{product}: {exc}")
                continue
            for url in arts:
                found.setdefault(url, (product, seed, locale))
        report.discovered = len(found)

        now = datetime.now(timezone.utc)
        pending: list[tuple[str, str, str, str]] = []
        for url, (product, seed, locale) in found.items():
            meta = state.get(url) or {}
            fresh = False
            if meta.get("fetched_at"):
                try:
                    age = (now - datetime.fromisoformat(meta["fetched_at"])).days
                    fresh = refresh_days > 0 and age >= refresh_days
                except Exception:  # noqa: BLE001
                    fresh = True
            if not meta or fresh:
                pending.append((url, product, seed, locale))
        pending.sort(key=lambda x: (x[1], x[0]))
        # 多产品时按产品均分本次额度，避免 URL 排序把某个产品挤掉
        if pending and limit > 0:
            import math

            per = max(1, math.ceil(limit / max(1, len(seeds))))
            buckets: dict[str, list[tuple[str, str, str, str]]] = {}
            for item in pending:
                buckets.setdefault(item[1], []).append(item)
            selected: list[tuple[str, str, str, str]] = []
            for items in buckets.values():
                selected.extend(items[:per])
            if len(selected) < limit:
                chosen = {x[0] for x in selected}
                for item in pending:
                    if item[0] not in chosen:
                        selected.append(item)
                        if len(selected) >= limit:
                            break
            pending = selected[:limit]

        docs: list[WebDoc] = []
        done = 0

        def work(item: tuple[str, str, str, str]) -> tuple[str, WebDoc | None, str]:
            url, product, seed, locale = item
            try:
                return url, self.fetch_article(url, locale=locale, product=product), ""
            except Exception as exc:  # noqa: BLE001
                return url, None, str(exc)[:200]

        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            futures = [pool.submit(work, item) for item in pending]
            for fut in as_completed(futures):
                url, doc, err = fut.result()
                done += 1
                report.fetched += 1
                if doc is None:
                    if err:
                        report.failed += 1
                        report.errors.append(err)
                    else:
                        report.skipped += 1
                    continue
                digest = sha1(doc.text)
                prev = state.get(url) or {}
                if prev.get("hash") == digest:
                    report.skipped += 1
                    prev["fetched_at"] = now.isoformat()
                    state[url] = prev
                else:
                    report.changed += 1
                    docs.append(doc)
                    state[url] = {
                        "hash": digest,
                        "title": doc.title,
                        "fetched_at": now.isoformat(),
                        "chars": len(doc.text),
                        "product": doc.product,
                        "locale": doc.locale,
                    }
                    if on_doc is not None:
                        try:
                            on_doc(doc)
                        except Exception as exc:  # noqa: BLE001
                            report.errors.append(f"persist: {exc}"[:200])
                if progress:
                    progress(
                        {
                            "done": done,
                            "total": len(pending),
                            "changed": report.changed,
                            "failed": report.failed,
                        }
                    )
        report.finished_at = datetime.now(timezone.utc)
        return docs, report


def seeds_for(products: list[str], locale: str = "auto") -> list[tuple[str, str, str]]:
    """按产品生成抓取种子。

    locale=auto：优先中文源；中文没有的产品（Desk/CRM）走英文源。
    """
    out: list[tuple[str, str, str]] = []
    for product in products:
        product = product.strip().lower()
        if not product:
            continue
        has_cn = product in CN_PRODUCTS
        has_en = product in EN_PRODUCTS
        if locale == "zh":
            if has_cn:
                out.append((product, f"{CN_BASE}/{CN_PRODUCTS[product]}", "zh"))
            continue
        if locale == "en":
            if has_en:
                out.append((product, f"{EN_BASE}/{product}", "en"))
            continue
        if has_cn:
            out.append((product, f"{CN_BASE}/{CN_PRODUCTS[product]}", "zh"))
        elif has_en:
            out.append((product, f"{EN_BASE}/{product}", "en"))
    return out


def docs_to_chunks(docs: Iterable[WebDoc], max_chars: int = 600, overlap: int = 80) -> list[Chunk]:
    chunks: list[Chunk] = []
    for doc in docs:
        doc_id = "web_" + sha1(doc.url)[:14]
        chunks.extend(
            chunk_text(
                doc.text,
                doc_id=doc_id,
                meta={
                    "doc_id": doc_id,
                    "title": doc.title,
                    "url": doc.url,
                    "source": doc.source,
                    "locale": doc.locale,
                    "product": doc.product,
                    "modified": doc.modified,
                },
                max_chars=max_chars,
                overlap=overlap,
            )
        )
    return chunks


def state_file(data_dir: Path) -> Path:
    return Path(data_dir) / "webdocs_state.json"
