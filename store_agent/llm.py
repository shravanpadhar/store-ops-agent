"""One OpenAI-compatible chat call. Provider, model and key come from the environment only."""

from __future__ import annotations

import os
import re
import time
from collections.abc import Callable
from typing import Any

import httpx

MAX_429_RETRIES = 3
_THINK = re.compile(r"<think>.*?</think>\s*", re.DOTALL)


class LLMError(Exception):
    """The model call failed. Messages never include the API key or headers."""


class LLM:
    def __init__(
        self, base_url: str, model: str, api_key: str, max_tokens: int = 1000,
        http: httpx.Client | None = None, sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.model, self.max_tokens = model, max_tokens
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._headers = {"Authorization": f"Bearer {api_key}"}
        self._http = http or httpx.Client(timeout=120)
        self._sleep = sleep

    @classmethod
    def from_env(cls) -> LLM:
        """Build from LLM_* variables. Raises LLMError if there is no key."""
        if not os.environ.get("LLM_API_KEY"):
            raise LLMError("LLM_API_KEY is not set. Copy .env.example to .env and add your key.")
        env = os.environ.get
        return cls(env("LLM_BASE_URL", "https://api.groq.com/openai/v1"),
                   env("LLM_MODEL", "qwen/qwen3.8-27b"), os.environ["LLM_API_KEY"],
                   int(env("LLM_MAX_TOKENS", "1000")))  # fmt: skip

    def __call__(self, messages: list[dict], tools: list[dict]) -> tuple[dict, dict]:
        """Return (assistant message, token usage). Waits out 429s up to 3 times."""
        # max_tokens: Groq's free tier refuses calls that could pass its 1,000 output tokens/min.
        body = {"model": self.model, "messages": messages, "tools": tools, "temperature": 0,
                "max_tokens": self.max_tokens}  # fmt: skip
        for attempt in range(MAX_429_RETRIES + 1):
            try:
                response = self._http.post(self._url, json=body, headers=self._headers)
            except httpx.TransportError as error:
                raise LLMError(f"no response from model API: {type(error).__name__}") from error
            if response.status_code != 429 or attempt == MAX_429_RETRIES:
                break
            self._sleep(float(response.headers.get("retry-after", 2 ** (attempt + 1))))
        if response.is_error:
            raise LLMError(f"model API returned {response.status_code}: {response.text[:500]}")
        data = response.json()
        choice = data["choices"][0]
        message = _clean(choice["message"])
        if choice.get("finish_reason") == "length" and not message.get("tool_calls"):
            message["content"] += "\n[Answer cut off: the model reached its max_tokens limit.]"
        return message, data.get("usage", {})


def _clean(message: dict[str, Any]) -> dict:
    """Keep only the fields providers accept back, and drop any inline reasoning. A tool call's
    `extra_content` is kept when present: Gemini requires its thought_signature to be returned."""
    content = _THINK.sub("", message.get("content") or "")
    cleaned: dict[str, Any] = {"role": "assistant", "content": content}
    if message.get("tool_calls"):
        cleaned["tool_calls"] = [{"id": c["id"], "type": "function", "function": {
            k: c["function"][k] for k in ("name", "arguments")},
            **{k: c[k] for k in ("extra_content",) if k in c}} for c in message["tool_calls"]]
    return cleaned
