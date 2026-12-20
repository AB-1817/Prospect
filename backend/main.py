"""Prospect -- the API.

Three layers, and this process is the middle two. A language model reads
pages and proposes values; deterministic code verifies, calculates and
checks; a person decides. Nothing here decides anything.
"""

from __future__ import annotations

import logging

from fastapi import Depends, FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

import backend.models  # noqa: F401  - registers the tables
from backend.config import settings
from backend.db import engine
from backend.migrate import upgrade
from backend.routers import (
    analysis,
    audit_router,
    auth_router,
    documents,
    extraction,
    insight,
    outputs,
    rag,
    review,
    runs,
    trends,
)
from backend.routers.deps import caller
from backend.services.extractor.field_catalogue import load_catalogue
from backend.services.extractor.providers import get_extractor
from backend.services.policy.engine import load_policy

log = logging.getLogger("prospect")

DESCRIPTION = """
An IPO appraisal is assembled here, not decided here.

* A language model reads pages and proposes values. It is given two to six
  pages per field, never the whole prospectus, and it may return only
  `{value, unit, period, page, quote}`.
* Deterministic code then tries to break every claim: the quoted sentence
  must be on the cited page, the number must be inside the quote, and the
  unit must agree with the page. A value that fails is blocked from every
  output.
* Calculations run in exact decimal arithmetic, never inside a model. A
  guard refuses rather than estimates.
* Where two sources disagree, both are shown and neither is chosen. A person
  chooses, and the choice is recorded.
* The recommendation section of the note ships empty. This system does not
  make, approve or execute an investment decision.
"""

app = FastAPI(
    title="Prospect",
    description=DESCRIPTION,
    version="1.0.0",
    contact={"name": "Team Outliers"},
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Prospect-Page-Index", "X-Prospect-Page-Printed"],
)

# Signing in is the only call a stranger may make. Every other router asks for
# a session before any of its own code runs.
app.include_router(auth_router.router)
# `rag` is the IPO Research subsystem. Its routes are mounted like every
# other router's -- behind a session -- and refuse with 503 unless
# RAG_ENABLED is set, so an installation that has not turned it on is
# unaffected by its presence.
for module in (runs, documents, extraction, review, analysis, insight,
               outputs, audit_router, rag, trends):
    app.include_router(module.router, dependencies=[Depends(caller)])


@app.on_event("startup")
def startup() -> None:
    upgrade(engine)
    policy, catalogue = load_policy(), load_catalogue()
    log.info("policy %s (%s), catalogue %s (%s), %d fields",
             policy.version, policy.hash, catalogue.version, catalogue.digest,
             len(catalogue))


@app.exception_handler(ValueError)
def value_error(request: Request, exc: ValueError) -> JSONResponse:
    """A refusal from the engines reads as a 422, not a crash."""
    return JSONResponse(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        content={"detail": str(exc)})


@app.get("/api/health", tags=["meta"])
def health() -> dict:
    """What is configured, and what is not. Useful before a demo."""
    policy, catalogue = load_policy(), load_catalogue()
    model = get_extractor()
    return {
        "status": "ok",
        "policy": {"version": policy.version, "hash": policy.hash,
                   "rules": len(policy.rules)},
        "catalogue": {"version": catalogue.version, "digest": catalogue.digest,
                      "fields": len(catalogue),
                      "critical": sum(1 for f in catalogue if f.is_critical)},
        "model": {"name": model.model, "configured": model.available,
                  "note": ("set GROQ_API_KEY or GEMINI_API_KEY to read new fields out of a "
                           "document; every other screen works without it"
                           if not model.available else "")},
        "database": settings.database_url.split("://", 1)[0],
        "bundled_sources": settings.sources_dir.exists(),
    }


@app.get("/api/principles", tags=["meta"])
def principles() -> dict:
    """The rules this system will not break, stated so they can be tested."""
    return {
        "rules": [
            "No number reaches an output without a document, a page and a "
            "sentence that contains it.",
            "No calculation happens inside a language model. Arithmetic is "
            "exact decimal code, and a guard refuses rather than estimates.",
            "No silent choice between sources that disagree. Both are shown "
            "and the field is withheld until a person chooses.",
            "No automated conclusion under an uncertain policy version. Every "
            "check carries the clause and a hash of the policy file.",
            "No recommendation. The system prepares the record; the "
            "Investment Committee decides.",
        ],
        "policy_hash": load_policy().hash,
        "catalogue_digest": load_catalogue().digest,
    }
