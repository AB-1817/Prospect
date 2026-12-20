"""Where an analyst should look, and what to ask.

Each flag states the figures it rests on, the arithmetic, and questions the
documents raise but do not answer. None of them scores the issue or says
whether to subscribe. A flag whose inputs were not verified says "not
assessed", because silence would read as a clean result.

The attention thresholds are the team's working assumptions, set out here so
a reader can disagree with them.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from decimal import Decimal

from backend.services import disclosure
from backend.services.engine.appraisal import Appraisal

HUNDRED = Decimal(100)


@dataclass
class Flag:
    key: str
    title: str
    #: raised | clear | not_assessed
    status: str
    attention: str = ""
    finding: str = ""
    formula: str = ""
    threshold: str = ""
    inputs: list[dict] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)
    caveat: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


class _Case:
    def __init__(self, ap: Appraisal):
        self.ap = ap
        self.flags: list[Flag] = []

    def inputs(self, keys: list[str]) -> list[dict]:
        out = []
        for key in keys:
            f = self.ap.fact(key)
            if f:
                out.append({"key": key, "label": f.label,
                            "value": f.text if f.value is None else format(f.value, "f"),
                            "unit": f.unit, "period": f.period, "basis": f.basis,
                            "document": f.source_doc, "document_id": f.document_id,
                            "page": f.page, "quote": f.quote, "bbox": f.bbox})
        return out

    def test(self, key: str, title: str, needs: list[str], judge, *,
             formula: str, threshold: str, questions: list[str]) -> None:
        values = [self.ap.value(k) for k in needs]
        missing = [k for k, v in zip(needs, values) if v is None]
        if missing:
            self.flags.append(Flag(
                key, title, "not_assessed", formula=formula, threshold=threshold,
                inputs=self.inputs(needs),
                finding="Not assessed. No verified value for: " + ", ".join(missing)))
            return
        attention, finding = judge(*values)
        bases = {self.ap.fact(k).basis for k in needs if self.ap.fact(k).basis}
        self.flags.append(Flag(
            key, title, "raised" if attention else "clear", attention or "",
            finding, formula, threshold, self.inputs(needs),
            questions if attention else [],
            "The figures mix consolidated and standalone accounts, so the "
            "comparison is indicative." if len(bases) > 1 else ""))


def _pct(x: Decimal) -> str:
    return f"{x.quantize(Decimal('0.1'))}%"


def _cr(x: Decimal) -> str:
    return f"Rs {x.quantize(Decimal('0.01')):,} Cr"


def assess(ap: Appraisal, readings: dict[str, str] | None = None) -> list[Flag]:
    """Every flag for one case.

    `readings` says what the extraction did with each field -- verified,
    failed, missing, or not attempted -- which is how a qualitative area
    can tell "nobody looked" from "we looked and the page says nothing".
    """
    c = _Case(ap)

    def fall(what):
        def judge(now, before):
            if before <= 0:
                return "high", f"{what} was {_cr(before)} a year earlier and is {_cr(now)}"
            change = (now - before) * HUNDRED / before
            said = f"{what} moved {_pct(change)}, from {_cr(before)} to {_cr(now)}"
            return ("high" if change <= -20 else "medium" if change < 0 else None), said
        return judge

    c.test("revenue_fall", "Revenue fell in the last full year",
           ["revenue_fy26", "revenue_fy25"], fall("Revenue"),
           formula="(FY2026 - FY2025) / FY2025",
           threshold="any fall; high at 20% or more",
           questions=["Which orders slipped, and how many have been delivered since?",
                      "How much of the order book is cancellable?",
                      "Is the fall in one customer, one product or one country?"])
    c.test("profit_fall", "Profit fell in the last full year",
           ["pat_fy26", "pat_fy25"], fall("Profit after tax"),
           formula="(FY2026 - FY2025) / FY2025",
           threshold="any fall; high at 20% or more",
           questions=["Did margins fall, or only volume?",
                      "Which costs did not come down with revenue?"])
    c.test("latest_quarter", "The latest quarter before the offer",
           ["pat_q1fy27"],
           lambda q: ("high" if q < 0 else None,
                      f"The quarter to June 2026 shows {'a loss of ' if q < 0 else ''}"
                      f"{_cr(abs(q))}"),
           formula="profit after tax, Q1 FY2027", threshold="a loss",
           questions=["Is the business seasonal, and did earlier June quarters also lose money?",
                      "What has to happen in the rest of the year for the price to make sense?"])

    def cash(cfo, pat):
        if cfo < 0 < pat:
            return "high", (f"The company reported a profit of {_cr(pat)} while its "
                            f"operations used {_cr(-cfo)} of cash")
        if pat > 0 and cfo * 2 < pat:
            return "medium", f"Operating cash of {_cr(cfo)} is under half of profit, {_cr(pat)}"
        return None, f"Operating cash of {_cr(cfo)} against profit of {_cr(pat)}"

    ask_cash = ["How old are the receivables, and who owes them?",
                "How much inventory is built for orders not yet billed?",
                "How was the gap funded, and for how long can it be?"]
    for year in ("fy26", "fy25"):
        c.test(f"cash_vs_profit_{year}", f"Profit against cash, {year.upper()}",
               [f"operating_cash_flow_{year}", f"pat_{year}"], cash,
               formula="operating cash flow compared with profit after tax",
               threshold="high when profit is positive and cash is negative",
               questions=ask_cash)

    def top(name, high, medium):
        return lambda p: ("high" if p >= high else "medium" if p >= medium else None,
                          f"{name} made up {_pct(p)} of revenue")

    ask_top = ["What are the contract terms and renewal dates of these customers?",
               "How many are government bodies with their own budget cycles?"]
    c.test("top_customer", "Largest customer", ["top1_customer_pct_fy26"],
           top("The largest customer", 25, 10), formula="share of FY2026 revenue",
           threshold="medium at 10%, high at 25%", questions=ask_top)
    c.test("top_ten_customers", "Ten largest customers", ["top10_customer_pct_fy26"],
           top("The ten largest customers", 70, 50), formula="share of FY2026 revenue",
           threshold="medium at 50%, high at 70%", questions=ask_top)

    def proceeds(fresh, ofs):
        if fresh == 0 and ofs > 0:
            return "medium", ("All the shares are sold by existing holders. The "
                              "company receives nothing from the offer")
        return None, "The company raises new money in the offer"
    # A pure offer for sale prints no zero for the fresh issue. Equal share
    # counts before and after the offer prove it.
    same = (ap.value("fresh_issue_shares") is None
            and ap.value("pre_issue_shares") is not None
            and ap.value("pre_issue_shares") == ap.value("post_issue_shares"))
    c.test("offer_for_sale_only", "Who receives the money",
           (["pre_issue_shares", "post_issue_shares", "offer_for_sale_shares"]
            if same else ["fresh_issue_shares", "offer_for_sale_shares"]),
           ((lambda pre, post, ofs: proceeds(post - pre, ofs)) if same else proceeds),
           formula=("shares before and after the offer are equal" if same else
                    "fresh issue compared with offer for sale"),
           threshold="no fresh issue",
           questions=["Why are the holders selling now, and how much do they keep?",
                      "How will the company fund growth without new money?"])

    def valuation(price, eps, peers):
        if eps <= 0:
            return "high", "Earnings are not positive, so a P/E has no meaning"
        pe = price / eps
        said = (f"At the cap price the P/E is {pe.quantize(Decimal('0.01'))}x against "
                f"a peer average of {peers.quantize(Decimal('0.01'))}x")
        return ("high" if pe > peers else "medium" if pe * 100 > peers * 90 else None), said
    c.test("valuation", "Price against listed peers",
           ["price_band_upper", "diluted_eps_fy26", "peer_average_pe"], valuation,
           formula="cap price / diluted EPS, compared with the peer average",
           threshold="high above the average; medium within 10% below it",
           questions=["Do the chosen peers match this company in size and growth?",
                      "What does the multiple become on the last twelve months?"])
    c.test("leverage", "Debt against net worth",
           ["total_debt_fy26", "net_worth_fy26"],
           lambda d, n: (("high" if n <= 0 or d > n else
                          "medium" if d * 2 > n else None),
                         f"Debt of {_cr(d)} against net worth of {_cr(n)}"),
           formula="total debt / net worth", threshold="medium above 0.5x, high above 1x",
           questions=["Which loans fall due within a year?"])
    c.test("contingent", "Contingent liabilities",
           ["contingent_liabilities_fy26", "net_worth_fy26"],
           lambda k, n: (("high" if n <= 0 or k * 4 > n else
                          "medium" if k * 10 > n else None),
                         f"Contingent liabilities of {_cr(k)}, "
                         f"{_pct(k * HUNDRED / n) if n > 0 else 'n/a'} of net worth"),
           formula="contingent liabilities / net worth",
           threshold="medium above 10%, high above 25%",
           questions=["Which of these are guarantees, and which are disputes?"])

    def turn(now, year):
        return (("high" if now < 0 else None),
                f"The quarter to September 2026 shows {_cr(now)}; the last full "
                f"year before the offer was {_cr(year)}")
    c.test("after_listing", "Results published after the offer",
           ["pat_q2fy27", "pat_fy26"], turn,
           formula="profit after tax, Q2 FY2027", threshold="a loss",
           questions=["Does the quarter change the view taken at the offer?"])
    if "pat_q2fy27" in ap.not_yet_public:
        c.flags[-1].finding = "Not used: " + ap.not_yet_public["pat_q2fy27"]

    # The qualitative areas. These used to report a flat "not assessed",
    # which told a reader nothing about whether anyone had looked. Each now
    # carries the state of the evidence and the sentence behind it.
    for area in disclosure.assess(ap, readings or {}):
        status = {disclosure.DISCLOSED_ITEMS_FOUND: "raised",
                  disclosure.DISCLOSED_NONE: "clear"}.get(area.state,
                                                          "not_assessed")
        finding = f"{area.state}: {area.meaning}."
        decisive = area.decisive
        if decisive:
            finding += (f" {decisive['text'][:200]}"
                        f" ({decisive['document']} p.{decisive['page']})")
        else:
            finding += (f" An analyst reads {area.read_it_at} in the "
                        f"prospectus.")
        c.flags.append(Flag(
            area.key, area.title, status,
            attention="medium" if status == "raised" else "",
            finding=finding, threshold=area.detail,
            inputs=[{"key": e["field"], "label": e["label"],
                     "value": e["text"][:120], "unit": None, "period": None,
                     "basis": None, "document": e["document"],
                     "document_id": None, "page": e["page"],
                     "quote": e["quote"], "bbox": None}
                    for e in area.evidence],
            questions=list(area.questions),
            caveat="Nothing found is not a finding that there are none."
                   if area.state == disclosure.NO_DISCLOSURE_FOUND else ""))

    order = {"raised": 0, "not_assessed": 1, "clear": 2}
    level = {"high": 0, "medium": 1, "": 2}
    return sorted(c.flags, key=lambda f: (order[f.status], level[f.attention]))
