"""生成器适配层：OpenAI 兼容 / Anthropic / 静态（测试用）。

生成器只负责「把证据写成话」，不负责判断能不能答。是否弃答、是否转人工、
是否加 AI 标识，全部由 ``AnswerEngine`` 决定。
"""

from __future__ import annotations

import os
from typing import Protocol


class Generator(Protocol):
    def generate(self, system: str, user: str) -> str: ...


class StaticGenerator:
    """测试用：总是返回固定文本。"""

    def __init__(self, text: str = "需要人工确认"):
        self.text = text
        self.calls = 0

    def generate(self, system: str, user: str) -> str:
        self.calls += 1
        return self.text


class OpenAICompatGenerator:
    """OpenAI / DeepSeek / Moonshot / vLLM 等兼容 ``/chat/completions`` 的服务。"""

    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str = "gpt-4.1-mini",
        temperature: float = 0.1,
        max_tokens: int = 1500,
        timeout: float = 60.0,
    ):
        self.base_url = (base_url or os.environ.get("WXAI_LLM_BASE_URL", "https://api.openai.com/v1")).rstrip("/")
        self.api_key = api_key or os.environ.get("WXAI_LLM_API_KEY", "")
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout = timeout

    def generate(self, system: str, user: str) -> str:
        import httpx

        resp = httpx.post(
            f"{self.base_url}/chat/completions",
            headers={"Authorization": f"Bearer {self.api_key}"},
            json={
                "model": self.model,
                "temperature": self.temperature,
                "max_tokens": self.max_tokens,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            },
            timeout=self.timeout,
        )
        resp.raise_for_status()
        return (resp.json()["choices"][0]["message"]["content"] or "").strip()


class AnthropicGenerator:
    def __init__(
        self,
        api_key: str | None = None,
        model: str = "claude-sonnet-4-5",
        temperature: float = 0.1,
        max_tokens: int = 400,
        base_url: str = "https://api.anthropic.com",
        timeout: float = 30.0,
    ):
        self.api_key = api_key or os.environ.get("WXAI_ANTHROPIC_KEY", "")
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def generate(self, system: str, user: str) -> str:
        import httpx

        resp = httpx.post(
            f"{self.base_url}/v1/messages",
            headers={
                "x-api-key": self.api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            json={
                "model": self.model,
                "max_tokens": self.max_tokens,
                "temperature": self.temperature,
                "system": system,
                "messages": [{"role": "user", "content": user}],
            },
            timeout=self.timeout,
        )
        resp.raise_for_status()
        blocks = resp.json().get("content", [])
        return "".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip()
