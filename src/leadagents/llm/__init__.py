from __future__ import annotations

import os

from ..config import LLMConfig, require_env
from .base import LLMClient, LLMError, QuotaExhausted  # noqa: F401


def make_llm(cfg: LLMConfig) -> LLMClient:
    """Build the configured provider. Switching provider is a config.yaml change only."""
    provider = cfg.provider.lower()
    if provider == "gemini":
        from .gemini import GeminiClient
        return GeminiClient(cfg, require_env("GEMINI_API_KEY"))
    if provider == "anthropic":
        from .anthropic import AnthropicClient
        return AnthropicClient(cfg, require_env("ANTHROPIC_API_KEY"))
    if provider == "openai_compat":
        from .openai_compat import OpenAICompatClient
        return OpenAICompatClient(cfg, os.environ.get("LLM_API_KEY", ""))
    raise ValueError(f"Unknown llm.provider '{cfg.provider}' (use gemini | anthropic | openai_compat)")
