"""A plain completion reader, reusing Prospect's configured providers.

The extraction providers answer with a structured `Extraction`, which is the
right shape for reading a field and the wrong shape for writing a paragraph.
This wraps the same credentials and the same model names in a plain
prompt-to-text call, so research does not introduce a second place where API
keys live or a second provider integration to keep in step.

It is deliberately thin. If no key is configured, `available` is False and
the answer generator stays in evidence mode, which needs no model.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request


class GroqReader:
    available = False

    def __init__(self, api_key: str, model: str):
        self.api_key = api_key
        self.model = model
        self.available = bool(api_key)

    #: The configured model is a reasoning model: it spends tokens on a
    #: `reasoning` field before it writes any `content`. At 700 the reasoning
    #: can consume the whole budget and the answer comes back empty, which
    #: looks like a model that had nothing to say rather than a budget that
    #: ran out. Measured on this model: 36 completion tokens for a one-word
    #: reply, of which 34 were reasoning.
    DEFAULT_MAX_TOKENS = 1600

    def complete(self, prompt: str, max_tokens: int | None = None) -> str:
        if not self.available:
            raise RuntimeError("no Groq API key")
        max_tokens = max_tokens or self.DEFAULT_MAX_TOKENS
        body = json.dumps({
            "model": self.model,
            "temperature": 0.0,
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": prompt}],
        }).encode()
        request = urllib.request.Request(
            "https://api.groq.com/openai/v1/chat/completions",
            data=body,
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {self.api_key}",
                     # Without a User-Agent, urllib sends its own and
                     # Cloudflare answers 403 error 1010 before the request
                     # reaches Groq. The extractor's client has always sent
                     # this; the omission here cost a whole evaluation run.
                     "User-Agent": "prospect/1.0"})
        try:
            with urllib.request.urlopen(request, timeout=60) as reply:
                payload = json.loads(reply.read())
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            raise RuntimeError(f"Groq returned {exc.code}: {detail}") from exc

        choice = (payload.get("choices") or [{}])[0]
        text = (choice.get("message") or {}).get("content") or ""
        if choice.get("finish_reason") == "length":
            # A truncated answer can stop in the middle of a figure, and half
            # a figure beside a citation is worse than no answer.
            raise RuntimeError(
                f"the reader's answer was cut off at {max_tokens} tokens; "
                f"nothing partial is shown")
        if not text.strip():
            raise RuntimeError(
                "the reader returned no answer text (its whole token budget "
                "went on reasoning)")
        return text


class NoReader:
    model = "none"
    available = False

    def complete(self, prompt: str, max_tokens: int | None = None) -> str:
        raise RuntimeError("no reader is configured")


def get_reader():
    from backend.config import settings

    key = getattr(settings, "groq_api_key", "") or ""
    if key:
        return GroqReader(key, getattr(settings, "groq_model", "openai/gpt-oss-120b"))
    return NoReader()
