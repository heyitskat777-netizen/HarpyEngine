"""Shared, conservative name matching. A match grants no permission to speak."""

import re

ADDRESS = re.compile(r"^(@?)([^,:\n]{1,60})[,:]")


def resolve_address(
    text: str, people: list[tuple[str, str]], *, explicit: bool = False
) -> str | None:
    """A known addressee, an unsafe explicit address, or an undirected line."""
    text = text.lstrip()
    match = ADDRESS.match(text)
    written = match[2].strip().casefold() if match else ""
    matches = {identity for label, identity in people if label and label.casefold() == written}
    if match:
        parts = re.split(r"\s+(?:and|or|&|/)\s+", written)
        names = {label.casefold() for label, _ in people if label}
        if ((matches or text.startswith("@")) and text[match.end() :].lstrip().startswith("@")) or (
            len(parts) > 1 and all(part.lstrip("@") in names for part in parts)
        ):
            return ""
    if not matches and (not explicit or text.startswith("@")):
        # Also recognize a leading @name followed by a space. Do not redirect a
        # partial match to one of two possible listeners.
        for label, identity in people:
            if label and (prefix := re.match(r"^@?" + re.escape(label) + r"(?:\s+|$)", text, re.I)):
                if re.match(r"^(?:@|(?:and|or|&|/)\s)", text[prefix.end() :], re.I):
                    return ""
                matches.add(identity)
    # A name at the end of a question beats conversational inference. Hold
    # conflicting addresses instead of letting either role take someone else's turn.
    tail = re.search(r",\s*@?([^,:\n?]{1,60})\s*\?\s*$", text)
    if tail and not explicit and (matches or not text.startswith("@")):
        name = tail[1].strip().casefold()
        matches.update(identity for label, identity in people if label and label.casefold() == name)
    if len(matches) == 1:
        return next(iter(matches))
    return "" if matches or text.startswith("@") else None


# A named request can sit between two unrelated statements. Do not treat a
# mention anywhere in the post as an address, or an attributed quote as a cue.
_SENTENCE = re.compile(r"(?<=[.!?])[^\S\r\n]+|[;\r\n]")
_FOLLOW_UP = re.compile(
    r"^(?:(?:will|would|can|could|do|did|are|have) you\b|"
    r"is there (?:anything|something) you\b)",
    re.I,
)
_QUOTE = re.compile(r'“([^”]*)”|"([^"]*)"')
_ATTRIBUTION = re.compile(
    r"\s*,?\s*(?:(?:[\w’-]+\s+){1,3}(?:said|asked|asks|says)|(?:said|asked)\s+\w+)\b", re.I
)
_LOOK = re.compile(
    r"(?:^|[.!?\n])\s*I (?:[^.!?\n]{1,160}, then )?(?:look at|turn to|face)"
    r"\s+([^,.:;!?\n]{1,60})[.:]\s*$",
    re.I,
)


def question_targets(text: str, people: list[tuple[str, str]]) -> tuple[str, ...] | None:
    """Distinct named listeners in question order. None requires clarification.

    Pass the current visible cast including the author. This only nominates
    listeners. The caller still checks hearing, role, consent and eligibility.
    """
    if "?" not in text:
        return ()
    if resolve_address(text, people, explicit=True) == "":
        return None
    targets: dict[str, None] = {}

    def collect(part: str, facing: str | None = None) -> bool:
        previous: str | None = None
        for clause in _SENTENCE.split(part.strip()):
            clause = clause.strip()
            if not clause.endswith("?"):
                facing = None
                # Carry a vocative over one adjacent sentence only, never a
                # paragraph, quoted speaker, attribution or passing mention.
                previous = (
                    resolve_address(clause, people, explicit=True)
                    if clause.endswith((".", "!"))
                    and not re.search(r"\b(?:said|asked|says|asks|wrote|reads?)\b", clause, re.I)
                    else None
                )
                if previous:
                    # Two names separated by commas do not identify one listener.
                    start = ADDRESS.match(clause)
                    if (
                        start
                        and resolve_address(clause[start.end() :].strip(), people, explicit=True)
                        is not None
                    ):
                        previous = ""
                continue
            who = resolve_address(clause, people, explicit=True)
            if who is None and re.match(
                r"^.{1,60}\s+(?:will|would|can|could|do|did|are|have) you\b", clause, re.I
            ):
                who = resolve_address(clause, people)
            # A bare name followed by a verb can be third person. Match a
            # question-tail vocative without accepting a bare opening mention.
            tail = re.search(r",\s*(@?[^,:?]{1,60})\?$", clause)
            if tail:
                named = resolve_address(tail[1].strip() + ",", people, explicit=True)
                if named is not None:
                    if who is not None and named != who:
                        return False
                    who = named
            if who is None and _FOLLOW_UP.match(clause):
                who = previous if previous is not None else facing
            previous = None
            facing = None
            if who == "":
                return False
            if who:
                targets[who] = None
        return True

    start = 0
    for quote in _QUOTE.finditer(text):
        before = text[start : quote.start()]
        if not collect(before):
            return None
        line = quote[1] or quote[2] or ""
        facing = _LOOK.search(before)
        # Only standalone speech or the speaker's own turn to a named listener.
        if (
            not before.strip() or before.rstrip().endswith((".", "!", "?")) or facing
        ) and not _ATTRIBUTION.match(text, quote.end()):
            listener = (
                resolve_address(facing[1].strip() + ",", people, explicit=True) if facing else None
            )
            if not collect(line, listener):
                return None
        start = quote.end()
    return tuple(targets) if collect(text[start:]) else None


def personal_follow_up(text: str) -> bool:
    """Conservative fallback for a selected, unquoted second-person question."""
    if text.count("?") != 1 or any(mark in text for mark in ('"', "“", "”", "@")):
        return False
    question = _SENTENCE.split(text.strip())[-1].strip()
    # A vocative, quotation or collective appeal is never an implicit one-to-one link.
    return (
        question.endswith("?")
        and re.search(r"\b(?:you|your|yours|yourself)\b", question, re.I) is not None
        and not re.search(
            r"\b(?:everyone|everybody|anyone|anybody|yourselves|(?:all|both|any|each) of you|"
            r"you (?:all|both|two|three|four|and|guys|folks|pilots)|said|asked|asks|says)\b",
            question,
            re.I,
        )
        and not re.match(r"^[^,?:]{1,60}[,:]", question)
    )


def turn_address(text: str, people: list[tuple[str, str]]) -> str | None:
    """Incoming single-listener floor. Never silently choose between separate asks."""
    targets = question_targets(text, people)
    if targets is None or len(targets) > 1:
        return ""
    if targets:
        return targets[0]
    return resolve_address(text, people)
