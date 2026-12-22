# Prospects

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

## Try it

Live at **https://prospect-nine-phi.vercel.app/** — the three role cards on
the door are the three permission boundaries the system enforces, picked
without a password because this installation is a prototype in front of
reviewers, not a public service. Any role will walk the whole workflow; the
Approver sees the release gate.

The deployment runs the same code as this repository, against the same
pipeline and the same verification gate. The free-tier backend sleeps after
fifteen quiet minutes, so the first click after idle takes about half a minute
to come back.

---

## The rules

These are structural, not aspirational. Each is enforced by code, and there is
a test that fails if it stops being true.

| Rule | Where it is enforced |
|---|---|
| **No number without the cell it sits in.** | `services/extractor/cellproof.py` — a page and a row are not enough. The figure's row label, column heading, period, accounting basis and scale are read from the page's own coordinates. A restated statement prints four years side by side, so ₹727.57 Mn offered as FY2026 is refused: the page says it is FY2025. A cell the page cannot settle is refused too. |
| **No number without a page.** | `services/extractor/verifier.py` — the quote must be found on the cited page and the figure must lie inside the quote, or the value is rejected and never reaches an output. |
| **No identity without a sign-in.** | `routers/deps.py` — a name or a role in a header or a request body is not read at all. Identity comes from a session token, every decision carries the account that made it, and a request body naming a reviewer is rejected rather than ignored. |
| **No final release without a second person.** | `services/release_control.py` — a draft is a working paper. A final release needs an account whose role is to approve, who did not prepare the case, with every blocking item closed against the same evidence hash and the same policy file the draft was built from. |
| **Absence is never reported as a clean bill of health.** | `services/disclosure.py` — litigation, related parties and the audit opinion report one of five states. "The pages were read and said neither" is a different state from "the document says there are none", and from "nobody looked". The sentence that decided it is quoted with its page. |
| **No sentence with a figure nobody can source.** | `services/claims.py` — every sentence proposed for the note's narrative is a claim bound to the evidence it cites. A figure in it that is not among that evidence blocks the sentence, whether a template or a language model wrote it. Blocked sentences go to the exception report. |
| **Nothing the day did not know.** | `services/engine/appraisal.py` — a case has a decision date. A document published after it, or whose publication date nobody has recorded, takes no part in the appraisal, so November's results cannot quietly improve an October decision. |
| **No calculation inside a model.** | `services/engine/calc.py` — every metric is `decimal.Decimal` arithmetic over verified facts. The model is asked only to read. It is never asked to compute, compare, conclude or recommend. |
| **No silent choice between disagreeing sources.** | `services/conflicts.py` — when two documents state different values for one field, the field is withheld from every output until a person picks one and types why. |
| **No automated conclusion under an uncertain policy version.** | `services/policy/engine.py` — a rule whose input did not clear verification is `blocked`; a rule the documents never supplied is `manual_review`. Neither is counted as a conclusion. |

One more is served at `GET /api/principles` and is the reason the note has no
recommendation in it.

---

## How it works

![Prospect architecture](docs/architecture.png)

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

### One figure, end to end

The same pipeline seen as the journey of a single number. A model is involved
at step 2 and nowhere else; every stage after it can only accept, refuse, or
hand the question to a person.

![The life of a figure](docs/control-loop.png)

Both diagrams are generated from `docs/architecture.html` and
`docs/control-loop.html` — edit the HTML and run `node docs/shots.mjs
diagrams` rather than editing the PNG.

---

## What is in the box

| | |
|---|---|
| **Field catalogue** | 62 fields, 25 critical, frozen with a digest. Each names its expected unit, period, source tier, the row wording it must sit in, and the sections it may be sought in. |
| **Source hierarchy** | 6 tiers: RHP > exchange and price-band filings > anchor intimation > investment policy > approved public snapshots > previous notes. |
| **Policy** | 7 mandatory checks as YAML with clause references a compliance officer can read, plus a separate exposure engine: RBI's aggregate and direct capital-market ceilings kept apart from the bank's own internal limits, in `data/exposure_limits.yaml`. Every result is stamped with the policy file's hash. |
| **Gold set** | 54 hand annotations — 47 asserted readings and 7 reasoned absences — each with its document, page and sentence, plus 6 witnesses that corroborate from a second source and are not scored. |
| **Tests** | 753, including the whole gold set pushed through the real gate against the real PDFs. 105 of them cover the optional research subsystem, which the appraisal does not depend on. |
| **Claim ledger** | Every sentence in the note's narrative sections is bound to the evidence it rests on; a figure that is not among the figures its sentence cites blocks the sentence. |
| **Measured against the rubric** | [`EVALUATION.md`](EVALUATION.md) — every criterion, the command that produces its number, and what is deliberately not claimed. |
| **Reconciliation** | `python -m backend.reconcile` — this system's figures beside the supplied sample working: 13 of 13 agree, and the sample's 10 `#REF!` cells are counted rather than skipped. |
| **Pre-release check** | `python -m backend.preflight` — credentials, confidential files, and whether every figure still says if it is published or invented. |
| **Qualitative disclosures** | Litigation, related parties and the auditors' report, read from the prospectus and reported as a disclosure state with the sentence behind it. |
| **Entity registry** | The issuer and its promoters by name, each with its page, so the ₹50 Cr group cap says who it is about. It computes no group exposure. |
| **API** | 59 routes, every one of them behind a session. |
| **UI** | A landing page and 10 workspace screens: Documents, Extraction, Conflicts, Calculations, Policy, Decision support, Outputs, Audit, Scorecard, IPO Research. Light and dark, and a contextual guide on every screen that explains what that screen refuses to do as well as what it does. |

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

### A figure in the supplied sample workbook that the prospectus contradicts

Found by the gate, not by looking for them:

| Field | Sample output | What the RHP states | Page |
|---|---|---|---|
| Net worth, FY2026 | ₹610.84 Cr | ₹553.159 Cr (5,531.59 million) | printed 428 |

The sample workbook is wrong in `IPO Summary`, cell G21. The sample Word note
carries the correct figure. This is recorded in `backend/data/gold_set.yaml` with the page, as part of
the annotation note.

---

## The workspace

Photographed from a real run of the bundled Tonbo package — 16 documents,
74 readings, 18 metrics, 7 policy rules and 106 audit events — not mocked up.
Regenerate them with `node docs/shots.mjs screens run-tonbo-demo` against a
running app.

Every screen carries the banner you can see below: **this run was seeded from
the hand annotations rather than read by a model**, and the system says so
rather than letting a reader assume otherwise. The same screens look identical
on a live run; only the banner and the scorecard's extraction row change.

### The landing page

![Landing page](docs/shot-landing.png)

Light and dark throughout. The preview panel is illustrative, and labelled as
such — the real figures start one click away, at *Open Workspace*.

### Documents — the registry, with a checksum and a classification per file

![Document register](docs/shot-documents.png)

Each file is stored by the SHA-256 of its bytes, so the same document supplied
twice is recognised rather than registered twice. **Rank** is the source tier
that settles disagreements — the prospectus is 1, exchange filings 2, the
anchor letter 3. **Classification** is what governs the OCR path: the two
`confidential` rows may never be sent to a remote reader. Two documents carry
no publication date and the register says `not used until dated` rather than
guessing one, because a case has a decision date and an undated document
cannot be shown to precede it.

### Extraction — click any figure and the page it came from opens beside it

![Extraction and click-to-source](docs/shot-extraction.png)

The reviewer clicked *Basic EPS, FY2026*. The right-hand pane renders **printed
page 139 of the real 554-page prospectus** with the quoted sentence boxed, and
reports `Cell proved: 9.19 sits in the row "March" and the FY2026 column,
consolidated`. The table on that page prints four years side by side — this is
exactly the layout the cell proof exists for. Note `Model confidence 0.00`
carries no weight: the gate consults the page, not the model's opinion of
itself. A correction cannot be typed without a document and a page to hang it on.

### Calculations — every metric shows its formula and its inputs

![Calculations with lineage](docs/shot-calculations.png)

`Issue size = total_issue_shares × price_band_upper / 1,00,00,000`, and so on
for all 18. The first row is the one judgement call in the codebase, stated in
full: the prospectus prints the fresh issue as *"Not applicable"* rather than
as a zero, so the zero is **derived** from the share count being identical
before and after the offer (57,282,100 both sides) and the row says so.

### Policy — seven rules, with the clause, the threshold and the headroom

![Policy checks](docs/shot-policy.png)

`PASS`, `CONDITIONAL` and `MANUAL REVIEW` are different states and are never
collapsed into a score. *Post-issue market capitalisation* passes with
₹2,009.75 Cr of headroom against the ₹2,000 Cr floor. *Post-issue free float*
is held for a person because the figure was never available — the row says
that, rather than reporting a zero or a pass.

### Outputs — a release that refuses to be released

![Outputs and release control](docs/shot-outputs.png)

The draft is built: 45 verified inputs, 18 metrics computed, 1 refused, 0
fields withheld. The *final release* is nevertheless **blocked on six items**,
each named with the reason it cannot be concluded and where to close it. The
line at the bottom is the four-eyes rule doing its job — *"only an account
with the approver role can approve a release; you are signed in as reviewer."*
The release is pinned to an evidence hash and a policy hash: if either
changes, the draft and its sign-offs stop counting.

### Audit — hash-chained, and it records the refusals too

![Audit trail](docs/shot-audit.png)

Each event carries the hash of the one before it (`prev` / `this`), and the
header re-verifies all 106 on demand. Events 105 and 106 are the two attempts
the demo makes *on purpose* and the system refuses: a reviewer trying to
approve, and an approver trying to approve with six items still open. Event
102 records that the IC Note shipped with its **recommendation section left
empty for the committee**.

### Scorecard — including what it refuses to measure

![Evaluation scorecard](docs/shot-scorecard.png)

Numerical accuracy and source traceability are at 100.00%. Policy checks
concluded reports **57.14%**, not a rounded-up figure, and names the three
rules held for a person underneath. Extraction accuracy reports **not
measured** on this run, because a case seeded from the same annotations it
would be scored against proves nothing about a model.

Also in the workspace, and not reproduced here: **Conflicts**, which is empty
on this run and says so — the values printed in more than one document agree
exactly, which the system reports as something it *observed* rather than
assumed; **Decision support**, the questions an analyst is left to answer; and
**IPO Research**.

---

## Running it

Python 3.12 (3.10+ should work; 3.12.2 is what this was built and measured
on), Node 18+.

**The supplied case documents are in this repository, which is private.** That
is a decision, not an oversight, and it is recorded in `distribution.yaml` with
its reason and its date: a clone should be complete and runnable without a
reviewer assembling the package by hand first. The package's governance file
classifies it Confidential and forbids uploading confidential information to an
unapproved *public* repository; a private one is not that, and whether this
account is an approved platform is the owner's judgement.

`python -m backend.preflight` restates this on every run rather than letting it
fade into the background, and it verifies the condition the decision rests on —
that the repository is private — against GitHub rather than against the file
that claims it. **If this repository is ever made public, read
`distribution.yaml`'s `if_made_public` note first: deleting the documents from
the tip does not remove them from the history.**

Three things are still absent, and two of them no file can authorise:
`storage/` (live account passwords, and 74 MB of cache that
`python -m backend.demo` rebuilds), `.env` (the API keys), and the capital
market exposure summary, which is the bank's own position rather than anything
about the issuer.

Where the package is absent, the suite still runs: 472 tests pass and 145 skip,
each naming the directory it wanted.

```bash
pip install -r requirements-dev.txt
cp .env.example .env            # a model key is optional; see below
python -m pytest backend/tests -q               # 753 passed, with the package
python -m backend.users add you "Your Name" reviewer
uvicorn backend.main:app --reload --port 8000
```

Before anything leaves the machine:

```bash
python -m backend.preflight        # credentials, confidential files, labels
```

There is no default account and no way in without one. `python -m backend.users
demo` creates one account per role with random passwords and writes them to
`storage/demo_credentials.txt`, which git ignores; `python -m backend.demo`
calls it for you.

**`DEMO_ROLES=true` opens a second door, and it is a demonstration door.** The
app then offers the three roles as a choice and enters as the demonstration
account for the one picked, with no password asked for. This is on in this
prototype so that a reviewer can watch an approver be refused their own draft
without first being handed three passwords. What it does *not* do is weaken the
rule above it: the choice still mints a real session token, the server still
reads identity from that token alone, and a request that names a role in its
body is still rejected. It changes who may obtain a session, not whether one is
required.

It is off unless something turns it on: `config.py` defaults it to `False`, so
an installation that says nothing about it gets the closed door. `render.yaml`
turns it on for the hosted service, which is the deliberate choice described
above and not an oversight. Nothing private is behind that door: the bank's
exposure *utilisation* in `backend/data/bank_position.yaml` is simulated and
labelled as such wherever it appears, the capital figures beside it are AU's
own published Pillar 3 disclosure, and the case package is already in this
public repository. A bank running this for real sets `DEMO_ROLES` nowhere and
issues accounts with `python -m backend.users add`.

```bash
cd frontend && npm install && npm run dev      # http://localhost:5173
```

`GET /api/health` reports what is configured and what is not — worth checking
before a demo.

To build a complete run from the bundled documents in one command:

```bash
python -m backend.demo
```

That creates the demo accounts, registers the documents, reads every field,
puts each reading through the gate, scans for conflicts, computes the appraisal
as it stood on 15 October 2026, writes and reconciles the four outputs, prints
the scorecard — and then tries three things that must fail: a figure taken from
the wrong year's column, an approval by the person who prepared the draft, and
an approval while items are still open. It prints the refusal for each.

Add `--model` to read with the configured model instead of the hand
annotations; everything downstream is identical. [`DEMO.md`](DEMO.md) is the
walkthrough for showing it to someone.

### Without an API key

Everything but the live extraction pass runs with no key at all. The gold set
stands in for the model, through the same gate — and a run built that way is
labelled **seeded** on every screen, because a benchmark that reads its own
answer key proves nothing about a model. The scorecard refuses to report an
extraction accuracy for such a run at all.

With a key the extraction screen reads the routed pages for real.

**Groq reads** (`openai/gpt-oss-120b`, free from
<https://console.groq.com/keys>), which is how this prototype is configured
and measured. `READER` in `.env` names which provider goes first, because
which one is usable changes with whose free allowance is intact — Gemini's
free tier is 20 requests a day, which a single evaluation run exhausts.

With a key for the other provider too, it stands behind the first: a hosted
model has quiet days, and the appraisal should not stop for one. When the
first reader cannot answer, the other is asked, and the field records the
model that actually answered rather than the one that was asked first. A
provider that reports its allowance spent sits out the rest of the run
instead of being retried on every field, but still serves answers it has
already cached.

Every critical field is read twice. Configured as it is now, the second
reading comes from `qwen/qwen3.8-27b`; with both makers available it comes
from the other maker, because two passes of one model agreeing proves only
that the model is consistent.

Google retires model ids. If extraction starts failing with a 404 that names a
replacement, put that name in `GEMINI_MODEL` and check `/api/health`.

### Database

SQLite by default, so a clone runs with no setup. Point `DATABASE_URL` at a
Supabase Postgres URI for the hosted deployment. `backend/migrate.py` runs at
startup: it creates new tables and adds new nullable columns, and does nothing
else. Nothing is dropped, renamed or rewritten, because an audit trail that a
schema change can edit is not an audit trail.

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

Against the bundled Tonbo package, with the gold set standing in for the model
(so extraction accuracy is deliberately not reported — see below):

| Criterion | Target | Measured | |
|---|---|---|---|
| Extraction accuracy | ≥95% | *not measured here* | the case was seeded from the answer key; the live figure is below |
| Numerical accuracy | 100% | **100.00%** | 90 of 90 workbook formulas re-derived in Python |
| Source traceability | 100% | **100.00%** | 45 of 45 facts carry a page and a sentence |
| Policy checks concluded | 100% | **57.14%** | 4 of 7; three are held for a person, each with its reason printed |
| Output completeness | ≥90% | **95.45%** | 42 of 44 critical fields and engine metrics |
| Productivity | ≥60% | *not measured* | the baseline is a person's hours, which this system cannot observe |
| Auditability | 100% | **100.00%** | every event's hash recomputed and matching |

---

## What the model actually does, measured

`python -m backend.evaluate --live` reads every annotated field from the public
documents with the live model and compares the result with the hand
annotations. Measured 20 December 2026, on **one issuer**, with
`openai/gpt-oss-120b` reading all 46 fields:

| | |
|---|---|
| Fields attempted | 46 |
| Read correctly **and** accepted by the gate | 29 |
| **Accepted but not matching the annotation** | **0** |
| Wrong, and refused by the gate | 10 |
| **Right, but refused by the gate** | 4 |
| Nothing found | 3 |

That second row is the one to read first. Across 46 live fields and 83
deliberately mis-offered neighbouring figures, **nothing wrong has been
accepted**. A refused reading costs coverage and reaches no output; an
accepted wrong one reaches the committee.

An earlier run, before the configuration was fixed to Groq alone, scored 29
because Gemini answered five fields and read two of them more tightly than
Groq did. The number moves with the reader, which is the honest reason to
report the reader beside it.

Coverage was 21 of 46 when first measured and is 29 now. The eight recovered were not bought
by relaxing a check: the gate still accepts 0 of 83 wrong neighbouring
figures and still refuses the same ten wrong readings. What changed is that a
second reader finding *nothing* no longer overturns a reading the page has
proved, a reader that answers with a whole table row has every figure in it
put through the gate separately (one is taken only if exactly one survives),
a table's caption may name a row that is only a date or a total, and a page
too large for the prompt no longer displaces four pages that would have
fitted.

Which model answered is recorded per field, and this run was a mixed one:
`gemini-3.8-flash` answered 5 fields and `openai/gpt-oss-120b` the other 41,
because the Gemini key's free allowance ran out partway through and the
fallback took over. The summary reports the split rather than a single model
name, since claiming one would be false.

Read that table pessimistically, because that is how it is meant to be read.
Just under half the catalogue comes out usable end to end. Ten wrong readings
were stopped — including the one this whole system exists for, the model
offering the FY2025 profit (₹727.57 Mn) and the June-quarter loss where FY2026
was asked for. Ten correct readings were refused by checks that are too
strict: a value quoted with its surrounding words (`Up to 12,174,046 Equity
Shares of face value of ₹2 each`), a figure in a table whose column heading the
page prints too far above the row. Those are our defects, not the model's, and
they cost coverage rather than correctness.

The two readers are not equally good at this. Of the five fields Gemini
answered before its allowance ran out, two — the employee reservation and the
registrar — were accepted where Groq's reading of the same field had been
refused for quoting the whole surrounding phrase. Five fields is a hint about
quoting style, not a comparison between the models.

**Where the rest is lost.** Every miss is labelled with the stage that lost
it, so a router problem is never mistaken for a model problem:

| Stage | Count | What it means |
|---|---|---|
| `PASSED` | 28 | cleared every check |
| `PERIOD_MISMATCH` | 6 | the model read another year's column — refusing these is the point |
| `CITATION_MISS` | 5 | the model quoted something the page does not say |
| `CELL_PROOF_MISS` | 3 | the page's own row or column headings could not be resolved |
| `EXTRACTION_MISS` | 3 | the right page was shown and nothing was found |
| `CONTRADICTION` | 1 | two documents state different values, so the field is withheld |
| `ROUTER_MISS` | 0 | the page holding the answer was never shown |

Those rows sum to 46, the whole set. An earlier version of this table omitted
the contradiction and summed to 45, which is the kind of arithmetic a reader
is entitled to check.

Measured separately, with no model and no network, the router puts the answer
page among the six a field is shown for **47 of 47** annotated fields, ranked
first for 70% of them (MRR 0.84). The router is not the bottleneck here, and
there is a test that fails if that stops being true.

The single accepted mismatch is `listing_exchanges`: the model answered
`BSE Limited ("BSE") and National Stock Exchange of India Limited ("NSE")`
where the annotation reads the same two names without the prospectus's own
abbreviations. We have left it counted as a mismatch rather than widen the
comparison to suit ourselves.

Measured separately, with no model involved — every annotated reading pushed
through the gate, and then every *other* figure printed in the same table row
offered in its place:

| | |
|---|---|
| Correct readings accepted | 47 of 47 |
| **Wrong neighbouring figures accepted** | **0 of 83** |

That second line is the point of the cell proof. Eighty-three times a figure
from the next column or the next row was offered as the answer, and eighty-three
times the page's own headings were used to refuse it.

Two caveats we will not bury. The prompt and the page layout were tuned while
looking at a handful of fields of this same prospectus, so these numbers are
optimistic for a second issuer in a way we cannot quantify from one case. And
one issuer is one issuer: nothing here says how the system reads a different
registrar's typesetting.

---

Three of these deserve their definitions stated plainly, because a looser
reading of any would flatter us.

**Extraction accuracy** is counted over every annotated field, and a field the
system failed to read counts against it. It is not "of the fields we returned,
how many were right" — that definition lets a system score well by returning
almost nothing. On a seeded run the scorecard reports it as *not measured*
rather than as 100%, because the readings and the answer key would be the same
hand's work.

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
  main.py                     59 routes, CORS, startup migration, session guard
  migrate.py  users.py        additive schema upgrade, account management
  evaluate.py                 measures the gate, the router and the live model
  preflight.py                the checks that run before a release
  models/core.py              users, sessions, releases, sign-offs, and the rest
  services/
    ingest.py                 registry, SHA-256, classification by file name
    parser/                   PyMuPDF text with coordinates, section map,
                              printed-page ↔ PDF-index labelling
    extractor/                router, model clients (Gemini, Groq, and the
                              fallback between them), the verification gate,
                              cell proof, field catalogue, gold-set
                              annotations, routing_eval (hit@k and MRR),
                              diagnosis (which stage lost a reading)
    engine/                   Decimal calc with lineage, guards, units
    policy/                   rules.yaml + evaluator
    output/                   Excel, Word, exception report, audit export,
                              the reconciler, and release
    auth.py  decisions.py  release_control.py  case.py
                              sign-in, reviewer decisions with evidence,
                              draft-to-approved control
    capacity.py  risk.py  lifecycle.py  semantics.py  package.py
                              exposure against RBI and internal limits,
                              questions for an analyst, lock-in and stop loss,
                              gross-versus-net reconciliation, audit package
    claims.py                 the claim ledger behind the note's prose
    disclosure.py             litigation, related parties, audit opinion
    entities.py               who the group is, by name, with pages
    conflicts.py  audit.py  exposure.py  scorecard.py
  data/
    field_catalogue.yaml      62 fields, digest-stamped
    gold_set.yaml             54 hand annotations
    exposure_limits.yaml      RBI limits, kept apart from the bank's own
    bank_position.yaml        published capital, SIMULATED utilisation
    manual_baseline.yaml      where the team's own timing goes
  tests/                      753 tests
frontend/src/
  pages/                      the landing page and the 10 workspace screens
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

`services/extractor/pipeline.py` enforces it at the point of sending: a
document above PUBLIC raises rather than being handed to a remote model, and
the live evaluation reports which fields it did not send for that reason.

Third-party components used: FastAPI, SQLAlchemy, Pydantic, PyMuPDF, openpyxl,
python-docx, python-pptx, PyYAML, rapidfuzz, React, Vite, Tailwind, and hosted
models (Google `gemini-3.8-flash`, Groq `openai/gpt-oss-120b` and
`qwen/qwen3.8-27b`) for reading public pages only.

---

## What is simulated, and what is unconfirmed

Stated here rather than in a footnote, because a figure that looks like the
bank's own position and is not would be the most damaging thing in this
repository.

**The bank's capital is published; what it has already invested is invented.**
`data/bank_position.yaml` is now split, and every figure carries its basis:

- The base the RBI ceilings are measured against comes from AU Small Finance
  Bank's own *Pillar 3 Disclosures at March 31, 2026*, Table DF-11: share
  capital with premium ₹6,288.61 Cr plus retained earnings ₹8,327.92 Cr =
  **₹14,616.53 Cr**. That is the conservative *lower bound* of RBI net worth:
  other reserves of ₹4,984.85 Cr are left out because RBI excludes revaluation
  reserves and the disclosure does not separate them. True net worth is
  between ₹14,616.53 Cr and ₹19,601.28 Cr, and using the lower bound makes the
  ceiling too small rather than too large — the safe direction for a limit.
- **Consolidated net worth is not published** in that disclosure, so the
  consolidated ceiling reports as *not tested* rather than being guessed.
- **What the bank has already put into the capital market is SIMULATED** — it
  is not public — and so is the group exposure. Each is labelled `simulated`
  in the file, on the screen, and in the outputs.

An authorised position can be placed at `storage/bank_position.yaml`, which
git ignores, and is used in preference. Every limit on the screen names which
kind of figure it rests on, so a limit resting on an invented number cannot be
mistaken for one resting on a published one.

**The RBI percentages were confirmed against the circular, and confirming
them found a bug.** `data/exposure_limits.yaml` now cites Master Circular –
Exposure Norms, RBI/2015-16/70 DBOD.No.Dir.BC.12/13.03.00/2015-16, 1 July
2015, paras 2.3.2.2 (A) and (B). The 40% and 20% figures were right; the base
was not. An earlier version measured both against **Tier 1 capital**. The
circular measures them against **net worth as on March 31 of the previous
year** (defined at 2.3.3), which is a different and usually smaller number —
so the earlier version overstated the bank's headroom. A compliance officer
should still read the clause themselves, but the file now names it.

**The internal limits are ours, not the bank's.** A 12% internal ceiling and a
₹50 Cr group cap are marked `simulated: true`. They are kept in a separate
block from the regulatory ones precisely so that the two are never confused.

**The attention thresholds in the risk engine are the team's judgement**, set
out in `services/risk.py` where a reader can disagree with them. The engine
raises questions for an analyst. It does not score the issue and it never says
whether to subscribe.

**The lifecycle screen tracks; it does not trade.** Lock-in is read from the
prospectus (printed page 121: 50% of anchor shares for 30 days, 50% for 90).
The allotment date is not in the prospectus at all, so a reviewer enters it
with a source, and until they do the timeline says it is not recorded.
