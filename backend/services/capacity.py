"""How much may the bank bid, and which limit stops it first?

Every limit is tested on its own and the tightest one is named. The bid is
tested as if it were allotted in full: a thinner book allots more than
expected, and a limit that only holds when the issue is oversubscribed is not
being kept.

The bank's position is simulated unless an authorised file says otherwise,
and every answer carries that label with it.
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
        "position": {k: str(v) for k, v in position.items()},
        "simulated": bool(position["simulated"]),
        "sources": {k: " ".join(config[k]["source"].split())
                    for k in ("regulatory", "internal")},
        "regulation_confirmed": bool(
            config["regulatory"].get("confirmed_against_primary_text")),
        "assumption": "the bid is tested as if it were allotted in full",
    }


def _one(kind: str, spec: dict, position: dict, bid: Decimal,
         price: Decimal | None, shares: Decimal | None) -> dict:
    strict = bool(spec.get("strict"))
    used: Decimal | None = Decimal(0)
    if "pct_of_post_issue_shares" in spec:
        pct = _d(spec["pct_of_post_issue_shares"])
        ceiling = (shares * pct / 100 * price / CRORE
                   if price is not None and shares is not None else None)
        formula = f"post-issue shares x {pct}% x cap price"
    elif "amount_cr" in spec:
        ceiling, formula = _d(spec["amount_cr"]), "a fixed amount"
        used = _d(position[spec["used"]]) if spec["used"] in position else None
    else:
        have = spec["base"] in position and spec["used"] in position
        ceiling = (_d(position[spec["base"]]) * _d(spec["pct"]) / 100
                   if have else None)
        used = _d(position[spec["used"]]) if have else None
        formula = f"{spec['pct']}% of {spec['base'].removesuffix('_cr')}"
    if ceiling is None or used is None:
        return {"id": spec["id"], "kind": kind, "name": spec["name"],
                "formula": formula, "ceiling": None, "used": used, "after": None,
                "headroom": None, "utilisation": None, "strict": strict,
                "status": "not tested", "simulated": bool(spec.get("simulated"))}
    after = used + bid
    broken = after >= ceiling if strict else after > ceiling
    return {"id": spec["id"], "kind": kind, "name": spec["name"],
            "formula": formula, "ceiling": ceiling, "used": used, "after": after,
            "headroom": ceiling - used, "strict": strict,
            "utilisation": after * 100 / ceiling if ceiling else None,
            "status": "breach" if broken else "within",
            "simulated": bool(spec.get("simulated"))}


def _out(row: dict) -> dict:
    return {k: (format(v.quantize(Decimal("0.01")), "f")
                if isinstance(v, Decimal) else v) for k, v in row.items()}
