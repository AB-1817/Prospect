"""Latency, reported as a distribution rather than as an average.

An average hides the request that took four seconds, and the slow request is
the one a person notices. p50 and p95 are reported for the whole request and
for each stage, so a regression can be attributed rather than guessed at.

Time to first token is **not** reported as measured. This build does not
stream: the reader is called once and returns a whole string, so there is no
first token to time. A TTFT figure would have to be invented, and an invented
latency is the kind of claim that loses a hackathon on inspection.
"""

from __future__ import annotations

from dataclasses import dataclass, field


def percentile(values: list[float], share: float) -> float | None:
    """Nearest-rank percentile: the smallest value at or above `share` of the
    sorted sample. No interpolation, so the number printed is a number that
    actually occurred."""
    if not values:
        return None
    ordered = sorted(values)
    if share <= 0:
        return ordered[0]
    rank = max(1, min(len(ordered), int(-(-len(ordered) * share // 1))))
    return ordered[rank - 1]


def distribution(values: list[float]) -> dict:
    if not values:
        return {"samples": 0}
    return {
        "samples": len(values),
        "min_ms": round(min(values), 2),
        "p50_ms": round(percentile(values, 0.50), 2),
        "p95_ms": round(percentile(values, 0.95), 2),
        "p99_ms": round(percentile(values, 0.99), 2),
        "max_ms": round(max(values), 2),
        "mean_ms": round(sum(values) / len(values), 2),
    }


@dataclass
class PerformanceLog:
    total: list[float] = field(default_factory=list)
    stages: dict[str, list[float]] = field(default_factory=dict)
    index_build_seconds: float | None = None
    index_chunks: int = 0
    corpus_pages: int = 0

    def record(self, total_ms: float, stage_ms: dict) -> None:
        self.total.append(total_ms)
        for stage, value in (stage_ms or {}).items():
            self.stages.setdefault(stage, []).append(float(value))

    def to_dict(self) -> dict:
        return {
            "query": distribution(self.total),
            "stages": {stage: distribution(values)
                       for stage, values in sorted(self.stages.items())},
            "index": {
                "build_seconds": (None if self.index_build_seconds is None
                                  else round(self.index_build_seconds, 2)),
                "chunks": self.index_chunks,
                "corpus_pages": self.corpus_pages,
                "seconds_per_100_pages": (
                    None if not (self.index_build_seconds and self.corpus_pages)
                    else round(self.index_build_seconds / self.corpus_pages * 100, 2)),
            },
            "time_to_first_token_ms": None,
            "time_to_first_token_note": (
                "not measured: this build does not stream, so there is no "
                "first token. The reader returns a whole answer, and the "
                "generation stage timing is what exists."),
        }
