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
