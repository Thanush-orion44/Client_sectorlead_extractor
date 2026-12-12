"""Provider-agnostic LLM interface with throttling, retry/backoff and strict JSON validation."""
from __future__ import annotations

import json
import logging
import re
import time
from abc import ABC, abstractmethod
from typing import TypeVar

import httpx
from pydantic import BaseModel, ValidationError

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)


class LLMError(Exception):
    """Recoverable problem with one call (bad JSON, blocked content, HTTP error)."""


class QuotaExhausted(Exception):
    """Rate/daily quota is used up. Callers should save progress and stop the run."""


def post_json(url: str, headers: dict, body: dict, timeout: int, max_retries: int,
              sleep=time.sleep) -> dict:
    """POST with backoff on 429/5xx. Raises QuotaExhausted when 429 persists."""
    last = ""
    for attempt in range(max_retries + 1):
        try:
            r = httpx.post(url, headers=headers, json=body, timeout=timeout)
        except httpx.HTTPError as e:
            last = f"network: {e}"
            sleep(min(2 ** attempt, 20))
            continue
        if r.status_code == 429:
            last = "429 rate limited"
            retry_after = r.headers.get("retry-after")
            wait = float(retry_after) if retry_after and retry_after.replace(".", "", 1).isdigit() \
                else min(5 * 2 ** attempt, 60)
            if attempt < max_retries:
                sleep(wait)
                continue
            raise QuotaExhausted(f"LLM rate/quota limit still hit after {max_retries + 1} tries: {r.text[:200]}")
        if r.status_code >= 500:
            last = f"{r.status_code} server error"
            sleep(min(2 ** attempt, 20))
            continue
        if r.status_code >= 400:
            raise LLMError(f"HTTP {r.status_code}: {r.text[:300]}")
        try:
            return r.json()
        except ValueError as e:
            raise LLMError(f"non-JSON HTTP body: {e}") from e
    raise LLMError(f"gave up after retries ({last})")


def parse_json_text(text: str):
    """Tolerates ```json fences and leading/trailing chatter."""
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.I)
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        pass
    starts = [i for i in (t.find("{"), t.find("[")) if i != -1]
    if not starts:
        raise LLMError("no JSON found in model output")
    start = min(starts)
    end = max(t.rfind("}"), t.rfind("]"))
    try:
        return json.loads(t[start:end + 1])
    except json.JSONDecodeError as e:
        raise LLMError(f"invalid JSON from model: {e}") from e


class LLMClient(ABC):
    def __init__(self, cfg, sleep=time.sleep, clock=time.monotonic):
        self.cfg = cfg
        self._sleep = sleep
        self._clock = clock
        self._min_interval = 60.0 / max(cfg.requests_per_minute, 1)
        self._last: float | None = None
        self.calls = 0

    def _throttle(self) -> None:
        gap = self._clock() - (self._last if self._last is not None else 0.0)
        if self._last is not None and gap < self._min_interval:
            self._sleep(self._min_interval - gap)
        self._last = self._clock()

    @abstractmethod
    def _raw(self, system: str, prompt: str) -> str:
        """One model call returning the text of the reply."""

    def complete_json(self, system: str, prompt: str, schema: type[T], repair_attempts: int = 1) -> T:
        """Call the model and validate the reply against `schema` (a pydantic model).
        Retries once with a repair hint if the output is not valid."""
        hint = ""
        last_err: Exception | None = None
        for _ in range(repair_attempts + 1):
            self._throttle()
            self.calls += 1
            text = self._raw(system, prompt + hint)
            try:
                return schema.model_validate(parse_json_text(text))
            except (LLMError, ValidationError) as e:
                last_err = e
                log.warning("LLM output failed validation: %s", str(e)[:200])
                hint = "\n\nYour previous reply was not valid JSON for the required schema. " \
                       "Reply with ONLY the JSON object, nothing else."
        raise LLMError(f"model never produced valid output: {last_err}")
