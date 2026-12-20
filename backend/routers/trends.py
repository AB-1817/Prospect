"""Trends: verified financial facts of one run, grouped into time series for
the chart on the Calculations screen.

The endpoint reads from the facts that already cleared the verification gate.
It computes nothing. A series with gaps in it is drawn with gaps, not with
zeros and not with interpolated bars.
"""

from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.db import get_db
from backend.models.core import ExtractedField, Run, VerificationStatus
from backend.routers.deps import get_run

router = APIRouter(prefix="/api", tags=["trends"])

# Which field prefixes we group into one series on the chart, and how each
# reads under its bars. Add a row here to show a new series.
SERIES: list[tuple[str, str]] = [
    ("revenue", "Revenue from operations"),
    ("ebitda", "EBITDA"),
    ("pat", "Profit after tax"),
    ("cashflow_ops", "Operating cash flow"),
]

# A field key is <series>_<period>. The period is fy<yy>, fy<yyyy> or
# q<n>fy<yy>. Anything that does not match is ignored for the chart; it
# can still appear in the facts table.
_KEY = re.compile(
    r"^(?P<series>[a-z_]+?)_(?:q(?P<q>[1-4]))?fy(?P<yy>\d{2,4})$"
)


def _period_sort(yy: int, q: int | None) -> float:
    """A period's position on the time axis. Quarters sit between full years:
    Q1 FY27 (Apr-Jun 2026 in the Indian FY) sits at 2026.25, Q4 at 2027.0."""
    year = 2000 + yy if yy < 100 else yy
    if q is None:
        return float(year)
    return float(year - 1) + q * 0.25


def _period_label(yy: int, q: int | None) -> str:
    year = 2000 + yy if yy < 100 else yy
    return f"FY{year}" if q is None else f"Q{q} FY{year}"


@router.get("/runs/{run_id}/trends")
def trends(run: Run = Depends(get_run), db: Session = Depends(get_db)) -> dict[str, Any]:
    rows = db.execute(
        select(ExtractedField).where(
            ExtractedField.run_id == run.run_id,
            ExtractedField.value_num.is_not(None),
        )
    ).scalars().all()

    # best verified reading per field_key (one field can be read twice)
    best: dict[str, ExtractedField] = {}
    for r in rows:
        if r.status != VerificationStatus.VERIFIED:
            continue
        if r.field_key not in best or (r.confidence or 0) > (
            best[r.field_key].confidence or 0
        ):
            best[r.field_key] = r

    # all keys that match the chart pattern (verified or not), so a missing
    # period still appears as a gap rather than silently disappearing
    seen_keys = {r.field_key for r in rows}

    out: list[dict[str, Any]] = []
    for prefix, label in SERIES:
        points: list[dict[str, Any]] = []
        units: set[str] = set()
        for key in seen_keys:
            m = _KEY.match(key)
            if not m or m.group("series") != prefix:
                continue
            yy = int(m.group("yy"))
            q = int(m.group("q")) if m.group("q") else None
            fact = best.get(key)
            value = fact.value_num if fact else None
            unit = fact.unit if fact else None
            if unit:
                units.add(unit)
            points.append({
                "period": _period_label(yy, q),
                "value": value,
                "field_key": key,
                "status": fact.status.value if fact else "refused",
                "sort": _period_sort(yy, q),
            })
        if not points:
            continue
        points.sort(key=lambda p: p["sort"])
        for p in points:
            del p["sort"]
        out.append({
            "key": prefix,
            "label": label,
            "unit": next(iter(units)) if len(units) == 1 else None,
            "mixed_units": len(units) > 1,
            "points": points,
        })
    return {"series": out}
