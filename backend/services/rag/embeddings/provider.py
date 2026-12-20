"""The dense half, behind an interface, and off unless it can be done safely.

Dense retrieval is optional in this subsystem and disabled by default. Three
facts decide that, and none of them is a preference:

1. **A confidential document may not be embedded remotely.** An embedding is
   derived from the sentence; sending it to a hosted service sends the
   content. Prospect forbids that for anything above public and enforces the
   same rule for OCR. So confidential chunks are never embedded, whatever the
   provider is, and they remain retrievable lexically.

2. **There is no local embedding model in this deployment.** A local model
   means torch on a 512 MB instance. See `reranker.py` for the same argument.

3. **Groq serves no embedding endpoint.** The configured reader cannot do
   this job, so dense retrieval needs a Gemini key that may not be present.

When no provider is available, `available` is False, the hybrid retriever
runs lexically, and every answer and metric says `dense: not run` rather than
implying a vector half that never happened. That is the honest failure mode
and it is a working one: BM25 over structure-aware chunks is a complete
retriever, not a placeholder.
"""

from __future__ import annotations

import math
from typing import Protocol, Sequence

from backend.models.core import Confidentiality


class EmbeddingProvider(Protocol):
    model: str
    dimensions: int
    available: bool

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        ...


class Unavailable:
    """No embedding provider. Says so, and never pretends otherwise.

    It would be easy to hash text into a pseudo-vector here and report a
    working dense index. That would produce retrieval scores with no meaning
    and a benchmark that looked complete, which is worse than a missing half
    that is labelled.
    """

    model = "none"
    dimensions = 0
    available = False
    reason = ("no embedding provider is configured: Groq serves no embedding "
              "endpoint, and no local model fits this deployment")

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        raise RuntimeError(self.reason)


class GeminiEmbeddings:
    """Gemini's embedding endpoint, for public documents only.

    Untested in this build: the key available during development was spent,
    so this path has never returned a vector here. It is written, it is
    behind the flag, and it is reported as unverified rather than as working.
    """

    available = False

    def __init__(self, api_key: str, model: str = "text-embedding-004",
                 dimensions: int = 768):
        self.api_key = api_key
        self.model = model
        self.dimensions = dimensions
        self.available = bool(api_key)

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if not self.available:
            raise RuntimeError("no Gemini API key")
        import json
        import urllib.request

        out: list[list[float]] = []
        for text in texts:
            body = json.dumps({
                "model": f"models/{self.model}",
                "content": {"parts": [{"text": text}]},
            }).encode()
            request = urllib.request.Request(
                f"https://generativelanguage.googleapis.com/v1beta/models/"
                f"{self.model}:embedContent?key={self.api_key}",
                data=body, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(request, timeout=30) as reply:
                payload = json.loads(reply.read())
            out.append(payload["embedding"]["values"])
        return out


def may_embed_remotely(confidentiality: str) -> bool:
    """Only a public document may be sent to a hosted embedding service."""
    try:
        return Confidentiality(confidentiality) == Confidentiality.PUBLIC
    except ValueError:
        return False


def get_provider() -> EmbeddingProvider:
    from backend.config import settings
    from backend.services.rag.config import load_config

    cfg = load_config()
    if not cfg.dense_enabled:
        return Unavailable()
    key = getattr(settings, "gemini_api_key", "") or ""
    if not key:
        return Unavailable()
    return GeminiEmbeddings(key, cfg.embedding_model, cfg.embedding_dimensions)


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0
