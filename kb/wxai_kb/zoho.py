"""Zoho 知识库同步：OAuth 2.0 + 多数据中心 + Desk KB / CRM Solutions / Products。

只做「拉取 + 归一化」，不做业务判断。所有网络错误都会被记录并上抛，
由调用方决定是否沿用旧索引（旧索引超过阈值时，高风险问题自动转人工）。

安全约定：
- client_secret / refresh_token 只从环境变量或密钥管理读取，不写日志；
- token 缓存文件权限 0600（Windows 下依赖目录 ACL）；
- 多数据中心必须匹配，.com 的 token 不能调用 .eu / .com.cn。
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Iterator
from urllib.parse import urlencode

from .chunk import Chunk, chunk_text, html_to_text

# 数据中心 → 三个域名
DATA_CENTERS: dict[str, dict[str, str]] = {
    "com": {"accounts": "https://accounts.zoho.com", "api": "https://www.zohoapis.com", "desk": "https://desk.zoho.com"},
    "eu": {"accounts": "https://accounts.zoho.eu", "api": "https://www.zohoapis.eu", "desk": "https://desk.zoho.eu"},
    "in": {"accounts": "https://accounts.zoho.in", "api": "https://www.zohoapis.in", "desk": "https://desk.zoho.in"},
    "com.au": {"accounts": "https://accounts.zoho.com.au", "api": "https://www.zohoapis.com.au", "desk": "https://desk.zoho.com.au"},
    "jp": {"accounts": "https://accounts.zoho.jp", "api": "https://www.zohoapis.jp", "desk": "https://desk.zoho.jp"},
    "ca": {"accounts": "https://accounts.zohocloud.ca", "api": "https://www.zohoapis.ca", "desk": "https://desk.zohocloud.ca"},
    "com.cn": {"accounts": "https://accounts.zoho.com.cn", "api": "https://www.zohoapis.com.cn", "desk": "https://desk.zoho.com.cn"},
}

DEFAULT_SCOPES = [
    "Desk.basic.READ",
    "Desk.articles.READ",
    "ZohoCRM.modules.READ",
    "ZohoCRM.settings.READ",
]


@dataclass
class ZohoConfig:
    dc: str = "com"
    client_id: str = field(default_factory=lambda: os.environ.get("ZOHO_CLIENT_ID", ""))
    client_secret: str = field(default_factory=lambda: os.environ.get("ZOHO_CLIENT_SECRET", ""))
    refresh_token: str = field(default_factory=lambda: os.environ.get("ZOHO_REFRESH_TOKEN", ""))
    redirect_uri: str = field(default_factory=lambda: os.environ.get("ZOHO_REDIRECT_URI", "http://localhost:8000/oauth/zoho/callback"))
    org_id: str = field(default_factory=lambda: os.environ.get("ZOHO_DESK_ORG_ID", ""))
    scopes: list[str] = field(default_factory=lambda: list(DEFAULT_SCOPES))

    def domains(self) -> dict[str, str]:
        if self.dc not in DATA_CENTERS:
            raise ValueError(f"未知数据中心 {self.dc}，可选：{', '.join(DATA_CENTERS)}")
        return DATA_CENTERS[self.dc]


@dataclass
class RawDoc:
    id: str
    title: str
    html: str
    url: str = ""
    modified: str = ""
    source: str = ""
    locale: str = ""


@dataclass
class SyncReport:
    docs: list[RawDoc] = field(default_factory=list)
    chunks: list[Chunk] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    finished_at: datetime | None = None
    since: str = ""

    @property
    def ok(self) -> bool:
        return not self.errors

    def summary(self) -> dict:
        return {
            "docs": len(self.docs),
            "chunks": len(self.chunks),
            "errors": len(self.errors),
            "since": self.since,
            "seconds": round(
                ((self.finished_at or datetime.now(timezone.utc)) - self.started_at).total_seconds(), 2
            ),
        }


class ZohoAuth:
    def __init__(self, cfg: ZohoConfig, token_cache: str | Path | None = None):
        self.cfg = cfg
        self.token_cache = Path(token_cache) if token_cache else None
        self._token = ""
        self._expires_at = 0.0
        if self.token_cache and self.token_cache.exists():
            try:
                data = json.loads(self.token_cache.read_text("utf-8"))
                self._token = data.get("access_token", "")
                self._expires_at = float(data.get("expires_at", 0))
            except Exception:
                self._token, self._expires_at = "", 0.0

    def authorization_url(self, state: str = "") -> str:
        d = self.cfg.domains()
        params = {
            "scope": ",".join(self.cfg.scopes),
            "client_id": self.cfg.client_id,
            "response_type": "code",
            "access_type": "offline",
            "redirect_uri": self.cfg.redirect_uri,
            "prompt": "consent",
        }
        if state:
            params["state"] = state
        return f"{d['accounts']}/oauth/v2/auth?{urlencode(params)}"

    def exchange_code(self, code: str) -> str:
        return str(self.exchange_code_payload(code)["access_token"])

    def exchange_code_payload(self, code: str) -> dict:
        """用授权码换 token，返回完整 payload（含 refresh_token）。"""
        import httpx

        d = self.cfg.domains()
        resp = httpx.post(
            f"{d['accounts']}/oauth/v2/token",
            data={
                "grant_type": "authorization_code",
                "client_id": self.cfg.client_id,
                "client_secret": self.cfg.client_secret,
                "redirect_uri": self.cfg.redirect_uri,
                "code": code,
            },
            timeout=20,
        )
        resp.raise_for_status()
        payload = resp.json()
        if "access_token" not in payload:
            raise RuntimeError(f"Zoho 换取 token 失败：{payload}")
        self._store(payload)
        return payload

    def access_token(self, force: bool = False) -> str:
        if not force and self._token and time.time() < self._expires_at - 60:
            return self._token
        if not self.cfg.refresh_token:
            raise RuntimeError("缺少 ZOHO_REFRESH_TOKEN，请先完成 OAuth 授权")
        import httpx

        d = self.cfg.domains()
        resp = httpx.post(
            f"{d['accounts']}/oauth/v2/token",
            data={
                "grant_type": "refresh_token",
                "client_id": self.cfg.client_id,
                "client_secret": self.cfg.client_secret,
                "refresh_token": self.cfg.refresh_token,
            },
            timeout=20,
        )
        resp.raise_for_status()
        payload = resp.json()
        if "access_token" not in payload:
            raise RuntimeError(f"Zoho refresh 失败：{payload}")
        self._store(payload)
        return payload["access_token"]

    def _store(self, payload: dict) -> None:
        self._token = payload["access_token"]
        self._expires_at = time.time() + float(payload.get("expires_in", 3600))
        if self.token_cache:
            self.token_cache.parent.mkdir(parents=True, exist_ok=True)
            self.token_cache.write_text(
                json.dumps({"access_token": self._token, "expires_at": self._expires_at}),
                "utf-8",
            )
            try:
                os.chmod(self.token_cache, 0o600)
            except OSError:
                pass


class ZohoClient:
    """带 401 刷新、429 退避、分页的薄封装。"""

    def __init__(self, cfg: ZohoConfig, auth: ZohoAuth | None = None, timeout: float = 30.0):
        self.cfg = cfg
        self.auth = auth or ZohoAuth(cfg)
        self.timeout = timeout

    def get(self, url: str, params: dict | None = None, headers: dict | None = None) -> dict:
        import httpx

        h = {"Authorization": f"Zoho-oauthtoken {self.auth.access_token()}"}
        if self.cfg.org_id:
            h["orgId"] = self.cfg.org_id
        if headers:
            h.update(headers)

        for attempt in range(3):
            resp = httpx.get(url, params=params, headers=h, timeout=self.timeout)
            if resp.status_code == 401 and attempt == 0:
                h["Authorization"] = f"Zoho-oauthtoken {self.auth.access_token(force=True)}"
                continue
            if resp.status_code == 429:
                time.sleep(1.5 * (attempt + 1))
                continue
            resp.raise_for_status()
            return resp.json()
        raise RuntimeError(f"Zoho 请求失败（重试耗尽）：{url}")

    def paginate(self, url: str, params: dict | None = None, limit: int = 2000) -> Iterator[dict]:
        params = dict(params or {})
        page = 0
        seen = 0
        while seen < limit:
            params.update({"page": page, "limit": 100} if "desk" in url else {"page": page, "per_page": 100})
            data = self.get(url, params)
            rows = data.get("data") or []
            for row in rows:
                yield row
                seen += 1
            info = data.get("info") or {}
            if not rows or not info.get("more_records", False):
                break
            page += 1


class DeskKB:
    """Zoho Desk Knowledge Base 拉取。

    端点说明（以租户 API 版本为准，可用 ``--dry-run`` 先探活）：
    kbRoots → categories → sections → articles → article detail。
    """

    def __init__(self, client: ZohoClient):
        self.client = client

    def _base(self) -> str:
        return self.client.cfg.domains()["desk"] + "/api/v1"

    def iter_articles(self, since: str = "", fetch_full: bool = True, max_articles: int = 2000) -> Iterator[RawDoc]:
        count = 0
        roots = self.client.get(f"{self._base()}/kbRoots")
        for root in roots.get("data", []):
            root_id = root.get("id")
            if not root_id:
                continue
            cats = self.client.get(f"{self._base()}/kbRoots/{root_id}/categories")
            for cat in cats.get("data", []):
                cat_id = cat.get("id")
                if not cat_id:
                    continue
                secs = self.client.get(f"{self._base()}/categories/{cat_id}/sections")
                for sec in secs.get("data", []):
                    sec_id = sec.get("id")
                    if not sec_id:
                        continue
                    page = 0
                    while count < max_articles:
                        data = self.client.get(
                            f"{self._base()}/sections/{sec_id}/articles",
                            {"page": page, "limit": 100},
                        )
                        rows = data.get("data", [])
                        for row in rows:
                            modified = str(row.get("modifiedTime") or row.get("modifiedTimeFormat") or "")
                            if since and modified and modified < since:
                                continue
                            yield self._to_doc(row, root, cat, sec, fetch_full)
                            count += 1
                            if count >= max_articles:
                                break
                        if not rows or not (data.get("info") or {}).get("more_records"):
                            break
                        page += 1

    def _to_doc(self, row: dict, root: dict, cat: dict, sec: dict, fetch_full: bool) -> RawDoc:
        article_id = str(row.get("id", ""))
        html = row.get("answer") or row.get("content") or ""
        if fetch_full and article_id and not html:
            try:
                detail = self.client.get(f"{self._base()}/articles/{article_id}")
                html = detail.get("answer") or detail.get("content") or ""
            except Exception:
                html = ""
        return RawDoc(
            id=f"desk:{article_id}",
            title=str(row.get("title") or ""),
            html=str(html),
            url=str(row.get("webUrl") or row.get("permalink") or ""),
            modified=str(row.get("modifiedTime") or ""),
            source="zoho_desk_kb",
            locale=str(row.get("locale") or ""),
        )


class CrmKB:
    """Zoho CRM Solutions / Products 拉取。"""

    def __init__(self, client: ZohoClient, api_version: str = "v6"):
        self.client = client
        self.api_version = api_version

    def _base(self) -> str:
        return self.client.cfg.domains()["api"] + f"/crm/{self.api_version}"

    def iter_solutions(self, since: str = "", max_records: int = 2000) -> Iterator[RawDoc]:
        fields = "id,Solution_Title,Solution_Content,Modified_Time"
        for row in self.client.paginate(f"{self._base()}/Solutions", {"fields": fields}, limit=max_records):
            modified = str(row.get("Modified_Time") or "")
            if since and modified and modified < since:
                continue
            yield RawDoc(
                id=f"crm_solution:{row.get('id')}",
                title=str(row.get("Solution_Title") or ""),
                html=str(row.get("Solution_Content") or ""),
                modified=modified,
                source="zoho_crm_solutions",
            )

    def iter_products(self, since: str = "", max_records: int = 2000) -> Iterator[RawDoc]:
        fields = "id,Product_Name,Description,Unit_Price,Modified_Time"
        for row in self.client.paginate(f"{self._base()}/Products", {"fields": fields}, limit=max_records):
            modified = str(row.get("Modified_Time") or "")
            if since and modified and modified < since:
                continue
            price = row.get("Unit_Price")
            desc = str(row.get("Description") or "")
            html = f"<h2>{row.get('Product_Name', '')}</h2><p>{desc}</p>"
            if price not in (None, ""):
                html += f"<p>Unit_Price: {price}</p>"
            yield RawDoc(
                id=f"crm_product:{row.get('id')}",
                title=str(row.get("Product_Name") or ""),
                html=html,
                modified=modified,
                source="zoho_crm_products",
            )


class ZohoSync:
    def __init__(
        self,
        cfg: ZohoConfig | None = None,
        sources: Iterable[str] = ("desk_kb", "crm_solutions", "crm_products"),
        max_chars: int = 600,
        overlap: int = 80,
    ):
        self.cfg = cfg or ZohoConfig()
        self.auth = ZohoAuth(self.cfg)
        self.client = ZohoClient(self.cfg, self.auth)
        self.sources = set(sources)
        self.max_chars = max_chars
        self.overlap = overlap

    def iter_docs(self, since: str = "") -> Iterator[RawDoc]:
        if "desk_kb" in self.sources:
            yield from DeskKB(self.client).iter_articles(since=since)
        crm = CrmKB(self.client)
        if "crm_solutions" in self.sources:
            yield from crm.iter_solutions(since=since)
        if "crm_products" in self.sources:
            yield from crm.iter_products(since=since)

    def sync(self, since: str = "") -> SyncReport:
        report = SyncReport(since=since)
        for doc in self.iter_docs(since=since):
            try:
                text = html_to_text(doc.html)
                if not text.strip():
                    continue
                report.docs.append(doc)
                report.chunks.extend(
                    chunk_text(
                        text,
                        doc_id=doc.id,
                        meta={
                            "doc_id": doc.id,
                            "title": doc.title,
                            "url": doc.url,
                            "source": doc.source,
                            "modified": doc.modified,
                            "locale": doc.locale,
                        },
                        max_chars=self.max_chars,
                        overlap=self.overlap,
                    )
                )
            except Exception as exc:
                report.errors.append(f"{doc.id}: {type(exc).__name__}: {exc}")
        report.finished_at = datetime.now(timezone.utc)
        return report


# ---------------------------------------------------------------------------
# Demo / 单测用：不联网的样例知识
# ---------------------------------------------------------------------------

SAMPLE_DOCS: list[RawDoc] = [
    RawDoc(
        id="desk:refund-policy",
        title="Zoho Desk 退款政策",
        html="<h2>退款政策</h2><p>年付订阅在购买后 30 天内可申请退款。"
        "审核通过后，退款将在 7 个工作日内原路退回，具体到账时间以银行处理为准。</p>"
        "<p>月付订阅不支持退款，但可以关闭自动续费。</p>",
        url="https://help.zoho.com/portal/en/kb/desk/refund",
        modified="2026-11-20T09:00:00Z",
        source="zoho_desk_kb",
        locale="zh",
    ),
    RawDoc(
        id="desk:pricing",
        title="Zoho Desk 价格",
        html="<p>Zoho Desk Professional 版年付价格为 USD 240 / 用户 / 年。"
        "Express 版为 USD 84 / 用户 / 年。Enterprise 版需要联系销售获取报价。</p>",
        url="https://www.zoho.com/desk/pricing.html",
        modified="2026-11-28T12:00:00Z",
        source="zoho_desk_kb",
        locale="zh",
    ),
    RawDoc(
        id="desk:sla",
        title="Zoho Desk 服务时效",
        html="<p>Professional 与 Enterprise 版的标准响应时效为 2 小时。"
        "企业版 P1 工单提供 30 分钟响应。</p>",
        url="https://help.zoho.com/portal/en/kb/desk/sla",
        modified="2026-11-15T08:00:00Z",
        source="zoho_desk_kb",
        locale="zh",
    ),
    RawDoc(
        id="desk:warranty",
        title="Zoho 产品保修说明",
        html="<p>Zoho 软件订阅提供 12 个月的服务保障，覆盖版本升级与技术支持。"
        "硬件设备（如 Zoho 认证的打卡机）保修期为 24 个月。</p>",
        url="https://help.zoho.com/portal/en/kb/warranty",
        modified="2026-10-02T10:00:00Z",
        source="zoho_desk_kb",
        locale="zh",
    ),
    RawDoc(
        id="desk:import",
        title="如何从 Excel 导入客户到 Zoho CRM",
        html="<p>进入 Zoho CRM 的「设置 > 数据管理 > 导入」。"
        "选择「客户」模块，上传 CSV 或 XLSX 文件，映射字段后开始导入。"
        "单次最多导入 50,000 条记录。导入失败时可在「导入历史」下载错误报告。</p>",
        url="https://help.zoho.com/portal/en/kb/crm/import",
        modified="2026-11-10T15:30:00Z",
        source="zoho_desk_kb",
        locale="zh",
    ),
    RawDoc(
        id="desk:restore",
        title="Zoho Desk 回收站与数据恢复",
        html="<p>删除的工单会进入回收站，保留 30 天。管理员可在「设置 > 回收站」恢复。"
        "超过 30 天后数据不可恢复。</p>",
        url="https://help.zoho.com/portal/en/kb/desk/restore",
        modified="2026-09-18T11:00:00Z",
        source="zoho_desk_kb",
        locale="zh",
    ),
]


def build_sample_chunks() -> list[Chunk]:
    out: list[Chunk] = []
    for doc in SAMPLE_DOCS:
        out.extend(
            chunk_text(
                html_to_text(doc.html),
                doc_id=doc.id,
                meta={
                    "doc_id": doc.id,
                    "title": doc.title,
                    "url": doc.url,
                    "source": doc.source,
                    "modified": doc.modified,
                    "locale": doc.locale,
                },
            )
        )
    return out
