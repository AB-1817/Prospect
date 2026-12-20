"""IPO Research endpoints.

Every route is behind a session, because `main.py` mounts this router with
the same `caller` dependency as every other one, and behind the feature flag,
because an operator who has not switched the subsystem on should not have it
answering. With the flag off these return 503 and no RAG module is touched.

Retrieval is always scoped to one case and to the asker's role, and the scope
is computed from the signed-in account rather than from anything in the
request body -- the same rule `deps.py` states for identity.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.db import get_db
from backend.models.core import Run
from backend.routers.deps import Caller, caller, get_run
from backend.services import audit
from backend.services.rag import load_config

router = APIRouter(prefix="/api/runs/{run_id}/research", tags=["ipo research"])


def _require_enabled():
    cfg = load_config()
    if not cfg.enabled:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "IPO Research is switched off on this installation. Set "
            "RAG_ENABLED=true to turn it on; everything else in Prospect "
            "works unchanged either way.")
    return cfg


class AskIn(BaseModel):
    question: str = Field(min_length=3, max_length=2000)
    #: Ask the configured reader to write a short answer from the evidence.
    #: Off by default: evidence mode needs no model and invents nothing.
    synthesise: bool = False


@router.get("/status")
def status_(run_id: str, db: Session = Depends(get_db),
            who: Caller = Depends(caller), run: Run = Depends(get_run)) -> dict:
    """Whether research is available here, and what it would search."""
    cfg = load_config()
    if not cfg.enabled:
        return {"enabled": False,
                "reason": "RAG_ENABLED is not set on this installation"}

    from backend.services.rag.indexing.index_manager import get_index
    from backend.services.rag.security.access_control import scope_for

    index = get_index(db, run_id, cfg)
    scope = scope_for(who, run_id, as_of=run.decision_date)
    from backend.services.rag.security.access_control import (visible,
                                                              withheld_summary)
    return {
        "enabled": True,
        "index": index.summary(),
        "visible_to_you": len(visible(index.chunks, scope)),
        "withheld_from_you": withheld_summary(index.chunks, scope),
        "config": {
            "index_version": cfg.index_version,
            "dense_enabled": cfg.dense_enabled,
            "final_k": cfg.retrieval.final_k,
            "context_word_budget": cfg.retrieval.context_word_budget,
        },
    }


@router.post("/reindex")
def reindex(run_id: str, db: Session = Depends(get_db),
            who: Caller = Depends(caller), run: Run = Depends(get_run)) -> dict:
    """Rebuild this case's index. Derived data only; nothing else changes."""
    _require_enabled()
    if who.level < 1:
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "rebuilding the research index is a reviewer's action")
    from backend.services.rag.indexing.index_manager import get_index

    index = get_index(db, run_id, rebuild=True)
    audit.record(db, run_id, "research.reindexed", actor=who.name,
                 actor_kind="human", subject=run_id,
                 payload={"chunks": len(index.chunks),
                          "index_version": index.index_version}, commit=True)
    return index.summary()


@router.post("/ask")
def ask(run_id: str, body: AskIn, db: Session = Depends(get_db),
        who: Caller = Depends(caller), run: Run = Depends(get_run)) -> dict:
    """Answer a research question from this case's documents, with citations."""
    cfg = _require_enabled()

    from backend.services.rag.generation import answer_generator
    from backend.services.rag.indexing.index_manager import get_index
    from backend.services.rag.retrieval import hybrid_retriever
    from backend.services.rag.retrieval.query_classifier import (CALCULATED,
                                                                 VERIFIED_FIGURE,
                                                                 classify)
    from backend.services.rag.security.access_control import scope_for

    plan = classify(body.question)
    index = get_index(db, run_id, cfg)
    scope = scope_for(who, run_id, as_of=run.decision_date)
    result = hybrid_retriever.retrieve(index, plan, scope, cfg)

    reader = None
    if body.synthesise:
        from backend.services.rag.generation.reader import get_reader
        reader = get_reader()

    out = answer_generator.answer(body.question, result, reader=reader, cfg=cfg)
    payload = out.to_dict()

    # A question asking for a stated or computed figure is answered elsewhere.
    # Saying so beside the evidence is the point: research supplies context,
    # the verified store supplies the number.
    if plan.route in (VERIFIED_FIGURE, CALCULATED):
        payload["deferred_to"] = {
            "route": plan.route,
            "where": ("the verified extraction store" if plan.route == VERIFIED_FIGURE
                      else "the deterministic calculation engine"),
            "why": ("a figure in an output must come from a cell proved against "
                    "the page, not from a passage that scored well. The "
                    "passages below are context for that figure, not the "
                    "figure itself."),
            "screens": ["Extraction", "Calculations"],
        }

    audit.record(db, run_id, "research.asked", actor=who.name,
                 actor_kind="human", subject=plan.intent,
                 payload={"route": plan.route,
                          "state": out.state,
                          "mode": out.mode,
                          "chunks_cited": len(out.citations),
                          "index_version": index.index_version},
                 commit=True)
    return payload
