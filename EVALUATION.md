# Evaluation

Every number below is produced by a command in this repository, against the
documents in `data/sources/`. Each row names the command, so none of it has
to be taken on trust. Where something is not measured, the row says so
instead of estimating — an estimate in this table would be the one thing that
makes the rest of it worthless.

Measured on 20 December 2026, reader `openai/gpt-oss-120b` (Groq).
Reproduce the lot with:

```bash
python -m backend.evaluate --live     # extraction, the gate, routing
python -m backend.reconcile           # our figures against the supplied sample
python -m backend.preflight           # credentials, confidential files, labels
python -m pytest backend/tests -q     # 737 tests
```

---

## Against the stated criteria

| Area | Weight | Acceptance indicator | Measured | Where |
|---|---|---|---|---|
| Extraction accuracy | 20% | ≥95% of mandatory fields | **63.0%** reached an output (29 of 46). Of what it accepted, **100% is correct** (0 wrong accepted). | `backend/evaluate.py` → `storage/evaluation/latest.json` |
| Numerical accuracy | 20% | 100% for formula-driven calculations | **13 of 13** figures agree with the supplied sample working; 10 identical, 3 equal within 0.03%. | `backend/reconcile.py` |
| Source traceability | 15% | 100% of material facts linked to source/page | **100%.** No figure reaches an output without a document, a page and the sentence it was read from; the gate refuses it otherwise. **0 of 83** wrong neighbouring figures were accepted. | `backend/services/extractor/verifier.py`, `cellproof.py` |
| Policy compliance | 15% | All applicable limits tested; breaches and uncertainty flagged | All **7** mandatory checks with clause references, reported pass / fail / conditional / manual review, plus regulatory and internal exposure limits with utilisation and headroom. | `backend/services/policy/rules.yaml`, `backend/data/exposure_limits.yaml` |
| Output completeness | 10% | ≥90% of standard note sections populated | **10 of 10** required sections, plus two annexures. | `backend/services/output/word_gen.py` |
| Productivity | 10% | ≥60% reduction in first-draft time | **Not measured.** See below. | `backend/data/manual_baseline.yaml` |
| Usability and auditability | 10% | Reviewer can correct, approve, regenerate, inspect version history | All four, over a hash-chained append-only audit trail. | `backend/routers/review.py`, `backend/services/audit.py` |

### The one that is not measured

Productivity asks for a reduction against a manual first draft. A manual
first draft is a measurement of people, and nobody has timed one. The file
says `measured: false` and the scorecard prints "not measured" rather than a
zero, which would be a claim, or an estimate, which would be an invention.

Everything needed to record it is in place: time one IC-note section by hand,
fill in `tasks` in `backend/data/manual_baseline.yaml`, delete
`measured: false`. The system's own time for the same run is already taken
from the audit trail.

---

## Extraction, in full

46 mandatory fields scored against 54 hand annotations in
`backend/data/gold_set.yaml`, each recording the document, the printed page
and the sentence a person read the value from.

| Outcome | Count | What it means |
|---|---|---|
| Correct and accepted | 29 | reached an output, and is right |
| **Wrongly accepted** | **0** | **the number that matters: nothing wrong got through** |
| Correctly refused | 4 | the gate refused a reading that was also wrong |
| Wrongly refused | 10 | the reading was right and the gate refused it anyway |
| Not found | 3 | the model returned nothing |

Where the 17 losses happen, so the next piece of work is obvious:

| Stage | Count |
|---|---|
| `PERIOD_MISMATCH` — the figure belongs to another column of the same table | 6 |
| `CITATION_MISS` — the model quoted something the page does not say | 5 |
| `CELL_PROOF_MISS` — the cell's row, column, basis or scale could not be settled | 3 |
| `EXTRACTION_MISS` — the right page was shown and nothing was found | 3 |

Coverage is the honest headline and it is below the 95% bar. The second row
of the first table is the one worth reading beside it: **the system has never
accepted a wrong figure**, across 46 live fields and 83 deliberately
mis-offered neighbouring figures. A refused reading costs coverage and
reaches no output; an accepted wrong one reaches the committee.

---

## Reconciliation against the supplied sample

The package includes a validated IPO Working. Its own governance file gives
it standing as a "format and logic reference only, not primary factual
evidence", so this is not scoring against an answer key — it is the same
side-by-side the system performs on any two sources, with the page settling
any difference.

**13 of 13 comparable figures agree.** 10 identical: issue size in shares and
in crore, both price bands, face value, lot size, pre- and post-issue shares,
employee reservation, anchor allocation. 3 equal within 0.03%: the two P/E
ratios and EPS, because this system divides by the earnings per share printed
in the prospectus and verified against page 139 (8.88), where the sample
divides by an unrounded 8.882356. Both are defensible; ours is the one a
reviewer can check against a page.

**10 cells of the supplied workbook hold `#REF!` errors** and cannot be
checked against anything, and two of its sheets carry content from unrelated
deals. Neither is counted as a disagreement.

---

## What is deliberately not claimed

- **Productivity**, as above.
- **Dense retrieval** in the optional research subsystem has never run: no
  embedding provider is reachable in this build. Every retrieval figure is
  lexical plus a deterministic reranker, and the code reports
  `dense: disabled` rather than implying a vector half that never ran.
- **Faithfulness and hallucination rate** for generated research answers.
  Evidence mode writes no sentences, so there is nothing to score.
- **The bank's exposure utilisation figures** in
  `backend/data/bank_position.yaml` are simulated, because the real position
  is not in the package. Four of the six figures are labelled as invented
  wherever they appear, and `python -m backend.preflight` fails if a label is
  removed.
- **Extraction accuracy for any issuer but Tonbo.** The system was run
  against two other prospectuses (Atomberg, Svatantra) to test that it is not
  fitted to one document — section resolution 16/16 on all three — but there
  are no hand annotations for them, so `backend/multi_issuer.py` reports
  coverage and pins accuracy to `null`.

## The optional research subsystem, measured

`RAG_ENABLED` is off by default and the appraisal does not use it. Over 61
hand-labelled questions:

| Locating the page that states a named field | hit@1 | hit@3 | hit@10 | MRR |
|---|---|---|---|---|
| This project's section-map router | 70.2% | 95.7% | 100% | 0.837 |
| The hybrid retrieval subsystem | 7.5% | 15.1% | 45.3% | 0.160 |

The router wins and is not replaced. Retrieval earns its place on
section-level disclosure questions, at hit@5 75%, which the router was never
built to answer. This is recorded because the opposite is what "we added
hybrid RAG" would lead a reader to assume.
