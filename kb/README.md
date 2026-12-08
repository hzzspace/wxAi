# wxAi KB — Zoho 知识库与防幻觉问答核心

对应设计：[`docs/13-Zoho知识库集成与防幻觉设计.md`](../docs/13-Zoho知识库集成与防幻觉设计.md)。

## 1. 这个目录解决什么

**不是「让模型答得更像」，而是「让模型没有机会编」。**

```
问题
 ├─ 投诉 / 要人工 ───────────────────────────▶ 固定话术 + 转人工
 ├─ 订单 / 工单 / 库存 / 保修 ──▶ 实时 API ───▶ 查不到就转人工（禁止生成）
 ├─ 价格 / 退款 / 时效 ─────────▶ T1 槽位模板 ─▶ 槽位抽不到就降级
 ├─ 步骤 / FAQ ────────────────▶ T2 抽取原句 ─▶ 不改写，天然有据
 └─ 解释 / 寒暄 ───────────────▶ T3 受控生成 ─▶ 护栏 → 异源校验 → 重写一次 → 仍失败转人工
```

外加三道硬约束：

1. **产品实体隔离**：问 `Zoho CRM` 时，`Zoho Desk` 的文档不会被用来回答。
2. **数字白名单**：回答里的每个数字必须出现在证据中。
3. **新鲜度熔断**：KB 超过阈值未同步，价格/退款/时效等高危问题直接转人工。

## 2. 目录

| 文件 | 作用 |
|---|---|
| `wxai_kb/chunk.py` | Zoho HTML → 纯文本 → 语义分块（600 字 / 80 重叠） |
| `wxai_kb/zoho.py` | OAuth 2.0、7 个数据中心、Desk KB / CRM Solutions / Products 拉取 |
| `wxai_kb/retrieve.py` | 稀疏 + bge-m3 dense + RRF + bge-reranker；无模型时自动降级为词面重排 |
| `wxai_kb/guard.py` | 数字 / 实体 / 承诺词 / 链接 / 隐私 / 长度 |
| `wxai_kb/templates.py` | T1 槽位：退款、价格、SLA、保修 |
| `wxai_kb/tools.py` | 订单 / 工单 / 库存 / 保修实时查询接口（含 Mock） |
| `wxai_kb/prompts.py` | 生成、校验、修复、转人工话术 |
| `wxai_kb/answer.py` | 意图路由、三档回答、弃答、AI 标识注入 |
| `wxai_kb/llm.py` | OpenAI 兼容 / Anthropic 生成器 |
| `demo.py` | 离线演示（无需模型/网络） |
| `sync.py` | Zoho 增量同步 → JSONL |

## 3. 本地运行

```powershell
cd kb
D:\python\python.exe -m unittest discover -s tests -v
D:\python\python.exe demo.py
D:\python\python.exe demo.py --stale --json
D:\python\python.exe sync.py --dry-run --out kb.sample.jsonl
```

`demo.py` 的输出可以直接作为验收样例：

- `退款多久能到账` → T1，引用「Zoho Desk 退款政策」
- `Zoho CRM 的退款政策` → 弃答（证据只有 Desk）
- `我要投诉` → 固定话术 + 转人工
- `你们公司有几个员工` → 弃答
- 订单号查不到 → 转人工，不编状态

## 4. 接生产模型

```python
from wxai_kb.answer import AnswerEngine, LLMVerifier
from wxai_kb.llm import AnthropicGenerator, OpenAICompatGenerator
from wxai_kb.retrieve import HybridRetriever, HttpReranker, QdrantDenseIndex

# 1) 本地 bge-m3 + Qdrant
dense = QdrantDenseIndex(embedder=BgeM3Embedder(), collection="zoho_kb")
retriever = HybridRetriever(dense=dense, reranker=HttpReranker("http://127.0.0.1:8102/rerank"))

# 2) 生成用 Claude，校验用 GPT（异源）
engine = AnswerEngine(
    retriever=retriever,
    generator=AnthropicGenerator(model="claude-sonnet-4-5"),
    verifier=LLMVerifier(OpenAICompatGenerator(model="gpt-4.1")),
    tools=ZohoRealtimeTools(...),
    kb_synced_at=sync_report.finished_at,
    freshness_handoff_minutes=120,
)
```

`Embedder` 只需实现：

```python
class Embedder(Protocol):
    dimension: int
    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...
    def embed_query(self, text: str) -> list[float]: ...
```

## 5. 评测（上线前必须做）

建议至少 300 条黄金集，按意图分层：

| 指标 | 目标 | 说明 |
|---|---|---|
| 高危意图（T1）准确率 | ≥ 98% | 价格/退款/时效/保修，错一条都算事故 |
| 不支持数字率 | 0 | 护栏硬指标 |
| 弃答率（证据不足时） | ≥ 95% | 该拒答必须拒答 |
| 误答率（有证据却转人工） | ≤ 10% | 体验成本 |
| P95 延迟 | ≤ 8s | 生成 + 校验 + 重排 |

黄金集格式建议：

```json
{"q": "退款多久到账", "intent": "refund", "expect": "7 个工作日", "must_cite": "desk:refund-policy"}
{"q": "Zoho CRM 的退款政策", "intent": "refund", "expect_decision": "handoff"}
```

## 6. 已知边界

- Zoho Desk KB 的层级端点（kbRoots → categories → sections → articles）会随租户版本略有差异，第一次接入先用 `sync.py` 探活并核对字段。
- CRM 的 `Solutions` 模块并非所有租户都启用；未启用时 `sync` 会记录错误但不影响其他来源。
- `bge-m3` / `bge-reranker-v2-m3` 需要 GPU 或较强 CPU；没有时先用内置词面重排跑通，再逐步替换。
- `HttpReranker` 的 `/rerank` 是自定义契约，部署时与本地服务保持一致。
