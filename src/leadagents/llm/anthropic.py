from __future__ import annotations

from .base import LLMClient, LLMError, post_json

_URL = "https://api.anthropic.com/v1/messages"


class AnthropicClient(LLMClient):
    """Native Anthropic Messages API. Set llm.model to a current model id from Anthropic's docs."""

    def __init__(self, cfg, api_key: str, **kw):
        super().__init__(cfg, **kw)
        self.api_key = api_key

    def _raw(self, system: str, prompt: str) -> str:
        body = {
            "model": self.cfg.model,
            "max_tokens": 2048,
            "temperature": 0,
            "system": system + "\nReply with a single JSON object only, no commentary.",
            "messages": [{"role": "user", "content": prompt}],
        }
        data = post_json(
            _URL,
            {"x-api-key": self.api_key, "anthropic-version": "2023-06-01",
             "content-type": "application/json"},
            body, self.cfg.timeout_s, self.cfg.max_retries, sleep=self._sleep,
        )
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        if not text.strip():
            raise LLMError("empty model reply")
        return text
