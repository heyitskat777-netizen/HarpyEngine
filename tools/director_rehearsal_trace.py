"""Offline comparison and anonymization for synthetic Director decisions."""

import re
from dataclasses import dataclass, field
from typing import Literal


@dataclass(frozen=True)
class DecisionTrace:
    evidence: tuple[str, ...]
    cited: tuple[str, ...]
    proposed: dict[str, str]
    proposal: str
    review: str | None = None
    receipt: str | None = None
    reopened: str | None = None
    # These are observed choices, never inferred from dialogue or an approval.
    actual: dict[str, str] = field(default_factory=dict)
    evidence_lane: Literal["scripted", "independent"] = "scripted"

    def __post_init__(self) -> None:
        if not set(self.cited) <= set(self.evidence):
            raise ValueError("A decision cited evidence outside its actor packet.")
        if self.receipt and not self.review:
            raise ValueError("Record review before calling an action committed.")
        if self.reopened is not None and self.reopened != self.receipt:
            raise ValueError("Reopen must recover the original receipt.")
        if self.actual and not self.receipt:
            raise ValueError("Do not score a draft or approval as a committed choice.")


def compare_choices(left: DecisionTrace, right: DecisionTrace) -> dict[str, str]:
    """Score separate behavior axes without treating different wording as an outcome."""
    return {
        axis: (
            "unproven"
            if axis not in left.actual or axis not in right.actual
            else "same"
            if left.actual[axis] == right.actual[axis]
            else "changed"
        )
        for axis in sorted(left.actual.keys() | right.actual.keys())
    }


def blind_excerpt(
    transcript: str, names: tuple[str, ...], catchphrases: tuple[str, ...] = ()
) -> str:
    """Remove recognizable wording without replacing commitments or actions."""
    result = transcript
    for phrase in sorted((x for x in catchphrases if x.strip()), key=len, reverse=True):
        result = re.sub(re.escape(phrase), "", result, flags=re.IGNORECASE)
    aliases = {name.casefold(): f"Cast {index}" for index, name in enumerate(names, 1) if name}
    if aliases:
        pattern = "|".join(re.escape(name) for name in sorted(aliases, key=len, reverse=True))
        result = re.sub(
            r"\b(?:" + pattern + r")\b",
            lambda match: aliases[match[0].casefold()],
            result,
            flags=re.IGNORECASE,
        )
    return result
