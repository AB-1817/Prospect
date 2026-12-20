# Demonstration walkthrough

Fifteen minutes with the Tonbo Imaging package. Run it in this order; each step
exists because it proves a different claim, and the three that matter most are
all refusals.

Before you start, open `GET /api/health` and read it aloud if the room is
technical: it reports the policy file's hash, the field catalogue's digest and
whether a model is configured. The point is that the system knows and states
what it is running against.

---

## Setup (do this before the room is watching)

```bash
pip install -r requirements-dev.txt
python -m backend.preflight                 # nothing to stop a release
python -m pytest backend/tests -q           # 560 passed
python -m backend.ocr_pass                  # reads the 3 scans, ~6 min, once
python -m backend.demo --fresh              # a complete run, ~90 seconds
uvicorn backend.main:app --port 8000
cd frontend && npm run dev
```

`ocr_pass` needs Tesseract on PATH (`winget install UB-Mannheim.TesseractOCR`).
It caches to `storage/ocr/`, so it is a one-off; skip it and the three scanned
documents stay registered, audited and unread, and the exception report says
so. `--fresh` drops every case first — accounts survive — because the document
registry is deduped on checksum, so without it a run can be built on a
classification made before a fix, which is a confusing thing to discover
mid-demo.

`python -m backend.demo` prints the whole pipeline, then tries three things
that must fail and prints the refusal for each. **Read that last section of its
output before the demo**; it is the script for sections 7 and 8 below.

Sign-in details for the demo accounts are written to
`storage/demo_credentials.txt`. There are four: `analyst`, `reviewer`,
`approver`, `admin`. Have the reviewer and the approver passwords to hand —
you will sign in as both.

Add `--model` to read with the configured model instead of the hand
annotations. **Do not make the live demo depend on it** — a quota or a dropped
connection will cost you the slot. Run it once beforehand, and show
`python -m backend.evaluate --live` output (section 9) for what the model
actually does.

---

## 0 · Choose a role — 30 seconds

The front page asks who you are: **Analyst**, **Reviewer** or **Approver**,
each with what it may and may not do, and a confirmation before you enter.
Choose **Reviewer**.

> "No password, because this is a demonstration. But the system still opens a
> real session for the role you picked, so every correction is recorded
> against that account and the approver is still refused on a case that
> account prepared. The screen says plainly what that does not prove: which
> person was sitting here."

> "What it is not is a role dropdown in the browser. The old prototype read
> the role from a request header, which anyone could set. This one reads it
> from the session alone — send a role in a header or a body now and the
> request is rejected rather than ignored."

Two things worth saying if the room is technical: administrator is
deliberately not one of the doors, and `DEMO_ROLES=false` in `.env` turns the
whole thing off and brings the password form back. Accounts with passwords
still exist (`python -m backend.users add`), and `storage/demo_credentials.txt`
holds the generated ones.

## 1 · Documents — 1 minute

Sixteen files, each with a SHA-256 checksum, a classification, and a
publication date.

> "Everything downstream names one of these files and a page in it. The
> checksum is here so a figure traces to the exact bytes it came from, not to
> a file with the same name."

Point at the November results filing at the bottom:

> "This was filed on 5 November. The case's decision date is 15 October, the
> day the offer opened, so this document is registered, checksummed and
> audited — and takes no part in the appraisal. You cannot judge an October
> decision with November's numbers, and the system will not let you do it by
> accident."

Point out that the policy extract and the exposure summary are
**Confidential**, and that no field is read from them by any model.

## 2 · Extraction, and the cell proof — 4 minutes, the heart of it

Click a verified field. The right pane shows the PDF page with a box round the
sentence. Then read the line under the field detail:

> "`508.80 sits in the row "Restated Profit for the period / year, net of tax"
> and the FY2026 column, consolidated.` That is not the model talking. The
> page's word coordinates were used to work out which row and which column the
> figure sits in, and what period that column is headed with."

**Now the demonstration the whole system is for.** In the correction box,
offer `727.57` as the FY2026 profit, with the same page and the same quoted
row — a figure that genuinely is printed on that page, one column across:

> "Page 329, correct row, the number is in the quote. Everything a page-level
> check tests, this passes."

Submit it. It is refused:

> *page 329 does not support 727.57 as Profit after tax, FY2026: 727.57 is the
> FY2025 figure (column "March 31, 2025"), but FY2026 was asked for.*

> "A reviewer gets no more trust than the model here. The correction went
> through exactly the same gate, against the same page."

Then show `promoter_holding_post`, marked **not found**:

> "The prospectus prints this as a placeholder, because the selling
> shareholders' portions are settled later. The system reports it is not
> stated. It does not estimate, and the free-float check that needs it is held
> for a person."

## 3 · Conflicts — 1 minute

If the run has none, say so and explain the mechanism: two documents, two
values, field withheld from every output until a person chooses and types why.

> "And a resolved conflict does not stay resolved if the evidence moves. A new
> reading reopens it, and the earlier decision is superseded rather than
> deleted."

## 3b · Why these pages — 1 minute

On **Extraction**, open **Why these pages** under any field: the pages the
router ranked, which of them the model was actually shown, the keywords that
ranked them, and the dated columns the gate would use on each page.

> "When a field comes back empty, the first question is whether the model was
> ever shown the page. This answers it without re-reading the document — and
> it stores nothing, because a preview must not become a reading."

## 4 · Calculations — 2 minutes

Click **Issue size** and walk the lineage: metric → formula → inputs →
verified quotes → pages → the cell each figure sits in. At the bottom of the
panel:

> "Evidence version `e61d69a9…`, policy `2026.10-redacted-extract`, released
> in draft v1. If any input changes, that hash changes, and the draft and
> every sign-off against it stop counting."

Then a **blocked** metric:

> "The engine refuses rather than estimating, and the reason names the input
> it is missing."

## 5 · Policy — 2 minutes

Seven checks, four outcomes, each with its clause reference and the policy
file's hash. Sign one conditional off with a reason, and point at what the
system will not let you do:

> "A conditional or a manual review can be accepted by a reviewer, on the
> record, with a reason. A **failed** limit cannot. The limit belongs to the
> policy, not to the person reading it."

## 6 · Decision support — 3 minutes

Four things a committee asks that no metric answers.

**Point in time.** Two dates side by side, and what became knowable between
them — the November results and the Q2 numbers in them.

**Exposure.** Enter a bid. Every limit is tested, RBI's separately from the
bank's own, and the binding one is named with the largest permitted bid in
lots. Say the sentence on the amber banner out loud:

> "These bank figures are simulated. Round numbers, ours, not AU's — they are
> here to exercise the engine. And the RBI percentages are from secondary
> summaries: the screen says they have not been checked against the Master
> Circular, because they haven't."

**Questions for the analyst.** Revenue down 22.7%, profit down 30.1%, a loss
in the quarter before the offer, ten customers at 77.8% of revenue.

**Litigation, related parties, the audit opinion.** These used to say "not
assessed". They now carry a state read from the prospectus:

> "Litigation comes back *disclosed items found* — not because we judged
> anything, but because the document says 'except as stated below, there is
> no outstanding material civil litigation', and that sentence contains a
> denial without being one. The audit opinion comes back *disclosed none*,
> with the auditors' own sentence and its page. And if we had read the pages
> and found nothing, it would say *no disclosure found*, which is not the
> same as 'there are none'. That distinction is the whole feature."

> "Each one names the figures it rests on and the pages they came from, and
> each ends in questions, not a verdict. There is no score here and no
> recommendation. The ones that say *not assessed* say so because this system
> reads no verified field for them — litigation, related parties, audit
> qualifications. Silence would read as a clean result."

**Gross or net.** Enter `852.09` against the system's `852.18`:

> "Not a contradiction — a different definition. 852.09 is the offer at the
> cap price after the employee discount, and the verified facts account for
> the 0.09 in full. The old prototype would have raised that as a conflict and
> wasted a reviewer's afternoon."

## 7 · Outputs, and the approval refusals — 3 minutes

Still signed in as **reviewer**. The final release panel lists what is blocking
it. Scroll to the bottom:

> *You cannot approve this release: only an account with the approver role can
> approve a release; you are signed in as reviewer.*

Sign out, sign in as **approver**, and try with items still open:

> "Six items stand between this draft and a final release. Nothing is
> hand-waved; each is listed, and each says whether a reviewer may sign it off
> or whether it must be fixed."

Sign the open items off as the reviewer, then approve as the approver. The
versions table now shows v2 marked **FINAL APPROVED** beside v1 **DRAFT**.
Open the workbook: the Word note carries a DRAFT watermark until it is
approved, and the file names say `_DRAFT` and `_FINAL`.

> "The approver could not be one of the people who prepared the case. If they
> had corrected a field or signed an item off, the system would have refused
> them by name — and recorded the refusal."

One more, if there is time: regenerate the draft after approving. The evidence
hash moves and every sign-off is no longer current.

## 8 · Audit — 1 minute

Every action, each event sealing the hash of the one before it, including the
three refusals you just triggered. Download the **audit package**: evidence,
decisions, sign-offs, lineage, the policy file, the outputs, and a `verify.py`
that recomputes the chain and the checksums with no part of this system
running.

```
15 files, 112 audit events
VERIFIED: nothing has been altered
```

> "An inspector takes that zip and checks our work on their own machine."

## 9 · Scorecard — 2 minutes, and the close

Three things, in this order.

1. **Extraction accuracy reads *not measured* on this run.** Say why:

   > "This case was seeded from our own hand annotations. Reporting accuracy
   > against the answer key the readings came from would be marking our own
   > homework, so the system refuses the number."

2. Scroll to **Measured accuracy** — the live figures, from
   `python -m backend.evaluate --live`:

   > "Forty-six fields, read live by Groq. Twenty-seven correct and accepted. Ten wrong
   > readings stopped, including the model offering ₹727.57 Mn and the June
   > quarter's loss where FY2026 was asked for. Five **correct** readings
   > still refused by checks of ours — our defect, and it costs coverage, not
   > correctness. And separately, with no model at all: eighty-three wrong
   > neighbouring figures offered to the gate, none accepted."

   Then the breakdown underneath:

   > "Every miss says which stage lost it. Six are the model reading another
   > year's column — refusing those is the entire point. None is the router:
   > measured on its own, with no model involved, the page holding the answer
   > is among the six a field is shown, for every annotated field."

   Add the caveat before anyone asks for it: one issuer, and the prompt was
   tuned while looking at this prospectus.

3. **Productivity reports as *not measured*.** The baseline is a person's
   hours, which this system cannot observe and will not estimate. Say what the
   team actually timed, if you timed it.

Finish on the sample workbook:

> "It also found a figure in the sample output supplied with this case that the
> prospectus contradicts: net worth of ₹610.84 crore where the RHP states
> ₹553.159 crore, on printed page 428. The sample note has it right. We are
> not claiming the sample is wrong about the company — we are showing that the
> system noticed, cited the page, and refused to quietly reconcile the
> difference."

---

## If something goes wrong

| | |
|---|---|
| **Signed out unexpectedly** | The session lasts eight hours and does not survive a restart of the API. Sign in again. |
| **A screen is empty** | The run has no verified readings. Run `python -m backend.demo --run <new-name>` and open that run. |
| **Generate is refused with a 409** | `NothingToRelease` — nothing has cleared the gate in this run. Expected on a brand-new run; use the demo run. |
| **A download is refused with a 409** | The file on disk no longer matches its recorded checksum. This is the system working. Regenerate. |
| **Approval is refused** | Read the reason aloud; it is the demonstration, not a fault. |
| **The model errors or rate-limits** | With both keys set the other provider is asked automatically, and the field says who answered. If both are down, drop `--model`: the annotations run through the same gate and the demo is unaffected. |
| **The exposure panel 403s** | You are signed in as the analyst. That position is confidential. Worth doing deliberately in front of the room. |

## What not to claim

- Do not say the system decides, recommends, or approves. It does not, and the
  IC Note's empty Recommendation section is the proof.
- Do not present the bank's exposure position as real. It is simulated, the
  screen says so, and saying otherwise in a room with treasury people in it
  would be the worst mistake available.
- Do not present the RBI limits as verified. They are from secondary summaries
  and are marked unconfirmed in the file.
- Do not quote the live accuracy as a general figure. It is one issuer, with a
  prompt tuned on that issuer.
- Do not quote a productivity figure the team has not timed.
- Do not describe the narrative sections of the IC Note as generated analysis.
  They ship as drafting prompts, are labelled AI DRAFT where a model is used at
  all, and are excluded from the completeness count.
