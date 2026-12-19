"""The life of the investment after the decision: dates, lock-in, stop loss.

This tracks; it does not trade. Its one argument is that a stop loss is only
useful on shares that can be sold. An anchor allotment is locked in, half for
30 days and half for 90, so a price trigger inside those windows is a warning
to the committee and not an instruction anyone could carry out.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import ROUND_FLOOR, Decimal

from backend.services.engine.appraisal import Appraisal

#: Anchor lock-in as the Tonbo prospectus states it, printed page 121.
TRANCHES = ((Decimal("0.5"), 30), (Decimal("0.5"), 90))
LOCK_IN_SOURCE = ("RHP printed page 121: 50% of the shares allotted to anchor "
                  "investors are locked in for 90 days from allotment and the "
                  "remaining 50% for 30 days")
EDITABLE = ("allotment_date", "listing_date", "shares_allotted",
            "acquisition_price", "route")


def _day(text) -> date | None:
    try:
        return date.fromisoformat(str(text)) if text else None
    except ValueError:
        return None


def check(milestones: dict) -> dict:
    """The reviewer's entries, or a ValueError naming the bad one."""
    out: dict = {}
    for key, value in milestones.items():
        if key not in EDITABLE:
            raise ValueError(f"{key!r} is not something this timeline records")
        if value in (None, ""):
            continue
        if key.endswith("_date"):
            if _day(value) is None:
                raise ValueError(f"{value!r} is not a date (use YYYY-MM-DD)")
        elif key == "route":
            if value not in ("anchor", "qib"):
                raise ValueError("route is either anchor or qib")
        else:
            try:
                number = Decimal(str(value))
            except ArithmeticError:
                number = Decimal(0)
            if not number.is_finite() or number <= 0:
                raise ValueError(f"{key.replace('_', ' ')} must be a positive number")
            if key == "shares_allotted" and number != number.to_integral_value():
                raise ValueError("shares allotted must be a whole number")
        out[key] = str(value)
    allotted, listed = _day(out.get("allotment_date")), _day(out.get("listing_date"))
    if allotted and listed and listed < allotted:
        raise ValueError("shares cannot list before they are allotted")
    return out


def timeline(ap: Appraisal, milestones: dict | None, *, on: date,
             price: Decimal | None = None) -> dict:
    m = milestones or {}
    allotted, listed = _day(m.get("allotment_date")), _day(m.get("listing_date"))
    shares = Decimal(m["shares_allotted"]) if m.get("shares_allotted") else None
    cost = (Decimal(m["acquisition_price"]) if m.get("acquisition_price")
            else ap.value("price_band_upper"))
    anchor = m.get("route", "anchor") == "anchor"

    events = []
    for key, label in (("issue_open_date", "Offer opens"),
                       ("issue_close_date", "Offer closes")):
        fact = ap.fact(key)
        events.append({"label": label, "date": fact.text if fact else None,
                       "source": fact.citation if fact else "not verified"})
    for label, day in (("Allotment", allotted), ("Listing", listed)):
        events.append({"label": label, "date": day.isoformat() if day else None,
                       "source": "entered by a reviewer" if day else
                       "not recorded; the prospectus does not fix this date"})

    tranches, sellable = [], None
    if allotted and anchor:
        done = Decimal(0)
        for n, (part, days) in enumerate(TRANCHES):
            free_on = allotted + timedelta(days=days)
            count = None
            if shares is not None:
                count = (shares - done if n == len(TRANCHES) - 1 else
                         (shares * part).to_integral_value(ROUND_FLOOR))
                done += count
            tranches.append({
                "share_pct": str(part * 100), "days": days,
                "free_on": free_on.isoformat(), "locked": on < free_on,
                "days_left": max(0, (free_on - on).days),
                "shares": str(count) if count is not None else None})
            events.append({"label": f"{part * 100:.0f}% of the anchor shares unlock",
                           "date": free_on.isoformat(), "source": LOCK_IN_SOURCE})
    tradable = listed is not None and on >= listed
    if shares is not None and allotted:
        unlocked = (sum((Decimal(t["shares"]) for t in tranches if not t["locked"]),
                        Decimal(0)) if anchor else shares)
        sellable = unlocked if tradable else Decimal(0)

    trigger = cost * Decimal("0.95") if cost is not None else None
    alert = None
    if price is not None and trigger is not None:
        hit = price <= trigger
        alert = {"price": str(price), "triggered": hit}
        if not hit:
            alert["message"] = "The price is above the stop-loss level."
        elif sellable is None:
            alert["message"] = ("The stop-loss level is reached. Enter the allotment "
                                "to see how many shares could be sold.")
        elif sellable == 0:
            alert["message"] = ("The stop-loss level is reached, but none of the "
                                "holding can be sold on this date. Report it to the "
                                "committee; there is no order to place.")
        elif shares is not None and sellable < shares:
            alert["message"] = (f"The stop-loss level is reached. {sellable:,} of "
                                f"{shares:,} shares can be sold; the rest are locked in.")
        else:
            alert["message"] = "The stop-loss level is reached and the holding can be sold."

    return {
        "on": on.isoformat(), "route": "anchor" if anchor else "qib",
        "milestones": m, "events": events, "tranches": tranches,
        "lock_in_source": LOCK_IN_SOURCE,
        "acquisition_price": str(cost) if cost is not None else None,
        "price_is_assumed": not m.get("acquisition_price"),
        "stop_loss_price": format(trigger, "f") if trigger is not None else None,
        "shares_allotted": str(shares) if shares is not None else None,
        "shares_sellable": str(sellable) if sellable is not None else None,
        "alert": alert,
        "note": "For monitoring only. Nothing here places or recommends a trade.",
    }
