"""One preauthorized ordinary NPC radio check in the offline Director rehearsal."""

import json
from typing import Any

import sqlalchemy as sa
from sqlalchemy import Connection

from girlframe.ai.observation import ObservationPolicy, ReviewBatch
from girlframe.database import tables as t
from girlframe.engine.ai_pilot_intake import is_ai_pilot_id
from girlframe.engine.m3_actor_state import ActorRef
from girlframe.services.activity_dialogue import has_delivered_reply
from girlframe.services.director_context import DirectorContextService
from girlframe.services.director_initiative import DirectorInitiative
from girlframe.services.director_npc_delivery import NpcDeliveryService
from girlframe.services.m2_state import load_state
from girlframe.services.onboarding import WorkflowError
from girlframe.services.read_only_bot import GuildViewer
from girlframe.services.scene_safety import EVENT as SCENE_SAFETY

GRANT = "director.synthetic_radio_check"
REPLY = "I hear you."


class NpcRadioCheck:
    def __init__(self, context: DirectorContextService):
        self.delivery = NpcDeliveryService(context)
        self.initiative = DirectorInitiative(context)
        self.observer, self.store = context.observations, context.store

    def _scope(
        self, c: Connection, scene: str, owner: int, npc: ActorRef, pilot: ActorRef
    ) -> dict[str, Any]:
        if not self.observer.synthetic or not self.observer.activity_shadow:
            raise WorkflowError("SYNTHETIC_ONLY: use an offline Activity rehearsal.")
        row = self.delivery._scope(c, scene)
        self.observer.game.unpaused(c)
        self.observer.game.scene_unpaused(c, scene)
        state = self.observer._state(c, scene)
        lock = self.observer.game.lock(c, row["channel_id"])
        canon = load_state(c, self.store.campaign_id)
        roles = self.initiative._alternate_roles(c, row)
        role = roles.get(npc)
        views = self.delivery.knowledge._actor_views(c, row)
        cast = {view.ref: view for view in views}
        contact = (
            next((x for x in canon.world.npcs if x.id == npc.entity), None) if canon.world else None
        )
        if (
            state.policy.scope != "synthetic_only"
            or state.policy.quiet_seconds < ObservationPolicy().quiet_seconds
            or (lock and lock["state"] != "released")
            or npc.kind != "npc"
            or role is None
            or role.controller != owner
            or not (control := self.initiative._delegated(c, row, role))
            or contact is None
            or not contact.alive
            or not contact.revealed
            or contact.captive_of is not None
            or contact.source_kind is not None
            or {"director", "prisoner", "handler"}.intersection(contact.jobs)
            or cast[npc].rules != "npc"
            or sum(v.label.casefold() == cast[npc].label.casefold() for v in views) != 1
            or pilot.kind != "pilot"
            or pilot not in cast
            or not cast[pilot].alive
            or cast[pilot].offstage_source
            or cast[pilot].controller == owner
            or is_ai_pilot_id(cast[pilot].controller)
        ):
            raise WorkflowError("RADIO_SCOPE: require a delegated contact and a present Pilot.")
        return {
            "scene": scene,
            "npc": npc.model_dump(mode="json"),
            "pilot": pilot.model_dump(mode="json"),
            "author": str(cast[pilot].controller),
            "control": control,
            "consent": state.consent_generation,
            "call": f"{cast[npc].label}, radio check?",
            "reply": REPLY,
        }

    def allow_once(
        self, owner: GuildViewer, key: str, scene: str, npc: ActorRef, pilot: ActorRef
    ) -> dict[str, Any]:
        """Trusted fixture setup by the controller. Disabling delegation revokes this grant."""

        def authorize(c: Connection) -> None:
            self.observer._scene(c, scene, owner)
            self._scope(c, scene, owner.user_id, npc, pilot)

        def operation(c: Connection) -> dict[str, Any]:
            scope = self._scope(c, scene, owner.user_id, npc, pilot)
            row = self.observer._scene(c, scene)
            state = self.observer._state(c, scene)
            if state.sequence != state.reviewed_sequence:
                raise WorkflowError("RADIO_BUSY: finish outstanding review before the check.")
            # Only the very next unedited input may advance this snapshot.
            expected = state.model_copy(update={"generation": state.generation + 1})
            return dict(
                **scope, sequence=state.sequence + 1, guard=self.observer._guard(c, row, expected)
            )

        return self.store._write(
            owner,
            key,
            GRANT,
            {"scene": scene, "npc": npc.token, "pilot": pilot.token},
            operation,
            authorize=authorize,
        )

    def _on_review(self, c: Connection, batch: ReviewBatch) -> None:
        """Run only inside successful non-model review, alongside the durable frontier."""
        if not self.observer.synthetic or batch.reason != "quiet" or len(batch.inputs) != 1:
            return
        (source,) = batch.inputs
        if (
            source.kind != "message"
            or source.source_revision != 1
            or source.actor.kind != "pilot"
            or source.fictional_channel != "comms"
            or source.gm_addressed
            or source.covers_turn
            or not source.text
            or not source.text.endswith(", radio check?")
        ):
            return
        events = t.events
        scene, campaign = batch.scene_id, self.store.campaign_id
        # A Stop supersedes an earlier grant even after the scene resumes.
        latest = c.execute(
            sa.select(events.c.id, events.c.kind, events.c.actor_id, events.c.payload_json)
            .where(
                events.c.campaign_id == campaign,
                events.c.kind.in_((GRANT, SCENE_SAFETY)),
                sa.func.json_extract(events.c.payload_json, "$.scene") == scene,
            )
            .order_by(events.c.seq.desc())
            .limit(1)
        ).first()
        if not latest or latest.kind != GRANT:
            return
        grant = json.loads(latest.payload_json)
        if (
            grant["sequence"] != source.sequence
            or grant["guard"] != batch.guard_digest
            or source.text != grant["call"]
            or source.author_id != grant["author"]
            or has_delivered_reply(c, campaign, scene, source.source_id)
        ):
            return
        # Opening a manual reaction reserves the source, even before approval.
        shadow = t.director_context["shadow"]
        if c.scalar(
            sa.select(shadow.c.id)
            .where(
                shadow.c.campaign_id == campaign,
                shadow.c.scene_id == scene,
                sa.func.json_extract(shadow.c.body_json, "$.record_type") == "reaction_request",
                sa.func.json_extract(shadow.c.body_json, "$.packet.source_id") == source.source_id,
            )
            .limit(1)
        ):
            return
        actor = ActorRef.model_validate(grant["npc"])
        try:
            scope = self._scope(c, scene, int(latest.actor_id), actor, source.actor)
            if any(grant[k] != value for k, value in scope.items()):
                return
            row = self.observer._scene(c, scene)
            views = self.delivery.knowledge._actor_views(c, row)
            comms = self.initiative._recent_comms(c, row, views)
            if (
                self.initiative._reply_source(c, scene, load_state(c, campaign), actor, comms)
                != source
            ):
                return
            plan = self.delivery.plan(
                c,
                scene,
                {
                    "actor": grant["npc"],
                    "source_id": source.source_id,
                    "activity_alternate_dialogue": scope["control"],
                },
                {"kind": "DIALOGUE", "text": REPLY, "cited_references": ()},
                (source.actor,),
            )
        except WorkflowError:
            # Optional speech loses its authority without blocking ordinary review.
            return
        plan.update(radio_grant=latest.id, review_run=batch.run_id)
        self.delivery._save_delivery(
            c, scene, "npc-delivery:radio:" + source.source_id, plan, REPLY, ()
        )
