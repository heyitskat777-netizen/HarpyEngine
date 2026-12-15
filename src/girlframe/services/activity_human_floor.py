"""One explicit human take-point decision, not a lock on the scene."""

import json
from collections.abc import Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

import sqlalchemy as sa
from sqlalchemy import Connection

from girlframe.ai.observation import Observation, SceneObservationState, SceneTurn
from girlframe.database import tables as t
from girlframe.engine.ai_pilot_intake import is_ai_pilot_id
from girlframe.engine.m3_actor_state import ActorRef, ActorView
from girlframe.services.activity_dialogue import current_turn
from girlframe.services.onboarding import WorkflowError
from girlframe.services.read_only_bot import GuildViewer

if TYPE_CHECKING:
    from girlframe.services.director_observation import DirectorObservationService

Scene = dict[str, Any]
PointAnswer = Literal["accept", "refuse"]

REQUESTED = "activity.human_point_requested"
ANSWERED = "activity.human_point_answered"


def _stamp(scene: Scene, state: SceneObservationState) -> dict[str, Any]:
    return {
        "binding": scene["binding_event"],
        "scene_revision": scene["revision"],
        "policy_revision": state.policy_revision,
        "consent_generation": state.consent_generation,
        "activity_epoch": state.activity_epoch,
    }


def _pilots(
    c: Connection,
    observer: "DirectorObservationService",
    scene: Scene,
    state: SceneObservationState,
) -> dict[ActorRef, ActorView]:
    if (
        not observer.store.managed_activity
        or not observer.reviewed_activity_trial
        or not observer.activity_shadow
        or not scene["open"]
        or state.activity_epoch is None
        or state.policy.mode != "shadow"
        or not observer._consented(c, scene, state)
    ):
        return {}
    from girlframe.services.director_context import DirectorContextService
    from girlframe.services.director_knowledge import DirectorKnowledgeService

    return {
        v.ref: v
        for v in DirectorKnowledgeService(DirectorContextService(observer))._actor_views(c, scene)
        if (
            v.ref.kind == "pilot"
            and v.controller != observer.store.policy.application_id
            and not is_ai_pilot_id(v.controller)
            and str(v.controller) == v.ref.entity
        )
    }


def _turn(source: Observation) -> SceneTurn:
    return SceneTurn(source_id=source.source_id, revision=source.source_revision)


def record_request(
    c: Connection,
    observer: "DirectorObservationService",
    scene: Scene,
    state: SceneObservationState,
    viewer: GuildViewer,
    source: Observation,
    recipient: ActorRef,
    key: str,
) -> None:
    """Commit alongside the authored native input, never from prose alone."""
    pilots = _pilots(c, observer, scene, state)
    if (
        viewer.ai_pilot
        or source.actor not in pilots
        or pilots[source.actor].controller != viewer.user_id
        or recipient not in pilots
        or recipient == source.actor
        or source.gm_addressed
        or source.fictional_channel != "comms"
    ):
        raise WorkflowError(
            "HUMAN_DECISION_SCOPE: choose another current consenting human Pilot in this scene."
        )
    observer.store._audit(
        c,
        viewer.user_id,
        key,
        REQUESTED,
        {
            "scene_id": scene["id"],
            "scope": _stamp(scene, state),
            "author": source.actor.model_dump(mode="json"),
            "recipient": recipient.model_dump(mode="json"),
            "turn": _turn(source).model_dump(mode="json"),
            "decision": "take_point",
        },
        event_index=1,
    )


@dataclass(frozen=True, slots=True)
class Decision:
    request_event: str
    author: ActorRef
    recipient: ActorRef
    turn: SceneTurn
    answer: Literal["accept", "refuse"] | None = None
    reply: SceneTurn | None = None
    answer_event: str | None = None


def decisions(
    c: Connection,
    observer: "DirectorObservationService",
    scene: Scene,
    state: SceneObservationState,
    pilots: dict[ActorRef, ActorView],
) -> Iterator[Decision]:
    if not pilots:
        return
    events = t.events
    campaign, identity = observer.store.campaign_id, scene["id"]
    rows = c.execute(
        sa.select(events.c.id, events.c.kind, events.c.actor_id, events.c.payload_json)
        .where(
            events.c.campaign_id == campaign,
            events.c.kind.in_((REQUESTED, ANSWERED)),
            sa.func.json_extract(events.c.payload_json, "$.scene_id") == identity,
        )
        .order_by(events.c.seq)
    ).all()
    saved = [(entry, json.loads(entry.payload_json)) for entry in rows]
    answers = {
        payload["request_event"]: (entry, payload)
        for entry, payload in saved
        if entry.kind == ANSWERED
    }
    for entry, data in saved:
        if entry.kind != REQUESTED or data["scope"] != _stamp(scene, state):
            continue
        author = ActorRef.model_validate(data["author"])
        recipient = ActorRef.model_validate(data["recipient"])
        if author not in pilots or recipient not in pilots or author == recipient:
            continue
        turn = SceneTurn.model_validate(data["turn"])
        source = current_turn(c, campaign, identity, turn)
        if (
            source is None
            or source.sequence <= state.capture_floor
            or source.kind != "message"
            or source.actor != author
            or source.author_id != entry.actor_id
            or author.entity != entry.actor_id
            or source.fictional_channel != "comms"
            or source.gm_addressed
            or source.audience_ids != tuple(sorted(str(x) for x in scene["participants"]))
            or source.cast_controllers is None
            or source.cast_controllers.get(author.token) != pilots[author].controller
            or source.cast_controllers.get(recipient.token) != pilots[recipient].controller
        ):
            continue
        answered = answers.get(entry.id)
        if answered:
            answer, payload = answered
            assert answer.actor_id == recipient.entity and payload["turn"] == data["turn"]
            yield Decision(
                entry.id,
                author,
                recipient,
                turn,
                payload["answer"],
                SceneTurn.model_validate(payload["reply"]),
                answer.id,
            )
        else:
            yield Decision(entry.id, author, recipient, turn)


def record_answer(
    c: Connection,
    observer: "DirectorObservationService",
    scene: Scene,
    state: SceneObservationState,
    viewer: GuildViewer,
    source: Observation,
    answer: PointAnswer,
    key: str,
) -> None:
    """Resolve only the exact current choice, by its original human owner."""
    pilots = _pilots(c, observer, scene, state)
    record = next(
        (d for d in decisions(c, observer, scene, state, pilots) if d.turn == source.covers_turn),
        None,
    )
    if (
        viewer.ai_pilot
        or record is None
        or record.answer is not None
        or source.actor != record.recipient
        or viewer.user_id != pilots[record.recipient].controller
        or source.gm_addressed
        or source.fictional_channel != "comms"
    ):
        raise WorkflowError("HUMAN_DECISION_OWNER: use your exact current unanswered decision.")
    observer.store._audit(
        c,
        viewer.user_id,
        key,
        ANSWERED,
        {
            "scene_id": scene["id"],
            "request_event": record.request_event,
            "turn": record.turn.model_dump(mode="json"),
            "reply": _turn(source).model_dump(mode="json"),
            "answer": answer,
        },
        event_index=1,
    )


def point_response(
    c: Connection,
    observer: "DirectorObservationService",
    scene: Scene,
    source: Observation,
) -> Decision | None:
    state = observer._state(c, scene["id"])
    return next(
        (
            d
            for d in decisions(c, observer, scene, state, _pilots(c, observer, scene, state))
            if d.reply == _turn(source)
            and d.recipient == source.actor
            and d.turn == source.covers_turn
        ),
        None,
    )


def point_closure(
    c: Connection,
    observer: "DirectorObservationService",
    scene: Scene,
    source: Observation,
) -> Decision | None:
    """Read an answered exact head. An address, a quote or a stale reply is not closure."""
    state = observer._state(c, scene["id"])
    for decision in decisions(c, observer, scene, state, _pilots(c, observer, scene, state)):
        if decision.turn != _turn(source) or not decision.answer_event or not decision.reply:
            continue
        reply = current_turn(c, observer.store.campaign_id, scene["id"], decision.reply)
        if (
            reply is not None
            and reply.kind == "message"
            and reply.actor == decision.recipient
            and reply.author_id == decision.recipient.entity
            and reply.covers_turn == decision.turn
            and reply.sequence > source.sequence
            and reply.fictional_channel == "comms"
            and not reply.gm_addressed
            and reply.audience_ids == source.audience_ids
            and reply.cast_controllers == source.cast_controllers
        ):
            return decision
    return None


def has_pending_point(
    c: Connection,
    observer: "DirectorObservationService",
    scene: Scene,
) -> bool:
    state = observer._state(c, scene["id"])
    return any(
        entry.answer is None
        for entry in decisions(c, observer, scene, state, _pilots(c, observer, scene, state))
    )


def composer_projection(
    c: Connection,
    observer: "DirectorObservationService",
    scene: Scene,
    viewer: GuildViewer,
) -> tuple[list[dict[str, Any]], dict[tuple[str, int], dict[str, Any]]]:
    """Only the sender and decision owner get the composer metadata."""
    state = observer._state(c, scene["id"])
    pilots = _pilots(c, observer, scene, state)
    own = next((ref for ref, v in pilots.items() if v.controller == viewer.user_id), None)
    if viewer.ai_pilot or own is None:
        return [], {}
    choices = [
        {"actor": ref.model_dump(mode="json"), "label": v.label}
        for ref, v in pilots.items()
        if ref != own
    ]
    projection: dict[tuple[str, int], dict[str, Any]] = {}
    for record in decisions(c, observer, scene, state, pilots):
        key = (record.turn.source_id, record.turn.revision)
        if own == record.author:
            projection[key] = {"reserve_point_for": record.recipient.model_dump(mode="json")}
        elif own == record.recipient and record.answer is None:
            projection[key] = {"may_answer_point": True}
    return choices, projection
