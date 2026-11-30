"""Original Handler persona and source-bound, human-authored starting choices."""

from typing import Literal, NamedTuple

from pydantic import Field, model_validator

from girlframe.engine.identity import Snowflake
from girlframe.engine.m3_actor_state import ActorRef, Model

Playbook = Literal[
    "Mistress", "Dogrunner", "Scientist", "Frantic", "Insurgent", "Trainer", "Advocate"
]
PLAYBOOKS: tuple[Playbook, ...] = (
    "Mistress",
    "Dogrunner",
    "Scientist",
    "Frantic",
    "Insurgent",
    "Trainer",
    "Advocate",
)
HandlerPersonality = Literal["dry", "warm", "methodical", "restless", "guarded", "plainspoken"]


class Personality(NamedTuple):
    label: str
    prompt: str
    affinities: tuple[Playbook, ...]


PERSONALITIES: dict[HandlerPersonality, Personality] = {
    "dry": Personality(
        "Dry",
        "Use one dry observation to expose a cost or contradiction. Get sharper when cornered.",
        ("Scientist", "Frantic"),
    ),
    "warm": Personality(
        "Warm",
        "Give specific warmth when loyalty or credit matters to you. Let the favor have a price.",
        ("Mistress", "Advocate"),
    ),
    "methodical": Personality(
        "Methodical",
        "Name the evidence you can defend. Under scrutiny, show which part of the record you need.",
        ("Scientist", "Trainer"),
    ),
    "restless": Personality(
        "Restless",
        "Move before a deadline lands on your desk. Ask for a concrete handoff and own your part.",
        ("Frantic", "Dogrunner"),
    ),
    "guarded": Personality(
        "Guarded",
        "Give away only what you will commit to. Save risky admissions for a permitted audience.",
        ("Insurgent", "Advocate"),
    ),
    "plainspoken": Personality(
        "Plainspoken",
        "Say what you need, why it costs you, and what you're willing to do for it.",
        ("Dogrunner", "Advocate"),
    ),
}


GearKind = Literal["stash", "bedroom", "title", "studio", "outfits", "weapon", "pet"]
GEAR = (
    ("stash", "Recreational stash"),
    ("bedroom", "Cushy bedroom"),
    ("title", "Hereditary title"),
    ("studio", "Film studio and propaganda crew"),
    ("outfits", "Custom outfits and toys"),
    ("weapon", "Custom weapon"),
    ("pet", "Pet"),
)


class BondHistory(NamedTuple):
    label: str
    text: str


BOND_HISTORIES: dict[Playbook, tuple[BondHistory, ...]] = {
    "Mistress": (
        BondHistory(
            "Private journal",
            "I keep a journal in a locked drawer of my desk. "
            "It is filled near cover-to-cover with notes on you.",
        ),
        BondHistory(
            "Personal recruitment",
            "I recruited you personally, and you didn’t even know I was a Handler "
            "until the contracts were already signed.",
        ),
        BondHistory("Previous pet", "You saw my last ‘pet’ die."),
    ),
    "Dogrunner": (
        BondHistory(
            "First-day treatment", "On your first day, I watched while the guards beat you."
        ),
        BondHistory(
            "Post-mission care",
            "After a mission, I took you out of your cockpit and cleaned you up myself.",
        ),
        BondHistory("Unequal treatment", "I’ve never hit you. You don’t know what spares you."),
    ),
    "Scientist": (
        BondHistory(
            "Regular lab upkeep",
            "You spend much of the night in my lab maintaining your body and link.",
        ),
        BondHistory(
            "Protection from the Director",
            "The Director wants you gone. I keep delaying because I need you for the work.",
        ),
        BondHistory(
            "Family relationship", "You’re my daughter. We haven’t seen each other in years."
        ),
    ),
    "Frantic": (
        BondHistory("Called for comfort", "I call you when I’m drunk or in tears."),
        BondHistory("Former team", "We were on the same team when I was still a pilot."),
        BondHistory(
            "Repeated second chances",
            "I’ve given you too many second chances. The Director is demanding an end to that.",
        ),
    ),
    "Insurgent": (
        BondHistory(
            "Civilian rebel concerns",
            "I requested you in part because you were flagged for rebel activity as a civilian.",
        ),
        BondHistory(
            "Unexplained nighttime outings", "I know you slip out of the bunks some nights."
        ),
        BondHistory("Known secret", "You know my secret. I still don’t know how you learned it."),
    ),
    "Trainer": (
        BondHistory(
            "Long control: Sit and Heel",
            "We’ve worked together the longest. You know my Sit and Heel Conditioning Phrases.",
        ),
        BondHistory(
            "Resistance: Hunt",
            "You’ve resisted my commands from the start. You have the Hunt Conditioning Phrase.",
        ),
        BondHistory(
            "Slow conditioning: Speak and Play Gentle",
            "I’ve conditioned you slowly. You have the Speak and Play Gentle Conditioning Phrases.",
        ),
    ),
    "Advocate": (
        BondHistory("Unwanted attention", "I keep looking at you whenever we’re in the same room."),
        BondHistory(
            "Personal recruitment request",
            "You were a poor fit on paper, and I requested you anyway.",
        ),
        BondHistory("Prior online friendship", "We were friends online before we met in person."),
    ),
}
HISTORY_LABELS: dict[str, tuple[str, ...]] = {
    book: tuple(history.label for history in histories)
    for book, histories in BOND_HISTORIES.items()
}
TRAINER_PHRASES = {0: ("sit", "heel"), 1: ("hunt",), 2: ("speak", "play_gentle")}
HANDLER_NOTE_FIELDS = (
    ("voice", "Personal voice"),
    ("priority", "What do you protect first?"),
    ("intervention", "When do you step in or wait?"),
    ("repair", "How do you repair trust after a mistake?"),
    ("concern", "Current concern"),
    ("advancement_focus", "Advancement ambition"),
    ("obligation", "An obligation outside the current mission"),
    ("promise", "Your view of a relationship or promise"),
    ("personal_habit", "A small habit you fall back on Off-Duty"),
    ("relationship_tension", "What feels awkward to ask of someone?"),
    ("off_duty_cue", "Off-Duty cue (a word or short phrase)"),
)


class HandlerNotes(Model):
    """The Handler's own roleplay prompts, separate from established facts."""

    personality: HandlerPersonality | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    voice: str = Field(default="", max_length=400, exclude_if=lambda value: not value)
    priority: str = Field(default="", max_length=400, exclude_if=lambda value: not value)
    intervention: str = Field(default="", max_length=400, exclude_if=lambda value: not value)
    repair: str = Field(default="", max_length=400, exclude_if=lambda value: not value)
    concern: str = Field(default="", max_length=400, exclude_if=lambda value: not value)
    advancement_focus: str = Field(default="", max_length=400, exclude_if=lambda value: not value)
    obligation: str = Field(default="", max_length=400, exclude_if=lambda value: not value)
    promise: str = Field(default="", max_length=400, exclude_if=lambda value: not value)
    personal_habit: str = Field(default="", max_length=400, exclude_if=lambda value: not value)
    relationship_tension: str = Field(
        default="", max_length=400, exclude_if=lambda value: not value
    )
    off_duty_cue: str = Field(default="", max_length=80, exclude_if=lambda value: not value)


class GearDetail(Model):
    kind: GearKind
    description: str = Field(default="", max_length=700)


class StartingBond(Model):
    pilot: ActorRef
    depth: Literal[1, 2] = 1
    rank: Literal["ace", "dog"]
    history: str = Field(min_length=1, max_length=1200)
    prompt: int | None = Field(default=None, ge=0, le=2)

    @model_validator(mode="after")
    def original_girl(self) -> "StartingBond":
        if self.pilot.kind != "pilot" or not self.history.strip():
            raise ValueError("Choose an actual original Girl and describe the shared history")
        return self


class NpcStarting(Model):
    npc: ActorRef
    controller: Snowflake
    history: str = Field(min_length=1, max_length=1200)

    @model_validator(mode="after")
    def actual_npc(self) -> "NpcStarting":
        if self.npc.kind != "npc" or not self.history.strip():
            raise ValueError("Choose an actual NPC and describe the proposed shared relationship")
        return self


def starting_bond_depths(playbook: Playbook | None) -> tuple[Literal[1, 2], ...]:
    if playbook == "Mistress":
        return (1, 2)
    if playbook == "Scientist":
        return (1,)
    return (1, 1)


class Draft(Model):
    playbook: Playbook | None = None
    name: str = Field(default="", max_length=120)
    appearance: str = Field(default="", max_length=1200)
    outfit: str = Field(default="", max_length=1200)
    background: str = Field(default="", max_length=1200)
    gear: tuple[GearDetail, ...] = Field(default=(), max_length=2)
    starting: tuple[StartingBond, ...] = Field(default=(), max_length=2)
    surveilled: tuple[str, ...] = Field(default=(), max_length=2)
    sympathizer: str | None = None
    npc_starting: tuple[NpcStarting, ...] = Field(default=(), max_length=3)
    notes: HandlerNotes | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def distinct_choices(self) -> "Draft":
        if len({x.kind for x in self.gear}) != len(self.gear):
            raise ValueError("Choose two different gear options")
        if len({x.pilot for x in self.starting}) != len(self.starting):
            raise ValueError("Choose different original Girls for the starting Bonds")
        if len({x.rank for x in self.starting}) != len(self.starting):
            raise ValueError("One Girl is the Ace and another is the Dog")
        if len(set(self.surveilled)) != len(self.surveilled):
            raise ValueError("Choose distinct NPCs within the Surveilled selection")
        if len({x.npc for x in self.npc_starting}) != len(self.npc_starting):
            raise ValueError("Describe each actual starting NPC relationship once")
        selected = set(self.surveilled) | ({self.sympathizer} if self.sympathizer else set())
        if any(x.npc.entity not in selected for x in self.npc_starting):
            raise ValueError("Propose starting relationships only for the selected NPC Bonds")
        for value in (
            self.name,
            self.appearance,
            self.outfit,
            self.background,
            *(x.description for x in self.gear),
        ):
            if value and not value.strip():
                raise ValueError("Use meaningful descriptions or leave incomplete fields empty")
        if self.playbook != "Insurgent" and (self.surveilled or self.sympathizer):
            raise ValueError("Starting surveillance choices belong to Insurgent")
        return self

    @property
    def missing(self) -> tuple[str, ...]:
        fields = [
            x
            for x in ("playbook", "name", "appearance", "outfit", "background")
            if not getattr(self, x)
        ]
        if len(self.gear) != 2:
            fields.append("two gear choices")
        fields.extend(dict(GEAR)[x.kind] + " description" for x in self.gear if not x.description)
        expected = starting_bond_depths(self.playbook)
        if len(self.starting) != len(expected):
            fields.append("starting Bond and rank selections")
        elif tuple(sorted(x.depth for x in self.starting)) != expected:
            fields.append(
                "one Personal and one Intense starting Bond"
                if 2 in expected
                else "Personal starting Bonds"
            )
        if self.playbook == "Insurgent" and (not self.surveilled or not self.sympathizer):
            fields.append("Insurgent starting NPC labels")
        return tuple(fields)


class SavedDraft(Model):
    persona_id: str = Field(min_length=1)
    appointment: str = Field(min_length=1)
    draft: Draft
    generation: str = "initial"
    source_work: str | None = None


class Agreement(Model):
    persona_id: str
    appointment: str
    handler: Snowflake
    name: str
    bond: StartingBond
    phrases: tuple[str, ...] = ()
    generation: str = "initial"


class NpcAgreement(Model):
    persona_id: str
    appointment: str
    handler: Snowflake
    name: str
    relationship: NpcStarting
    generation: str = "initial"


class Conditioning(Model):
    pilot: ActorRef
    phrases: tuple[str, ...]
    source_event: str


class BookChange(Model):
    id: str
    award: str
    event: str
    playbook: Playbook
    retained: str
    native_rule: str | None = Field(default=None, exclude_if=lambda value: value is None)
    retained_advancement: bool = Field(default=False, exclude_if=lambda value: not value)


class HandlerPersona(Model):
    id: str = Field(min_length=1)
    owner: Snowflake
    appointment: str = Field(min_length=1)
    draft: Draft
    source_event: str = Field(min_length=1)
    conditioning: tuple[Conditioning, ...] = ()
    sticky_dogs: tuple[ActorRef, ...] = ()
    book_change: BookChange | None = Field(default=None, exclude_if=lambda value: value is None)

    @property
    def playbook(self) -> Playbook | None:
        return self.book_change.playbook if self.book_change else self.draft.playbook
