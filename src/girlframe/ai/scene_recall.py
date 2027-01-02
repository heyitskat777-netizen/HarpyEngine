"""Select prompt material from one already-authorized view. No lookup or retained state."""

import json
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, Literal

from girlframe.ai.activity_batch import ActivityBatchPacket, ActivityPilotPacket
from girlframe.ai.director import KnowledgeReference
from girlframe.ai.director_dossiers import (
    DossierPacket,
    DossierPerspective,
    DossierPressure,
    DossierState,
)
from girlframe.ai.director_planning import DirectorPlanningPacket
from girlframe.ai.mission_direction import HookContext
from girlframe.engine.m3_actor_state import ActorRef
from girlframe.scenes.opening import SceneOpening

# Exact words only. Never let a selected memory activate another by its prose.
_COMMON = frozenset(
    """
    about after again all already also and another any are ask asked back because been before
    both but can check claim come could did does doing else enough established for from get give
    going got had handler has have her here him his how into just know last let like looking
    make may might more must need needs never next nothing now offer one only other our out
    pilot please really reported said same say she should some still take tell than that the
    their them then there they think this time too twice want wants was way were what when where
    which who why will with world would you your
    """.split()
)


def _words(*texts: str) -> set[str]:
    return set(re.findall(r"[^\W_]{3,}", " ".join(texts).casefold())) - _COMMON


def _size(item: object) -> int:
    # Use the transport's escaped JSON, including a separator. This is a byte budget.
    return len(json.dumps(item).encode()) + 2


# Soft total input targets. The provider's usage remains the billing source.
# The low end is for a single consequential cue, the high end for competing aims.
@dataclass(frozen=True)
class DecisionBudget:
    role: Literal["pilot", "handler", "director"]
    instructions: str
    schema: dict[str, Any]

    def target(self, competing: bool, *, base_tokens: int = 0) -> int:
        low, high = {
            "pilot": (4000, 5000),
            "handler": (3500, 5000),
            "director": (5000, 7000),
        }[self.role]
        # A large contract or character card can crowd out even the usual
        # six short references. Make room for them within the approved range.
        return high if competing else min(high, max(low, base_tokens + 900))

    def estimate(self, packet: dict[str, Any]) -> int:
        """Approximate message tokens offline. Include escaped JSON, schema and wrapper."""
        # JSON contains IDs and punctuation. Allow fewer characters per token
        # than for the developer prose. No remote tokenizer or cached transcripts.
        payload = json.dumps({"contract": self.schema, "packet": packet})
        return 48 + (len(self.instructions.encode()) + 3) // 4 + (len(payload) * 2 + 6) // 7


def _priorities(state: DossierState | None) -> list[set[str]]:
    if not state:
        return []
    return [
        _words(
            item.text,
            item.pressure.stake,
            item.pressure.trigger or "",
            item.pressure.next_step or "",
            item.pressure.blocker or "",
        )
        if isinstance(item, DossierPressure)
        else _words(item.text)
        for item in state.pressures
        if not isinstance(item, DossierPressure) or item.pressure.status == "open"
    ]


def _personal_stakes(state: DossierState | None, cue: set[str], speakers: set[ActorRef]) -> bool:
    """A dormant term with someone else need not expand a routine turn."""
    if not state:
        return False
    return (
        any(item.subject in speakers for item in state.terms)
        or any(item.subject in speakers for item in state.decision_evidence)
        or any(cue & _words(item.text) for item in (*state.promises, *state.obligations))
    )


def earlier_replies(
    cue: str, lines: Iterable[str], *, latest: str = "", limit: int = 2, max_bytes: int = 1024
) -> tuple[str, ...]:
    """Keep an immediate follow-up and select older, distinct, complete lines in order."""
    keys = _words(cue)
    candidates: dict[str, tuple[int, int]] = {}
    for index, line in enumerate(lines):
        if line != latest and (matches := keys & _words(line)):
            candidates[line] = (len(matches), index)
    selected: list[str] = []
    remaining = max_bytes
    for line in sorted(candidates, key=candidates.__getitem__, reverse=True):
        cost = _size(line)
        if cost <= remaining:
            selected.append(line)
            remaining -= cost
            if len(selected) == limit:
                break
    selected.sort(key=lambda line: candidates[line][1])
    return (*selected, latest) if latest else tuple(selected)


def _scene(opening: SceneOpening | None) -> set[str]:
    if not opening:
        return set()
    return _words(opening.location, opening.intro, *(detail.text for detail in opening.details))


def _sources(state: DossierState | None) -> set[str]:
    if not state:
        return set()
    ids = set(state.resource_refs) | set(state.goal_refs)
    if state.objective_ref:
        ids.add(state.objective_ref)
    for entry in (
        *state.pressures,
        *state.promises,
        *state.obligations,
        *state.beliefs,
        *state.experiences,
        *state.relationships,
        *state.terms,
        *state.continuity,
    ):
        ids.update(entry.knowledge_refs)
    for decision in state.decision_evidence:
        ids.add(decision.reference)
        if decision.acknowledgement:
            ids.add(decision.acknowledgement)
        if decision.acceptance_reference:
            ids.add(decision.acceptance_reference)
    return ids


def _disputed(refs: tuple[KnowledgeReference, ...], cue: set[str]) -> bool:
    linked = {link.reference_id for ref in refs for link in ref.relations}
    return any((r.relations or r.id in linked) and cue.intersection(_words(r.text)) for r in refs)


def _references(
    refs: tuple[KnowledgeReference, ...],
    required: set[str],
    keys: set[str],
    *,
    focus: set[str] | None = None,
    fits: Callable[[tuple[KnowledgeReference, ...]], bool] | None = None,
) -> tuple[KnowledgeReference, ...]:
    """Keep authoritative terms, outcomes, and whole linked accounts, even over budget."""
    links = {ref.id: set(ref.dependencies) for ref in refs}
    pinned = set()
    for ref in refs:
        if (
            ref.id in required
            or ref.origin_reference in required
            or ref.topic in ("objective", "scope", "completion", "briefing")
            or ref.classification in ("committed_play", "approved_outcome")
        ):
            pinned.add(ref.id)
        # A correction or a competing account must travel with its target in either direction.
        for link in ref.relations:
            if link.reference_id in links:
                links[link.reference_id].add(ref.id)
                links[ref.id].add(link.reference_id)

    def connected(seeds: set[str]) -> set[str]:
        result: set[str] = set()
        pending = list(seeds)
        while pending:
            key = pending.pop()
            if key in links and key not in result:
                result.add(key)
                pending.extend(links[key] - result)
        return result

    selected = connected(pinned)
    linked = {link.reference_id for ref in refs for link in ref.relations}

    def rank(ref: KnowledgeReference) -> tuple[int, int, int]:
        words = _words(ref.text)
        return (
            len(words & (focus or set())),
            int(bool(focus and (ref.relations or ref.id in linked) and keys & words)),
            len(keys & words),
        )

    ranked = sorted(
        ((rank(ref), i, ref.id) for i, ref in enumerate(refs) if ref.id not in selected),
        reverse=True,
    )
    sizes = {ref.id: _size(ref.model_dump(mode="json")) for ref in refs if ref.id not in selected}
    remaining, slots = (65536, len(refs)) if fits else (8192, 6)
    for score, _, identity in ranked:
        if not any(score) or not slots:
            break
        group = connected({identity}) - selected
        if not group:
            continue
        cost = sum(sizes[key] for key in group)
        if cost <= remaining and len(group) <= slots:
            if fits and not fits(
                tuple(ref for ref in refs if ref.id in selected or ref.id in group)
            ):
                continue
            selected.update(group)
            remaining -= cost
            slots -= len(group)
    return tuple(ref for ref in refs if ref.id in selected)


def _hooks(
    packet: DirectorPlanningPacket,
    keys: set[str],
    fits: Callable[[tuple[HookContext, ...]], bool] | None = None,
) -> tuple[HookContext, ...]:
    priority = set(packet.editorial_memory.consider_first) if packet.editorial_memory else set()
    if packet.opening and packet.opening.off_duty:
        keys = keys | {"quiet", "break", "duty"}

    def rank(item: HookContext) -> tuple[int, bool, bool]:
        hits = keys & _words(item.hook.trigger, *item.cast)
        return len(hits), not item.last_suggested, bool(priority.intersection(item.cast))

    remaining = 12288
    selected: list[HookContext] = []
    for item in sorted(packet.character_hooks, key=rank, reverse=True):
        if not rank(item)[0]:
            break
        cost = _size(item.model_dump(mode="json"))
        if cost <= remaining and (not fits or fits((*selected, item))):
            selected.append(item)
            remaining -= cost
            if len(selected) == 4:
                break
    return tuple(selected)


def planning_data(packet: DirectorPlanningPacket) -> dict[str, Any]:
    return packet.model_dump(
        mode="json",
        exclude={"fronts": {"__all__": {"front": {"subject_controllers", "confirmed_by"}}}},
    )


def planning_context(
    packet: DirectorPlanningPacket, budget: DecisionBudget | None = None
) -> DirectorPlanningPacket:
    """GM only. Keep the complete ledger separately for freshness and disclosure checks."""
    required = set(packet.trigger_refs)
    keys = _scene(packet.opening)
    for front in packet.fronts:
        required.update(front.evidence)
        keys.update(_words(front.front.title, front.front.situation))
    for ref in packet.references:
        if ref.id in required:
            keys.update(_words(ref.text))
    for actor in packet.actors:
        required.update(_sources(actor.state))
    focus = _words(*(r.text for r in packet.references if r.id in packet.trigger_refs))
    for front in packet.fronts:
        focus.update(_words(*front.front.unresolved_consequences))
    keys.update(focus)
    competing = (
        len(packet.fronts) > 1
        or any(f.front.unresolved_consequences or len(f.actors) > 1 for f in packet.fronts)
        or packet.source.kind == "closeout"
    )

    def project(
        refs: tuple[KnowledgeReference, ...], hooks: tuple[HookContext, ...]
    ) -> DirectorPlanningPacket:
        visible = {ref.id for ref in refs}
        return packet.model_copy(
            update={
                "references": refs,
                "actors": tuple(
                    actor.model_copy(
                        update={"known_refs": tuple(k for k in actor.known_refs if k in visible)}
                    )
                    for actor in packet.actors
                ),
                "character_hooks": hooks,
            }
        )

    def fits(view: DirectorPlanningPacket) -> bool:
        return not budget or budget.estimate(planning_data(view)) <= budget.target(competing)

    # Make room for a relevant authorized hook before expanding optional history.
    pinned = _references(packet.references, required, set())
    hooks = _hooks(packet, keys, lambda items: fits(project(pinned, items)))
    refs = _references(
        packet.references,
        required,
        keys,
        focus=focus,
        fits=(lambda items: fits(project(items, hooks))) if budget else None,
    )
    return project(refs, hooks)


def handler_context(
    packet: ActivityBatchPacket,
    budget: DecisionBudget | None = None,
    render: Callable[[ActivityBatchPacket], dict[str, Any]] | None = None,
) -> ActivityBatchPacket:
    """Keep response obligations and private debriefs separate from speakable evidence."""
    required = _sources(packet.persona.state if packet.persona else None)
    required.update(ref.id for ref in packet.references[-2:])
    required.update(ref.id for ref in packet.scene_details)
    required.update(item.reference for item in packet.recent_contributions)
    for offer in (*packet.play_opportunities, packet.response_need, packet.opportunity):
        if offer:
            required.update(offer.source_refs)
    if packet.persona:
        for experience in packet.persona.experiences:
            required.add(experience.reference_id)
            if experience.offer_reference:
                required.add(experience.offer_reference)
    state = packet.persona.state if packet.persona else None
    cue = _words(*(r.text for r in packet.reports if r.source_id == packet.response_report_id))
    if not cue and packet.reports:
        cue = _words(packet.reports[-1].text)
    keys = _scene(packet.opening) | _words(*(report.text for report in packet.reports))
    priorities = [terms for terms in _priorities(state) if terms & keys]
    personal = _personal_stakes(state, cue, {report.speaker for report in packet.reports})
    disputed = _disputed(packet.references, keys)
    competing = disputed or len(priorities) > 1 or len(packet.play_opportunities) > 1
    hard = (
        competing
        or packet.opportunity
        or packet.play_opportunities
        or packet.native_signatures
        or packet.has_completed_play
        or (
            packet.response_need
            and (packet.response_need.source_refs or packet.response_need.concern_id)
        )
        or personal
        or priorities
    )
    if not budget or not hard:
        return packet.model_copy(
            update={
                "references": _references(packet.references, required, keys),
                "private_memories": _references(packet.private_memories, required, keys),
            }
        )
    keys.update(*priorities)

    def size(view: ActivityBatchPacket) -> int:
        return budget.estimate(render(view) if render else view.model_dump(mode="json"))

    # Account for both pools in one envelope. Never use a private memory as a citation.
    pinned = _references(packet.private_memories, required, set())
    current = packet.model_copy(update={"private_memories": pinned})
    base = current.model_copy(
        update={"references": _references(packet.references, required, set())}
    )
    target = budget.target(bool(competing or (personal and priorities)), base_tokens=size(base))
    refs = _references(
        packet.references,
        required,
        keys,
        focus=cue,
        fits=lambda items: size(current.model_copy(update={"references": items})) <= target,
    )
    current = current.model_copy(update={"references": refs})
    private = _references(
        packet.private_memories,
        required,
        keys,
        focus=cue,
        fits=lambda items: size(current.model_copy(update={"private_memories": items})) <= target,
    )
    return current.model_copy(update={"private_memories": private})


def pilot_context(
    packet: ActivityPilotPacket,
    budget: DecisionBudget | None = None,
    *,
    private_choice: bool = False,
) -> ActivityPilotPacket:
    """Run independently after audience selection so private references cannot reappear."""
    dossier = packet.dossier
    required = _sources(dossier.state) | set(packet.front_refs)
    required.update(ref.id for ref in dossier.context.references[-2:])
    required.update(ref.id for ref in packet.scene_details)
    required.update(item.reference for item in packet.recent_contributions)
    required.update(item.reference for item in packet.received_offers)
    if packet.opportunity:
        required.update(packet.opportunity.source_refs)
    keys = _scene(packet.opening) | _words(
        packet.report.text, *(r.text for r in packet.nearby_reports)
    )
    state = dossier.state
    cue = _words(packet.report.text)
    # Never let a private motive broaden the retrieval made after ADDRESS.
    priorities = [] if packet.speech else [terms for terms in _priorities(state) if terms & keys]
    personal = _personal_stakes(state, cue, {packet.report.speaker})
    competing = (
        len(priorities) > 1
        or len(packet.native_plays) > 1
        or bool(
            packet.received_offers
            or packet.opportunity
            or (packet.intent and packet.intent.tradeoff)
        )
    )
    hard = (
        competing
        or packet.native_plays
        or packet.front_refs
        or personal
        or priorities
        or _disputed(dossier.context.references, cue)
    )
    if not budget or not hard:
        return _pilot_view(packet, _references(dossier.context.references, required, keys))
    keys.update(*priorities)

    def size(items: tuple[KnowledgeReference, ...]) -> int:
        view = _pilot_view(packet, items)
        data = _brief(view) if private_choice else view.model_dump(mode="json")
        return budget.estimate(data)

    base = _references(dossier.context.references, required, set())
    target = budget.target(competing, base_tokens=size(base))
    refs = _references(
        dossier.context.references,
        required,
        keys,
        focus=cue,
        fits=lambda items: size(items) <= target,
    )
    return _pilot_view(packet, refs)


def _pilot_view(
    packet: ActivityPilotPacket, refs: tuple[KnowledgeReference, ...]
) -> ActivityPilotPacket:
    dossier = packet.dossier
    visible = {ref.id for ref in refs}

    def retained(ids: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(key for key in ids if key in visible)

    return packet.model_copy(
        update={
            "dossier": dossier.model_copy(
                update={
                    "context": dossier.context.model_copy(update={"references": refs}),
                    "source_refs": retained(dossier.source_refs),
                }
            ),
            "audience": tuple(
                listener.model_copy(update={"source_refs": retained(listener.source_refs)})
                for listener in packet.audience
            ),
        }
    )


def pilot_brief(
    packet: ActivityPilotPacket, budget: DecisionBudget | None = None
) -> dict[str, object]:
    """Private choice only. Index the current authorized snapshot, never cache a second diary."""
    return _brief(pilot_context(packet, budget, private_choice=True))


def _brief(view: ActivityPilotPacket) -> dict[str, object]:
    data = view.model_dump(mode="json")
    state = view.dossier.state
    if view.speech or state is None:
        return data

    # Pointers are zero-based positions in *this* view. They cannot grant a source,
    # fill a missing reference, or change a Bond, obligation or native permission.
    peers: set[ActorRef] = {view.report.speaker}
    peers.update(offer.speaker for offer in view.received_offers)
    if view.opportunity and view.opportunity.reply_from:
        peers.add(view.opportunity.reply_from)
    cue = _words(view.report.text, *(r.text for r in view.nearby_reports))
    active = [
        (i, item)
        for i, item in enumerate(state.pressures)
        if not isinstance(item, DossierPressure) or item.pressure.status == "open"
    ]

    def relevance(pair: tuple[int, DossierPerspective]) -> tuple[int, int]:
        index, item = pair
        words = _words(item.text)
        if isinstance(item, DossierPressure):
            plan = item.pressure
            words.update(_words(plan.stake, plan.trigger or "", plan.next_step or ""))
        return len(cue & words), index

    focus = {
        "pressures": [i for i, _ in sorted(active, key=relevance, reverse=True)[:2]],
        "relationships": [i for i, x in enumerate(state.relationships) if x.subject in peers],
        "terms": [i for i, x in enumerate(state.terms) if x.subject in peers],
        "decision_evidence": [
            i for i, x in enumerate(state.decision_evidence) if x.subject in peers
        ][-3:],
        "continuity": [
            i for i, x in enumerate(state.continuity) if x.subject is None or x.subject in peers
        ][-3:],
    }
    for name, entries in (
        ("promises", state.promises),
        ("obligations", state.obligations),
        ("experiences", state.experiences),
    ):
        if entries:
            focus[name] = [max(enumerate(entries), key=relevance)[0]]
    profile = view.dossier.profile
    if profile and profile.pilot_portrayal and profile.pilot_portrayal.voice_mode:
        # One relevant belief from this private view. Never send this pointer on speech.
        if state.beliefs:
            belief = max(enumerate(state.beliefs), key=relevance)
            if relevance(belief)[0]:
                focus["beliefs"] = [belief[0]]
    if any(focus.values()):
        data["personal_focus"] = {key: indices for key, indices in focus.items() if indices}
    return data


def rehearsal_dossier(
    dossier: DossierPacket,
    packet: dict[str, Any],
    budget: DecisionBudget,
) -> DossierPacket:
    """Native seat rehearsal. Reuse the authorized dossier, never expand the timeline."""
    state = dossier.state
    refs = dossier.context.references
    cue = _words(packet["scene_frame"], *(r["text"] for r in packet["heard_here"][-2:]))
    priorities = [terms for terms in _priorities(state) if terms & cue]
    plays = packet.get("native_plays", ())
    competing = len(plays) > 1 or len(priorities) > 1 or _disputed(refs, cue)
    if not (
        competing
        or plays
        or priorities
        or (state and (state.terms or state.promises or state.decision_evidence))
    ):
        return dossier
    required = _sources(state) | {r.id for r in refs[-2:]}
    required.update(r["id"] for r in packet["scene_details"])
    keys = cue.union(*priorities)
    keys.update(_words(*(p["cue"] for p in plays)))

    def project(items: tuple[KnowledgeReference, ...]) -> DossierPacket:
        visible = {r.id for r in items}
        return dossier.model_copy(
            update={
                "context": dossier.context.model_copy(update={"references": items}),
                "source_refs": tuple(key for key in dossier.source_refs if key in visible),
            }
        )

    def fits(items: tuple[KnowledgeReference, ...]) -> bool:
        return budget.estimate(
            packet | {"dossier": project(items).model_dump(mode="json")}
        ) <= budget.target(competing)

    return project(_references(refs, required, keys, focus=cue, fits=fits))


def room_history(
    refs: tuple[KnowledgeReference, ...], packet: dict[str, Any], budget: DecisionBudget
) -> list[dict[str, Any]]:
    """Render only cast-shared evidence. Use request-local numbers for linked accounts."""
    cue = _words(packet["heard"])
    situation = packet.get("situation", {})
    concerns = [
        situation[k] for k in ("terms", "pressures", "promises", "obligations") if k in situation
    ]
    actions = set(packet["choices"]) - {"WAIT", "SAY", "OPEN"}
    competing = len(concerns) > 1 or len(actions) > 1 or _disputed(refs, cue)
    if not (competing or concerns or actions):
        return []
    keys = cue | _words(*concerns, situation.get("objective", ""))
    linked = {link.reference_id for ref in refs for link in ref.relations}
    required = {
        r.id for r in refs if r.text in situation.values() and (r.relations or r.id in linked)
    }

    def render(items: tuple[KnowledgeReference, ...]) -> list[dict[str, Any]]:
        # Avoid repeating mission terms and latest observations already sent verbatim.
        unique = [r for r in items if r.id in required or r.text not in situation.values()]
        positions = {r.id: i for i, r in enumerate(unique, 1)}
        history: list[dict[str, Any]] = []
        for r in unique:
            entry: dict[str, Any] = {
                "number": positions[r.id],
                "kind": r.classification,
                "topic": r.topic,
                "text": r.text,
            }
            if r.relations:
                entry["relations"] = [
                    {link.kind: positions[link.reference_id]}
                    for link in r.relations
                    if link.reference_id in positions
                ]
            history.append(entry)
        return history

    def fits(items: tuple[KnowledgeReference, ...]) -> bool:
        return budget.estimate(packet | {"witnessed": render(items)}) <= budget.target(competing)

    return render(_references(refs, required, keys, focus=cue, fits=fits))
