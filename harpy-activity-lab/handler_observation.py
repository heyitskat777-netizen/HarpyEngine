"""Signed authority for the original Handler's bounded Void Observation selections."""

import json

import sqlalchemy as sa
from ordinary_handler_reply import ObservationDecision, ObservationPrompt
from signed_handler_selection import SignedHandlerSelection, canonical_roll_event

from girlframe.database import tables as t
from girlframe.discord_adapter.m3_observation import LABELS
from girlframe.engine import m3_observation as rules
from girlframe.engine.m3_off_duty import Period
from girlframe.services.handler_setup import HandlerService
from girlframe.services.m3_access import Access
from girlframe.services.m3_observation import ObservationService, work_id
from girlframe.services.m3_play_support import periods
from girlframe.services.onboarding import WorkflowError
from girlframe.services.read_only_bot import GuildViewer

RULE = "play.basic.void_observation"
NATIVE = "handler-observation:"
# Selection creates pending work. Effects requiring loss, disclosure or hidden-branch
# adjudication remain in the existing manual path.
SUPPORTED = frozenset({"assigned_observer", "medical_probing", "hospital_stay"})


class HandlerObservations(SignedHandlerSelection):
    namespace = "observation"
    native_key = NATIVE
    decision_type = ObservationDecision
    release_action = "release"

    def __init__(self, handler):
        super().__init__(handler)
        self.observation = ObservationService(periods(self.game))

    def resource(self, period, viewer):
        return work_id(period, viewer.user_id, self.bot.user_id)

    def public_id(self, identity):
        return identity.partition(":")[0]

    def options(self, scope):
        return {
            "count": scope["count"],
            "options": [LABELS[value] for value in scope["options"]],
        }

    def receipt_id(self, receipt):
        return receipt["id"]

    def prompt(self, scope):
        return ObservationPrompt(tuple(scope["options"]), scope["count"])

    def allowed(self, packet, choice):
        return choice in packet.selections()

    def file(self, identity, scope, choice, guard):
        with self.store.source_guard(guard):
            self.observation.select(
                self.bot,
                NATIVE + identity,
                scope["period"],
                scope["period_revision"],
                scope["game_revision"],
                scope["pilot"],
                self.prompt(scope).selections()[choice],
            )

    def _pending(self, c, viewer):
        work, period = t.m3["m3_required_work"], t.m3["m3_off_duty"]
        return c.scalars(
            sa.select(work.c.id)
            .distinct()
            .join(
                period,
                sa.and_(
                    period.c.campaign_id == work.c.campaign_id, period.c.id == work.c.off_duty_id
                ),
            )
            .where(
                period.c.phase == "active",
                work.c.campaign_id == self.store.campaign_id,
                work.c.kind == "observation_choice",
                work.c.state == "pending",
                work.c.subject_id == str(viewer.user_id),
                work.c.owner_id == str(self.bot.user_id),
            )
        ).all()

    def _observer_available(self, c, state, access):
        try:
            access.authorize(c, self.bot, "world")
        except WorkflowError:
            return False
        return state.world is not None and any(
            npc.alive
            and npc.captive_of is None
            and set(npc.jobs).intersection(("handler", "guard"))
            and npc.revealed
            and ("director" not in npc.jobs or npc.controller != self.bot.user_id)
            and HandlerService(self.store)._member(c, npc.controller)
            for npc in state.world.npcs
        )

    def _source(self, c, period, progress, observation, row, activation, pilot):
        action = self.game.action(c, progress.action_id)
        data = action["data"]
        if (
            action["actor_id"] != str(pilot)
            or action["state"] != "complete"
            or data.get("play") != "void_observation"
            or data.get("m3", {}).get("period_id") != period.id
            or data.get("m3_finished") is not True
            or data.get("result", {}).get("total") != progress.roll.total
            or not data.get("receipt")
            or data.get("private_audience")
        ):
            raise WorkflowError("Recover the original completed Observation roll.")
        rolled = canonical_roll_event(c, self.store.campaign_id, action, pilot)
        if rolled != progress.reward_source_event:
            raise WorkflowError("Recover the original period's canonical Observation receipt.")
        event = t.events
        proofs = {
            item.id: item
            for item in c.execute(
                sa.select(
                    event.c.id, event.c.seq, event.c.kind, event.c.actor_id, event.c.payload_json
                ).where(
                    event.c.campaign_id == self.store.campaign_id,
                    event.c.id.in_((activation, observation.source_event, rolled, row["event_id"])),
                )
            )
        }
        activated, ordered, raw, finished = (
            proofs.get(ref)
            for ref in (activation, observation.source_event, rolled, row["event_id"])
        )
        if (
            len(proofs) != 4
            or ordered.kind != "m3.observation_ordered"
            or ordered.actor_id != str(period.handler)
            or json.loads(ordered.payload_json).get("period_id") != period.id
            or not activated.seq < ordered.seq < raw.seq < finished.seq
            or json.loads(finished.payload_json).get("action_id") != action["id"]
        ):
            raise WorkflowError("Recover the original Handler order and final choice receipt.")
        history = t.m3["m3_off_duty_history"]
        snapshots = {
            source: Period.model_validate_json(body).progress.get(str(pilot))
            for source, body in c.execute(
                sa.select(history.c.event_id, history.c.body_json).where(
                    history.c.campaign_id == self.store.campaign_id,
                    history.c.id == period.id,
                    history.c.event_id.in_((ordered.id, finished.id)),
                )
            )
        }
        placed, final = snapshots.get(ordered.id), snapshots.get(finished.id)
        if (
            placed is None
            or placed.observation is None
            or placed.observation.source_event != observation.source_event
            or final is None
            or final.roll != progress.roll
            or final.action_id != action["id"]
            or final.observation is None
            or final.observation.source_event != observation.source_event
        ):
            raise WorkflowError("Recover the exact Pilot order and final Observation snapshot.")
        return action, rolled

    def _scope(self, c, db, identity, pilot):
        row = self.observation._row(c, identity)
        if (
            row["state"] != "pending"
            or row["kind"] != "observation_choice"
            or row["owner_id"] != str(self.bot.user_id)
            or row["subject_id"] != str(pilot)
            or not row["off_duty_id"]
            or identity != work_id(row["off_duty_id"], pilot, self.bot.user_id)
        ):
            raise WorkflowError("Recover the original private Observation selection.")
        state, persona, control = self.handler._actor(c)
        epoch = self.handler._enabled(c, db)
        access = Access(self.store)
        access.authorize(c, self.bot, "missions")
        access.authorize(c, self.bot, "plays")
        if not access.activity_specialist_enabled(RULE):
            raise WorkflowError(
                "This managed Void Observation grant requires exact scoped approval."
            )
        period, _ = self.observation.cycle._current(c, self.bot, row["off_duty_id"], state.revision)
        viewer = GuildViewer(pilot, self.store.policy.guild_id, True, False)
        self.game.authorize(c, viewer, game=False)
        self.observation.cycle._original(c, period, state, pilot)
        if period.phase != "active" or period.handler != self.bot.user_id:
            raise WorkflowError("Recover the active period under the original Handler.")
        try:
            progress, observation = rules.context(period, pilot)
            native, count = rules.choices(period, pilot, period.handler)
        except ValueError as error:
            raise WorkflowError(str(error)) from None
        stored_grant = json.loads(row["body_json"])
        if (
            count not in (1, 2)
            or stored_grant.get("count") != count
            or observation.suspects_hiding
            or observation.hiding_review_event is not None
            or progress.roll.adjudication is not None
            or not progress.action_id
            or not progress.reward_source_event
            or stored_grant.get("observation_source") != observation.source_event
        ):
            raise WorkflowError("This Observation needs its original manual decision.")
        eligible = (
            SUPPORTED
            if self._observer_available(c, state, access)
            else (SUPPORTED - {"assigned_observer"})
        )
        options = [value for value in native if value in eligible]
        if len(options) < count:
            raise WorkflowError("The eligible private options do not fill this native selection.")
        action, rolled = self._source(
            c, period, progress, observation, row, persona.source_event, pilot
        )
        self.game.action_characters(c, action, state)
        self.game.unpaused(c)
        scene = action["scene_id"]
        if scene:
            self.game.scene_unpaused(c, scene)
        review = self.store.policy.m3_approval
        return {
            "period": period.id,
            "period_revision": period.revision,
            "game_revision": state.revision,
            "work_revision": row["revision"],
            "pilot": pilot,
            "character": period.character_ids[str(pilot)],
            "order": observation.source_event,
            "action": action["id"],
            "action_revision": action["revision"],
            "roll": rolled,
            "final": row["event_id"],
            "activation": persona.source_event,
            "control": control,
            "stop": self.handler._stop_revision(c, scene),
            "epoch": epoch,
            "review": [review.registry_sha256, review.reference],
            "count": count,
            "options": options,
        }
