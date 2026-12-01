"""Source-scoped relationship context for a reviewed AI Bond reply."""

import sqlalchemy as sa
from sqlalchemy import Connection

from girlframe.ai.director import KnowledgeReference
from girlframe.database import tables as t
from girlframe.engine.m3_actor_state import ActorRef
from girlframe.services.confirmed_ai_pilots import ConfirmedAIPilot
from girlframe.services.director_context import DirectorContextService
from girlframe.services.onboarding import WorkflowError


def shared_bond_knowledge(
    c: Connection,
    context: DirectorContextService | None,
    ai: ConfirmedAIPilot,
    source: ActorRef,
    target: ActorRef,
) -> tuple[dict[str, object], ...]:
    if context is None:
        return ()
    table = t.director_context["knowledge"]
    audience = sa.func.json_each(table.c.body_json, "$.known_by").table_valued("value")
    scenes = c.scalars(
        sa.select(table.c.scene_id)
        .where(
            table.c.campaign_id == context.store.campaign_id,
            *(
                sa.exists(sa.select(1).select_from(audience).where(audience.c.value == ref.token))
                for ref in (source, target)
            ),
        )
        .distinct()
        .order_by(table.c.scene_id.desc())
        .limit(8)
    ).all()
    related = {
        ref for note in ai.relationships if note.subject == source for ref in note.knowledge_refs
    }
    known: dict[str, KnowledgeReference] = {}
    for scene in scenes:
        try:
            observer = context.observations
            row = observer._scene(c, scene, allow_closed=True)
            if not observer._consented(c, row, observer._state(c, scene)):
                continue
            references = context._current(c, scene, allow_closed=True)
        except WorkflowError:
            continue
        for ref in reversed(references):
            if not {source.token, target.token} <= set(ref.known_by):
                continue
            if ref.reported_by == source or ref.id in related:
                known[ref.id] = ref
            elif ref.reported_by is None and ref.classification == "reported_claim":
                original = observer._latest_source(c, ref.source_id)
                if (
                    original
                    and original.actor == source
                    and original.fictional_channel in ("scene", "comms")
                ):
                    known[ref.id] = ref
    return tuple(
        {"classification": ref.classification, "text": ref.text} for ref in list(known.values())[:6]
    )
