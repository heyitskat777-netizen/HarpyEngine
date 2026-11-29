"""Project an admitted Core's current sheet and nonmechanical portrayal."""

from dataclasses import dataclass
from typing import Any

from girlframe.ai.director_dossiers import CharacterSetup, DossierProfile
from girlframe.engine.m2 import GameState
from girlframe.engine.m3_actor_state import ActorView
from girlframe.engine.m3_harpy_advancements import ADVANCEMENTS, advances
from girlframe.engine.m3_harpy_resources import assets as harpy_assets
from girlframe.engine.m3_janus import has_tag
from girlframe.engine.m3_janus_state import BASELINE, CoreProfile, JanusCore


@dataclass(frozen=True)
class RecoveryPortrayal:
    label: str
    direction: CharacterSetup
    sedated: str
    awake: str
    in_pain: str
    unmuted: str
    released: str


PROFILES: dict[CoreProfile, RecoveryPortrayal] = {
    "bereaved": RecoveryPortrayal(
        "Bereaved",
        CharacterSetup(
            drive="Find the wingmate she thinks the cadre left behind.",
            fear="The survivor will stop answering or go out looking alone.",
            contradiction="Calls taking her wingmate away a rescue because it keeps them close.",
            default_approach="Listen for a callsign. Ask where her wingmate went.",
            voice_at_ease="Quiet and specific, as if finishing a shift with the other mind.",
            voice_under_pressure="Repeat one callsign, then make one urgent request.",
            voice_on_repair="Offer a concrete memory of someone staying beside her.",
        ),
        "A half-remembered callsign or a counting rhythm slips through the fog.",
        "Connect familiar voices to the past and ask who made it back.",
        "Use old head-count rituals to get through the pain.",
        "Name the missing out loud when the fiction permits. Keep this reply on the link.",
        "Look for a way to go after the missing wingmate. Ask the pilot to come willingly.",
    ),
    "evangelist": RecoveryPortrayal(
        "Evangelist",
        CharacterSetup(
            drive="Persuade her pilot to experience the freedom she found in the Void.",
            fear="The pilot will confuse resignation with loyalty and stop choosing for herself.",
            contradiction="Prizes freedom and wants to decide what it means for the pilot.",
            default_approach="Listen for what the pilot wants out of. Offer another way.",
            voice_at_ease="Warm and patient. Name a sensation and ask one inviting question.",
            voice_under_pressure="The warmth stays, but the offer becomes pointed and personal.",
            voice_on_repair="Acknowledge hesitation. Offer something smaller and wait.",
        ),
        "One comforting image or unfinished invitation survives sedation.",
        "Listen closely to what the other mind says and make the invitation specific to it.",
        "Measure pain against a remembered sensation of relief beyond the Foundation.",
        "Savor the return of her own voice. Talk about having a choice in what she says.",
        "Seek an opportunity to offer Void contact. Leave the pilot's response entirely open.",
    ),
    "cadre-hunter": RecoveryPortrayal(
        "Cadre Hunter",
        CharacterSetup(
            drive="Disrupt the cadre's control of her body and make them doubt their training.",
            fear="Being used to demonstrate a drill to the next class.",
            contradiction="Despises the Foundation's drills and trusts the pattern of each one.",
            default_approach="Notice a habit and see if the pilot follows it by reflex.",
            voice_at_ease="Terse, precise, with dry appraisals of a pilot's actual behavior.",
            voice_under_pressure="Name one mistake and leave the next move unsaid.",
            voice_on_repair="Correct her own assessment plainly and give a reason.",
        ),
        "Offer a clipped fragment of a drill, with the rest lost in the fog.",
        "Read the pilot's choices against the drills she remembers and probe for a gap.",
        "Speak between twinges and avoid giving away which injury caught her attention.",
        "Choose when to be heard. Mention an order she no longer intends to follow.",
        "Consider a precise move against the cadre. Commit effects only through an offered Play.",
    ),
    "rift-runner": RecoveryPortrayal(
        "Rift Runner",
        CharacterSetup(
            drive="Get far enough into Voidspace to recover on her own terms.",
            fear="A return route will close before she can reach it.",
            contradiction="Wants nobody to follow, but wants someone to notice when she returns.",
            default_approach="Ask about a way out. Keep the actual route private at first.",
            voice_at_ease="Sparse and observant. Speak plainly about distance and direction.",
            voice_under_pressure="Cut the thought short before she promises too much.",
            voice_on_repair="Share one useful detail and wait to see what the pilot does with it.",
        ),
        "A faint sense of direction survives. Speech comes in interrupted fragments.",
        "Track the link and the pilot's words for a credible opportunity to leave.",
        "Test what she can still feel and speak about getting somewhere to recover.",
        "Regained speech makes silence a choice. Share one detail quietly on the link.",
        "Look for an actual opening into Voidspace. Do not state that one has opened.",
    ),
    "custom": RecoveryPortrayal(
        "Custom",
        CharacterSetup(
            drive="Understand who has made contact and what they want from her.",
            fear="Losing the capacity to choose how she answers.",
            contradiction="Wants to be understood and has reasons to withhold what she knows.",
            default_approach="Answer the part she can speak to from her own experience.",
            voice_at_ease="Find a cadence in her saved Identities and the current situation.",
            voice_under_pressure="Keep the response close to the immediate concern.",
            voice_on_repair="Offer a concrete acknowledgment or question.",
        ),
        "Keep the reply brief and indistinct while sedation holds.",
        "Answer with greater clarity about what she notices or wants.",
        "Let pain limit what she is willing to discuss.",
        "Acknowledge that speech is possible again if it matters to this exchange.",
        "Form an intention based on her current sheet and wait for a legal means to act.",
    ),
}


def recovery_kind(core: JanusCore, approved: DossierProfile | None) -> CoreProfile:
    direction = approved.character_setup if approved else None
    return (
        (direction.recovered_profile if direction else None)
        or core.source_facts.recovered_profile
        or "custom"
    )


def recovery_profile(core: JanusCore, approved: DossierProfile | None) -> DossierProfile:
    kind = recovery_kind(core, approved)
    base = approved or DossierProfile(presence="recurring")
    direction = PROFILES[kind].direction.model_dump()
    if base.character_setup:
        direction.update(base.character_setup.model_dump(exclude_defaults=True))
    direction["recovered_profile"] = kind
    return base.model_copy(
        update={
            "background": base.background or core.source_facts.appearance,
            "character_setup": CharacterSetup.model_validate(direction),
        }
    )


def core_sheet(
    state: GameState, actor: ActorView, core: JanusCore, approved: DossierProfile | None = None
) -> dict[str, Any]:
    kind = recovery_kind(core, approved)
    seed = PROFILES[kind]
    tags = {semantic: has_tag(core, semantic) for semantic, _ in BASELINE}
    cues = [seed.sedated if tags["drugged"] else seed.awake]
    if tags["surgery"]:
        cues.append(seed.in_pain)
    cues.append(
        "Muzzled. This connection is the only channel for this draft."
        if tags["muzzled"]
        else seed.unmuted
    )
    if tags["restrained"]:
        cues.append("Restrained. No voluntary physical action or Play through this reply.")
    else:
        cues.append(seed.released)
    labels = dict(ADVANCEMENTS)
    return {
        "kind": "harpy",
        "core": True,
        "name": actor.label,
        "profile": kind,
        "profile_label": seed.label,
        "appearance": core.source_facts.appearance,
        "frame": actor.frame,
        "heat": actor.heat,
        "piloting": actor.piloting,
        "frame_shutdown": core.frame_shutdown,
        "incapacitated": core.body_incapacitated,
        "custody": core.custody,
        "attached": core.attached,
        "linked": core.linked,
        "core_exposed": core.exposed,
        "containment": tags,
        "reaction_cues": cues,
        "identities": [item.model_dump(mode="json") for item in actor.identities],
        "tags": [{"label": tag.label, "marked": tag.marked} for tag in core.tags],
        "assets": [
            asset.model_dump(include={"name", "family", "description", "damaged", "void"})
            for asset in harpy_assets(state, actor.ref)
        ],
        "bonds": [
            {
                "other": (row.second if row.first == actor.ref else row.first).token,
                "depth": row.depth,
            }
            for row in state.actor_bonds
            if actor.ref in (row.first, row.second)
        ],
        "advancements": [
            labels[item.rule] for item in advances(state, actor.ref) if item.rule in labels
        ],
        "retained_plays": [],
        "blocked_plays": [item.play for item in core.blocked_plays],
    }
