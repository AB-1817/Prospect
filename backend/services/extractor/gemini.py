"""Gemini client for field extraction.

Every call is cached on disk by the hash of its prompt. A rerun of the same
extraction costs nothing and returns the same answer, so a demo never
depends on the network and the free tier is never the bottleneck.
"""

from __future__ import annotations

import hashlib
import json
import logging
import random
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from backend.config import BASE_DIR, settings
from backend.services.extractor.contract import RESPONSE_SCHEMA, SYSTEM_RULES, Extraction

log = logging.getLogger(__name__)

CACHE_DIR = BASE_DIR / "storage" / "llm_cache"


class NoApiKey(RuntimeError):
    pass


@dataclass
class LlmReply:
    extraction: Extraction
    cached: bool
    model: str
    raw: dict


#: Values that mean "not configured yet" rather than a key.
_PLACEHOLDERS = {"", "your_key_here", "changeme", "none", "null", "todo"}


def _is_real_key(key: str | None) -> bool:
    return bool(key) and key.strip().lower() not in _PLACEHOLDERS


class _RateLimiter:
    """Free tier allows a limited number of requests a minute."""

    def __init__(self, per_minute: int = 28):
        self.interval = 60.0 / max(1, per_minute)
        self._lock = threading.Lock()
        self._last = 0.0

    def wait(self) -> None:
        with self._lock:
            gap = time.monotonic() - self._last
            if gap < self.interval:
                time.sleep(self.interval - gap)
            self._last = time.monotonic()


class GeminiExtractor:
    #: Pages leave this machine when this reader is used.
    remote = True
    #: Another model that can read independently, when there is one.
    second = None
    #: The most page text to show at once; None means all routed pages.
    max_prompt_chars: int | None = None

    def __init__(self, api_key: str | None = None, model: str | None = None,
                 use_cache: bool = True):
        self.api_key = api_key if api_key is not None else settings.gemini_api_key
        self.model = model or settings.gemini_model
        self.use_cache = use_cache
        self._client = None
        self._limiter = _RateLimiter()
        CACHE_DIR.mkdir(parents=True, exist_ok=True)


    @property
    def available(self) -> bool:
        return _is_real_key(self.api_key)

    def _ensure_client(self):
        if self._client is None:
            if not self.available:
                raise NoApiKey(
                    "GEMINI_API_KEY is not set. Get a free key at "
                    "https://aistudio.google.com/apikey and put it in .env"
                )
            from google import genai

            self._client = genai.Client(api_key=self.api_key)
        return self._client

    #: Appended to the prompt before the cache key is taken, for a reader
    #: that has to spell the contract out in the prompt itself.
    cache_suffix = ""

    def _cache_key(self, prompt: str, temperature: float) -> str:
        blob = f"{self.model}|{temperature}|{SYSTEM_RULES}|{prompt}"
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()

    def cached_reply(self, prompt: str, temperature: float = 0.0) -> LlmReply | None:
        """An answer already on disk, or None. Never calls out.

        A reader whose allowance is spent can still serve what it has
        already answered, and that costs nobody anything.
        """
        if not self.use_cache:
            return None
        hit = self._read_cache(self._cache_key(prompt + self.cache_suffix,
                                               temperature))
        if hit is None:
            return None
        return LlmReply(Extraction.model_validate(hit), True, self.model, hit)

    def _read_cache(self, key: str) -> dict | None:
        path = CACHE_DIR / f"{key}.json"
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return None

    def _write_cache(self, key: str, payload: dict) -> None:
        try:
            (CACHE_DIR / f"{key}.json").write_text(
                json.dumps(payload, ensure_ascii=False), encoding="utf-8"
            )
        except OSError as exc:  # pragma: no cover
            log.warning("could not cache reply: %s", exc)

    #: A second reading of the same pages is worth something here: the call
    #: is independent and the model may answer differently.
    supports_second_pass = True

    def extract(self, prompt: str, temperature: float = 0.0,
                attempts: int = 4, key: str | None = None,
                document: str = "") -> LlmReply:
        # `key` names the field for readers that need it; this one works from
        # the prompt alone and deliberately keeps it out of the cache key, so
        # renaming a field does not invalidate a cached answer.
        cache_key = self._cache_key(prompt, temperature)
        if self.use_cache:
            hit = self._read_cache(cache_key)
            if hit is not None:
                return LlmReply(Extraction.model_validate(hit), True, self.model, hit)

        client = self._ensure_client()
        from google.genai import types

        config = types.GenerateContentConfig(
            system_instruction=SYSTEM_RULES,
            temperature=temperature,
            response_mime_type="application/json",
            response_schema=RESPONSE_SCHEMA,
            max_output_tokens=1024,
        )

        last: Exception | None = None
        for attempt in range(attempts):
            try:
                self._limiter.wait()
                reply = client.models.generate_content(
                    model=self.model, contents=prompt, config=config
                )
                payload = _parse(reply.text)
                extraction = Extraction.model_validate(payload)
                if self.use_cache:
                    self._write_cache(cache_key, extraction.model_dump())
                return LlmReply(extraction, False, self.model, payload)
            except Exception as exc:  # noqa: BLE001 - provider raises many shapes
                last = exc
                if not _retryable(exc) or attempt == attempts - 1:
                    break
                back = (2**attempt) + random.uniform(0, 0.8)
                log.warning("gemini retry %s in %.1fs: %s", attempt + 1, back, exc)
                time.sleep(back)
        raise RuntimeError(f"extraction failed after {attempts} attempts: {last}") from last


def _parse(text: str | None) -> dict:
    if not text:
        raise ValueError("empty reply")
    body = text.strip()
    if body.startswith("```"):
        body = body.split("```")[1]
        body = body[4:] if body.lower().startswith("json") else body
    data = json.loads(body)
    if not isinstance(data, dict):
        raise ValueError(f"expected an object, got {type(data).__name__}")
    if data.get("unit") == "NONE":
        data["unit"] = None
    return data


_RETRYABLE = ("429", "rate", "quota", "503", "502", "500", "deadline",
              "unavailable", "timeout", "overloaded", "resource_exhausted")


def _retryable(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(tok in msg for tok in _RETRYABLE)


def cache_stats() -> dict:
    files = list(CACHE_DIR.glob("*.json")) if CACHE_DIR.exists() else []
    return {"entries": len(files),
            "bytes": sum(f.stat().st_size for f in files)}
