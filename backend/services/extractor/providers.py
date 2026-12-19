"""Which model reads the pages, and the adapter for Groq.

The rest of the system sees one interface: `extract(prompt)` returning a
claim that the gate then tries to break. Swapping the provider changes who
proposes a value and nothing about how it is checked.

Groq serves open models. Two different ones are used: the first reads every
field and the second re-reads the critical ones. Two models from different
makers agreeing is better evidence than one model asked twice at temperature
zero, which mostly repeats itself.
"""

from __future__ import annotations

import json
import logging
import random
import re
import threading
import time
import urllib.error
import urllib.request

from backend.config import settings
from backend.services.extractor.contract import RESPONSE_SCHEMA, SYSTEM_RULES, Extraction
from backend.services.extractor.gemini import (
    GeminiExtractor,
    LlmReply,
    NoApiKey,
    _parse,
)

log = logging.getLogger(__name__)

URL = "https://api.groq.com/openai/v1/chat/completions"
_SHAPE = ("\n\nReply with one JSON object with exactly these keys: "
          + ", ".join(RESPONSE_SCHEMA["properties"])
          + ". unit is one of " + ", ".join(
              RESPONSE_SCHEMA["properties"]["unit"]["enum"])
          + ". found is true or false, page is an integer, confidence is a "
            "number from 0 to 1, and value is a string copied from the page. "
            "Use null where a key does not apply.")


class QuotaSpent(RuntimeError):
    """The provider's daily allowance is used up; retrying will not help."""


class GroqExtractor(GeminiExtractor):
    """Shares the disk cache and reply contract with the Gemini reader."""

    remote = True
    #: The free tier counts 8,000 tokens a minute for prompt and reply
    #: together, so the pages shown for one field have to fit well inside it.
    max_prompt_chars = 11_000
    #: Reply length to ask for. A smaller model may have a lower per-minute
    #: output allowance than the first reader, and asking for more than it
    #: allows is refused outright rather than throttled, which would leave
    #: every critical field with no second reading at all.
    max_reply_tokens = 1500

    _pause_until: dict[str, float] = {}
    _lock = threading.Lock()

    def __init__(self, api_key: str | None = None, model: str | None = None,
                 use_cache: bool = True, second: str | None = None):
        super().__init__(
            api_key=settings.groq_api_key if api_key is None else api_key,
            model=model or settings.groq_model, use_cache=use_cache)
        other = settings.groq_second_model if second is None else second
        #: An independent reader for critical fields.
        self.second = None
        if other and other != self.model:
            self.second = GroqExtractor(self.api_key, other, use_cache, second="")
            self.second.max_reply_tokens = settings.groq_second_reply_tokens

    def extract(self, prompt: str, temperature: float = 0.0, attempts: int = 4,
                key: str | None = None, document: str = "") -> LlmReply:
        cache_key = self._cache_key(prompt + _SHAPE, temperature)
        if self.use_cache:
            hit = self._read_cache(cache_key)
            if hit is not None:
                return LlmReply(Extraction.model_validate(hit), True, self.model, hit)
        if not self.available:
            raise NoApiKey("GROQ_API_KEY is not set")

        last: Exception | None = None
        for attempt in range(attempts):
            self._wait()
            try:
                payload = _tidy(_parse(self._call(prompt, temperature)))
                extraction = Extraction.model_validate(payload)
            except QuotaSpent:
                raise
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", "replace")[:400]
                last = RuntimeError(f"groq {exc.code}: {body}")
                if exc.code == 429:
                    self._hold(exc, body)
                elif exc.code not in (400, 500, 502, 503):
                    break
            except (urllib.error.URLError, TimeoutError, ValueError, KeyError) as exc:
                last = exc
                time.sleep(2**attempt + random.uniform(0, 0.8))
            else:
                if self.use_cache:
                    self._write_cache(cache_key, extraction.model_dump())
                return LlmReply(extraction, False, self.model, payload)
        raise RuntimeError(f"extraction failed after {attempts} attempts: {last}") from last

    def _call(self, prompt: str, temperature: float) -> str:
        body = {
            "model": self.model, "temperature": temperature,
            "max_completion_tokens": self.max_reply_tokens,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": SYSTEM_RULES + _SHAPE},
                         {"role": "user", "content": prompt}],
        }
        if "gpt-oss" in self.model:
            body["reasoning_effort"] = "low"
        elif "qwen" in self.model:
            body["reasoning_effort"] = "none"
        request = urllib.request.Request(
            URL, data=json.dumps(body).encode("utf-8"), method="POST",
            headers={"Authorization": f"Bearer {self.api_key}",
                     "Content-Type": "application/json",
                     "User-Agent": "prospect/1.0"})
        with urllib.request.urlopen(request, timeout=90) as reply:  # noqa: S310
            left = reply.headers.get("x-ratelimit-remaining-tokens")
            reset = _seconds(reply.headers.get("x-ratelimit-reset-tokens"))
            if left is not None and int(left) < 7000 and reset:
                self._pause(reset)
            return json.load(reply)["choices"][0]["message"]["content"]

    def _pause(self, seconds: float) -> None:
        with self._lock:
            self._pause_until[self.model] = max(
                self._pause_until.get(self.model, 0.0), time.monotonic() + seconds)

    def _wait(self) -> None:
        delay = self._pause_until.get(self.model, 0.0) - time.monotonic()
        if delay > 0:
            time.sleep(delay)

    def _hold(self, exc: urllib.error.HTTPError, body: str) -> None:
        wait = _seconds(exc.headers.get("retry-after")) or 15.0
        if wait > 120 or "per day" in body.lower():
            raise QuotaSpent(f"the daily allowance for {self.model} is used up; "
                             f"the provider asks to wait {wait:.0f}s")
        self._pause(wait + 1)


def _seconds(text: str | None) -> float:
    """Reads "7.66s", "2m59.56s", "850ms" and a bare number of seconds."""
    if not text:
        return 0.0
    try:
        return float(text)
    except ValueError:
        pass
    scale = {"h": 3600.0, "m": 60.0, "s": 1.0, "ms": 0.001}
    return sum(float(n) * scale[u]
               for n, u in re.findall(r"([\d.]+)(ms|h|m|s)", text))


def _tidy(data: dict) -> dict:
    """An open model may send a number where the contract wants its text."""
    for k in ("value", "quote", "unit", "period", "not_found_reason"):
        if data.get(k) is not None and not isinstance(data[k], str):
            data[k] = str(data[k])
    if isinstance(data.get("page"), str):
        digits = re.search(r"\d+", data["page"])
        data["page"] = int(digits.group()) if digits else None
    try:
        data["confidence"] = min(1.0, max(0.0, float(data.get("confidence") or 0)))
    except (TypeError, ValueError):
        data["confidence"] = 0.0
    return data


def get_extractor() -> GeminiExtractor:
    """The configured reader. Groq when it has a key, Gemini otherwise."""
    groq = GroqExtractor()
    return groq if groq.available else GeminiExtractor()
