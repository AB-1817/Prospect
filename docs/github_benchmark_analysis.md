# GitHub Benchmark & Enhancement Analysis for Prospect (AUreka 2026 — UC2)

**Date:** 2026-12-20  
**Reference Project:** `Prospect` (`c:\Users\rahul\OneDrive\Desktop\aureka\Prospect`)  
**Problem Statement:** `UC2_IPO_Note_and_Investment_Working_Automation23bab5d.pdf`

---

## 1. Executive Summary & Strategic Verdict

Out of the **8 GitHub repositories** evaluated:
- **5 are publicly indexed/documented** and analyzed in detail below:
  1. [`Aman4563/finresearch`](https://github.com/Aman4563/finresearch) — **Highest-value reference** for RHP/DRHP processing, table rebuilding, and claim-ledger narrative verification.
  2. [`LangModule/ingestlib`](https://github.com/LangModule/ingestlib) — **Highest-value reference** for visual review UX (hover-to-highlight bounding boxes, try-before-you-commit rules) and retrieval/routing evaluation harnesses (`hit@k`, `MRR`).
  3. [`thaisangcr7/credit-rag`](https://sangthai.dev) *(documented on creator's portfolio; GitHub path not directly indexed)* — Strong reference for **two-pass retrieval** (coarse search + local cross-encoder reranking) and strict `"not found"` fallback on long 200+ page financial PDFs.
  4. [`rohanbeingsocial/ipo-radar`](https://github.com/rohanbeingsocial/ipo-radar) — Good reference for **Indian RHP rule-to-page traceability UX** and historical Indian IPO dataset benchmarking (though its 0–100 score itself must **not** be copied into Prospect).
  5. [`GuangzhiSu/Prospectus-AI`](https://github.com/GuangzhiSu/Prospectus-AI) — Useful only for **multi-agent IC Note narrative drafting** ideas (section-by-section synthesis); its core problem (generating a prospectus) is the inverse of Prospect's (appraising one).
- **3 are not publicly indexed / inaccessible** (private, deleted, or renamed):
  6. `SandulaVinay/IPO-Analysis`
  7. `Akshu24Tech/financial-pdf-extraction-pipeline`
  8. `jain-namit6365/FinancialDocumentAnalysis_AgenticRAG`

### The Bottom Line
**Prospect is already architecturally ahead of all 8 repositories on trust, auditability, and deterministic finance** (coordinate-level `cellproof.py`, `Decimal` arithmetic with Excel formula re-derivation, dual-control release gate, hash-chained audit trail + standalone `verify.py`, point-in-time cutoff, and confidential-document local-only OCR).

What will take Prospect to the next level is **not** replacing its deterministic core with an agentic RAG framework—it is **fixing our live extraction coverage bottleneck (currently 21/46 end-to-end vs. the ≥95% UC2 target)** and **upgrading IC Note narrative drafting with claim-level verification**.

---

## 2. Prospect's Current Baseline & Real Gaps

| Area | Current State in Prospect | UC2 Target | Real Gap / Opportunity |
|---|---|---|---|
| **Numerical Accuracy** | 100.00% (90/90 formulas re-derived in Python) | 100% | Already met. |
| **Source Traceability** | 100.00% (45/45 facts carry page + sentence + cell proof) | 100% | Already met. |
| **Auditability & Controls** | 100.00% hash-chained events, RBAC, dual-control | Full audit & versioning | Already met (note: 2 tests in `test_insight.py` currently fail due to uncommitted YAML changes + `None` handling in `capacity.py`). |
| **Live Extraction Accuracy** | **21/46** accepted (`evaluate --live`), 10 right readings rejected by overly strict gate checks, 10 wrong readings blocked | **≥ 95%** | **Critical Gap.** Gate rules + table-header distance + quote-phrasing strictness are hurting coverage. |
| **IC Note Narrative** | Ships as drafting prompts / `AI DRAFT` | ≥ 90% sections populated | **High-Value Upgrade.** Needs claim-verified narrative synthesis (like `finresearch`). |
| **Multi-Issuer Generalization** | Tuned on 1 issuer (Tonbo Imaging) | Mainboard & SME IPOs | **Medium-Term Gap.** Needs retrieval/routing eval across multiple RHPs (`ingestlib` style). |

---

## 3. Repository-by-Repository Analysis

### 3.1 `Aman4563/finresearch` — **ADOPT KEY PATTERNS (Tier 1)**
- **URL:** https://github.com/Aman4563/finresearch
- **What it is:** Local-first AI investment research application tailored for **Indian financial markets** (IPOs/RHP/DRHP, stocks, mutual funds, bonds). Uses multi-agent pipelines (planners, research streams, adversarial verifiers, bull/bear analysts, synthesizer/critic) paired with Python-enforced arithmetic and a **claim ledger**.
- **What we should take from it:**
  1. **Claim Ledger + Adversarial Verifier for IC Note Narrative:** Right now, Prospect's numeric facts are gate-verified, while IC Note narrative sections ship mostly as drafting prompts. Adopting a *claim ledger* where every sentence in an AI-drafted IC Note section (Company Profile, Strengths, Risks, Industry Overview) must bind to a verified page/line citation—and an adversarial verifier rejects unsupported prose before rendering—would let Prospect populate ≥90% of IC Note sections safely without violating Prospect's "no unverified claims" rule.
  2. **RHP/DRHP Table Rebuilding:** `finresearch` explicitly rebuilds tables from Indian offer documents before extraction. Prospect's live eval lost coverage because table column headers printed far above the row were missed by `cellproof.py`. Adding a structured table-reconstruction pass (stitching multi-line headers and merged cells before `cellproof.py` checks them) directly addresses our biggest coverage loss.
  3. **Bull / Bear / Risk-Question Synthesis:** Framing risks and strengths as balanced, evidence-linked bull/bear points (rather than a verdict) fits Prospect's "no recommendation" principle while making the IC Note far richer for an IC committee.
- **What to reject:** Its personal portfolio/tax/CAS tracking features (out of scope for AU Bank DCM) and letting an LLM act as the primary verifier without deterministic coordinate checks.

---

### 3.2 `LangModule/ingestlib` — **ADOPT KEY PATTERNS (Tier 1)**
- **URL:** https://github.com/LangModule/ingestlib
- **What it is:** Self-hosted document intelligence library for RAG pipelines (alternative to LlamaParse/Reducto/Unstructured), paired with `ingestlib-studio` (visual local UI) and built-in retrieval evaluation harnesses.
- **What we should take from it:**
  1. **Routing / Retrieval Evaluation Harness (`hit@k`, `MRR`):** Prospect routes 2–6 pages per field using a TOC section map + keywords. As we expand beyond Tonbo to multiple Mainboard and SME RHPs, we have no automated metric measuring whether the router actually put the right page in those 2–6 pages. Adopting an `ingestlib`-style routing benchmark (`hit@k` and `MRR` against `gold_set.yaml` across multiple RHPs) will separate *router misses* from *LLM misses* and *gate misses*.
  2. **Try-Before-You-Commit & Content-Rules Editor UX:** In `ingestlib-studio`, users can test-run parsing/extraction rules on sample pages and inspect hover-to-highlight bounding boxes before committing a run. Adding a lightweight "test rule / preview routed pages" mode in Prospect's Extraction screen would make debugging new issuers/registrars much faster.
  3. **Schema-Scoped Context Injection:** Just as `ingestlib` retrieves only relevant tables and foreign-key bridges for SQL/Schema-RAG, Prospect can enrich its field prompts with only the specific table's reconstructed header/unit context rather than raw page text.
- **What to reject:** Replacing Prospect's deterministic TOC + keyword router with pure dense vector RAG (vector search blurs "which page is *about* PAT" vs. "which page *authoritatively states* Restated Consolidated PAT").

---

### 3.3 `thaisangcr7/credit-rag` — **ADOPT KEY PATTERNS (Tier 2)**
- **Reference:** Documented via creator's portfolio ([sangthai.dev](https://sangthai.dev)); exact GitHub repo path is not publicly indexed.
- **What it is:** Open-source AI extraction service for 200+ page commercial credit agreements—extracting structured terms (borrower, facility, maturity, pricing, covenants, defaults) with page + sentence citations, programmatic verification, and strict `"not found"` fallback.
- **What we should take from it:**
  1. **Two-Pass Retrieval (Coarse Candidate + Local Cross-Encoder Reranker):** When Prospect's TOC/keyword router finds 10–15 candidate pages in a 554-page RHP (common for Risk Factors, Objects of the Issue, or Litigation), a lightweight **local** cross-encoder reranker (e.g., `sentence-transformers` running offline) can rank the top 3–4 pages before sending them to Gemini/Groq—improving precision without leaking confidential docs or adding API cost.
  2. **Strict Negative / Absence Discipline:** `credit-rag` reinforces Prospect's existing `not found` discipline; its pattern for handling multi-clause legal/covenant text (useful for Prospect's currently `not_assessed` qualitative flags like litigation, related-party transactions, and audit qualifications) is directly applicable.
- **What to reject:** Using `pgvector` as the sole retrieval mechanism for financial tables (numeric tables need coordinate/header awareness, not just semantic similarity).

---

### 3.4 `rohanbeingsocial/ipo-radar` — **SELECTIVE ADOPTION (Tier 2)**
- **URL:** https://github.com/rohanbeingsocial/ipo-radar
- **What it is:** Open-source Indian IPO (DRHP/RHP) analyzer that outputs an explainable **0–100 score** where every point traces to a rule, exact number, and PDF page number, plus an automated 20-year Indian IPO dataset pipeline.
- **What we should take from it:**
  1. **Multi-Issuer Benchmark Dataset:** Its 20-year Indian IPO dataset / DRHP-RHP corpus idea is valuable for **testing Prospect's parser, section mapper, and extraction gate across 10–20 diverse Indian RHPs** (different Book Running Lead Managers and registrars) so Prospect isn't overfit to Tonbo Imaging.
  2. **Rule-to-Page Traceability Badges in UI:** Cleanly linking each policy/risk rule badge directly to the underlying number and PDF page jump.
- **What to reject:** **Do NOT adopt the 0–100 IPO score.** Prospect's core design principle (and UC2's requirement) is that the system **never** scores, recommends, or decides whether to subscribe to an IPO.

---

### 3.5 `GuangzhiSu/Prospectus-AI` — **LOW PRIORITY / LIMITED FIT (Tier 3)**
- **URL:** https://github.com/GuangzhiSu/Prospectus-AI
- **What it is:** Multi-agent + Knowledge Graph platform (Python + Node.js + Qwen) that **generates** IPO prospectus drafts from structured corporate/financial data (HackDKU 2026 Finance Track winner).
- **What we should take from it:**
  1. **Section-Wise Multi-Agent Drafting Pattern:** Useful inspiration if Prospect expands its IC Note generator to synthesize multi-paragraph narrative sections (Company Overview, Industry Landscape, Business Model) from verified facts using open/local models (like Qwen).
  2. **Entity/Relationship Knowledge Graph (Optional Future):** Mapping issuer → subsidiaries → promoters → group companies → selling shareholders could help automate the **group exposure & related-party** checks that currently require manual review.
- **What to reject:** Its core workflow (generating a prospectus from scratch) is the opposite of bank-side IPO appraisal.

---

### 3.6 Inaccessible / Unindexed Repositories (3 of 8)
The following three URLs returned **no public GitHub index or verifiable source code** at the time of analysis (likely private, deleted, or renamed):
- `https://github.com/SandulaVinay/IPO-Analysis`
- `https://github.com/Akshu24Tech/financial-pdf-extraction-pipeline`
- `https://github.com/jain-namit6365/FinancialDocumentAnalysis_AgenticRAG`

*No claims or recommendations are extrapolated for these three repositories.*

---

## 4. Concrete Action Plan to Take Prospect to the Next Level

### P0 — Fix Current Regressions & Unlock Live Extraction Coverage (Target: 21/46 → ≥95%)
1. **Fix `capacity.py` `None` handling & `test_insight.py`:** Guard against `null` values (like `net_worth_prev_march_consolidated_cr: null` in `bank_position.yaml`) in `backend/services/capacity.py` so untested limits return `"not tested"` instead of raising `decimal.InvalidOperation`, and align `test_insight.py` fixtures.
2. **Relax overly strict gate formatting rejections without weakening verification:**
   - Normalize surrounding boilerplate phrases in quotes (e.g., `"Up to 12,174,046 Equity Shares of face value of ₹2 each"`) before numeric matching, instead of rejecting valid readings.
   - **Table-header stitching (`finresearch` pattern):** Reconstruct multi-row/distant table headers in `services/parser/` so `cellproof.py` can resolve column periods even when headers sit several lines above the data row.

### P1 — Upgrade IC Note & Multi-Issuer Generalization
3. **Claim-Verified IC Note Narrative (`finresearch` pattern):** Add a `claim_ledger` pass for the IC Note's narrative sections (Company Profile, Business Model, Strengths, Risks, Objects of the Issue) where every sentence must cite a verified `(doc, page, quote)` and pass an adversarial check before appearing in `IC_Note.docx`.
4. **Routing Evaluation Harness (`ingestlib` pattern) + Local Reranker (`credit-rag` pattern):** Measure `hit@k` and `MRR` of Prospect's page router across multiple Indian RHPs (Mainboard + SME), and add an optional local cross-encoder reranker for multi-page prose sections (Risk Factors, Litigation, Related Parties).

### P2 — Qualitative Risk & Group-Entity Automation
5. **Expand `not_assessed` Risk Flags:** Use the two-pass local reranker + claim-verified extraction to populate currently `not_assessed` risk flags (Litigation, Related-Party Transactions, Audit Qualifications) with page-cited excerpts.
6. **Issuer/Group Entity Graph (`Prospectus-AI` pattern):** Extract Promoter & Group Company entities from the RHP to assist reviewers in checking the ₹50 Cr group concentration limit.
