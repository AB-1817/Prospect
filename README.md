# Prospect

**AUreka 2026 — Use Case 2, Round 3 prototype. Team Outliers.**

An IPO appraisal is assembled here. It is not decided here.

Prospect turns a 554-page Red Herring Prospectus and the filings around it into
an IPO Working (Excel), an IC Note (Word), an Exception Report and an Audit
Trail. Every figure in those files names the document, the page and the
sentence it came from, and was blocked from entering until deterministic code
confirmed that the sentence is on that page and the figure is inside the
sentence.

The system makes no recommendation. The Recommendation section of the IC Note
ships empty, on purpose.

---

## The four rules

These are structural, not aspirational. Each is enforced by code, and there is
a test that fails if it stops being true.

| Rule | Where it is enforced |
|---|---|
| **No number without a page.** | `services/extractor/verifier.py` — the quote must be found on the cited page and the figure must lie inside the quote, or the value is rejected and never reaches an output. |
| **No calculation inside a model.** | `services/engine/calc.py` — every metric is `decimal.Decimal` arithmetic over verified facts. The model is asked only to read. It is never asked to compute, compare, conclude or recommend. |
| **No silent choice between disagreeing sources.** | `services/conflicts.py` — when two documents state different values for one field, the field is withheld from every output until a person picks one and types why. |
| **No automated conclusion under an uncertain policy version.** | `services/policy/engine.py` — a rule whose input did not clear verification is `blocked`; a rule the documents never supplied is `manual_review`. Neither is counted as a conclusion. |

A fifth is served at `GET /api/principles` and is the reason the note has no
recommendation in it.

---

## How it works

```
documents ──▶ routing ──▶ extraction ──▶ VERIFICATION GATE ──▶ facts
                 │           (AI)         (deterministic)        │
            section map                         │                │
            + keywords                    rejected ──▶ exceptions │
                                                                  ▼
  outputs ◀── reconciliation ◀── policy engine ◀── calc engine ◀──┘
     │            (Python == Excel)      (YAML)      (Decimal)
     ▼
  audit trail (hash-chained, append-only)
```

**Three layers.** A model reads pages and proposes values. Deterministic code
verifies and calculates. A person decides.

**Routed, not retrieved.** Each field sees between two and six pages of the
554, chosen by a section map built from the prospectus's own table of contents
and scored against the field's keywords. There is no vector store, because the
question is not "which pages are about this" but "which page states this".

**The gate is a barrier, not a review.** An unverified value cannot physically
reach the workbook or the note. The pipeline enforces it; no prompt is involved
and no confidence score can override it. A model that is 99% sure of a sentence
that is not on the page is refused exactly as one that is 20% sure.

**The build verifies itself.** After the workbook is written, every formula in
it is read back out of the saved file and re-derived in Python with exact
decimal arithmetic. One divergence refuses the release. "100% numerical
accuracy" is therefore a property of the release process, testable on demand,
rather than a claim.

---

## What is in the box

| | |
|---|---|
| **Field catalogue** | 49 fields, 25 critical, frozen with a digest. Each names its expected unit, period, source tier and the sections it may be sought in. |
| **Source hierarchy** | 6 tiers: RHP > exchange and price-band filings > anchor intimation > investment policy > approved public snapshots > previous notes. |
| **Policy** | 7 mandatory checks and 2 exposure limits, as YAML with clause references a compliance officer can read. Every result is stamped with the policy file's hash. |
| **Gold set** | 48 hand annotations — 37 asserted readings and 11 reasoned absences — each with its document, page and sentence, plus 6 witnesses that corroborate from a second source and are not scored. |
| **Tests** | 377, including the whole gold set pushed through the real gate against the real PDFs. |
| **API** | 42 routes. |
| **UI** | 8 screens: Documents, Extraction, Conflicts, Calculations, Policy, Outputs, Audit, Scorecard. |

### The gold set does two jobs

It is the accuracy benchmark: agreement is measured against a human who read
the document, so scoring is a comparison rather than an opinion.

It is also how the system demonstrates without a model behind it. The
annotations are fed in as readings and face every check a model's answer
faces. **A hand annotation gets no privilege for being human.** Building it
this way caught seven real defects that no unit test had — an en dash that
dropped two entire sections from the section map, a correct printed page
number being silently reinterpreted as a PDF index, a unit check that rejected
nine correct readings, bracketed negatives asked for in the prompt and then
stripped by the parser, among others — and it caught four annotations that
were themselves wrong, where the gate was right to refuse them.

### Two figures in the supplied sample output that the prospectus contradicts

Found by the gate, not by looking for them:

| Field | Sample output | What the RHP states | Page |
|---|---|---|---|
| Net worth, FY2026 | ₹610.84 Cr | ₹553.159 Cr (5,531.59 million) | printed 428 |
| NAV per share, FY2026 | 106.64 | 96.57 | printed 428 |

Both are recorded in `backend/data/gold_set.yaml` with the page, as part of
the annotation note.

---

## Running it

Python 3.10+, Node 18+.

**The supplied case documents are not in this repository.** They are not ours
to redistribute, and part of the package is classified Confidential — the
investment policy extract and the capital market exposure summary. The same
rule is enforced in the code, so it would be strange to break it here. Place
the package in `data/sources/`, keeping the organisers' folder names, before
running the tests: a good many of them read the real PDFs rather than
fixtures, which is deliberate and is why they catch what they catch.

```bash
pip install -r requirements-dev.txt
cp .env.example .env            # a Gemini key is optional; see below
python -m pytest backend/tests -q
uvicorn backend.main:app --reload --port 8000
```

```bash
cd frontend && npm install && npm run dev      # http://localhost:5173
```

`GET /api/health` reports what is configured and what is not — worth checking
before a demo.

To build a complete run from the bundled documents in one command:

```bash
python -m backend.demo
```

That registers the documents, reads every field, puts each reading through the
gate, scans for conflicts, computes the appraisal, writes and reconciles the
four outputs, and prints the scorecard. Add `--model` to read with Gemini
instead of the hand annotations; everything downstream is identical.
[`DEMO.md`](DEMO.md) is the walkthrough for showing it to someone.

### Without an API key

Everything but the live extraction pass runs with no key at all. The gold set
stands in for the model, through the same gate, which makes a complete
end-to-end demonstration possible offline. With a key
(free, from <https://aistudio.google.com/apikey>) the extraction screen runs
Gemini 2.0 Flash against the routed pages for real; put it in `.env` as
`GEMINI_API_KEY`.

### Database

SQLite by default, so a clone runs with no setup. Point `DATABASE_URL` at a
Supabase Postgres URI for the hosted deployment. The schema is created at
startup from the SQLAlchemy models and the create is idempotent; there is no
migration history, because this prototype has had one schema and inventing a
migration chain for it would be ceremony rather than engineering.

### Scanned documents

Three of the fifteen files carry no extractable text: both price band
advertisements, which are scans of newspaper pages, and the thirteen-page
investment policy extract. `services/parser/ocr.py` reads them, and the part
of it worth reading is the refusal rather than the recognition.

Recognition decides *where a page is sent*. A local engine reads it on this
machine; a vision model reads it by uploading an image of it. The policy
extract is classified confidential, which makes that upload the one thing the
governance rules for this case forbid outright — so an engine declares whether
it is local, and a remote engine is refused for any document above public. The
refusal raises before a single page is handed over; it is not a warning that
can be clicked past.

Recognition is an offline pass, because a newspaper page takes Tesseract about
forty seconds and that cannot happen inside a web request:

```bash
python -m backend.ocr_pass
```

It writes each page's words **and their boxes** to `storage/ocr/<sha256>.json`,
keyed on the file's checksum rather than its name. From then on the parser
serves a recognised page exactly as it serves a typeset one, so the router, the
verification gate and the page viewer cannot tell the difference — and
click-to-source still draws a box round the recognised sentence.

Recognised text gets no concession at the gate. All 28 scanned pages in the
package read at 0.73–0.96 confidence, and the price band verifies out of both
advertisements at a 97% match. Tesseract has no glyph for the rupee sign in the
English training data and renders it as stray punctuation, differently in each
of the two newspapers; the figures survive intact and the garbled currency mark
is left in the annotation rather than tidied away.

### Corroboration

A field is authoritatively stated by one source. Some fields are stated again,
independently, by another: the price band appears in the exchange filing and in
both advertisements, and the face value appears in the prospectus and in both.
A field may therefore name `corroborate` tiers in the catalogue, and is read
from each of them.

The two readings then go to the conflict scanner like any other pair. If they
agree, the system has **observed** that three documents agree rather than
assuming it. If they disagree, the field is withheld until a person chooses. A
corroborating source can confirm a reading or stop it; it can never quietly
override one, because `source` still decides which value the hierarchy uses.

In the gold set a second reading is a *witness* (`corroborates: true`). A
witness answers for its own document and is deliberately excluded from the
score: accuracy is agreement per field, and counting the price band three times
because three documents print it would pad the denominator with the easiest
readings in the package.

### Deployment

`render.yaml` (API) and `frontend/vercel.json` (browser app) are the hosted
configuration. The Render service mounts a persistent disk at `storage/`
deliberately: generated files are recorded with a checksum and a download is
refused when the file on disk no longer matches, so on an ephemeral filesystem
every release would become unverifiable at the next deploy.

---

## The scorecard

Screen 8 reports the seven criteria the evaluation asks for. Numbers a system
reports about itself are the easiest numbers in any system to make flattering,
so each measure carries its method in a sentence, the denominator it was
counted over, and whatever qualifies it. A criterion the system cannot measure
reports as **not measured** — not as zero, which would be a claim, and not as
full marks, which would be a lie.

Against the bundled Tonbo package, with the gold set standing in for the model:

| Criterion | Target | Measured | |
|---|---|---|---|
| Extraction accuracy | ≥95% | **100.00%** | 48 of 48 annotated fields |
| Numerical accuracy | 100% | **100.00%** | 86 of 86 workbook formulas re-derived in Python |
| Source traceability | 100% | **100.00%** | 37 of 37 facts carry a page and a sentence |
| Policy checks concluded | 100% | **57.14%** | 4 of 7; three are held for a person, each with its reason printed |
| Output completeness | ≥90% | **90.91%** | 40 of 44 critical fields and engine metrics |
| Productivity | ≥60% | *not measured* | the baseline is a person's hours, which this system cannot observe |
| Auditability | 100% | **100.00%** | 79 of 79 events, every hash recomputed |

Two of these deserve their definitions stated plainly, because a looser
reading of either would flatter us.

**Extraction accuracy** is counted over every annotated field, and a field the
system failed to read counts against it. It is not "of the fields we returned,
how many were right" — that definition lets a system score well by returning
almost nothing.

**Policy checks concluded** counts rules that reached pass, fail *or*
conditional. A rule that fails is the system working. What is *not* counted is
a rule held for manual review: two of the three open ones here need the bank's
own position — its holding in the issuer, its group exposure — which no
prospectus contains and the system will not guess. The third needs a
post-issue promoter holding that the RHP prints as `[●]`.

**Productivity** has no figure because there is nothing honest to put there.
The comparison is against a person drafting the same note by hand; that has to
be timed by the team and entered beside this number.

---

## Layout

```
backend/
  main.py                     42 routes, CORS, startup schema
  models/core.py              10 tables
  services/
    ingest.py                 registry, SHA-256, classification by file name
    parser/                   PyMuPDF text with coordinates, section map,
                              printed-page ↔ PDF-index labelling
    extractor/                router, Gemini client, verification gate,
                              field catalogue, gold-set annotations
    engine/                   Decimal calc with lineage, guards, units
    policy/                   rules.yaml + evaluator
    output/                   Excel, Word, exception report, audit export,
                              the reconciler, and release
    conflicts.py  audit.py  exposure.py  scorecard.py
  data/
    field_catalogue.yaml      49 fields, digest-stamped
    gold_set.yaml             48 hand annotations
  tests/                      377 tests
frontend/src/
  pages/                      the 8 screens
  components/                 primitives, PDF page viewer with highlight box
```

### One thing worth reading the code for

`services/engine/appraisal.py`, `_fresh_issue`. Tonbo is a pure offer for
sale, and the prospectus prints the fresh issue as **"Not applicable"** rather
than as a zero. A numeric field cannot be annotated from those words, so the
extractor records it as absent — correctly. Left there, the headline issue
size would be blocked for want of a figure the document declined to write.

So there is one derivation, and only one. The prospectus states, on a single
line, the shares outstanding *prior to* and *after* the offer. Where both are
verified and equal, the document has itself proved that no new share is
created. The derived zero carries both citations, the workbook says in the
lineage that it was derived and not read, and if the two counts differ or
either is missing, nothing is derived and the metric stays blocked.

That is the shape of every judgement call in this codebase: find what the
document actually proves, derive from that in code that shows its working, and
refuse where it proves nothing.

---

## Handling of the supplied data

The package's internal documents are classified Confidential. The investment
policy extract and the capital market exposure summary are **never sent to any
external service**: no confidential document is routed to the model, and the
`/api/runs/{id}/exposure` endpoint refuses an analyst role with a 403. Of the
49 catalogue fields, exactly one (`credit_rating`) is sourced from a
non-public document, and it is read locally.

Third-party components used: FastAPI, SQLAlchemy, Pydantic, PyMuPDF, openpyxl,
python-docx, python-pptx, PyYAML, rapidfuzz, React, Vite, Tailwind, and Google
Gemini 2.0 Flash for extraction only.
