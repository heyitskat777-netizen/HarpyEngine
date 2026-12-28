"""An explicit Handler decision on one filed Pilot claim and reviewed briefing."""

from typing import TYPE_CHECKING, Any, Literal, Self

import sqlalchemy as sa
from pydantic import Field, model_validator
from sqlalchemy import Connection

from girlframe.ai.contracts import Contract
from girlframe.ai.director import PilotHandoff
from girlframe.ai.observation import SceneObservationState
from girlframe.database import tables as t
from girlframe.engine.m3_actor_state import ActorRef
from girlframe.scenes.campaign_time import Identity, Principal
from girlframe.services import canon_history
from girlframe.services.director_closeout import _pilot_relays, pilot_handoffs
from girlframe.services.director_observation import _digest
from girlframe.services.onboarding import WorkflowError
from girlframe.services.read_only_bot import GuildViewer

if TYPE_CHECKING:
    from girlframe.services.ai_mission_briefings import DraftMissionBriefingService
    from girlframe.services.director_session import DirectorSessionService


class ContinuationDecision(Contract):
    report: Identity
    previous: Identity
    briefing: Identity
    action: Literal["adopt", "revise", "defer"]
    replacement: Identity | None = None
    pilots: tuple[Principal, ...] = Field(default=(), max_length=25)

    @model_validator(mode="after")
    def explicit_choice(self) -> Self:
        if (self.action == "revise") != (
            self.replacement is not None
        ) or self.replacement == self.briefing:
            raise ValueError("Only a revision requires a different reviewed briefing.")
        if self.action == "defer" and self.pilots:
            raise ValueError("Deferring does not invite Pilots.")
        if self.action != "defer" and (
            not self.pilots or len(set(self.pilots)) != len(self.pilots)
        ):
            raise ValueError("Choose distinct Pilots for the offer.")
        return self


def _fresh(
    service: "DraftMissionBriefingService",
    session: "DirectorSessionService",
    c: Connection,
    viewer: GuildViewer,
    decision: ContinuationDecision,
    cue: PilotHandoff,
    origin: str,
    handler: ActorRef,
    target: SceneObservationState,
) -> None:
    missions, store = service.missions, service.store
    previous = missions._mission(c, decision.previous)
    history, events = t.m3["m3_mission_history"], t.events
    latest = c.execute(
        sa.select(history.c.id, history.c.revision, events.c.seq, events.c.kind)
        .join(
            events,
            (events.c.campaign_id == history.c.campaign_id) & (events.c.id == history.c.event_id),
        )
        .where(history.c.campaign_id == store.campaign_id)
        .order_by(events.c.seq.desc())
        .limit(1)
    ).first()
    if (
        latest is None
        or (latest.id, latest.revision) != (previous.id, previous.revision)
        or latest.kind not in ("m3.mission_completed", "m3.mission_rewards_committed")
        or previous.phase != "complete"
        or previous.success is None
        or not previous.debrief
        or previous.handler != viewer.user_id
        or missions._pending(c, previous.id)
        or not any(
            ActorRef(kind="pilot", entity=uid, incarnation=character).token == cue.reporter
            for uid, character in previous.character_ids.items()
        )
    ):
        raise WorkflowError("REPORT_MISSION: require the latest completed crew debrief.")

    # Recheck both halves of the sealed relay, including dependencies, cast and consent.
    scene = session.observer._scene(c, origin, allow_closed=True)
    refs = session.context._current(c, origin, allow_closed=True)
    sources = _pilot_relays(session.context, c, scene, handler, refs).get(cue.reference)
    if scene["open"] or not sources:
        raise WorkflowError("REPORT_SOURCE: the filed observation or report is unavailable.")
    state = session.observer._state(c, origin)
    last = max(state.last_input_at or 0, target.last_input_at or 0)
    quiet = max(120, state.policy.quiet_seconds, target.policy.quiet_seconds)
    lifetime = min(600, state.policy.max_age_seconds, target.policy.max_age_seconds)
    now = store.clock()
    for identity in sources:
        line = session.observer._latest_source(c, identity)
        if (
            not line
            or line.actor.token != cue.reporter
            or line.audience_ids != tuple(sorted((line.author_id, str(viewer.user_id))))
            or not c.scalar(
                sa.select(events.c.id).where(
                    events.c.campaign_id == store.campaign_id,
                    events.c.seq > latest.seq,
                    events.c.kind == "director.input",
                    events.c.actor_id == line.author_id,
                    sa.func.json_extract(events.c.payload_json, "$.scene_id") == origin,
                    sa.func.json_extract(events.c.payload_json, "$.source_id") == line.source_id,
                    sa.func.json_extract(events.c.payload_json, "$.source_revision")
                    == line.source_revision,
                )
            )
        ):
            raise WorkflowError("REPORT_SOURCE: require a private post-debrief Pilot report.")
        if not max(last, line.accepted_at) + quiet <= now < line.accepted_at + lifetime:
            raise WorkflowError("REPORT_TIMING: the report must be quiet and unexpired.")

    # Never infer an objective from speech. A revision needs its own later approval.
    sequence = latest.seq
    for draft_id in (decision.briefing, decision.replacement):
        if draft_id is None:
            continue
        approved = service.briefings.record(c, viewer, draft_id).approval
        issued = c.scalar(
            sa.select(events.c.seq).where(
                events.c.campaign_id == store.campaign_id,
                events.c.kind == canon_history.DRAFT,
                events.c.id == draft_id,
            )
        )
        if (
            approved is None
            or approved.handler != viewer.user_id
            or approved.introductory
            or issued is None
            or issued <= sequence
        ):
            raise WorkflowError("REPORT_BRIEFING: use current, separately reviewed briefings.")
        service.briefings.prepare(
            c, viewer, draft_id, objective=approved.objective, hard_stake=approved.hard_stake
        )
        sequence = issued


def continue_from_report(
    service: "DraftMissionBriefingService",
    viewer: GuildViewer,
    session: "DirectorSessionService",
    scene: str,
    decision: ContinuationDecision,
) -> dict[str, Any]:
    """One native command per report, independently of the client interaction key."""
    store, missions = service.store, service.missions
    if session.store is not store or not session.observer.activity_shadow:
        raise WorkflowError("REPORT_SCOPE: use this campaign's authorized Activity session.")
    decision = ContinuationDecision.model_validate_json(decision.model_dump_json())
    key = "pilot-continuation:" + _digest((store.campaign_id, decision.report))

    def reserve(c: Connection) -> None:
        # Runs under the native writer lock before receipt lookup, including on retry.
        _, state, actor = session.observer._authorize_input(c, viewer, scene, "handler")
        missions._handler(c, viewer)
        missions._not_off_duty(c)
        session.game.scene_unpaused(c, scene)
        cue = next(
            (
                item
                for item in pilot_handoffs(session.context, c, actor)
                if item.reference == decision.report
            ),
            None,
        )
        if cue is None:
            raise WorkflowError("REPORT_UNAVAILABLE: select a currently authorized filed report.")
        table = t.director_context["knowledge"]
        origin = c.scalar(
            sa.select(table.c.scene_id).where(
                table.c.campaign_id == store.campaign_id, table.c.id == cue.reference
            )
        )
        if origin is None:
            raise WorkflowError("REPORT_SOURCE: the original reference is unavailable.")
        session.game.scene_unpaused(c, origin)
        stamp = _digest(
            (actor.token, scene, state.consent_generation, decision.model_dump(mode="json"))
        )
        shadow = t.director_context["shadow"]
        prior = c.scalar(
            sa.select(sa.func.json_extract(shadow.c.body_json, "$.intent")).where(
                shadow.c.campaign_id == store.campaign_id, shadow.c.id == key
            )
        )
        receipt = c.scalar(
            sa.select(t.commands.c.interaction_key).where(
                t.commands.c.campaign_id == store.campaign_id, t.commands.c.interaction_key == key
            )
        )
        if prior or receipt:
            if prior != stamp or not receipt:
                raise WorkflowError("REPORT_CONSUMED: this report already has a decision.")
            return
        _fresh(service, session, c, viewer, decision, cue, origin, actor, state)
        # A failed offer rolls back this private reservation in the same transaction.
        session.knowledge._save(
            c,
            origin,
            key,
            {
                "record_type": "pilot_continuation",
                "intent": stamp,
                "decision": decision.action,
            },
        )

    with store.source_guard(reserve):
        if decision.action == "defer":
            return missions._write(
                viewer,
                key,
                "m3.mission_deferred",
                {"report": decision.report},
                lambda c: {"phase": "deferred"},
            )
        return service.offer(
            viewer, key, decision.replacement or decision.briefing, decision.pilots
        )
