"""Explicitly consented ordinary-room wakeups for the native Pilot worker."""

import json
import logging
import sqlite3
from functools import partial
from threading import RLock
from uuid import uuid4

import sqlalchemy as sa
from activity_live_sol import PilotComms, PilotObservation
from activity_pilot_worker import PilotBinding
from pydantic import ValidationError
from scene_questions import Listener, addressed_person

from girlframe.ai.addressee import turn_address
from girlframe.ai.observation import Observation, ObservationPolicy
from girlframe.ai.pilot_initiative import pilot_initiative
from girlframe.database import tables as t
from girlframe.services.activity_pilot_queue import ATTEMPT, BACKGROUND_SOURCE, PilotQueue, T
from girlframe.services.confirmed_ai_pilots import native_ai_portrayals
from girlframe.services.director_knowledge import DirectorKnowledgeService
from girlframe.services.director_observation import _digest
from girlframe.services.m2_state import load_state
from girlframe.services.m3_scene_requisitions import audience as protected_audience
from girlframe.services.onboarding import WorkflowError
from girlframe.services.scene_safety import EVENT

LOG = logging.getLogger(__name__)


def addressed_actor(text, views):
    """An ambiguous address must not fall through to another Pilot."""
    return turn_address(text, [(v.label, v.ref.token) for v in views])


class BackgroundObservation(PilotObservation):
    reviewed_scope = "background_activity_pilots"

    def _activity_event(self, *, reviewed=False):
        return "activity.background_pilots_policy"

    def _policy_for_scene(self, policy):
        return ObservationPolicy(
            mode=policy.mode,
            scope=self.reviewed_scope,
            retention_ref="background-activity-pilots-v1",
        )


class BackgroundPilots(PilotComms):
    def __init__(self, context, setup, relay_channel, pilots, *, fresh_only=False):
        super().__init__(context, setup, relay_channel, pilots)
        # Serialize the ordinary room receipt and short native authorization/commit
        # across the two stores. Never hold this lock during a provider request.
        self.floor = RLock()
        # Reconnecting a worker must never pick up an earlier session's cues.
        # Only captures made by this binding can pass its claim and commit checks.
        self.capture_epoch = uuid4().hex if fresh_only else None
        self.knowledge = DirectorKnowledgeService(context)

    def settings(self, c, viewer, row):
        if protected_audience(c, self.context.store, row["id"]) is not None:
            raise WorkflowError("Background AI Pilots require a shared scene.")
        return super().settings(c, viewer, row)

    def room_post(self, viewer, key, data, *, pilot_mode):
        with self.floor:
            return self.setup.perform(
                viewer,
                key,
                "room-post",
                data,
                pilot_mode=pilot_mode,
                after_dialogue=lambda entry: self.capture(
                    viewer, data["target"], data["text"], entry
                ),
            )

    def _guard(self, c, row, state):
        stop = c.scalar(
            sa.select(sa.func.max(t.events.c.seq)).where(
                t.events.c.campaign_id == self.context.store.campaign_id,
                t.events.c.kind == EVENT,
                sa.func.json_extract(t.events.c.payload_json, "$.scene") == row["id"],
            )
        )
        guard = (self.observer._guard(c, row, state), stop)
        return _digest((*guard, self.capture_epoch) if self.capture_epoch else guard)

    def capture(self, viewer, room, text, entry, *, followup=None):
        text = text.strip()
        if viewer.ai_pilot or len(text) > 1000:
            return
        observer = self.observer
        store = self.context.store
        try:
            if self.setup.records.narrative_room(room):
                return
            with store.transaction() as c:
                if not observer._activity_policy(c)["enabled"]:
                    return
                row = self.scene(c, viewer, room)
                if not self.settings(c, viewer, row)["ready"]:
                    return
                row, state, actor = observer._authorize_input(c, viewer, row["id"], "pilot")
                observer.game.unpaused(c)
                observer.game.scene_unpaused(c, row["id"])
                views = self.knowledge._actor_views(c, row)
                cast = {item.ref.token: item.controller for item in views}
                if cast.get(actor.token) != viewer.user_id:
                    return
                if followup and (followup.scene != row["id"] or followup.token not in cast):
                    return
                source = Observation(
                    sequence=state.sequence + 1,
                    generation=state.generation + 1,
                    source_id=BACKGROUND_SOURCE + str(entry),
                    source_revision=1,
                    kind="message",
                    author_id=str(viewer.user_id),
                    actor=actor,
                    accepted_at=store.clock(),
                    audience_ids=tuple(
                        sorted(str(participant) for participant in row["participants"])
                    ),
                    cast_controllers=cast,
                    text=text,
                    fictional_channel="comms",
                )
                observer._append(c, row["id"], state, source)
                guard = self._guard(c, row, observer._state(c, row["id"]))
                recipient = addressed_actor(text, views)
                if (
                    recipient is None
                    and addressed_person(text, load_state(c, store.campaign_id)) is not None
                ):
                    # A character outside this scene cannot yield a turn to a substitute.
                    recipient = ""
                if followup and recipient is None:
                    recipient = followup.token
                c.execute(
                    T.insert().values(
                        campaign_id=store.campaign_id,
                        scene_id=row["id"],
                        id=source.source_id,
                        body_json=json.dumps(
                            {"guard": guard, "recipient": recipient, "inferred": bool(followup)}
                        ),
                    )
                )
                if recipient == "" and "?" in text:
                    return Listener("held", "", "", row["id"])
                if recipient is None or any(a.token == recipient for a in self.roster(c)):
                    label = next((v.label for v in views if v.ref.token == recipient), "")
                    identity = ATTEMPT + _digest(
                        (store.campaign_id, row["id"], row["binding_event"], source.source_id)
                    )
                    return Listener(
                        "pilot",
                        recipient or "",
                        label,
                        row["id"],
                        identity,
                        direct=recipient is not None and followup is None,
                    )
        except (WorkflowError, ValidationError):
            # The ordinary human post already committed. It remains valid with no AI wakeup.
            return
        except (sa.exc.SQLAlchemyError, sqlite3.Error):
            LOG.warning("Could not record the background Pilot opportunity.")

    def background_bindings(self, c, row, actors, choose, ready):
        channel, scene = int(row["channel_id"]), row["id"]
        room = (
            "relay"
            if channel == self.relay_channel and not self.setup.relay_reserved_for_introduction(c)
            else self.setup.records.bound_rooms().get(channel, (None, None))[0]
        )
        if (
            room is None
            or self.setup.records.narrative_room(room)
            or protected_audience(c, self.context.store, scene) is not None
        ):
            return ()

        def room_head():
            entry = self.setup.records.latest_dialogue(room)
            return None if entry is None else BACKGROUND_SOURCE + str(entry)

        eligible = [actor for actor in actors if int(actor.entity) in row["participants"]]
        if not eligible:
            return ()

        def priority(connection, actor):
            last = (
                connection.scalar(
                    sa.select(sa.func.max(claim_sequence)).where(
                        *claims, claim_actor == actor.entity
                    )
                )
                or 0
            )
            return last, actor.entity

        def current(connection, scene_row, source, actor):
            if (
                room_head() != source.source_id
                or protected_audience(connection, self.context.store, scene) is not None
            ):
                return False
            raw = connection.scalar(
                sa.select(T.c.body_json).where(
                    T.c.campaign_id == self.context.store.campaign_id,
                    T.c.scene_id == scene,
                    T.c.id == source.source_id,
                )
            )
            if not raw:
                return False
            receipt = json.loads(raw)
            state = self.observer._state(connection, scene)
            if receipt["guard"] != self._guard(connection, scene_row, state):
                return False
            if receipt["recipient"] is not None:
                return receipt["recipient"] == actor.token
            owner = connection.scalar(
                sa.select(claim_actor).where(
                    *claims,
                    sa.func.json_extract(T.c.body_json, "$.turn.source_id") == source.source_id,
                )
            )
            if owner is not None:
                return owner == actor.entity
            # Recheck fairness inside the claim transaction, independent of
            # resolver order. WAIT and uncertain attempts also count as turns.
            ages = {candidate: priority(connection, candidate) for candidate in eligible}
            order = sorted(eligible, key=ages.__getitem__)
            if len(order) == 1 or ages[order[0]][0] != ages[order[1]][0]:
                return actor == order[0]
            # A fresh shared cue can break a tie among equally rested Pilots.
            # Never jump someone who has waited longer, or override a named listener.
            oldest = ages[order[0]][0]
            profiles = native_ai_portrayals(connection, self.context.store)
            for candidate in order:
                if ages[candidate][0] != oldest:
                    break
                proof = profiles.get(candidate)
                if proof and pilot_initiative(
                    proof.profile.pilot_portrayal, source.source_id, source.text or ""
                ):
                    return actor == candidate
            return actor == order[0]

        queue = PilotQueue(
            self.context, scene, eligible[0], background=partial(current, actor=eligible[0])
        )
        claims = (
            *queue.records(row["binding_event"]),
            sa.func.json_extract(T.c.body_json, "$.state") == "claimed",
        )
        claim_actor = sa.func.json_extract(T.c.body_json, "$.actor.entity")
        claim_sequence = sa.func.json_extract(T.c.body_json, "$.source_sequence")

        return tuple(
            PilotBinding(
                self.context,
                scene,
                actor,
                choose,
                basic_plays=True,
                chooser_ready=ready,
                background=lambda c, row, source, actor=actor: current(c, row, source, actor),
                floor=lambda: self.floor,
                room_head=room_head,
            )
            for actor in sorted(eligible, key=lambda actor: actor.entity)
        )

    def _includes_entry(self, entry):
        # The ordinary room already contains each human post. Filter its
        # observation copy before the merged transcript applies its row limit.
        return entry["id"].startswith("npc-delivery:activity-pilot:")

    def transcript(self, viewer, room, transcript):
        result = super().transcript(viewer, room, transcript)
        if result is transcript or "pilot_settings" not in result:
            return result
        return transcript | {
            "pilot_background_settings": result["pilot_settings"],
            "entries": result["entries"],
        }
