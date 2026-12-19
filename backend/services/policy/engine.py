"""The policy engine.

Rules are read from YAML, not written in code, so the policy can be argued
against the document it came from. Every result carries the clause it rests
on and a hash of the policy file, and nothing passes on an input the
verification gate did not clear.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

import yaml

RULES_PATH = Path(__file__).with_name("rules.yaml")

PASS = "pass"
FAIL = "fail"
CONDITIONAL = "conditional"
MANUAL_REVIEW = "manual_review"
BLOCKED = "blocked"

#: Long-term rating scale, strongest first. Used only to compare grades.
RATING_SCALE = [
    "AAA", "AA+", "AA", "AA-", "A+", "A", "A-",
    "BBB+", "BBB", "BBB-", "BB+", "BB", "BB-", "B+", "B", "B-",
    "C", "D",
]


@dataclass
class Value:
    """An input offered to the policy engine."""

    key: str
    value: Decimal | str | None
    unit: str | None = None
    verified: bool = False
    source: str = ""
    page: int | None = None
    note: str = ""

    def to_dict(self) -> dict:
        return {"key": self.key,
                "value": str(self.value) if self.value is not None else None,
                "unit": self.unit, "verified": self.verified,
                "source": self.source, "page": self.page, "note": self.note}


@dataclass
class CheckResult:
    rule_id: str
    name: str
    clause: str
    status: str
    threshold: str | None
    actual: str | None
    reason: str
    inputs: list[dict] = field(default_factory=list)
    headroom: str | None = None
    policy_version: str = ""
    policy_hash: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Policy:
    version: str
    hash: str
    source_document: str
    source_pages: str
    note: str
    rules: list[dict]
    limits: list[dict]


@lru_cache(maxsize=1)
def load_policy(path: str | Path = RULES_PATH) -> Policy:
    raw = Path(path).read_bytes()
    data = yaml.safe_load(raw.decode("utf-8"))
    return Policy(
        version=data["version"],
        hash=hashlib.sha256(raw).hexdigest()[:16],
        source_document=data.get("source_document", ""),
        source_pages=data.get("source_pages", ""),
        note=data.get("note", ""),
        rules=data["rules"],
        limits=data.get("limits", []),
    )


def _dec(v) -> Decimal | None:
    if v is None:
        return None
    try:
        return Decimal(str(v).replace(",", "").strip())
    except Exception:  # noqa: BLE001
        return None


def _fmt(v, unit: str | None) -> str:
    if v is None:
        return "-"
    if isinstance(v, Decimal):
        q = v.quantize(Decimal("0.01")) if v % 1 else v.quantize(Decimal(1))
        if unit == "INR_CRORE":
            return f"Rs {q:,} Cr"
        if unit == "PERCENT":
            return f"{q}%"
        if unit == "INR":
            return f"Rs {v.quantize(Decimal('0.01')):,}"
        if unit == "SHARES":
            return f"{v.quantize(Decimal(1)):,} shares"
        return f"{q:,}"
    return str(v)


#: Longest first, so BBB+ is never read as BBB. A trailing word boundary
#: cannot be used: in "BBB+/Stable" the character after the suffix is "/",
#: and \b would backtrack onto the unsuffixed grade.
_GRADE_RX = re.compile(
    r"\b(?:CRISIL|ICRA|CARE|IND|BWR|ACUITE)?\s*"
    r"(AAA|AA[+-]|AA|A[+-]|A|BBB[+-]|BBB|BB[+-]|BB|B[+-]|B|C|D)"
    r"(?![A-Z0-9])"
)


def _grade(text: str) -> str | None:
    """Pull a rating grade out of a line such as 'CRISIL BBB+/Stable'."""
    m = _GRADE_RX.search((text or "").upper())
    return m.group(1) if m else None


def _rank(grade: str | None) -> int | None:
    return RATING_SCALE.index(grade) if grade in RATING_SCALE else None


class PolicyEngine:
    def __init__(self, policy: Policy | None = None):
        self.policy = policy or load_policy()

    def _result(self, rule: dict, status: str, reason: str, *,
                actual=None, threshold=None, headroom=None,
                inputs: list[Value] | None = None) -> CheckResult:
        return CheckResult(
            rule_id=rule["id"], name=rule["name"], clause=rule["clause"],
            status=status, reason=reason,
            threshold=str(threshold) if threshold is not None else None,
            actual=actual, headroom=headroom,
            inputs=[i.to_dict() for i in (inputs or [])],
            policy_version=self.policy.version, policy_hash=self.policy.hash,
        )

    def evaluate_all(self, values: dict[str, Value]) -> list[CheckResult]:
        return [self.evaluate(rule, values) for rule in self.policy.rules]

    def evaluate(self, rule: dict, values: dict[str, Value]) -> CheckResult:
        kind = rule["kind"]
        handler = {
            "minimum": self._minimum,
            "maximum": self._maximum,
            "all_positive": self._all_positive,
            "rating": self._rating,
            "derived": self._derived,
        }.get(kind)
        if handler is None:
            return self._result(rule, BLOCKED, f"no handler for rule kind {kind!r}")
        return handler(rule, values)

    # ------------------------------------------------------------- handlers

    def _need(self, rule: dict, key: str, values: dict[str, Value]
              ) -> tuple[Value | None, CheckResult | None]:
        """Fetch an input, refusing when it is absent or unverified."""
        v = values.get(key)
        if v is None or v.value is None:
            return None, self._result(
                rule, MANUAL_REVIEW,
                f"{key.replace('_', ' ')} was not available to the prototype; "
                f"the check cannot be concluded without it")
        if not v.verified:
            return None, self._result(
                rule, BLOCKED,
                f"{key.replace('_', ' ')} did not clear verification, so no "
                f"conclusion may rest on it", inputs=[v])
        return v, None

    def _minimum(self, rule: dict, values: dict[str, Value]) -> CheckResult:
        v, bad = self._need(rule, rule["metric"], values)
        if bad:
            return bad
        actual, threshold = _dec(v.value), _dec(rule["threshold"])
        unit = rule.get("unit")
        head = actual - threshold
        return self._result(
            rule, PASS if actual >= threshold else FAIL,
            (f"{_fmt(actual, unit)} is at or above the floor of {_fmt(threshold, unit)}"
             if actual >= threshold else
             f"{_fmt(actual, unit)} is below the floor of {_fmt(threshold, unit)}"),
            actual=_fmt(actual, unit), threshold=_fmt(threshold, unit),
            headroom=_fmt(head, unit) if rule.get("report_headroom") else None,
            inputs=[v])

    def _maximum(self, rule: dict, values: dict[str, Value]) -> CheckResult:
        key = rule["metric"]
        v = values.get(key)
        if v is None or v.value is None:
            fallback = values.get(rule.get("fallback_metric", ""))
            if fallback is not None and fallback.value is not None:
                # A fallback figure plays one of two roles, and the rule must
                # say which. Where it is the ceiling, it is the most that may
                # be taken. Where it is only context -- an aggregate position
                # when the rule asks about one group -- reporting it as a
                # ceiling would state something false, so it is reported
                # beside the rule's own cap instead.
                role = rule.get("fallback_role", "ceiling")
                shown = _fmt(_dec(fallback.value), fallback.unit)
                tail = f" ({fallback.note})" if fallback.note else ""
                if role == "ceiling":
                    reason = (f"no {key.replace('_', ' ')} has been entered yet, "
                              f"so there is nothing to test; the maximum "
                              f"permissible is {shown}{tail}")
                else:
                    reason = (f"no {key.replace('_', ' ')} is available, so the "
                              f"cap of "
                              f"{_fmt(_dec(rule['threshold']), rule.get('unit'))} "
                              f"cannot be tested. For context only, {shown}{tail}")
                return self._result(
                    rule, MANUAL_REVIEW, reason,
                    threshold=f"{rule['threshold']} {rule.get('unit', '')}".strip(),
                    inputs=[fallback])
            return self._result(
                rule, MANUAL_REVIEW,
                f"{key.replace('_', ' ')} was not supplied to the prototype; "
                f"the check is held for manual review",
                threshold=f"{rule['threshold']} {rule.get('unit', '')}".strip())
        if not v.verified:
            return self._result(rule, BLOCKED,
                                f"{key} did not clear verification", inputs=[v])
        actual, threshold = _dec(v.value), _dec(rule["threshold"])
        unit = rule.get("unit")
        within = actual < threshold if rule.get("strict") else actual <= threshold
        word = "below" if rule.get("strict") else "at or below"
        return self._result(
            rule, PASS if within else FAIL,
            (f"{_fmt(actual, unit)} is {word} the cap of {_fmt(threshold, unit)}"
             if within else
             f"{_fmt(actual, unit)} exceeds the cap of {_fmt(threshold, unit)}"),
            actual=_fmt(actual, unit), threshold=_fmt(threshold, unit),
            headroom=_fmt(threshold - actual, unit), inputs=[v])

    def _all_positive(self, rule: dict, values: dict[str, Value]) -> CheckResult:
        used, missing, negative = [], [], []
        for key in rule["metrics"]:
            v = values.get(key)
            if v is None or v.value is None:
                missing.append(key)
                continue
            if not v.verified:
                return self._result(rule, BLOCKED,
                                    f"{key} did not clear verification", inputs=[v])
            used.append(v)
            if (_dec(v.value) or Decimal(0)) <= 0:
                negative.append(v)
        if missing:
            return self._result(
                rule, MANUAL_REVIEW,
                f"no verified figure for {', '.join(missing)}; the three-year "
                f"test cannot be completed", inputs=used)
        detail = ", ".join(f"{v.key.replace('pat_', '').upper()} "
                           f"{_fmt(_dec(v.value), v.unit)}" for v in used)
        if negative:
            return self._result(
                rule, FAIL,
                f"a loss in {', '.join(v.key for v in negative)}: {detail}",
                actual=detail, threshold="profit in each year", inputs=used)

        watch = values.get(rule.get("watch_metric", ""))
        if watch is not None and watch.value is not None and (_dec(watch.value) or 0) <= 0:
            return self._result(
                rule, PASS,
                f"{detail}. The three preceding years are profitable. Note that "
                f"{watch.key} shows {_fmt(_dec(watch.value), watch.unit)}; it falls "
                f"outside this rule but is raised as an exception",
                actual=detail, threshold="profit in each year", inputs=used + [watch])
        return self._result(rule, PASS, detail, actual=detail,
                            threshold="profit in each year", inputs=used)

    def _rating(self, rule: dict, values: dict[str, Value]) -> CheckResult:
        v, bad = self._need(rule, "credit_rating", values)
        if bad:
            return bad
        text = str(v.value)
        grade, floor = _grade(text), rule["threshold"]
        g_rank, f_rank = _rank(grade), _rank(floor)
        if g_rank is None:
            return self._result(
                rule, MANUAL_REVIEW,
                f"no rating grade could be read from {text!r}",
                threshold=floor, inputs=[v])
        if g_rank > f_rank:
            return self._result(
                rule, FAIL, f"{grade} is below the floor of {floor}",
                actual=text, threshold=floor, inputs=[v])
        stable = "stable" in text.lower()
        if not stable:
            return self._result(
                rule, CONDITIONAL,
                f"{grade} meets the floor of {floor}, but a stable outlook is "
                f"not stated in {text!r}", actual=text, threshold=f"{floor} stable",
                inputs=[v])
        return self._result(
            rule, CONDITIONAL,
            f"{grade} with a stable outlook meets the floor of {floor}. Confirm "
            f"the rating attaches to the instrument being subscribed rather than "
            f"to the issuer's bank facilities",
            actual=text, threshold=f"{floor} stable", inputs=[v])

    def _derived(self, rule: dict, values: dict[str, Value]) -> CheckResult:
        v = values.get(rule["metric"])
        if v is None or v.value is None:
            return self._result(rule, MANUAL_REVIEW,
                                "the trigger price has not been computed")
        return self._result(
            rule, CONDITIONAL,
            f"trigger at {_fmt(_dec(v.value), v.unit)}, {rule['pct']}% below the "
            f"price used. Monitored against the actual acquisition price once "
            f"allotment is published",
            actual=_fmt(_dec(v.value), v.unit),
            threshold=f"{rule['pct']}% below acquisition price", inputs=[v])
