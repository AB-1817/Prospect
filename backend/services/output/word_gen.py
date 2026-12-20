"""The Investment Committee note.

Three things make this document different from a generated report.

First, every material figure carries a reference marker into a source
register at the back, naming the document, the page and the sentence it was
read from. A reader who doubts a number can check it without opening the
system.

Second, every statement is labelled by how it was arrived at: EXTRACTED FACT,
SYSTEM CALCULATION, or AI DRAFT. The labels are not decoration. They tell a
committee member which sentences a machine wrote and which ones rest on a
page of the prospectus.

Third, the recommendation ships empty. The system is not permitted to reach
a conclusion on an investment, and a document that left a persuasive-looking
draft in that section would invite someone to sign it. So the section
contains the question, the sign-off blocks, and nothing else.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from docx import Document as DocxDocument
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor

from backend.services import claims
from backend.services.engine.appraisal import Appraisal, Fact
from backend.services.output.excel_gen import status_line

INK = RGBColor(0x1F, 0x2A, 0x37)
GREY = RGBColor(0x5A, 0x68, 0x76)
BLUE = RGBColor(0x1A, 0x4F, 0x9C)      # extracted
GREEN = RGBColor(0x1E, 0x7A, 0x3C)     # calculated
AMBER = RGBColor(0x9A, 0x6A, 0x00)     # AI draft
RED = RGBColor(0xA3, 0x20, 0x20)

EXTRACTED = ("EXTRACTED FACT", BLUE)
CALCULATED = ("SYSTEM CALCULATION", GREEN)
DRAFT = ("AI DRAFT", AMBER)

NOT_AVAILABLE_CRITICAL = "Not available in sources — critical"
NOT_AVAILABLE_OTHER = "Not available in sources — non-critical"
NOT_APPLICABLE = "Not applicable to this issue"

#: Sections a language model may draft. Everything else is facts and
#: arithmetic. The model is never asked for a number, a conclusion or a
#: compliance view, and nothing it writes enters the document unlabelled.
NARRATIVE_SECTIONS = [
    ("business_overview", "Business overview"),
    ("objects_of_the_offer", "Objects of the offer"),
    ("financial_performance", "Financial performance"),
    ("strengths", "Competitive strengths"),
    ("risks", "Key risks"),
    ("industry", "Industry and demand drivers"),
    ("open_questions", "Open questions for the committee"),
]

#: How a claim was arrived at, for the label in front of it.
CLAIM_LABEL = {"factual": EXTRACTED, "calculated": CALCULATED,
               "quoted": CALCULATED, "drafted": DRAFT}


@dataclass
class SourceRegister:
    """Reference markers, assigned once per distinct citation."""

    entries: list[tuple[str, int | None, str]] = field(default_factory=list)

    def ref(self, fact: Fact) -> int:
        key = (fact.source_doc, fact.page, (fact.quote or "").strip()[:240])
        if key not in self.entries:
            self.entries.append(key)
        return self.entries.index(key) + 1

    def __len__(self) -> int:
        return len(self.entries)


def _shade(cell, hex_colour: str) -> None:
    tc = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:fill"), hex_colour)
    tc.append(shd)


#: Word draws a watermark as a shape anchored in the page header.
_WATERMARK = (
    '<w:pict xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
    'xmlns:v="urn:schemas-microsoft-com:vml" '
    'xmlns:o="urn:schemas-microsoft-com:office:office">'
    '<v:shapetype id="_x0000_t136" coordsize="21600,21600" o:spt="136" '
    'path="m@7,l@8,m@5,21600l@6,21600e"><v:textpath on="t" fitshape="t"/>'
    '</v:shapetype>'
    '<v:shape id="ProspectDraft" o:spid="_x0000_s2049" type="#_x0000_t136" '
    'style="position:absolute;width:420pt;height:140pt;rotation:315;z-index:-251;'
    'mso-position-horizontal:center;mso-position-horizontal-relative:margin;'
    'mso-position-vertical:center;mso-position-vertical-relative:margin" '
    'fillcolor="#d9d9d9" stroked="f"><v:fill opacity=".5"/>'
    '<v:textpath style="font-family:Calibri;font-size:1pt" string="DRAFT"/>'
    '</v:shape></w:pict>')


class ICNote:
    def __init__(self, appraisal: Appraisal, *, version: int = 1,
                 narrative: dict[str, str] | None = None,
                 ledger=None,
                 exception_counts: dict[str, int] | None = None,
                 documents: list[dict] | None = None,
                 reviewer: str = "Reviewer", stamp: dict | None = None):
        self.ap = appraisal
        self.stamp = stamp or {"status": "draft"}
        self.final = self.stamp.get("status") == "approved"
        self.version = version
        self.narrative = narrative or {}
        self.ledger = ledger
        self.exception_counts = exception_counts or {}
        self.documents = documents or []
        self.reviewer = reviewer
        self.sources = SourceRegister()
        self.doc = DocxDocument()
        self._generated = datetime.now(timezone.utc).strftime("%d %B %Y, %H:%M UTC")
        self._setup_styles()
        self._mark_every_page()

    # -- styling -------------------------------------------------------

    def _setup_styles(self) -> None:
        normal = self.doc.styles["Normal"]
        normal.font.name = "Calibri"
        normal.font.size = Pt(10)
        normal.font.color.rgb = INK
        normal.paragraph_format.space_after = Pt(6)

    def _mark_every_page(self) -> None:
        """The status in the header of every page, and DRAFT across a draft."""
        p = self.doc.sections[0].header.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = p.add_run(status_line(self.stamp))
        run.bold = True
        run.font.size = Pt(9)
        run.font.color.rgb = GREEN if self.final else RED
        if not self.final:
            p.add_run()._r.append(parse_xml(_WATERMARK))

    def _heading(self, text: str, level: int = 1) -> None:
        p = self.doc.add_paragraph()
        run = p.add_run(text)
        run.bold = True
        run.font.size = Pt(14 if level == 1 else 11)
        run.font.color.rgb = INK
        p.paragraph_format.space_before = Pt(14 if level == 1 else 10)
        p.paragraph_format.space_after = Pt(4)

    def _para(self, text: str, *, italic: bool = False, colour: RGBColor = INK,
              size: int = 10) -> None:
        p = self.doc.add_paragraph()
        run = p.add_run(text)
        run.italic = italic
        run.font.size = Pt(size)
        run.font.color.rgb = colour

    def _labelled(self, label: tuple[str, RGBColor], text: str) -> None:
        p = self.doc.add_paragraph()
        tag = p.add_run(f"[{label[0]}] ")
        tag.bold = True
        tag.font.size = Pt(8)
        tag.font.color.rgb = label[1]
        body = p.add_run(text)
        body.font.size = Pt(10)

    def _table(self, headers: list[str], widths: list[int] | None = None):
        table = self.doc.add_table(rows=1, cols=len(headers))
        table.style = "Table Grid"
        table.alignment = WD_TABLE_ALIGNMENT.LEFT
        for i, h in enumerate(headers):
            cell = table.rows[0].cells[i]
            cell.text = ""
            run = cell.paragraphs[0].add_run(h)
            run.bold = True
            run.font.size = Pt(9)
            run.font.color.rgb = INK
            _shade(cell, "EDF1F5")
        return table

    def _row(self, table, values: list[str], *, bold_first: bool = False,
             colours: list[RGBColor | None] | None = None) -> None:
        cells = table.add_row().cells
        for i, value in enumerate(values):
            cells[i].text = ""
            run = cells[i].paragraphs[0].add_run(value)
            run.font.size = Pt(9)
            run.bold = bold_first and i == 0
            if colours and i < len(colours) and colours[i] is not None:
                run.font.color.rgb = colours[i]

    # -- value helpers --------------------------------------------------

    def _fact_cell(self, key: str, unit_suffix: str = "") -> tuple[str, str]:
        """A fact as (value with reference marker, basis)."""
        fact = self.ap.fact(key)
        if fact is None:
            why = self.ap.withheld.get(key)
            if why:
                return ("Withheld — sources disagree", "conflict open")
            return (NOT_AVAILABLE_CRITICAL, "not verified")
        marker = f" [{self.sources.ref(fact)}]"
        if fact.value is not None:
            shown = self._format(fact.value, fact.unit) + unit_suffix
        else:
            shown = (fact.text or "").strip()
        origin = ("reviewer decision" if fact.origin == "reviewer"
                  else f"{fact.source_doc}"
                       + (f", p.{fact.page}" if fact.page is not None else ""))
        return (shown + marker, origin)

    def _metric_cell(self, key: str) -> tuple[str, str]:
        m = self.ap.metric(key)
        if m is None:
            return (NOT_AVAILABLE_OTHER, "not computed")
        if not m.ok:
            return (f"Blocked — {m.blocked_reason}", "guard refused")
        return (m.display(), m.formula)

    @staticmethod
    def _format(value: Decimal, unit: str | None) -> str:
        if unit == "SHARES" or unit == "COUNT":
            return f"{value.quantize(Decimal(1)):,}"
        if unit == "PERCENT":
            return f"{value.quantize(Decimal('0.01'))}%"
        if unit == "TIMES":
            return f"{value.quantize(Decimal('0.01'))}x"
        if unit == "INR_CRORE":
            return f"Rs {value.quantize(Decimal('0.01')):,} Cr"
        if unit == "INR":
            return f"Rs {value.quantize(Decimal('0.01')):,}"
        return str(value)

    # -- sections ---------------------------------------------------------

    def _cover(self) -> None:
        p = self.doc.add_paragraph()
        run = p.add_run("Investment Committee Note")
        run.bold = True
        run.font.size = Pt(20)
        run.font.color.rgb = INK

        p = self.doc.add_paragraph()
        run = p.add_run(self.ap.issuer or "Issuer not established")
        run.font.size = Pt(14)
        run.font.color.rgb = GREY

        self._para("Initial Public Offering — subscription appraisal",
                   colour=GREY)

        table = self._table(["", ""])
        for k, v in [
            ("Prepared by", "Prospect, automated appraisal system"),
            ("Run reference", self.ap.run_id),
            ("Document version", str(self.version)),
            ("Release status", status_line(self.stamp)),
            ("Draft prepared by", self.stamp.get("created_by") or "-"),
            ("Approved by", self.stamp.get("approved_by") or "Not approved"),
            ("Approver's note", self.stamp.get("approval_note") or "-"),
            ("Decision date", self.ap.as_of or "not set"),
            ("Evidence version", self.stamp.get("evidence_hash") or "-"),
            ("Generated", self._generated),
            ("Extraction model", self.ap.model_name or "not recorded"),
            ("Policy version", self.ap.policy_version),
            ("Policy file hash", self.ap.policy_hash),
            ("Verified inputs", str(len(self.ap.facts))),
        ]:
            self._row(table, [k, v], bold_first=True)

        self.doc.add_paragraph()
        self._heading("How to read this note", 2)
        self._para(
            "Each statement below is marked with how it was arrived at. The "
            "marks matter: they separate what a document says from what the "
            "system calculated from it, and both from what a language model "
            "drafted.")
        key = self._table(["Mark", "Meaning"])
        for (label, colour), meaning in [
            (EXTRACTED,
             "Read from a named document, located on a named page, and "
             "confirmed by matching the quoted sentence against that page "
             "before it was allowed into this note."),
            (CALCULATED,
             "Computed from extracted facts in exact decimal arithmetic. The "
             "formula is shown. No figure here was produced by a language "
             "model."),
            (DRAFT,
             "Written by a language model from the prospectus text. It is "
             "prose, it may be wrong, and it requires an analyst's review. "
             "No number, conclusion or compliance view comes from this lane."),
        ]:
            self._row(key, [label, meaning], colours=[colour, None])
        for row in key.rows[1:]:
            row.cells[0].paragraphs[0].runs[0].bold = True
        self._para(
            "A bracketed number after a figure, such as [3], points to the "
            "source register at the end of this note, where the document, the "
            "page and the sentence are set out in full.", italic=True,
            colour=GREY, size=9)
        self.doc.add_page_break()

    def _facts_table(self, title: str, rows: list[tuple[str, str]],
                     unit_suffix: str = "") -> None:
        self._heading(title, 2)
        table = self._table(["Particulars", "Value", "Source"])
        for label, key in rows:
            value, basis = self._fact_cell(key, unit_suffix)
            colour = (GREY if value.startswith(("Not available", "Withheld"))
                      else None)
            self._row(table, [label, value, basis], colours=[None, colour, GREY])

    def _metrics_table(self, title: str, rows: list[tuple[str, str]]) -> None:
        self._heading(title, 2)
        table = self._table(["Measure", "Value", "Formula"])
        for label, key in rows:
            value, formula = self._metric_cell(key)
            colour = GREY if value.startswith(("Blocked", "Not available")) else None
            self._row(table, [label, value, formula], colours=[None, colour, GREY])

    def _issue(self) -> None:
        self._heading("1. The issue")
        self._labelled(EXTRACTED,
                       "Every figure in this section was read from a document.")
        self._facts_table("1.1 Terms of the offer", [
            ("Issuer", "issuer_name"),
            ("Price band, floor", "price_band_lower"),
            ("Price band, cap", "price_band_upper"),
            ("Face value", "face_value"),
            ("Bid lot", "lot_size"),
            ("Fresh issue", "fresh_issue_shares"),
            ("Offer for sale", "offer_for_sale_shares"),
            ("Employee reservation", "employee_reservation_shares"),
            ("Employee discount", "employee_discount"),
            ("Issue opens", "issue_open_date"),
            ("Issue closes", "issue_close_date"),
            ("Proposed listing", "listing_exchanges"),
            ("Book running lead managers", "lead_managers"),
            ("Registrar", "registrar"),
        ])
        self._labelled(CALCULATED, "Derived from the terms above.")
        self._metrics_table("1.2 Size of the offer", [
            ("Total issue size", "total_issue_shares"),
            ("Issue size at the cap price", "issue_size"),
            ("Issue size at the floor price", "issue_size_lower"),
        ])

    def _capital(self) -> None:
        self._heading("2. Capital structure and market capitalisation")
        self._facts_table("2.1 Equity shares", [
            ("Pre-issue equity shares", "pre_issue_shares"),
            ("Post-issue equity shares", "post_issue_shares"),
            ("Promoter holding, pre-issue", "promoter_holding_pre"),
            ("Promoter holding, post-issue", "promoter_holding_post"),
        ])
        self._metrics_table("2.2 Implied capitalisation and float", [
            ("Market capitalisation at the cap price", "market_cap_upper"),
            ("Market capitalisation at the floor price", "market_cap_lower"),
            ("Post-issue free float", "free_float_pct"),
        ])

    def _financials(self) -> None:
        self._heading("3. Restated financial statements")
        self._labelled(
            EXTRACTED,
            "Figures as restated in the prospectus. Where a line appears on a "
            "row carrying several periods, the reference marker names the row; "
            "the exception report records any row the system could not resolve "
            "to a single column.")
        self._facts_table("3.1 Results", [
            ("Revenue from operations, FY2024", "revenue_fy24"),
            ("Revenue from operations, FY2025", "revenue_fy25"),
            ("Revenue from operations, FY2026", "revenue_fy26"),
            ("EBITDA, FY2026", "ebitda_fy26"),
            ("Profit after tax, FY2024", "pat_fy24"),
            ("Profit after tax, FY2025", "pat_fy25"),
            ("Profit after tax, FY2026", "pat_fy26"),
            ("Profit after tax, Q1 FY2027", "pat_q1fy27"),
        ])
        self._facts_table("3.2 Balance sheet and per-share data", [
            ("Net worth, FY2026", "net_worth_fy26"),
            ("Total borrowings, FY2026", "total_debt_fy26"),
            ("Diluted earnings per share, FY2026", "diluted_eps_fy26"),
            ("Net asset value per share, FY2026", "nav_per_share_fy26"),
            ("Return on net worth as disclosed, FY2026", "ronw_fy26"),
            ("Operating cash flow, FY2026", "operating_cash_flow_fy26"),
            ("Contingent liabilities, FY2026", "contingent_liabilities_fy26"),
        ])
        self._metrics_table("3.3 Ratios computed by the system", [
            ("Revenue growth, FY2025 to FY2026", "revenue_growth_fy26"),
            ("Revenue CAGR, FY2024 to FY2026", "revenue_cagr_3y"),
            ("PAT growth, FY2025 to FY2026", "pat_growth_fy26"),
            ("EBITDA margin, FY2026", "ebitda_margin_fy26"),
            ("PAT margin, FY2026", "pat_margin_fy26"),
            ("Return on net worth, FY2026", "ronw"),
            ("Debt to equity, FY2026", "debt_to_equity"),
        ])
        loss = self.ap.fact("pat_q1fy27")
        if loss is not None and loss.value is not None and loss.value < 0:
            self._labelled(
                EXTRACTED,
                f"The three preceding full financial years are profitable, but "
                f"the stub period to Q1 FY2027 shows a loss of "
                f"{self._format(abs(loss.value), loss.unit)} "
                f"[{self.sources.ref(loss)}]. The profitability rule is written "
                f"over full years and is not failed by this, so the system "
                f"records a pass on the rule and raises the stub-period loss "
                f"separately. It is put in front of the committee here rather "
                f"than left in the arithmetic.")

    def _valuation(self) -> None:
        self._heading("4. Valuation")
        self._metrics_table("4.1 Multiples at the price band", [
            ("P/E at the cap price", "pe_upper"),
            ("P/E at the floor price", "pe_lower"),
            ("Price to book at the cap price", "price_to_book"),
        ])
        self._facts_table("4.2 As disclosed in the prospectus", [
            ("P/E at the cap price, as disclosed", "pe_upper_disclosed"),
            ("Peer group average P/E", "peer_average_pe"),
            ("Weighted average return on net worth", "weighted_avg_ronw"),
        ])
        disclosed = self.ap.fact("pe_upper_disclosed")
        computed = self.ap.metric("pe_upper")
        if (disclosed is not None and disclosed.value is not None
                and computed is not None and computed.ok):
            gap = abs(computed.value - disclosed.value)
            if gap > Decimal("0.05"):
                self._labelled(
                    CALCULATED,
                    f"The multiple this system computes ({computed.display()}) "
                    f"differs from the one disclosed in the prospectus "
                    f"({self._format(disclosed.value, disclosed.unit)} "
                    f"[{self.sources.ref(disclosed)}]). The difference is "
                    f"raised as a conflict rather than reconciled here; the "
                    f"two rest on different earnings bases and a reviewer must "
                    f"say which applies.")

    def _anchor(self) -> None:
        self._heading("5. The anchor book")
        self._facts_table("5.1 Allocation", [
            ("Anchor allocation, shares", "anchor_total_shares"),
            ("Anchor allocation, value", "anchor_total_value"),
            ("Anchor allocation price", "anchor_price"),
            ("Share allocated to domestic mutual funds", "anchor_mf_share"),
            ("Number of anchor investors", "anchor_investor_count"),
        ])
        self._metrics_table("5.2 Anchor participation", [
            ("Anchor share of the issue", "anchor_share"),
        ])

    def _objects_and_risks(self) -> None:
        self._heading("6. Objects of the offer and risk factors")
        self._facts_table("6.1 Objects", [
            ("Objects of the offer", "objects_of_offer"),
            ("Offer expenses", "offer_expenses"),
        ])
        self._facts_table("6.2 Risk factors as disclosed", [
            ("Principal risk factors", "top_risk_factors"),
        ])

    def _narrative(self) -> None:
        self._heading("7. Narrative sections")
        self._para(
            "Every sentence below is a claim bound to the evidence it rests "
            "on. A figure in a sentence must be one of the figures that "
            "sentence cites; one that is not stops the sentence from being "
            "printed at all, and it appears in the exception report instead. "
            "That rule is applied to sentences this system composed and to "
            "sentences a language model wrote, in the same way.",
            italic=True, colour=GREY, size=9)

        for index, (key, title) in enumerate(NARRATIVE_SECTIONS, start=1):
            self._heading(f"7.{index} {title}", 2)
            written = self._claims_for(key)
            prose = (self.narrative.get(key) or "").strip()
            if not written and not prose:
                self._para(
                    "Nothing in this run supports a sentence here. The section "
                    "is left for an analyst rather than filled with text the "
                    "system cannot source.", italic=True, colour=GREY)
                continue
            for claim in written:
                seen: list[int] = []
                for key in claim.evidence:
                    fact = self.ap.fact(key)
                    if fact is None:
                        continue
                    ref = self.sources.ref(fact)
                    if ref not in seen:
                        seen.append(ref)
                marks = "".join(f" [{ref}]" for ref in seen)
                self._labelled(CLAIM_LABEL.get(claim.kind, EXTRACTED),
                               f"{claim.text}{marks}")
            if prose and not self._ledger_read(key):
                # Prose the ledger never saw, because the caller passed a
                # ledger of its own. It is still a model's words, and it is
                # labelled as such -- but prose the ledger *did* read and
                # block must never appear here by this route.
                self._labelled(DRAFT, prose)
            if prose:
                self._para("Requires analyst review before circulation.",
                           italic=True, colour=AMBER, size=9)

        blocked = list(getattr(self.ledger, "blocked", []) or [])
        if blocked:
            self._para(
                f"{len(blocked)} proposed sentence(s) were withheld from the "
                f"sections above because a figure in them could not be traced "
                f"to the evidence cited. Each is listed in the exception "
                f"report.", italic=True, colour=AMBER, size=9)

    def _claims_for(self, section: str) -> list:
        if self.ledger is None:
            return []
        return self.ledger.section(section)

    def _ledger_read(self, section: str) -> bool:
        """Did the ledger consider a model's prose for this section?

        If it did, whatever it blocked stays blocked. Printing the raw
        paragraph as a fallback would hand back the sentence the check had
        just stopped.
        """
        claims_ = getattr(self.ledger, "claims", []) or []
        return any(c.section == section and c.kind == "drafted" for c in claims_)

    def _compliance(self) -> None:
        self._heading("8. Investment policy compliance")
        self._labelled(
            CALCULATED,
            f"Each check below was evaluated against policy version "
            f"{self.ap.policy_version} (file hash {self.ap.policy_hash}) on "
            f"verified inputs only. A check resting on an unverified or absent "
            f"input is not passed; it is returned for manual review.")
        table = self._table(["Rule", "Clause", "Threshold", "Actual", "Status"])
        colours = {"pass": GREEN, "fail": RED, "conditional": AMBER,
                   "manual_review": GREY, "blocked": RED}
        for check in self.ap.checks:
            self._row(table, [check.name, check.clause, check.threshold or "-",
                              check.actual or "-",
                              check.status.replace("_", " ").upper()],
                      colours=[None, GREY, None, None,
                               colours.get(check.status, INK)])
        self.doc.add_paragraph()
        detail = 0
        for check in self.ap.checks:
            if check.status == "pass":
                continue
            detail += 1
            self._heading(f"8.{detail} {check.name}", 2)
            self._para(check.reason)
            if check.headroom:
                self._para(f"Headroom: {check.headroom}", italic=True,
                           colour=GREY, size=9)

        if self.ap.exposure is not None:
            self._heading(f"8.{detail + 1} Capital market exposure", 2)
            expo = self.ap.exposure
            table = self._table(["Particulars", "Value"])
            if expo.as_of:
                self._row(table, ["Position as at", expo.as_of])
            if expo.utilised_cr is not None:
                self._row(table, ["Capital market exposure",
                                  f"Rs {expo.utilised_cr:,} Cr"])
            if expo.utilised_pct is not None:
                self._row(table, ["Utilisation of net worth",
                                  f"{expo.utilised_pct}%"])
            for limit in expo.limits:
                self._row(table, [limit.label, limit.stated_as])
            for advisory in expo.advisories:
                self._para(advisory, italic=True, colour=GREY, size=9)

    def _exceptions(self) -> None:
        self._heading("9. Exceptions")
        if not self.exception_counts:
            self._para("No exceptions were raised in this run.")
        else:
            table = self._table(["Category", "Count"])
            for category in sorted(self.exception_counts):
                self._row(table, [category.replace("_", " "),
                                  str(self.exception_counts[category])])
            self._para(
                "Each exception is set out in full in the Exception Report "
                "issued with this note, with the page image where one applies.",
                italic=True, colour=GREY, size=9)

        if self.ap.withheld:
            self._heading("9.1 Fields withheld because sources disagree", 2)
            self._para(
                "For each field below, two or more sources give different "
                "values. The system has not chosen between them. Until a "
                "reviewer does, the field is absent from every figure in this "
                "note rather than silently taken from one side.")
            table = self._table(["Field", "Why it is withheld"])
            for key, why in sorted(self.ap.withheld.items()):
                self._row(table, [key, why])

        blocked = self.ap.blocked_metrics
        if blocked:
            self._heading("9.2 Calculations the system refused to make", 2)
            table = self._table(["Measure", "Reason"])
            for metric in sorted(blocked, key=lambda m: m.key):
                self._row(table, [metric.label or metric.key,
                                  metric.blocked_reason or ""])

    def _recommendation(self) -> None:
        self.doc.add_page_break()
        self._heading("10. Recommendation")
        p = self.doc.add_paragraph()
        run = p.add_run("This section is intentionally empty.")
        run.bold = True
        run.font.color.rgb = RED
        self._para(
            "This system prepares the record on which a decision is made. It "
            "does not make, approve or execute the decision, and it does not "
            "draft a recommendation for someone else to sign. The committee's "
            "view, the amount applied for and the conditions attached to it "
            "belong here, in the committee's own words.")

        table = self._table(["", "Name", "Date", "Signature"])
        for role in ["Proposed by", "Checked by", "Recommended by",
                     "Approved by"]:
            self._row(table, [role, "", "", ""], bold_first=True)

        self.doc.add_paragraph()
        self._para(
            "Before signing, note which checks above are marked CONDITIONAL or "
            "MANUAL REVIEW. A conditional status means the threshold is met but "
            "rests on something a person must confirm; it is not a pass.",
            italic=True, colour=GREY, size=9)

    def _register(self) -> None:
        self.doc.add_page_break()
        self._heading("Annexure A — Source register")
        self._para(
            "Every bracketed reference in this note resolves below. The quoted "
            "sentence is the text the system located on the cited page; the "
            "figure was admitted only because it was found inside that "
            "sentence.", italic=True, colour=GREY, size=9)
        table = self._table(["Ref", "Document", "Page", "Quoted text"])
        for index, (document, page, quote) in enumerate(self.sources.entries,
                                                        start=1):
            self._row(table, [f"[{index}]", document or "-",
                              str(page) if page is not None else "-",
                              quote or "-"])

        if self.documents:
            self._heading("Annexure B — Documents relied upon", 2)
            table = self._table(["Document", "Type", "Pages", "Classification",
                                 "SHA-256"])
            for entry in self.documents:
                self._row(table, [
                    entry.get("file_name", ""), entry.get("doc_type", ""),
                    str(entry.get("page_count", "")),
                    entry.get("confidentiality", ""),
                    (entry.get("checksum_sha256") or "")[:16] + "…",
                ])
            self._para(
                "The checksum is the first 16 characters of the SHA-256 of the "
                "file as ingested. It fixes which version of each document the "
                "figures above were read from.", italic=True, colour=GREY,
                size=9)

    # -- entry point -------------------------------------------------------

    def _executive_summary(self) -> None:
        """The one-page view, assembled from figures already in this note.

        It states nothing new. Every cell is the same verified fact or
        computed metric that appears, with its citation, in the section named
        beside it -- so a summary cannot drift from the body, and cannot carry
        a figure the gate refused. Where a figure was withheld or blocked, the
        row says so rather than leaving the committee with a tidier picture
        than the evidence supports.

        There is deliberately no verdict here. The system does not make or
        execute an investment decision, and a summary that opened with one
        would be the single easiest place to forget that.
        """
        self._heading("Executive summary", 2)
        self._labelled(
            EXTRACTED,
            "Nothing in this summary is new. Each line repeats a figure "
            "stated later in the note, with the section that carries its "
            "citation.")

        table = self._table(["", "Value", "Where it is set out"])
        rows: list[tuple[str, str, str, bool]] = [
            ("Issuer", "issuer_name", "1. The issue", False),
            ("Price band", "price_band_upper", "1. The issue", False),
            ("Issue size", "issue_size", "1. The issue", True),
            ("Post-issue market capitalisation", "market_cap_upper",
             "2. Capital structure", True),
            ("Revenue, FY2026", "revenue_fy26", "3. Restated financials", False),
            ("Profit after tax, FY2026", "pat_fy26", "3. Restated financials", False),
            ("P/E at the cap", "pe_upper", "4. Valuation", True),
            ("Anchor share of the offer", "anchor_share", "5. The anchor book", True),
        ]
        for label, key, where, is_metric in rows:
            value, _ = (self._metric_cell(key) if is_metric
                        else self._fact_cell(key))
            colour = (GREY if value.startswith(
                ("Not available", "Withheld", "Blocked")) else None)
            self._row(table, [label, value, where], colours=[None, colour, GREY])

        passed, failed, open_checks = self._compliance_counts()
        self._para(
            f"Investment policy: {passed} check(s) pass, {failed} fail, "
            f"{open_checks} need a person. Section 8 sets out each against its "
            f"clause. Section 9 lists every field withheld because sources "
            f"disagree and every calculation the engine refused to make.",
            size=9)
        self._para(
            "No recommendation is offered here or anywhere in this note. The "
            "system assembles the appraisal; the committee decides.",
            italic=True, colour=GREY, size=9)
        self.doc.add_page_break()

    def _compliance_counts(self) -> tuple[int, int, int]:
        passed = failed = other = 0
        for check in getattr(self.ap, "checks", []) or []:
            status = str(getattr(check, "status", "")).lower()
            if "pass" in status:
                passed += 1
            elif "fail" in status or "breach" in status:
                failed += 1
            else:
                other += 1
        return passed, failed, other

    def build(self, path: str | Path) -> Path:
        self._cover()
        self._executive_summary()
        self._issue()
        self._capital()
        self._financials()
        self._valuation()
        self._anchor()
        self._objects_and_risks()
        self._narrative()
        self._compliance()
        self._exceptions()
        self._recommendation()
        self._register()
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.doc.save(path)
        return path


def generate(appraisal: Appraisal, path: str | Path, *, version: int = 1,
             narrative: dict[str, str] | None = None, ledger=None,
             exception_counts: dict[str, int] | None = None,
             documents: list[dict] | None = None,
             reviewer: str = "Reviewer", stamp: dict | None = None) -> Path:
    """Write the note. Without a ledger, one is built from the appraisal.

    The sections are then the claims this case supports, which is the
    behaviour every caller wants; passing one in is for a caller that has
    already built it and wants the same object in the exception report.
    """
    if ledger is None:
        ledger = claims.build(appraisal, narrative)
    return ICNote(appraisal, version=version, narrative=narrative,
                  ledger=ledger, exception_counts=exception_counts,
                  documents=documents, reviewer=reviewer, stamp=stamp).build(path)
