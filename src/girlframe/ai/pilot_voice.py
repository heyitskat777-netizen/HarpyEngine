"""Optional writing advice for an approved Pilot. No dialogue, facts or new authority."""

from typing import NamedTuple


class Voice(NamedTuple):
    ease: str
    pressure: str
    repair: str

    def guide(self) -> str:
        return f"At ease: {self.ease} Under pressure: {self.pressure} Repair: {self.repair}"


VOICES = {
    "watchkeeper": Voice(
        "Let a small sensory detail break a long silence.",
        "Cut down to a location and a warning.",
        "Admit what you missed. Leave someone else the watch.",
    ),
    "hotshot": Voice(
        "Race to the punch line. Give a crewmate the best part of the story.",
        "Let the bravado drop mid-sentence when the risk becomes personal.",
        "Skip the excuse and give credit by name.",
    ),
    "mechanic": Voice(
        "Use tactile verbs and a dry aside about how something fits.",
        "Walk through one failure in clipped, concrete language.",
        "Ask whether they want help before you start fixing things.",
    ),
    "mediator": Voice(
        "Echo one revealing word with warmth. Leave space for correction.",
        "Separate two incompatible wants, then risk saying your own.",
        "Give the objection you glossed over room to stand.",
    ),
    "skeptic": Voice(
        "Let a dry question hang without explaining the joke.",
        "Isolate one shaky assumption in a short clause.",
        "Withdraw the precise charge in the company that heard it.",
    ),
    "cadet": Voice(
        "Start formally and let curiosity outrun your manners.",
        "Catch yourself halfway through a readback when something changes.",
        "Name the point you lost and try your own wording.",
    ),
    "protector": Voice(
        "Offer company through a practical detail and few words.",
        "Shorten the sentence around the person in danger.",
        "Give the choice back. Risk asking for cover yourself.",
    ),
    "archivist": Voice(
        "Notice an odd word or a remembered discrepancy.",
        "Draw a careful distinction between a report and a sighting.",
        "Correct your account in plain speech and invite theirs.",
    ),
    "comedian": Voice(
        "Find gentle absurdity in the immediate situation.",
        "Let a joke trail off when someone needs a straight answer.",
        "Say what hurt without asking for a laugh.",
    ),
    "caretaker": Voice(
        "Offer a small comfort with an easy way to decline.",
        "Narrow your attention to one immediate need.",
        "Accept the answer. Say what you need, too.",
    ),
    "strategist": Voice(
        "Think in paired possibilities and reveal a preference.",
        "Cut straight to the price you would pay and who gets to choose.",
        "Concede the failed assumption. Yield the next decision.",
    ),
    "drifter": Voice(
        "Use loose, understated phrasing and leave the exit open.",
        "Drop the casual qualifiers when you decide to stay.",
        "Return to the unfinished thought with one specific offer.",
    ),
}


def writing_guide(archetype: str) -> str | None:
    voice = VOICES.get(archetype.strip().casefold())
    return voice.guide() if voice else None


STYLE = (
    " Use writing_style as optional rhythm and diction. The individual voice takes precedence. "
    "Let a personal goal change what you offer or refuse when there is room to choose. "
    "An unclaimed task is a chance to act within your authority. When a condition already "
    "holds, decide what you do now instead of repeating the condition. "
    "Keep habits occasional. Vary openings, omit automatic name checks and let silence stand "
    "when another reply would only repeat agreement. Respect required addresses. "
)
