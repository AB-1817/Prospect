"""Run the labelled set against a real case and write the result down.

    python -m backend.services.rag.evaluation.evaluation_runner --run run-tonbo-demo

It builds the case's index from the documents on disk, asks every labelled
question, and scores retrieval, generation and latency. The report names what
produced it -- index version, corpus fingerprint, whether the dense half ran,
the dataset version -- because a retrieval number without those is not
comparable to anything, including itself a week later.

By default no model is called: evidence mode is what this build was tested in,
and it is the mode the generation metrics describe. `--synthesise` asks the
configured reader to write answers as well, which is what produces a
faithfulness figure; without it, faithfulness is reported as not measured
rather than as perfect.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from backend.config import settings
from backend.db import SessionLocal
from backend.services.rag import document_adapter
from backend.services.rag.config import RagConfig, load_config
from backend.services.rag.evaluation import (dataset, generation_metrics,
                                             performance_metrics,
                                             retrieval_metrics)
from backend.services.rag.generation import answer_generator
from backend.services.rag.indexing.index_manager import build_index
from backend.services.rag.retrieval import hybrid_retriever
from backend.services.rag.retrieval.query_classifier import classify
from backend.services.rag.security.access_control import Scope


def _pages_by_document(db, run_id: str) -> tuple[dict, int]:
    """pdf page -> text, per document. Read from the files, not the index.

    Keyed on the PDF page because the printed one is not unique: a
    prospectus's unnumbered front matter makes printed pages 1-5 occur twice
    in Tonbo's RHP.
    """
    out: dict[str, dict[int, str]] = {}
    total = 0
    for document in document_adapter.documents_for_case(db, run_id):
        view = document_adapter.view(document)
        if view is None:
            continue
        out[view.file_name] = {page.pdf_page: page.text for page in view.pages}
        total += len(view.pages)
    return out, total


def run(run_id: str, role: str = "reviewer", synthesise: bool = False,
        limit: int | None = None, say=print) -> dict:
    cfg = load_config()
    db = SessionLocal()
    try:
        say(f"building the index for {run_id} ...")
        index = build_index(db, run_id, cfg)
        if not index.chunks:
            say("no chunks were produced: the case has no readable document "
                "on this machine. Nothing is measured, and nothing is "
                "reported as measured.")
            return {"run_id": run_id, "error": "no readable documents",
                    "index": index.summary()}
        say(f"  {len(index.chunks)} chunks from {len(index.documents)} documents "
            f"in {index.build_seconds:.1f}s; dense: {index.dense_state}")

        pages, corpus_pages = _pages_by_document(db, run_id)
        names = set(pages)

        cases = dataset.known_item_cases()
        views = [document_adapter.view(d)
                 for d in document_adapter.documents_for_case(db, run_id)]
        for view in views:
            if view is not None and view.doc_type == "rhp":
                cases += dataset.section_cases(view)
                break
        # A case labelled against a document this machine does not hold cannot
        # be scored, and is dropped rather than counted as a miss.
        scorable, dropped = [], []
        for case in cases:
            if set(case.relevant) <= names:
                scorable.append(case)
            else:
                dropped.append(case.case_id)
        if limit:
            scorable = scorable[:limit]
        say(f"  {len(scorable)} labelled questions ({len(dropped)} dropped: the "
            f"document they are labelled against is not in this case)")

        scope = Scope(case_id=run_id, role=role, user_id=0)
        reader = None
        if synthesise:
            from backend.services.rag.generation.reader import get_reader
            reader = get_reader()
            say(f"  reader: {getattr(reader, 'model', None) or 'none available'}")

        scores, shown_scores, answers = [], [], []
        perf = performance_metrics.PerformanceLog(
            index_build_seconds=index.build_seconds,
            index_chunks=len(index.chunks), corpus_pages=corpus_pages)
        citations = generation_metrics.CitationAudit()
        provenance_checked: list = []

        for n, case in enumerate(scorable, start=1):
            started = time.perf_counter()
            plan = classify(case.question)
            result = hybrid_retriever.retrieve(index, plan, scope, cfg)
            out = answer_generator.answer(case.question, result,
                                          reader=reader, cfg=cfg)
            elapsed = (time.perf_counter() - started) * 1000
            perf.record(elapsed, result.timings_ms)

            # Scored twice, because the two are different questions.
            #   `considered` is the ranked candidate list: how good the
            #   ranking is, measurable past the cut-off.
            #   `selected` is what a reader is actually shown, after the
            #   evidence threshold and the context budget. hit@10 over it can
            #   never exceed final_k, and saying otherwise would be a metric
            #   measuring its own configuration.
            score = retrieval_metrics.score_case(case, result.considered,
                                                 route=plan.route)
            shown = retrieval_metrics.score_case(case, result.selected,
                                                 route=plan.route)
            scores.append(score)
            shown_scores.append(shown)
            answers.append((case.case_id, out.to_dict()))
            provenance_checked += result.selected

            audit = generation_metrics.audit_citations(out.citations, pages)
            citations.checked += audit.checked
            citations.valid += audit.valid
            citations.unknown_document += audit.unknown_document
            citations.page_out_of_range += audit.page_out_of_range
            citations.text_not_on_page += audit.text_not_on_page

            mark = "." if shown.hit_at_5 else ("~" if score.hit_at_10 else "x")
            say(f"  [{n:>3}/{len(scorable)}] {mark} {case.case_id} "
                f"rank {score.rank_of_first_hit or '-'} {elapsed:6.0f}ms "
                f"{case.question[:58]}")

        report = {
            "produced_on": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "run_id": run_id,
            "role_evaluated_as": role,
            "dataset": dataset.summary(scorable),
            "dropped_cases": dropped,
            "index": index.summary(),
            "config": {
                "index_version": cfg.index_version,
                "dense_enabled": cfg.dense_enabled,
                "dense_state": index.dense_state,
                "final_k": cfg.retrieval.final_k,
                "rrf_k": cfg.retrieval.rrf_k,
                "rerank_candidates": cfg.retrieval.rerank_candidates,
                "reranker": "evidence-reranker-1.0.0",
                "min_evidence_score": cfg.min_evidence_score,
            },
            "retrieval": retrieval_metrics.aggregate(scores),
            "retrieval_as_shown_to_the_reader": retrieval_metrics.aggregate(
                shown_scores),
            # The two label kinds are not the same task and are not averaged
            # together as though they were. A known-item question has one
            # right page out of 554; a section question has any page of the
            # section the document itself names, which is easier by
            # construction, and reporting them in one figure would flatter the
            # harder half.
            "retrieval_known_item": retrieval_metrics.aggregate(
                [s for s in scores if s.case_id.startswith("known-")]),
            "retrieval_section_level": retrieval_metrics.aggregate(
                [s for s in scores if s.case_id.startswith("section-")]),
            "retrieval_by_category": _by_category(scores),
            "generation": generation_metrics.score_generation(answers).to_dict(),
            "citations": citations.to_dict(),
            "chunk_provenance": generation_metrics.chunk_provenance(
                provenance_checked, pages),
            "performance": perf.to_dict(),
            "per_case": [s.to_dict() for s in scores],
            "compared_with_the_existing_router": _baseline(),
            "what_was_not_measured": _not_measured(cfg, index, synthesise),
        }
        return report
    finally:
        db.close()


def _baseline() -> dict:
    """What Prospect's own router scores on the same annotated pages.

    This belongs in the report rather than in a slide, because it is the
    finding: for locating the page that states a specific field, the section
    map beats lexical retrieval by a wide margin, and a reader who was told
    "we added hybrid RAG" would assume the opposite. The two sets are close
    but not identical -- the router is scored on the RHP fields it can route,
    this set covers every annotated field in every document -- so the
    comparison is indicative, not a controlled trial.
    """
    path = settings.storage_dir / "evaluation" / "routing.json"
    if not path.exists():
        return {"available": False,
                "reason": "no routing evaluation has been run on this machine"}
    overall = json.loads(path.read_text(encoding="utf-8")).get("overall", {})
    return {
        "available": True,
        "what_it_is": ("the section map plus field keywords, scored on the "
                       "same hand-annotated pages by backend/evaluate.py"),
        "router": {k: overall.get(k) for k in
                   ("fields", "hit@1", "hit@3", "hit@6", "hit@10", "mrr")},
        "caveat": ("the router is scored over the RHP fields it is asked to "
                   "route; this set covers every annotated field in every "
                   "document, so the two are indicative of each other rather "
                   "than strictly comparable."),
    }


def _by_category(scores: list) -> dict:
    groups: dict[str, list] = {}
    for score in scores:
        groups.setdefault(score.category, []).append(score)
    return {name: retrieval_metrics.aggregate(items)
            for name, items in sorted(groups.items())}


def _not_measured(cfg: RagConfig, index, synthesise: bool) -> list[str]:
    out = [
        "precision@5 and NDCG@10 are lower bounds: this is a known-item set "
        "with one labelled page per question, so a retrieved page that is "
        "relevant but unlabelled counts against them.",
        "time to first token: this build does not stream.",
    ]
    if not index.vectors:
        out.append(
            f"dense retrieval: {index.dense_state}. Every number here is "
            f"lexical retrieval plus the deterministic reranker. The hybrid's "
            f"vector half has never run in this build.")
    if not synthesise:
        out.append(
            "faithfulness and hallucination rate: no model was called, so no "
            "sentence was generated to check. Re-run with --synthesise to "
            "measure them.")
    out.append(
        "answer quality as a person would judge it: no human rated these "
        "answers, and no model was used as a judge.")
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", default="run-tonbo-demo",
                        help="the case to evaluate")
    parser.add_argument("--role", default="reviewer",
                        help="evaluate as this role; changes what is searchable")
    parser.add_argument("--synthesise", action="store_true",
                        help="also ask the configured reader to write answers")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--out", default=None, help="where to write the report")
    args = parser.parse_args(argv)

    report = run(args.run, role=args.role, synthesise=args.synthesise,
                 limit=args.limit)

    out = Path(args.out) if args.out else (
        settings.storage_dir / "evaluation" / "rag" / f"{args.run}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")

    if "error" in report:
        print(f"\n{report['error']}")
        return 1

    print("\n" + "=" * 72)
    for name, label in (("retrieval_known_item",
                         "known-item (one labelled page in the whole corpus)"),
                        ("retrieval_section_level",
                         "section-level (any page of the named section)")):
        sub = report[name]
        if not sub.get("cases"):
            continue
        print(f"{label}: {sub['cases']} questions")
        print(f"  hit@1 {sub['hit@1']:.1%}   hit@3 {sub['hit@3']:.1%}   "
              f"hit@5 {sub['hit@5']:.1%}   hit@10 {sub['hit@10']:.1%}   "
              f"MRR {sub['mrr']:.3f}")
    r = report["retrieval"]
    print(f"\nboth subsets together, {r['cases']} labelled questions "
          f"(ranked candidate list, depth {report['config']['rerank_candidates']})")
    print(f"  hit@1 {r['hit@1']:.1%}   hit@3 {r['hit@3']:.1%}   "
          f"hit@5 {r['hit@5']:.1%}   hit@10 {r['hit@10']:.1%}")
    print(f"  MRR {r['mrr']:.3f}   recall@10 {r['recall@10']:.1%}   "
          f"NDCG@10 >= {r['ndcg@10_lower_bound']:.3f}")
    if r["context_entity_recall"] is not None:
        print(f"  the period asked for was in the evidence in "
              f"{r['context_entity_recall']:.1%} of "
              f"{r['context_entity_recall_cases']} cases that name one")
    q = report["performance"]["query"]
    print(f"  latency p50 {q['p50_ms']}ms  p95 {q['p95_ms']}ms  "
          f"max {q['max_ms']}ms")
    shown = report["retrieval_as_shown_to_the_reader"]
    print(f"  of the {report['config']['final_k']} passages a reader is shown: "
          f"hit@1 {shown['hit@1']:.1%}  hit@5 {shown['hit@5']:.1%}  "
          f"MRR {shown['mrr']:.3f}")
    g = report["generation"]
    if g["reader_failures"]:
        print(f"  the reader failed on {g['reader_failures']} of "
              f"{g['answered'] + g['abstained']} questions, so those carry "
              f"evidence and no written answer")
    if g["faithfulness"] is not None:
        print(f"  faithfulness {g['faithfulness']:.1%} over "
              f"{g['sentences_checked']} generated sentences "
              f"(hallucination rate {g['hallucination_rate']:.1%}); "
              f"{g['answers_with_a_removed_sentence']} answer(s) had a "
              f"sentence struck out")
    c = report["citations"]
    print(f"  citations valid {c['citations_valid']}/{c['citations_checked']}")
    p = report["chunk_provenance"]
    print(f"  chunks on their stated page "
          f"{p['chunks_on_their_stated_page']}/{p['chunks_checked']}")
    misses = r["cases_with_no_hit_in_10"]
    if misses:
        print(f"\n{len(misses)} question(s) found no labelled page in 10:")
        for miss in misses:
            print(f"  {miss['case_id']}  {miss['question'][:60]}")
            print(f"     labelled {miss['labelled']} -> returned {miss['returned']}")
    base = report["compared_with_the_existing_router"]
    if base.get("available"):
        b = base["router"]
        k = report["retrieval_known_item"]
        print(f"\nagainst Prospect's own router on the same annotated pages:")
        print(f"  router    hit@1 {b['hit@1']:.1%}  hit@3 {b['hit@3']:.1%}  "
              f"hit@10 {b['hit@10']:.1%}  MRR {b['mrr']:.3f}  "
              f"({b['fields']} fields)")
        print(f"  this RAG  hit@1 {k['hit@1']:.1%}  hit@3 {k['hit@3']:.1%}  "
              f"hit@10 {k['hit@10']:.1%}  MRR {k['mrr']:.3f}  "
              f"({k['cases']} questions)")
        print("  for locating the page that states a named field, the "
              "section map wins and is not replaced.")

    print("\nnot measured:")
    for line in report["what_was_not_measured"]:
        print(f"  - {line}")
    print(f"\nwritten to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
