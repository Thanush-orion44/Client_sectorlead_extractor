from __future__ import annotations

from .base import LLMClient, LLMError, post_json


class OpenAICompatClient(LLMClient):
    """Any server exposing /chat/completions: Ollama, vLLM, OpenRouter, Groq, Mistral, ..."""

    def __init__(self, cfg, api_key: str = "", **kw):
        super().__init__(cfg, **kw)
        if not cfg.base_url:
            raise RuntimeError("llm.base_url is required for provider 'openai_compat'")
        self.api_key = api_key

    def _raw(self, system: str, prompt: str) -> str:
        body = {
            "model": self.cfg.model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
        }
        if self.cfg.json_mode:
            body["response_format"] = {"type": "json_object"}
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        data = post_json(
            self.cfg.base_url.rstrip("/") + "/chat/completions",
            headers, body, self.cfg.timeout_s, self.cfg.max_retries, sleep=self._sleep,
        )
        try:
            text = data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as e:
            raise LLMError(f"unexpected response shape: {str(data)[:200]}") from e
        if not text.strip():
            raise LLMError("empty model reply")
        return text
