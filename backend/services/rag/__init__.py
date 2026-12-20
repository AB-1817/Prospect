"""IPO Research: evidence retrieval over one case's documents.

An additive subsystem. It reads documents Prospect has already registered,
classified and parsed, through one read-only adapter, and it writes nothing
back: no extraction record, no metric, no policy result, no audit of its own
beyond retrieval events. With `RAG_ENABLED` unset the router returns 503 and
nothing in this package is imported at request time.

What it is for: the questions the appraisal pipeline does not answer. The
pipeline reads 62 catalogued fields; a prospectus holds several hundred pages
of disclosure that no field asks about. "What does the company say about
customer concentration", "which proceedings involve the promoters", "how does
management explain the fall in margin" -- those have answers in the document
and no field in the catalogue.

What it is emphatically not for: supplying a figure. A question that asks for
a verified number is routed to the extraction store, and a question that asks
for a computed one to the calculation engine. See
`retrieval/query_classifier.py`, which mostly says no.
"""

from backend.services.rag.config import load_config

__all__ = ["load_config", "is_enabled"]


def is_enabled() -> bool:
    return load_config().enabled
