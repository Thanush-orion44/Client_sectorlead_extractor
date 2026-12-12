from __future__ import annotations

from .base import LLMClient, LLMError, post_json

_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


class GeminiClient(LLMClient):
    def __init__(self, cfg, api_key: str, **kw):
        super().__init__(cfg, **kw)
        self.api_key = api_key

    def _raw(self, system: str, prompt: str) -> str:
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0, "responseMimeType": "application/json"},
        }
        data = post_json(
            _URL.format(model=self.cfg.model),
            {"x-goog-api-key": self.api_key, "Content-Type": "application/json"},
            body, self.cfg.timeout_s, self.cfg.max_retries, sleep=self._sleep,
        )
        cands = data.get("candidates") or []
        if not cands:
            raise LLMError(f"no candidates returned (blocked or empty): {str(data)[:200]}")
        parts = (cands[0].get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts)
        if not text.strip():
            raise LLMError("empty model reply")
        return text
