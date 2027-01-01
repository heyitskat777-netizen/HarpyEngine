"""Private editorial advice. No dispatch, time, rules or campaign writes."""

from typing import Annotated, Literal

from pydantic import Field, StringConstraints, model_validator

from girlframe.ai.contracts import Contract
from girlframe.engine.m3_strain_state import Track

Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
Job = Literal[
    "Elimination", "Defence", "Rescue", "Repossession", "Peacekeeping", "Publicity", "Infiltration"
]
Intensity = Annotated[int, Field(ge=1, le=10)]


class CharacterHook(Contract):
    """A sourced opportunity for private review. Never an event or a rule."""

    source: str = Field(pattern=r"^(story|bond|npc|handler)-[1-9][0-9]*$")
    intro: str = Field(pattern=r"^line-[1-9][0-9]*$")
    kind: Literal[
        "attachment",
        "history",
        "obligation",
        "identity",
        "expertise",
        "ambition",
        "relationship",
        "unfinished_business",
    ]
    trigger: Note
    opportunity: Note
    payoff: Note
    boundary: Note


class HookContext(Contract):
    hook: CharacterHook
    cast: tuple[str, ...]
    source_text: str = Field(max_length=5000)
    last_suggested: bool


class MissionIdea(Contract):
    structure: Job
    intensity: Intensity
    foundation_priority: Note
    opposition: Note
    hard_choice: Note
    reward: Note


class Rhythm(Contract):
    """Only a suggested contour. A consequential choice can end a thread early."""

    next_mission: Intensity
    quiet_beat: Intensity
    high_strain: tuple[Track, ...] | None
    off_duty: bool

    @classmethod
    def suggest(cls, completed: int, high: tuple[Track, ...] | None, quiet: bool) -> "Rhythm":
        stage = completed % 3
        return cls(
            next_mission=(5, 7, 9)[stage],
            quiet_beat=(2, 3, 5)[stage] if completed else 3,
            high_strain=high,
            off_duty=quiet,
        )


class NextJob(MissionIdea):
    only_if: Note
    objective: Note
    way_out: Note
    completion: Note


class ArcRevision(Contract):
    """One optional GM-only reconsideration. No actor receives this object."""

    front: str = Field(min_length=1, max_length=100)
    evidence: tuple[str, ...] = Field(min_length=1, max_length=6)
    changed: Note
    preserve: Note
    drop: Note
    off_duty_question: Note
    quiet_intensity: Intensity
    next_job: NextJob | None
    hook_refs: tuple[str, ...] = Field(default=(), max_length=2, exclude_if=lambda x: not x)
    if_declined: Note

    @model_validator(mode="after")
    def distinct(self) -> "ArcRevision":
        if len(set(self.evidence)) != len(self.evidence):
            raise ValueError("Cite distinct evidence for an arc revision.")
        return self


# Book pp. 120–121, 140–150. These numbers are editorial preferences only.
FOUNDATION = (
    " Choose one GIRL FRAME structure: Elimination, Defence, Rescue, Repossession, "
    "Peacekeeping, Publicity or Infiltration. Give the Foundation a concrete reason to "
    "send these Girls now. Prefer an evidenced Gorgon, Harpy, Rebel or internal threat. "
    "Show whose safety, freedom or capability is at stake. Give fair warning, leave room "
    "for a clever third approach and preserve earned advantages. Never replace a removed "
    "obstacle simply to restore difficulty. Treat allegations as claims. Do not invent "
    "Strain rolls, orders, Bonds, rewards, punishments, deaths or off-screen outcomes."
)
PEAK = (
    FOUNDATION
    + " Peak GIRL FRAME editorial defaults out of five: Foundation cruelty 5, scarcity 4, "
    "Void horror 4, tactical difficulty 4, moral conflict 5, personal pressure 5, tempo 3, "
    "warmth 4, reward for mastery 5. Respect table limits and actual campaign settings. "
    "Intensity out of ten measures immediate pressure, not difficulty or odds. Aim for "
    "opening 5, Off-Duty 3, development 7, Off-Duty 5, climax 9, aftermath 2. Reserve 10 "
    "for a supported endgame. Bigger stakes can coexist with easier tactics. "
    "At 7, put two concrete interests in competition over a scarce opportunity. "
    "Show what each route secures and what may become unavailable before commitment. "
    "Let preparation or a clever plan save both. Keep possible solutions private. "
    "At Off-Duty 5, offer one specific, optional question about a choice between "
    "the Girls or its personal cost. Give them room to pass or simply share time. "
    "Do not require disclosure, assume feelings or force a new crisis."
)
OPENING = (
    PEAK + " Include direction for the one first mission. Keep its objective simple. Use arcs "
    "for conditional forks, an earned advantage, a route that could close and optional "
    "personal downtime. Let an early win end the arc. New premises are suggestions only. "
    "Never assume a campaign fact from a sheet label. Keep private guidance out of the offer. "
    "If character_sources exist, create up to one hook per distinct source, at most eight. "
    "Copy the source ref and a relevant intro line ref. Respect the desired spotlight. "
    "Use backstory or an accepted Bond to offer an approach, advantage or difficult choice. "
    "A Bond proves neither feelings nor consent. Do not repeatedly endanger contacts. "
    "For npc and handler sources, prefer a concrete reciprocal choice tied to the "
    "shared history or the pilot's stated perspective. Respect the other person's "
    "agency. Never assume presence, cooperation, access, or knowledge. "
    "With no sources leave hooks empty. Never disclose source text or secrets in the offer."
)
REVISION = (
    PEAK + " When evidence changes a mission prospect, include one private arc_revision citing "
    "one eligible front with current evidence IDs covering the trigger and that Front. "
    "For arc_revision.front and each moves[].front copy the full fronts[].front.id "
    "from the corresponding enum. Never use the key, title or evidence ID. "
    "For mixed results, separate the secured gain from the failed objective. "
    "Carry only evidenced costs forward, retire solved work and change the next "
    "decision accordingly. Leave uncertain outcomes open. "
    "Distinguish confirmed gains, lost routes and unresolved claims. Explain what to "
    "preserve and drop. Let prior success remove work. Offer an optional quiet question "
    "owned by the Girls. Give a conditional next_job only when warranted, otherwise null. "
    "Vary the structure when useful. With no change omit arc_revision. Rhythm is a loose "
    "fallback from completed missions. Follow actual developments over the count. "
    "High Strain is context only, never proof of an event. On Off-Duty leave the scene "
    "quiet, with no mission dispatch. A decline adds no fact or penalty. Keep all arc "
    "notes out of moves. Never turn a proposal into history. "
    "Use only relevant approved character_hooks. Cite their hook.source in hook_refs, "
    "one primary and optionally one supporting hook. Allow none. Prefer fresh spotlight, "
    "earned options and developments over repeating a question. last_suggested means "
    "proposed only. Follow current evidence and respect refusals and closed threads. "
    "For an NPC or Handler Bond, show how a confirmed interaction changes what each "
    "can ask, risk or offer. Carry promises and limits forward. Do not turn every "
    "relationship into leverage. Depth is live rules data, not a trust score. "
    "Hooks never count as Front evidence. Keep them out of moves and public objectives. "
    "Never infer feelings, modify Bonds or grant mechanical benefits."
)
