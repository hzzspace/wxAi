"""wxAi 知识库与防幻觉问答核心。

模块边界：

- ``chunk``     Zoho HTML → 纯净文本 → 语义分块
- ``store``     内存稀疏索引（demo / 单测）
- ``retrieve``  混合检索（dense + sparse + RRF + rerank）
- ``guard``     确定性护栏（数字/实体/承诺/链接/隐私）
- ``answer``    意图路由 + 三档回答 + 弃答/转人工
- ``zoho``      Zoho OAuth / 多数据中心 / Desk + CRM 同步
"""

from .answer import AnswerEngine, AnswerResult, apply_ai_tag
from .chunk import Chunk, chunk_text, html_to_text
from .guard import Violation, check_answer, redact
from .retrieve import HybridRetriever, LexicalReranker, RetrievedChunk
from .store import Hit, InMemoryIndex

__all__ = [
    "AnswerEngine",
    "AnswerResult",
    "apply_ai_tag",
    "Chunk",
    "chunk_text",
    "html_to_text",
    "Violation",
    "check_answer",
    "redact",
    "HybridRetriever",
    "LexicalReranker",
    "RetrievedChunk",
    "Hit",
    "InMemoryIndex",
]

__version__ = "0.1.0"
