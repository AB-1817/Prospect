# Demonstration walkthrough

Twelve minutes, with the Tonbo Imaging package. Run it in this order; each
step exists because it proves a different claim.

Before you start, open `GET /api/health` and read it aloud if the room is
technical: it reports the policy file's hash, the field catalogue's digest and
whether a model is configured. The point is that the system knows and states
what it is running against.

---

## Setup (do this before the room is watching)

```bash
pip install -r requirements-dev.txt
python -m pytest backend/tests -q          # 377 passed
python -m backend.ocr_pass                  # reads the 3 scans, ~6 min, once
python -m backend.demo --fresh              # builds a complete run, ~90 seconds
uvicorn backend.main:app --port 8000
cd frontend && npm run dev
```

`ocr_pass` needs Tesseract on PATH (`winget install UB-Mannheim.TesseractOCR`).
It caches to `storage/ocr/`, so it is a one-off; skip it and the three scanned
documents stay registered, audited and unread, and the exception report says
so. `--fresh` drops every table first: the document registry is global and
deduped on checksum, so without it a run can be built on a classification made
before a fix, which is a confusing thing to discover mid-demo.

`python -m backend.demo` registers the documents, reads every field, puts each
reading through the gate, scans for conflicts, computes the appraisal, writes
and reconciles the four outputs, and prints the scorecard. It is the whole
pipeline, not a seeded database: run it live if you have the time, show its
output if you do not.

Add `--model` to read with Gemini instead of the hand annotations. Everything
downstream is identical. **Do not make the live demo depend on it** — a quota
or a dropped connection will cost you the slot. Run `--model` once beforehand
and show the result; run the walkthrough from the annotations, which face the
same gate.

---

## 1 · Documents — 1 minute

Open **Documents**. Fifteen files, each with a SHA-256 checksum, a
classification and a page count.

> "Everything downstream names one of these files and a page in it. The
> checksum is here so that a figure can be traced to the exact bytes it came
> from, not to a file with the same name."

Point out that the Investment Policy extract and the Capital Market Exposure
summary are marked **Confidential**, and that no field is read from them by
the model. One field in the whole catalogue comes from a non-public document,
and it is read locally.

## 2 · Extraction — 3 minutes, and the heart of it

Open **Extraction**. Click any verified field. The right pane shows the actual
PDF page with a box drawn round the sentence the figure came from.

> "The model proposed this value. Before it was allowed in, deterministic code
> went to the cited page, found the quoted sentence, and confirmed the number
> is inside it. If any of those had failed, the value would be in the
> exception report and not here."

Now show a field marked **not found** — `promoter_holding_post` is a good one.

> "The prospectus prints this as a placeholder, because the selling
> shareholders' individual portions are settled later. The system reports that
> it is not stated. It does not estimate it, and the free-float check that
> needs it is held for a person rather than concluded."

**This is the slide to linger on.** The gate is a barrier, not a review: an
unverified value cannot physically reach the workbook or the note. No
confidence score overrides it.

## 3 · Conflicts — 2 minutes

Open **Conflicts**. If the run has none, say so and explain the mechanism:

> "When two documents state different values for one field, the field is
> withheld from every output until a person picks one and types why. The
> system never picks. Their choice is an audit event with their name on it."

Then show the other half of the same mechanism, on **Extraction**: filter to
`price_band_lower` and show it read three times — from the NSE filing, and
from both price band advertisements.

> "Two of those three are newspaper scans with no extractable text. They were
> read by OCR, and then put through the same gate as everything else: the
> sentence had to be found on the page and the figure had to be inside it.
> All three agree. The system has not assumed they agree — it read all three
> and compared them. Had they differed, the price band would be withheld and
> this screen would be asking you to choose."

If you want a live conflict, edit one value on the Extraction screen first; the
field is withheld and the conflict appears.

## 4 · Calculations — 2 minutes

Open **Calculations**. Click **Issue size** and walk the lineage tree back:
metric → formula → input facts → verified quotes → pages.

> "Nothing here was computed by a model. This is exact decimal arithmetic over
> verified facts, and every input is one click from the page it was read on."

Then show a **blocked** metric — `debt_to_equity`.

> "The engine refuses rather than estimating. A blocked metric carries the
> reason, and the reason names the input it is missing."

If you have a moment, open `total_issue_shares` and read its note. Tonbo is a
pure offer for sale and the prospectus prints the fresh issue as "Not
applicable" rather than as a zero; the engine derives the zero from the share
counts before and after the offer, which the prospectus does print on one
line, and says in the lineage that it did so.

## 5 · Policy — 1 minute

Open **Policy**. Seven checks, four outcomes, each with its clause reference
and the policy file's hash.

> "A conditional is not a pass and a manual review is not a failure. The
> rating is BBB+ stable, which clears the floor — but it is a rating on the
> bank facilities, not on the instrument being subscribed, so it is
> conditional and says why."

Note that three checks are held for a person. Two of them need the bank's own
position, which no prospectus contains.

## 6 · Outputs — 2 minutes

Open **Outputs** and generate. Then read the reconciliation line:

> "After the workbook is written, every formula in it is read back out of the
> saved file and re-derived in Python with exact decimal arithmetic. Eighty-six
> of eighty-six matched. One divergence and the release is refused — the file
> is left on disk for inspection but never recorded as a released version."

Open the generated workbook in Excel and hover a cell: the comment names the
document, the page and the sentence. Open the IC Note and scroll to the
Recommendation section — **it is empty**.

> "The system will not make, approve or execute an investment decision. That
> section is for the committee."

Regenerate to show v2 appearing beside v1. Nothing is overwritten.

## 7 · Audit — 1 minute

Open **Audit**. Every system and reviewer action, each event sealing the hash
of the one before it. Export the CSV and show the integrity line at the top.

If you want the strongest version of this: alter one row in the database and
re-export. The chain reports where it broke.

## 8 · Scorecard — 2 minutes, and the close

Open **Scorecard**. Seven criteria, each with its method, its denominator and
its caveats.

> "Numbers a system reports about itself are the easiest numbers in any system
> to make flattering, so none of these is shown without the method beside it."

Three things to say, in this order:

1. **Extraction accuracy is counted over every annotated field**, and a field
   the system failed to read counts against it. Not "of the fields we
   returned, how many were right" — that definition lets a system score well
   by returning almost nothing.

2. **Productivity reports as *not measured*.** The baseline is a person's
   hours, which this system cannot observe and will not estimate. Say what the
   team actually timed, if you timed it.

3. Scroll to **Against the hand annotations**. Forty-eight fields read by hand
   and pushed through the same gate as the model's readings.

> "A hand annotation gets no privilege for being human. Building the benchmark
> this way found seven real defects in our own system that no unit test had
> caught — and four annotations that were themselves wrong, where the gate was
> right to refuse them."

Finish on the two contradictions:

> "It also found two figures in the sample output supplied with this case that
> the prospectus contradicts: net worth of ₹610.84 crore where the RHP states
> ₹553.159 crore, and NAV of 106.64 where the RHP states 96.57. Both are on
> printed page 428. We are not claiming the sample is wrong about the company.
> We are showing that the system noticed, cited the page, and refused to
> quietly reconcile the difference."

---

## If something goes wrong

| | |
|---|---|
| **A screen is empty** | The run has no verified readings. Run `python -m backend.demo --run <new-name>` and open that run. |
| **Generate is refused with a 409** | `NothingToRelease` — nothing has cleared the gate in this run. Expected on a brand-new run; use the demo run. |
| **A download is refused with a 409** | The file on disk no longer matches its recorded checksum. This is the system working. Regenerate. |
| **The model errors or rate-limits** | Drop `--model`. The annotations run through the same gate and the demo is unaffected. |
| **The exposure screen 403s** | You are in the analyst role. That document is classified confidential; switch the role in the header. Worth doing deliberately in front of the room. |

## What not to claim

- Do not say the system decides, recommends, or approves. It does not, and the
  IC Note's empty Recommendation section is the proof.
- Do not quote a productivity figure the team has not timed.
- Do not describe the narrative sections of the IC Note as generated analysis.
  They ship as drafting prompts, are labelled AI DRAFT where a model is used
  at all, and are excluded from the completeness count.
