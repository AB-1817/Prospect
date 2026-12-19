"""A reason has to say something.

Whitespace, punctuation and one-word fillers are refused. This cannot tell a
good reason from a poor one, and does not claim to; it stops an empty one
from standing in the audit trail as if a person had explained themselves.
"""

from __future__ import annotations

import re

MIN_LETTERS = 10
MIN_WORDS = 3
_FILLER = {"na", "none", "ok", "okay", "fine", "test", "testing", "asdf", "yes",
           "no", "done", "approved", "good", "checked", "tbd", "todo", "reason"}


def require(text: str | None, what: str = "a rationale") -> str:
    """The text, trimmed. Raises ValueError when it explains nothing."""
    cleaned = " ".join((text or "").split())
    words = re.findall(r"[^\W\d_]+", cleaned)
    distinct = {w.lower() for w in words}
    if (sum(len(w) for w in words) < MIN_LETTERS or len(distinct) < MIN_WORDS
            or distinct <= _FILLER or len(set("".join(words).lower())) < 5):
        raise ValueError(
            f"{what} must say what was checked and why, in at least "
            f"{MIN_WORDS} different words. Blank or filler text is not recorded.")
    return cleaned
