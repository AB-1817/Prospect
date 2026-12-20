"""Which model reads the pages, the adapter for Groq, and the fallback.

The rest of the system sees one interface: `extract(prompt)` returning a
claim that the gate then tries to break. Swapping the provider changes who
proposes a value and nothing about how it is checked.

Gemini reads first when it has a key, with Groq's open models behind it. A
hosted model has quiet days -- a retired model id, a spent daily allowance, a
dropped connection -- and an appraisal should not stop for one. What must not
happen is the record going vague about it, so the model that actually
answered is stored on every field.

Critical fields are read a second time, and the second reader is from the
other maker wherever both are configured. Two models from different makers
agreeing is better evidence than one model asked twice at temperature zero,
which mostly repeats itself.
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
    cache_suffix = _SHAPE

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
        cache_key = self._cache_key(prompt + self.cache_suffix, temperature)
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


#: A provider that says its allowance is spent is not asked again for this
#: long. Retrying it on every field turns a 46-field run into a quarter of an
#: hour of backoff for nothing.
QUOTA_COOLDOWN = 15 * 60

#: What a provider says when the answer is "not now, and not in a second".
_SPENT = ("resource_exhausted", "quota", "rate limit", "429",
          "too many requests")


def _allowance_spent(exc: Exception) -> bool:
    text = str(exc).lower()
    return any(phrase in text for phrase in _SPENT)


class FallbackExtractor:
    """One reader with another behind it, and no doubt about which answered.

    `model` always names the reader that answered the most recent call, so
    the field rows written straight after an extraction carry the truth
    rather than the name of whoever was asked first.
    """

    remote = True
    supports_second_pass = True

    def __init__(self, primary, backup):
        self.primary = primary
        self.backup = backup
        self.model = primary.model
        self.second = primary.second or backup.second
        self.failures: list[str] = []
        self._resting_until = 0.0
        # The prompt is built once, so it has to fit whichever reader takes
        # it. The smaller allowance wins.
        limits = [r.max_prompt_chars for r in (primary, backup)
                  if r.max_prompt_chars]
        self.max_prompt_chars = min(limits) if limits else None

    @property
    def available(self) -> bool:
        return self.primary.available or self.backup.available

    @property
    def resting(self) -> bool:
        """Is the first reader sitting out, having said it has nothing left?"""
        return time.monotonic() < self._resting_until

    def extract(self, prompt: str, temperature: float = 0.0, attempts: int = 4,
                key: str | None = None, document: str = "") -> LlmReply:
        if self.resting and self.backup.available:
            # Resting means "do not call out again", not "forget what you
            # already read".
            reply = (self.primary.cached_reply(prompt, temperature)
                     or self.backup.extract(prompt, temperature, attempts,
                                            key=key, document=document))
            self.model = reply.model
            return reply
        try:
            reply = self.primary.extract(prompt, temperature, attempts, key=key,
                                         document=document)
        except Exception as exc:  # noqa: BLE001 - every provider fails differently
            if not self.backup.available:
                raise
            spent = _allowance_spent(exc)
            note = (f"{self.primary.model} could not answer"
                    f"{' (its allowance is spent)' if spent else f' ({exc})'}; "
                    f"{self.backup.model} was asked instead")
            if spent:
                # Said once per run, not once per field.
                self._resting_until = time.monotonic() + QUOTA_COOLDOWN
            if note not in self.failures:
                log.warning("%s", note)
                self.failures.append(note)
            reply = self.backup.extract(prompt, temperature, attempts, key=key,
                                        document=document)
        self.model = reply.model
        return reply


def get_extractor() -> GeminiExtractor:
    """The reader this installation uses, with its fallback and second pass.

    `settings.reader` names which provider reads first; the other stands
    behind it when it has a key of its own. Whichever is configured alone is
    used alone. With both, the second reading of a critical field comes from
    the other maker, because two models from different makers agreeing is
    better evidence than one model asked twice.
    """
    groq, gemini = GroqExtractor(), GeminiExtractor()
    first, backup = ((gemini, groq) if settings.reader.strip().lower() == "gemini"
                     else (groq, gemini))
    if not first.available:
        return backup
    if backup.available:
        # The other maker reads critical fields a second time, with its own
        # best model: a cross-maker second reading is the strong case, and
        # there is no reason to weaken it by reaching for a smaller model.
        first.second = (GroqExtractor(second="")
                        if isinstance(backup, GroqExtractor)
                        else GeminiExtractor())
        return FallbackExtractor(first, backup)
    # Alone: a second model of the same maker is weaker evidence, but it is
    # still a separate reading, and the gate judges both the same.
    if isinstance(first, GroqExtractor):
        first.second = (GroqExtractor(settings.groq_api_key,
                                      settings.groq_second_model, second="")
                        if settings.groq_second_model else None)
        if first.second is not None:
            first.second.max_reply_tokens = settings.groq_second_reply_tokens
    else:
        first.second = GeminiExtractor(model=settings.gemini_second_model)
    return first
