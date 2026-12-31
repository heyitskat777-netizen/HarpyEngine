"""Current, native-owned opportunities for the bounded Activity Pilot worker."""

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

import sqlalchemy as sa
from sqlalchemy import Connection

from girlframe.ai.observation import Observation, SceneTurn
from girlframe.database import tables as t
from girlframe.engine.ai_pilot_intake import AI_PILOT_ID_MIN
from girlframe.engine.m3_actor_state import ActorRef
from girlframe.services.activity_dialogue import floor_claims, has_delivered_reply
from girlframe.services.activity_human_floor import has_pending_point, point_closure, point_response
from girlframe.services.confirmed_ai_pilots import ConfirmedAIPilot, native_ai_portrayals
from girlframe.services.director_context import DirectorContextService
from girlframe.services.director_knowledge import DirectorKnowledgeService
from girlframe.services.director_observation import _digest
from girlframe.services.onboarding import WorkflowError
from girlframe.services.scene_safety import EVENT

RECORD = "activity_pilot_wake"
ATTEMPT = "activity-pilot:"
BACKGROUND_SOURCE = "activity-dialogue:"
T = t.director_context["shadow"]
INPUTS = t.director["inputs"]


@dataclass(frozen=True)
class Epoch:
    binding: str
    enrollment: str
    policy: int
    consent: int
    activity: int
    scene_stop: int | None
    campaign_stop: int | None
    cast: tuple[tuple[str, int], ...]


@dataclass(frozen=True)
class Cue:
    epoch: Epoch
    turn: SceneTurn
    sequence: int
    burst: int
    guard: str
    direct: bool
    heard: str
    author: ActorRef
    voice: str


class PilotQueue:
    def __init__(
        self,
        context: DirectorContextService,
        scene: str,
        actor: ActorRef,
        *,
        background: Callable[[Connection, dict[str, Any], Observation], bool] | None = None,
        source_filter: Callable[[Connection, dict[str, Any], Observation], bool] | None = None,
    ) -> None:
        self.context, self.scene, self.actor = context, scene, actor
        self.background = background
        self.source_filter = source_filter
        self.observer, self.store = context.observations, context.store
        self.knowledge = DirectorKnowledgeService(context)

    def scope(self, c: Connection) -> tuple[dict[str, Any], Epoch, ConfirmedAIPilot]:
        row = self.observer._scene(c, self.scene)
        state = self.observer._state(c, self.scene)
        enrolled = native_ai_portrayals(c, self.store).get(self.actor)
        views = {x.ref: x.controller for x in self.knowledge._actor_views(c, row)}
        game = self.observer.game
        game.unpaused(c)
        game.scene_unpaused(c, self.scene)
        if (
            not self.store.managed_activity
            or self.actor.kind != "pilot"
            or enrolled is None
            or enrolled.controller is not None
            or views.get(self.actor) != int(self.actor.entity)
            or state.policy.mode != "shadow"
            or state.activity_epoch is None
            or not self.observer._consented(c, row, state)
        ):
            raise WorkflowError("PILOT_SCOPE: active native Pilot and current consent required.")
        event = t.events
        scoped = sa.select(sa.func.max(event.c.seq)).where(
            event.c.campaign_id == self.store.campaign_id
        )
        stop = c.scalar(
            scoped.where(
                event.c.kind == EVENT,
                sa.func.json_extract(event.c.payload_json, "$.scene") == self.scene,
            )
        )
        global_stop = c.scalar(scoped.where(event.c.kind == "safety.changed"))
        return (
            row,
            Epoch(
                row["binding_event"],
                enrolled.confirmation,
                state.policy_revision,
                state.consent_generation,
                state.activity_epoch,
                stop,
                global_stop,
                tuple(sorted((ref.token, controller) for ref, controller in views.items())),
            ),
            enrolled,
        )

    def records(self, binding: str) -> tuple[sa.ColumnElement[bool], ...]:
        return (
            T.c.campaign_id == self.store.campaign_id,
            T.c.scene_id == self.scene,
            T.c.id.like(ATTEMPT + "%"),
            sa.func.json_extract(T.c.body_json, "$.record_type") == RECORD,
            sa.func.json_extract(T.c.body_json, "$.binding") == binding,
            sa.func.coalesce(sa.func.json_extract(T.c.body_json, "$.background"), 0)
            == int(self.background is not None),
        )

    def comms(self) -> tuple[sa.ColumnElement[bool], ...]:
        return (
            INPUTS.c.kind == "message",
            sa.func.json_extract(INPUTS.c.body_json, "$.fictional_channel") == "comms",
            sa.cast(INPUTS.c.owner_id, sa.BigInteger) < AI_PILOT_ID_MIN,
            INPUTS.c.source_id.startswith(BACKGROUND_SOURCE)
            if self.background is not None
            else ~INPUTS.c.source_id.startswith(BACKGROUND_SOURCE),
        )

    def identity(self, epoch: Epoch, turn: SceneTurn) -> str:
        # Not actor-local: a second actor/worker cannot consume the same cue.
        return ATTEMPT + _digest(
            (self.store.campaign_id, self.scene, epoch.binding, turn.source_id)
        )

    def find(self, c: Connection, identity: str) -> dict[str, Any] | None:
        body = c.scalar(
            sa.select(T.c.body_json).where(
                T.c.campaign_id == self.store.campaign_id,
                T.c.scene_id == self.scene,
                T.c.id == identity,
            )
        )
        return json.loads(body) if body else None

    def save(self, c: Connection, identity: str, record: dict[str, Any]) -> None:
        # The existing Director journal is append-only, including claims.
        c.execute(
            T.insert().values(
                campaign_id=self.store.campaign_id,
                scene_id=self.scene,
                id=identity,
                body_json=json.dumps(record, sort_keys=True),
            )
        )

    def head(self, c: Connection, *, closure: bool = False) -> Cue | None:
        row, epoch, enrolled = self.scope(c)
        st = self.observer._state(c, self.scene)
        frontier = (
            c.scalar(
                sa.select(sa.func.max(sa.func.json_extract(T.c.body_json, "$.frontier"))).where(
                    *self.records(epoch.binding)
                )
            )
            or 0
        )
        raw = c.scalar(
            self.observer._pending(self.scene, int(frontier), include_handled=True)
            .with_only_columns(INPUTS.c.body_json)
            .where(*self.comms())
            .order_by(
                INPUTS.c.sequence.desc()
                if self.background or self.source_filter
                else INPUTS.c.sequence
            )
            .limit(1)
        )
        if not raw:
            return None
        source = Observation.model_validate_json(raw)
        if self.background and (
            not self.background(c, row, source)
            or self.store.clock() > source.accepted_at + st.policy.max_age_seconds
            or has_pending_point(c, self.observer, row)
        ):
            return None
        if self.source_filter and (
            not self.source_filter(c, row, source)
            or self.store.clock() > source.accepted_at + st.policy.max_age_seconds
            or has_pending_point(c, self.observer, row)
        ):
            return None
        turn = SceneTurn(source_id=source.source_id, revision=source.source_revision)
        ident = self.identity(epoch, turn)

        cast = dict(epoch.cast)
        if (
            source.actor.kind != "pilot"
            or source.gm_addressed
            or source.author_id == str(self.store.policy.application_id)
            or cast.get(source.actor.token) != int(source.author_id)
            or source.cast_controllers != cast
            or not {source.author_id, self.actor.entity} <= set(source.audience_ids)
        ):
            return None
        npc, covered = floor_claims(c, self.store.campaign_id, self.scene, (source,), cast)
        direct = source.covers_turn is not None and point_response(c, self.observer, row, source)
        if source.source_id in npc or has_delivered_reply(
            c, self.store.campaign_id, self.scene, source.source_id
        ):
            return None
        if source.source_id in covered and not direct:
            decision = point_closure(c, self.observer, row, source)
            if closure and decision and decision.answer_event:
                self.save(
                    c,
                    ident + ":outcome",
                    {
                        "record_type": RECORD,
                        "binding": epoch.binding,
                        "frontier": source.sequence,
                        "turn": turn.model_dump(mode="json"),
                        "state": "human_closed",
                        "background": self.background is not None,
                        "answer_event": decision.answer_event,
                    },
                )
            return None
        if source.covers_turn is not None and not direct:
            return None
        if st.last_input_at is None or self.store.clock() < st.last_input_at + max(
            120, st.policy.quiet_seconds
        ):
            return None
        burst = int(
            c.scalar(
                sa.select(sa.func.max(INPUTS.c.sequence)).where(
                    INPUTS.c.campaign_id == self.store.campaign_id,
                    INPUTS.c.scene_id == self.scene,
                    *self.comms(),
                )
            )
            or 0
        )
        if not direct and c.scalar(
            sa.select(T.c.id)
            .where(
                *self.records(epoch.binding),
                sa.func.json_extract(T.c.body_json, "$.initiative_burst") == burst,
            )
            .limit(1)
        ):
            return None
        heard = self.knowledge.heard(c, self.scene, source.source_id, self.actor)
        if len(heard) != 1:
            return None
        return Cue(
            epoch,
            turn,
            source.sequence,
            burst,
            self.observer._guard(c, row, st),
            bool(direct),
            heard[0],
            source.actor,
            enrolled.profile.voice,
        )

    def claim(
        self,
        *,
        recover_open: Callable[[Connection, str, Cue, dict[str, Any], dict[str, Any]], bool]
        | None = None,
    ) -> tuple[str, Cue] | None:
        with self.store.transaction() as c:
            cue = self.head(c, closure=True)
            if cue is None:
                return None
            ident = self.identity(cue.epoch, cue.turn)
            prior = self.find(c, ident)
            if prior is not None:
                # A new comms burst invalidates the previous chooser's exact Cue in
                # require(). Never reissue it or infer whether a delivery succeeded.
                # Retire only this source, under the same writer lock as claim().
                # Pre-upgrade claims lack a burst; fence them only behind later input.
                observed = prior.get("observed_through", cue.sequence)
                if (
                    type(observed) is int
                    and cue.sequence <= observed <= cue.burst
                    and (recover_open is not None or observed < cue.burst)
                    and prior.get("record_type") == RECORD
                    and prior.get("state") == "claimed"
                    and prior.get("binding") == cue.epoch.binding
                    and prior.get("actor") == self.actor.model_dump(mode="json")
                    and prior.get("turn") == cue.turn.model_dump(mode="json")
                    and self.find(c, ident + ":outcome") is None
                    and self.find(c, ident + ":held") is None
                ):
                    if recover_open is not None and "observed_through" in prior:
                        intent = self.find(c, ident + ":open-intent")
                        if intent and recover_open(c, ident, cue, prior, intent):
                            return None
                    if observed == cue.burst:
                        return None
                    self.save(
                        c,
                        ident + ":held",
                        prior
                        | {
                            "state": "held",
                            "reason": "newer_input_without_outcome",
                            "frontier": cue.sequence,
                        },
                    )
                return None
            self.save(
                c,
                ident,
                {
                    "record_type": RECORD,
                    "binding": cue.epoch.binding,
                    "state": "claimed",
                    "background": self.background is not None,
                    "source_sequence": cue.sequence,
                    "observed_through": cue.burst,
                    "actor": self.actor.model_dump(mode="json"),
                    "turn": cue.turn.model_dump(mode="json"),
                },
            )
            return ident, cue

    def require(self, c: Connection, ident: str, cue: Cue) -> dict[str, Any]:
        row = self.find(c, ident)
        if (
            not row
            or row["state"] != "claimed"
            or row["actor"] != self.actor.model_dump(mode="json")
            or row["turn"] != cue.turn.model_dump(mode="json")
            or row["binding"] != cue.epoch.binding
            or self.head(c) != cue
        ):
            raise WorkflowError("PILOT_STALE: the original native opportunity changed.")
        return row

    def finish(
        self,
        c: Connection,
        ident: str,
        cue: Cue,
        row: dict[str, Any],
        kind: Literal[
            "SAY",
            "SENSORS",
            "WAIT",
            "OPEN",
            "KEEP",
            "ENGAGE",
            "FLIRT",
            "RECEIVE",
            "BENEATH",
            "DIVE",
            "DEFEAT",
            "FOLLOW_THROUGH",
            "REJECT_TAG",
            "OFF_DUTY",
            "VOID_OBSERVE",
            "CONVERSE",
            "ADVISE",
            "ATTACK",
            "END_TURN",
        ],
        **details: Any,
    ) -> None:
        self.save(
            c,
            ident + ":outcome",
            row
            | {
                "state": "done",
                "frontier": cue.sequence,
                "decision": kind,
                "initiative_burst": cue.burst if kind != "WAIT" and not cue.direct else None,
            }
            | details,
        )
