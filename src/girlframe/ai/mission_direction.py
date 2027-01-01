"""Private editorial advice. No dispatch, time, rules or campaign writes."""

import re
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


class Pattern(Contract):
    """Coarse editorial metadata only. No source dialogue or proposed outcomes."""

    structure: Job
    motifs: tuple[str, ...]
    intensity: Intensity


def pattern(job: MissionIdea) -> Pattern:
    prose = " ".join((job.opposition, job.hard_choice, job.foundation_priority)).casefold()
    motifs = {
        "sentinel": r"sentinel",
        "rebel": r"rebel",
        "gorgon": r"gorgon",
        "harpy": r"harp(?:y|ies)",
        "evacuation": r"evacuat|rescue|safe passage|escape",
        "obedience": r"disobey|orders?|command|insubordinat",
        "secrecy": r"secre|expos|reveal|identit|anonym",
        "scarcity": r"last |scarce|only |power|ration",
        "trust": r"betray|trust|truce|ceasefire|negotiat",
    }
    return Pattern(
        structure=job.structure,
        motifs=tuple(tag for tag, expression in motifs.items() if re.search(expression, prose)),
        intensity=job.intensity,
    )


class EditorialMemory(Contract):
    recent_proposals: tuple[Pattern, ...] = ()
    suggestions_by_pilot: dict[str, int]
    consider_first: tuple[str, ...]


def editorial_memory(
    hooks: tuple[HookContext, ...],
    history: list[list[str]],
    patterns: list[Pattern],
) -> EditorialMemory:
    # Derive names exclusively from still-approved sources. Only pilot Bonds have two pilots.
    cast = {
        h.hook.source: h.cast if h.hook.source.startswith("bond-") else h.cast[:1] for h in hooks
    }
    counts = dict.fromkeys((pilot for names in cast.values() for pilot in names), 0)
    for refs in history[:4]:
        for pilot in {p for ref in refs for p in cast.get(ref, ())}:
            counts[pilot] += 1
    return EditorialMemory(
        recent_proposals=tuple(patterns[:3]),
        suggestions_by_pilot=counts,
        consider_first=tuple(p for p in counts if counts[p] == min(counts.values())),
    )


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
    "Make the possible arcs distinct in pressure and opposition. Give each willing pilot "
    "a different way to change what happens, including a noncombat solution. "
    "With no sources leave hooks empty. Never disclose source text or secrets in the offer."
)
REVISION = (
    PEAK + " When evidence changes a mission prospect, include one private arc_revision citing "
    "one eligible front with current evidence IDs covering the trigger and that Front. "
    "For arc_revision.front and each moves[].front copy the full fronts[].front.id "
    "from the corresponding enum. Never use the key, title or evidence ID. "
    "Before proposing another job, identify who can act on the last decision and "
    "whose response is still owed. If the original stakes are unresolved, let that "
    "decision breathe. A recommendation alone cannot enact an order. "
    "Use editorial_memory.recent_proposals to distinguish a continuation from a new "
    "job. Rechecking the same obstacle or completing the same assignment belongs in "
    "the current scene. For a stalled plan, look for an evidenced alternative the "
    "Cadre can choose now or a decision an established actor can make under pressure. "
    "Offer a linked job only if the objective or the price of acting has changed. "
    "For the quiet beat draw on a witnessed choice between people and leave its answer open. "
    "Give a returning NPC a pursuit independent of the Cadre when supported. "
    "Choose structure by the actual objective. Peacekeeping targets political opposition. "
    "A Rebel contact alone is insufficient. Let the Pilot choose a downtime partner or rest. "
    "Use a different activity or relationship when the last quiet scene already covered one. "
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
    "Never infer feelings, modify Bonds or grant mechanical benefits. "
    "When a live Front has unresolved pressure, originate a plausible complication even "
    "without a supplied next crisis. In reasoning name the evidence and the warning sign "
    "that would test your idea. Put that unconfirmed trigger in next_job.only_if. "
    "Do not insert it into facts or moves. If nothing remains, stop. "
    "Editorial memory lists reviewed suggestions, newest first, never played outcomes. "
    "Compare both structure and motifs. Prefer a different pressure, opponent or decision "
    "over reskinning the same rescue. Explain a repeat when the evidence calls for it. "
    "Consider an eligible underused pilot first for a choice or earned opportunity, even "
    "through a different Bond. A shared Bond counts for both. Respect spotlight limits. "
    "Explain a repeated focus or a skipped hook briefly. Scale pressure to what remains "
    "at risk and let a decisive success bypass the suggested climax."
)
