"""Select prompt material from one already-authorized view. No lookup or retained state."""

import json
import re
from collections.abc import Iterable

from girlframe.ai.activity_batch import ActivityBatchPacket, ActivityPilotPacket
from girlframe.ai.director import KnowledgeReference
from girlframe.ai.director_dossiers import DossierPerspective, DossierPressure, DossierState
from girlframe.ai.director_planning import DirectorPlanningPacket
from girlframe.ai.mission_direction import HookContext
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


def earlier_replies(
    cue: str, lines: Iterable[str], *, latest: str = "", limit: int = 2
) -> tuple[str, ...]:
    """Keep an immediate follow-up and select older, distinct, complete lines in order."""
    keys = _words(cue)
    candidates: dict[str, tuple[int, int]] = {}
    for index, line in enumerate(lines):
        if line != latest and (matches := keys & _words(line)):
            candidates[line] = (len(matches), index)
    selected: list[str] = []
    remaining = 1024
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
    ids = set(state.resource_refs)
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


def _references(
    refs: tuple[KnowledgeReference, ...], required: set[str], keys: set[str]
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
    ranked = sorted(
        (
            (len(keys & _words(ref.text)), i, ref.id)
            for i, ref in enumerate(refs)
            if ref.id not in selected
        ),
        reverse=True,
    )
    sizes = {ref.id: _size(ref.model_dump(mode="json")) for ref in refs if ref.id not in selected}
    remaining, slots = 8192, 6
    for score, _, identity in ranked:
        if not score or not slots:
            break
        group = connected({identity}) - selected
        cost = sum(sizes[key] for key in group)
        if cost <= remaining and len(group) <= slots:
            selected.update(group)
            remaining -= cost
            slots -= len(group)
    return tuple(ref for ref in refs if ref.id in selected)


def _hooks(packet: DirectorPlanningPacket, keys: set[str]) -> tuple[HookContext, ...]:
    priority = set(packet.editorial_memory.consider_first) if packet.editorial_memory else set()
    if packet.opening and packet.opening.off_duty:
        keys = keys | {"quiet", "break", "duty"}

    def rank(item: HookContext) -> tuple[int, bool, bool]:
        hits = keys & _words(item.hook.trigger, *item.cast)
        return len(hits), not item.last_suggested, bool(priority.intersection(item.cast))

    remaining = 12288
    selected = []
    for item in sorted(packet.character_hooks, key=rank, reverse=True):
        if not rank(item)[0]:
            break
        cost = _size(item.model_dump(mode="json"))
        if cost <= remaining:
            selected.append(item)
            remaining -= cost
            if len(selected) == 4:
                break
    return tuple(selected)


def planning_context(packet: DirectorPlanningPacket) -> DirectorPlanningPacket:
    """GM-only. Retain the complete ledger separately for freshness and disclosure checks."""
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
    refs = _references(packet.references, required, keys)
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
            "character_hooks": _hooks(packet, keys),
        }
    )


def handler_context(packet: ActivityBatchPacket) -> ActivityBatchPacket:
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
    keys = _scene(packet.opening) | _words(*(report.text for report in packet.reports))
    return packet.model_copy(
        update={
            "references": _references(packet.references, required, keys),
            "private_memories": _references(packet.private_memories, required, keys),
        }
    )


def pilot_context(packet: ActivityPilotPacket) -> ActivityPilotPacket:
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
    refs = _references(dossier.context.references, required, keys)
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


def pilot_brief(packet: ActivityPilotPacket) -> dict[str, object]:
    """Private choice only. Index the current authorized snapshot, never cache a second diary."""
    view = pilot_context(packet)
    data = view.model_dump(mode="json")
    state = view.dossier.state
    if view.speech or state is None:
        return data

    # Pointers are zero-based positions in *this* view. They cannot grant a source,
    # fill a missing reference, or change a Bond, obligation or native permission.
    speaker = view.report.speaker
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
        "relationships": [i for i, x in enumerate(state.relationships) if x.subject == speaker],
        "terms": [i for i, x in enumerate(state.terms) if x.subject == speaker],
        "decision_evidence": [
            i for i, x in enumerate(state.decision_evidence) if x.subject == speaker
        ][-3:],
        "continuity": [i for i, x in enumerate(state.continuity) if x.subject in (None, speaker)][
            -3:
        ],
    }
    for name, entries in (
        ("promises", state.promises),
        ("obligations", state.obligations),
        ("experiences", state.experiences),
    ):
        if entries:
            focus[name] = [max(enumerate(entries), key=relevance)[0]]
    if any(focus.values()):
        data["personal_focus"] = {key: indices for key, indices in focus.items() if indices}
    return data
