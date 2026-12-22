"""One OpenAI-compatible chat call. Provider, model and key come from the environment only."""

from __future__ import annotations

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
        self,
        base_url: str,
        model: str,
        api_key: str,
        http: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.model = model
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._headers = {"Authorization": f"Bearer {api_key}"}
        self._http = http or httpx.Client(timeout=120)
        self._sleep = sleep

    def __call__(self, messages: list[dict], tools: list[dict]) -> tuple[dict, dict]:
        """Return (assistant message, token usage). Waits out 429s up to 3 times."""
        body = {"model": self.model, "messages": messages, "tools": tools, "temperature": 0}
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
        message = data["choices"][0]["message"]
        return _clean(message), data.get("usage", {})


def _clean(message: dict[str, Any]) -> dict:
    """Keep only fields every provider accepts back, and drop any inline reasoning."""
    content = _THINK.sub("", message.get("content") or "")
    cleaned: dict[str, Any] = {"role": "assistant", "content": content}
    if message.get("tool_calls"):
        cleaned["tool_calls"] = [
            {"id": c["id"], "type": "function",
             "function": {"name": c["function"]["name"], "arguments": c["function"]["arguments"]}}
            for c in message["tool_calls"]
        ]  # fmt: skip
    return cleaned
