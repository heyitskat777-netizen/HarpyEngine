"""Validate decision indexes against current, actor-scoped Director knowledge."""

from sqlalchemy import Connection

from girlframe.ai.director import KnowledgeReference
from girlframe.ai.director_dossiers import DecisionEvidence
from girlframe.engine.m3_actor_state import ActorRef
from girlframe.services.director_context import DirectorContextService
from girlframe.services.onboarding import WorkflowError

_VERIFIED = {"committed_play", "approved_outcome", "established_world"}


def reference_map(refs: tuple[KnowledgeReference, ...]) -> dict[str, KnowledgeReference]:
    return {
        identity: ref
        for ref in refs
        for identity in (ref.id, ref.origin_reference)
        if identity is not None
    }


def validate_evidence(
    context: DirectorContextService,
    c: Connection,
    scene: str,
    actor: ActorRef,
    memory: DecisionEvidence,
    refs: dict[str, KnowledgeReference],
    full: dict[str, KnowledgeReference],
) -> bool:
    actual = refs.get(memory.reference)
    if actual is None or memory.subject == actor:
        return False
    earlier = refs.get(memory.acknowledgement) if memory.acknowledgement else None
    if memory.acknowledgement and (
        earlier is None
        or earlier.order >= actual.order
        or (earlier.origin_scene, earlier.source_id) == (actual.origin_scene, actual.source_id)
    ):
        return False

    def speaker(ref: KnowledgeReference) -> ActorRef | None:
        # Plain source records predate reported_by. Prove the original observed role,
        # not the (possibly shared) Discord account that authored the message.
        if ref.classification != "reported_claim":
            return None
        source = context.observations._latest_source(c, ref.source_id)
        return ref.reported_by or (source.actor if source else None)

    def heard_by_both(ref: KnowledgeReference) -> bool:
        # Actor packets redact other witnesses. Use the full current reference only
        # to prove the counterpart, without widening the outgoing packet.
        actual_ref = full.get(ref.id)
        return (
            actual_ref is not None
            and memory.subject is not None
            and {actor.token, memory.subject.token} <= set(actual_ref.known_by)
        )

    if memory.kind == "boundary":
        return speaker(actual) == memory.subject and heard_by_both(actual)
    if memory.kind == "commitment":
        pair = (actor, memory.subject)
        if memory.status in ("offered", "withdrawn"):
            return speaker(actual) in pair and heard_by_both(actual)
        if earlier is None or not heard_by_both(earlier) or speaker(earlier) not in pair:
            return False
        if memory.status in ("accepted", "renegotiated"):
            return (
                heard_by_both(actual)
                and speaker(actual) in pair
                and speaker(actual) != speaker(earlier)
            )
        acceptance = refs.get(memory.acceptance_reference or "")
        return (
            acceptance is not None
            and earlier.order < acceptance.order < actual.order
            and acceptance.source_id != earlier.source_id
            and heard_by_both(acceptance)
            and speaker(acceptance) in pair
            and speaker(acceptance) != speaker(earlier)
            and actual.classification in _VERIFIED
            and heard_by_both(actual)
        )
    if memory.status in ("offered", "proposed"):
        return actual.classification == "reported_claim"
    if actual.classification not in _VERIFIED:
        return False
    if actual.source_id.startswith("world-disclosure:"):
        # A witnessed historical development can remain in memory. It cannot
        # establish present custody or use of a route after the record changes.
        from girlframe.engine.m3_world_development import current as current_developments
        from girlframe.services.director_worldbuilding import DirectorWorldbuildingService
        from girlframe.services.m2_state import load_state

        world = DirectorWorldbuildingService(context)
        origin = actual.origin_scene or scene
        try:
            disclosure = world._record(c, origin, actual.source_id, "worldbuilding_disclosure")
            commit, _ = world._prove_commit(c, origin, disclosure["commit_id"])
        except WorkflowError:
            return False
        if commit["native_result"].get("id") is not None:
            native_id = commit["native_result"]["id"]
            return any(
                item.id == native_id and item.key == memory.key and item.kind == "detail"
                for item in current_developments(load_state(c, context.store.campaign_id))
            )
    # Generic Play receipts do not attest an arbitrary piece of equipment or its custody.
    return memory.kind == "work"


def visible_evidence(
    context: DirectorContextService,
    c: Connection,
    scene: str,
    actor: ActorRef,
    memories: tuple[DecisionEvidence, ...],
    refs: tuple[KnowledgeReference, ...],
) -> tuple[DecisionEvidence, ...]:
    if not memories:
        return ()
    sources = reference_map(refs)
    full = {ref.id: ref for ref in context._current(c, scene)}
    return tuple(
        memory
        for memory in memories
        if validate_evidence(context, c, scene, actor, memory, sources, full)
    )
