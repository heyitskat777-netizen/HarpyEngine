"""Private signed disclosure for one original, ordinary Handler discovery choice."""

import json

import sqlalchemy as sa
from ordinary_handler_reply import DiscoveryDecision, DiscoveryPrompt
from signed_handler_selection import SignedHandlerSelection, canonical_roll_event

from girlframe.database import tables as t
from girlframe.engine.m2 import ChoiceAnswer
from girlframe.engine.m3_actor_bonds import current_ref
from girlframe.engine.m3_intracadre_marriage import marriage_for
from girlframe.services.m3_access import Access
from girlframe.services.m3_npc_orders import order as native_order
from girlframe.services.m3_npc_orders import source as ranked_source
from girlframe.services.m3_scene_requisitions import audience as protected_audience
from girlframe.services.onboarding import WorkflowError
from girlframe.services.read_only_bot import GuildViewer

RULE = "play.basic.disobey_orders"
DISCLOSED = "activity.handler_discovery_disclosed"
CLAIMED = "activity.handler_discovery_claimed"
CHOSEN = "activity.handler_discovery_chosen"
CLOSED = "activity.handler_discovery_closed"
NATIVE = "handler-discovery:"


class HandlerDiscoveries(SignedHandlerSelection):
    namespace = "discovery"
    native_key = NATIVE
    decision_type = DiscoveryDecision

    def options(self, scope):
        return {"order": scope["instruction"]}

    def receipt_id(self, receipt):
        return receipt["action_id"]

    def prompt(self, scope):
        return DiscoveryPrompt(scope["instruction"])

    def allowed(self, packet, choice):
        return choice == "DISCOVER"

    def file(self, identity, scope, choice, guard):
        self.game.respond(
            self.bot,
            NATIVE + identity,
            identity,
            scope["choice_revision"],
            ChoiceAnswer(flag=True),
            source_authorize=guard,
        )

    def _pending(self, c, viewer):
        choices, actions = t.m2["m2_choices"], t.m2["m2_actions"]
        return c.scalars(
            sa.select(choices.c.id)
            .join(
                actions,
                sa.and_(
                    actions.c.campaign_id == choices.c.campaign_id,
                    actions.c.id == choices.c.action_id,
                ),
            )
            .where(
                choices.c.campaign_id == self.store.campaign_id,
                actions.c.actor_id == str(viewer.user_id),
                choices.c.actor_id == str(self.bot.user_id),
                choices.c.kind == "handler_disobey",
                choices.c.state == "pending",
            )
        ).all()

    def _source_event(self, c, action, kind, owner):
        return c.execute(
            sa.select(t.events.c.id, t.events.c.seq).where(
                t.events.c.campaign_id == self.store.campaign_id,
                t.events.c.kind == kind,
                t.events.c.actor_id == str(owner),
                sa.func.json_extract(t.events.c.payload_json, "$.action_id") == action,
            )
        ).one_or_none()

    def _scope(self, c, db, identity, pilot):
        """Only the native direct Order and its ready, still-owned response qualify."""
        state, persona, control = self.handler._actor(c)
        epoch = self.handler._enabled(c, db)
        approvals = Access(self.store)
        approvals.authorize(c, self.bot, "plays")
        try:
            approvals.require_specialist_rule(RULE)
        except ValueError as error:
            raise WorkflowError(str(error)) from None
        if persona.playbook in {"Advocate", "Insurgent", "Trainer"}:
            raise WorkflowError("This Handler book has a separate native discovery workflow.")
        choices, orders = t.m2["m2_choices"], t.m2["m2_orders"]
        actions = t.m2["m2_actions"]
        decision = (
            c.execute(
                sa.select(choices)
                .join(
                    actions,
                    sa.and_(
                        actions.c.campaign_id == choices.c.campaign_id,
                        actions.c.id == choices.c.action_id,
                    ),
                )
                .where(
                    choices.c.campaign_id == self.store.campaign_id,
                    choices.c.id == identity,
                    choices.c.actor_id == str(self.bot.user_id),
                    actions.c.actor_id == str(pilot),
                    choices.c.kind == "handler_disobey",
                    choices.c.state == "pending",
                )
            )
            .mappings()
            .first()
        )
        if decision is None:
            raise WorkflowError("Use the original pending Handler discovery choice.")
        refusal = self.game.action(c, decision["action_id"])
        data = refusal["data"]
        if (
            refusal["actor_id"] != str(pilot)
            or not refusal["parent_id"]
            or refusal["state"] in ("complete", "aborted")
            or data.get("play") != "disobey_orders"
            or data.get("handler") != self.bot.user_id
            or data.get("private_audience")
            or data.get("npc_order")
            or data.get("virus_order")
            or data.get("conditioning_refusal")
            or data.get("actor_basic")
            or data.get("result", {}).get("tier") not in ("mid", "high")
            or data["result"].get("can_disobey") is not True
            or "handler_knows" in data["result"]
            or not data.get("receipt")
            or [item["id"] for item in self.game.pending(c, refusal["id"])] != [identity]
        ):
            raise WorkflowError(
                "Use the original resolved Pilot refusal and owned discovery choice."
            )
        parent = self.game.action(c, refusal["parent_id"])
        root = parent["data"]
        order_id = data["prepared"].get("order_id")
        saved_order = (
            c.execute(
                sa.select(orders).where(
                    orders.c.campaign_id == self.store.campaign_id,
                    orders.c.id == order_id,
                    orders.c.issuer_id == str(self.bot.user_id),
                    orders.c.target_id == str(pilot),
                    orders.c.channel_id == refusal["channel_id"],
                    orders.c.state == "disobey",
                )
            )
            .mappings()
            .first()
        )
        if (
            saved_order is None
            or not root.get("order_text")
            or root.get("order_id") != order_id
            or root.get("play") != "receive_orders"
            or root.get("handler") != self.bot.user_id
            or parent["parent_id"]
            or parent["actor_id"] != str(pilot)
            or parent["scene_id"] != refusal["scene_id"]
            or parent["state"] in ("complete", "aborted")
            or root.get("private_audience")
            or root.get("result", {}).get("response") != "disobey"
        ):
            raise WorkflowError(
                "This disclosure requires the original Handler's actual direct Order."
            )
        if data.get("ranked_order"):
            order = native_order(self.game, c, refusal)
            if (
                order.origin_kind != "ranked"
                or order != native_order(self.game, c, parent)
                or order.issuer != self.handler.enrollment.actor
                or order.controller != self.bot.user_id
                or order.target != current_ref(state, pilot)
            ):
                raise WorkflowError("Use the original Handler's ranked Order to this Pilot.")
            ranked_source(self.game, c, state, order)
            source = self._source_event(c, parent["id"], "m3.ranked_order_issued", self.bot.user_id)
            confirmed = self._source_event(c, refusal["id"], "m3.play_confirmed", pilot)
            if source is None or source.id != order.event:
                raise WorkflowError("Recover the original ranked Order filing.")
        else:
            if json.loads(saved_order["body_json"]) != {"text": root["order_text"]}:
                raise WorkflowError("This disclosure requires the original direct Order.")
            source = self._source_event(c, parent["id"], "m2.order_issued", self.bot.user_id)
            confirmed = self._source_event(c, refusal["id"], "m2.play_confirmed", pilot)
        activation = c.scalar(
            sa.select(t.events.c.seq).where(
                t.events.c.campaign_id == self.store.campaign_id,
                t.events.c.id == persona.source_event,
            )
        )
        if (
            source is None
            or confirmed is None
            or activation is None
            or not activation < source.seq < confirmed.seq
        ):
            raise WorkflowError("Recover the original signed Order and refusal receipts.")
        viewer = GuildViewer(pilot, self.store.policy.guild_id, True, False)
        self.game.authorize(c, viewer, game=False)
        self.game.action_characters(c, parent, state)
        self.game.action_characters(c, refusal, state)
        if marriage_for(state, current_ref(state, pilot)) is not None:
            raise WorkflowError(
                "The original Handler must review any affected person's discipline allocation."
            )
        rolled = canonical_roll_event(c, self.store.campaign_id, refusal, pilot)
        self.game.unpaused(c)
        scene = self.game.scene(c, int(refusal["channel_id"]))
        self.game.scene_unpaused(c, scene["id"])
        room = db.execute(
            "SELECT room FROM room_channels WHERE channel=?", (refusal["channel_id"],)
        ).fetchone()
        lock = self.game.lock(c, refusal["channel_id"])
        cast = {pilot, self.bot.user_id}
        if (
            room is None
            or not lock
            or lock["state"] != "held"
            or lock["action_id"] != parent["id"]
            or scene["id"] != refusal["scene_id"]
            or set(scene["participants"]) != cast
            or set(data["participants"]) != cast
            or set(root["participants"]) != cast
            or protected_audience(c, self.store, scene["id"]) is not None
        ):
            raise WorkflowError("Recover the original private Order scene and audience.")
        room = room[0]
        self.work.records.require_open(db, room)
        members = {
            actor for (actor,) in db.execute("SELECT actor FROM participants WHERE room=?", (room,))
        }
        if (
            members != {pilot}
            or self.work.records._is_introduction(db, room)
            or not self.work.handler_room(c, db, room)
        ):
            raise WorkflowError(
                "Only the original ordinary Pilot and Handler can use this disclosure."
            )
        if any(x.kind == "punishment" and x.action == refusal["id"] for x in state.obligations):
            raise WorkflowError("This refusal already has its native Punishment obligation.")
        review = self.store.policy.m3_approval
        return {
            "order": order_id,
            "issued": source.id,
            "confirmed": confirmed.id,
            "rolled": rolled,
            "instruction": root["order_text"],
            "room": room,
            "scene": scene["id"],
            "action": refusal["id"],
            "action_revision": refusal["revision"],
            "choice_revision": decision["revision"],
            "parent_revision": parent["revision"],
            "actor": data["character_ids"][str(pilot)],
            "scene_revision": scene["revision"],
            "game_revision": state.revision,
            "control": control,
            "policy": epoch,
            "activation": persona.source_event,
            "stop": self.handler._stop_revision(c, scene["id"]),
            "review": [review.registry_sha256, review.reference],
        }
