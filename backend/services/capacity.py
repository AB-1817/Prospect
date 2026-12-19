"""How much may the bank bid, and which limit stops it first?

Every limit is tested on its own and the tightest one is named. The bid is
tested as if it were allotted in full: a thinner book allots more than
expected, and a limit that only holds when the issue is oversubscribed is not
being kept.

Nothing here is estimated. A figure the position does not provide -- missing
from the file, or written as null because nobody has published it -- makes
the limits that rest on it "not tested", with the reason naming the figure.
The alternative, treating absent as zero, would report a comfortable
headroom against a limit nobody had measured.

Each figure also carries where it came from: published and cited, a
conservative bound derived from published figures, or simulated. A limit is
only as trustworthy as its weakest input, so a limit says which of those it
rests on.
"""

from __future__ import annotations

from decimal import ROUND_DOWN, Decimal
from pathlib import Path

import yaml

from backend.config import BASE_DIR, settings
from backend.services.engine.appraisal import Appraisal

LIMITS = BASE_DIR / "backend" / "data" / "exposure_limits.yaml"
SIMULATED = BASE_DIR / "backend" / "data" / "bank_position.yaml"
CRORE = Decimal(10_000_000)


def _read(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def bank_position() -> dict:
    authorised = Path(settings.storage_dir) / "bank_position.yaml"
    body = _read(authorised if authorised.exists() else SIMULATED)
    body.setdefault("simulated", True)
    return body


def _d(value) -> Decimal:
    return Decimal(str(value))


class Missing:
    """Why a figure the limit needs is not available."""

    def __init__(self, key: str, why: str):
        self.key, self.why = key, why

    def __str__(self) -> str:
        return self.why


def _figure(position: dict, key: str) -> tuple[Decimal | None, Missing | None]:
    """A figure from the bank's position, or the reason there isn't one."""
    if key not in position:
        return None, Missing(key, f"{_plain(key)} is not in the bank position")
    value = position[key]
    if value is None or value == "":
        return None, Missing(
            key, f"{_plain(key)} is recorded as not available, so a limit "
                 f"measured against it is not tested")
    try:
        return _d(value), None
    except ArithmeticError:
        return None, Missing(key, f"{_plain(key)} is not a number: {value!r}")


def _plain(key: str) -> str:
    return key.removesuffix("_cr").replace("_", " ")


def _basis(position: dict, key: str) -> str:
    """published, lower_bound_from_published, simulated, and so on."""
    entry = (position.get("provenance") or {}).get(key) or {}
    return entry.get("basis") or ("simulated" if position.get("simulated")
                                  else "unstated")


def assess(ap: Appraisal, bid_cr: Decimal, *, position: dict | None = None,
           limits: dict | None = None) -> dict:
    if bid_cr <= 0:
        raise ValueError("a bid has to be a positive amount")
    position = position or bank_position()
    config = limits or _read(LIMITS)
    price = ap.value("price_band_upper")
    shares = ap.value("post_issue_shares")
    lot = ap.value("lot_size")

    rows = []
    for kind in ("regulatory", "internal"):
        for spec in config[kind]["limits"]:
            rows.append(_one(kind, spec, position, bid_cr, price, shares))
    tested = [r for r in rows if r["headroom"] is not None]
    binding = min(tested, key=lambda r: r["headroom"]) if tested else None

    largest = lots = value = None
    if binding is not None and price and lot:
        room = max(Decimal(0), binding["headroom"])
        lots = (room * CRORE / (price * lot)).to_integral_value(ROUND_DOWN)
        if binding["strict"] and lots and lots * lot * price / CRORE >= room:
            lots -= 1                     # "below 1%" is not "at 1%"
        value = lots * lot * price / CRORE
        largest = {"lots": str(lots), "shares": str(lots * lot),
                   "value_cr": format(value, "f")}

    breaches = [r["name"] for r in rows if r["status"] == "breach"]
    return {
        "bid_cr": format(bid_cr, "f"),
        "within_every_limit": not breaches and len(tested) == len(rows),
        "breaches": breaches,
        "untested": [r["name"] for r in rows if r["headroom"] is None],
        "binding": binding["id"] if binding else None,
        "maximum_bid": largest,
        "limits": [_out(r) for r in rows],
        "position": {k: str(v) for k, v in position.items()
                     if k != "provenance"},
        "position_provenance": {
            k: {"basis": _basis(position, k),
                "source": " ".join(
                    ((position.get("provenance") or {}).get(k) or {})
                    .get("source", "").split()),
                "working": " ".join(
                    ((position.get("provenance") or {}).get(k) or {})
                    .get("working", "").split())}
            for k in position if k not in ("provenance", "simulated", "label",
                                           "as_of")},
        "simulated": bool(position["simulated"]),
        "position_label": " ".join(str(position.get("label", "")).split()),
        "position_as_of": position.get("as_of"),
        "sources": {k: " ".join(config[k]["source"].split())
                    for k in ("regulatory", "internal")},
        "regulation_confirmed": bool(
            config["regulatory"].get("confirmed_against_primary_text")),
        "citation": config["regulatory"].get("citation") or {},
        "confirmed_on": config["regulatory"].get("confirmed_on"),
        "base_rule": " ".join(
            (config["regulatory"].get("base_rule") or "").split()),
        "assumption": "the bid is tested as if it were allotted in full",
    }


def _one(kind: str, spec: dict, position: dict, bid: Decimal,
         price: Decimal | None, shares: Decimal | None) -> dict:
    strict = bool(spec.get("strict"))
    used: Decimal | None = Decimal(0)
    gaps: list[Missing] = []
    bases: list[str] = []

    if "pct_of_post_issue_shares" in spec:
        # Measured against the issue itself, not against the bank's books.
        pct = _d(spec["pct_of_post_issue_shares"])
        ceiling = (shares * pct / 100 * price / CRORE
                   if price is not None and shares is not None else None)
        formula = f"post-issue shares x {pct}% x cap price"
        if ceiling is None:
            gaps.append(Missing(
                "post_issue_shares",
                "the post-issue share count and the cap price are not both "
                "verified yet, so this limit is not tested"))
    elif "amount_cr" in spec:
        ceiling, formula = _d(spec["amount_cr"]), "a fixed amount"
        used, gap = _figure(position, spec["used"])
        bases.append(_basis(position, spec["used"]))
        if gap:
            gaps.append(gap)
    else:
        base, base_gap = _figure(position, spec["base"])
        used, used_gap = _figure(position, spec["used"])
        bases += [_basis(position, spec["base"]), _basis(position, spec["used"])]
        gaps += [g for g in (base_gap, used_gap) if g]
        ceiling = base * _d(spec["pct"]) / 100 if base is not None else None
        formula = f"{spec['pct']}% of {_plain(spec['base'])}"

    row = {"id": spec["id"], "kind": kind, "name": spec["name"],
           "formula": formula, "strict": strict,
           "clause": spec.get("clause", ""), "covers": " ".join(
               (spec.get("covers") or "").split()),
           "bases": sorted(set(bases)),
           "simulated": bool(spec.get("simulated")) or "simulated" in bases}

    if ceiling is None or used is None:
        return {**row, "ceiling": None, "used": used, "after": None,
                "headroom": None, "utilisation": None, "status": "not tested",
                "why_not_tested": "; ".join(str(g) for g in gaps)}

    after = used + bid
    broken = after >= ceiling if strict else after > ceiling
    return {**row, "ceiling": ceiling, "used": used, "after": after,
            "headroom": ceiling - used,
            "utilisation": after * 100 / ceiling if ceiling else None,
            "status": "breach" if broken else "within", "why_not_tested": ""}


def _out(row: dict) -> dict:
    return {k: (format(v.quantize(Decimal("0.01")), "f")
                if isinstance(v, Decimal) else v) for k, v in row.items()}
