"""Signed, revocable handoffs for exact ordinary Handler Plays."""

import json
import sqlite3
from contextlib import ExitStack, closing

import sqlalchemy as sa
from activity_records import location_fields
from handler_control import EVENT as CONTROL
from handler_playbook import RULES, support_effect
from ordinary_handler_reply import (
    MAX_AGE_SECONDS,
    QUIET_SECONDS,
    ExpectationDecision,
    ExpectationPrompt,
    MessTagDecision,
    MessTagPrompt,
    OffDutyLinkDecision,
    OffDutyLinkPrompt,
    PunishDecision,
    SupportDecision,
    SupportPrompt,
)

from girlframe.ai.conversation import RULES_IN_PROSE
from girlframe.database import tables as t
from girlframe.engine.m3_handler_play_state import Effect
from girlframe.engine.m3_world import introduce_npc
from girlframe.services.director_context import next_contribution_ordinal
from girlframe.services.m3_access import Access
from girlframe.services.m3_handler_plays import HandlerPlayService, _authority, _off_duty, _source
from girlframe.services.m3_rebel_taunt import pending as taunt_pending
from girlframe.services.m3_scene_requisitions import audience as protected_audience
from girlframe.services.m3_wyvern_combat import require_targetable
from girlframe.services.onboarding import WorkflowError
from girlframe.services.read_only_bot import GuildViewer

OPTIONS = {
    "expectation": ("EXPECTATION", ExpectationDecision, ("account", "detail", "stakes")),
    "support": (
        "SUPPORT",
        SupportDecision,
        ("account", "name", "description", "department", "location"),
    ),
    "mess": ("TAG", MessTagDecision, ("account", "tag")),
    "off_duty": ("LINK_OFF_DUTY", OffDutyLinkDecision, ("account", "period")),
    "punish": ("", PunishDecision, ()),
}


class DeferredHandlerPlay:
    recover_chosen = True
    options = OPTIONS

    def __init__(self, handler, play):
        self.handler = handler
        self.store, self.game, self.work = handler.store, handler.game, handler.work
        self.bot = handler.setup.handler
        self.play = play
        self.choice, self.decision_type, self.approval_fields = self.options[play]
        prefix = f"activity.handler_{play}_"
        self.approved = prefix + "approved"
        self.released = prefix + "released"
        self.claimed = prefix + "claimed"
        self.chosen = prefix + "chosen"
        self.closed = prefix + "closed"
        self.stages = (self.approved, self.released, self.claimed, self.chosen, self.closed)
        self.dispatch_prefix = f"handler-deferred-{play}:"

    def _events(self, c, grant):
        rows = c.execute(
            sa.select(
                t.events.c.kind, t.events.c.actor_id, t.events.c.id, t.events.c.payload_json
            ).where(
                t.events.c.campaign_id == self.store.campaign_id,
                t.events.c.kind.in_(self.stages),
                t.events.c.command_key.in_(f"{kind}:{grant}" for kind in self.stages),
            )
        )
        return {
            kind: json.loads(body) | {"actor": int(actor), "event": event}
            for kind, actor, event, body in rows
        }

    def _receipt(self, c, grant):
        body = c.scalar(
            sa.select(t.commands.c.outcome_json).where(
                t.commands.c.campaign_id == self.store.campaign_id,
                t.commands.c.interaction_key == self.dispatch_prefix + grant,
            )
        )
        return json.loads(body) if body else None

    @classmethod
    def surface(cls, queues, viewer, *, authoring=False):
        """Read the four existing consent ceremonies for one signed Activity account."""
        queue = queues["expectation"]
        with (
            queue.store.engine.connect() as c,
            closing(sqlite3.connect(queue.work.records.path)) as db,
        ):
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            queue.game.authorize(c, viewer, game=False)
            ordinary = [queues[key] for key in ("expectation", "support", "mess", "off-duty")]
            actions = [queues[key] for key in ("order", "sensors") if key in queues]
            cards = [
                card
                for play in (*ordinary, *actions)
                for card in play.correspondence(c, db, viewer)
            ]
            if not authoring or not queue.handler.control.allows(c, viewer):
                return cards, {}
            try:
                state, _, _ = queue.handler._actor(c, controller=viewer.user_id)
                queue.handler._enabled(c, db)
            except WorkflowError:
                return cards, {}
            scenes = t.m2["m2_scenes"]
            room_channels = {
                str(channel): room
                for channel, room in db.execute("SELECT channel, room FROM room_channels")
            }
            rooms = {
                scene: room_channels[channel]
                for scene, channel in c.execute(
                    sa.select(scenes.c.id, scenes.c.channel_id).where(
                        scenes.c.campaign_id == queue.store.campaign_id,
                        scenes.c.open.is_(True),
                    )
                )
                if channel in room_channels
            }
            candidates = [
                (grant, rooms[grant.scope.scene_id])
                for grant in state.handler_plays
                if grant.state == "pending"
                and grant.source == "ordinary"
                and grant.clause == "basic_handler_play"
                and grant.scope.scene_id in rooms
                and grant.chooser_actor == queue.handler.enrollment.actor
            ]
            periods = t.m3["m3_off_duty"]
            active = c.scalars(
                sa.select(periods.c.id).where(
                    periods.c.campaign_id == queue.store.campaign_id,
                    periods.c.handler_id == str(queue.bot.user_id),
                    periods.c.phase == "preparing",
                    periods.c.revision == 1,
                )
            ).all()
            fresh_period = active[0] if len(active) == 1 else None
            preparations = {}
            for play in ordinary:
                preparations.update(
                    play.preparations(c, db, viewer.user_id, candidates, fresh_period)
                )
            for play in actions:
                preparations.update(play.basic_preparations(c, db, viewer.user_id, rooms.values()))
            return cards, preparations

    def _scope(
        self,
        c,
        db,
        identity,
        room,
        *,
        authored_by,
        operator=None,
        location=None,
        period=None,
        additional=(),
    ):
        state, persona, control = self.handler._actor(c, controller=operator)
        policy = self.handler._enabled(c, db)
        access = Access(self.store)
        access.authorize(c, self.bot, "plays")
        _, grant = _source(c, self.game, identity)
        _authority(c, self.game, state, grant)
        if (
            grant.state != "pending"
            or grant.source != "ordinary"
            or grant.clause != "basic_handler_play"
            or grant.offered_play != self.play
            or grant.chooser_actor != self.handler.enrollment.actor
            or grant.chooser_controller != self.bot.user_id
            or len(grant.targets) != 1
            or grant.targets[0].kind != "pilot"
        ):
            raise WorkflowError("Use the prepared ordinary Handler Play for its original Pilot.")
        target = grant.targets[0]
        pilot = int(target.entity)
        sheet = state.sheets.get(target.entity)
        viewer = GuildViewer(pilot, self.store.policy.guild_id, True, False)
        self.game.authorize(c, viewer, game=False)
        self.work.records.require_open(db, room)
        channel = db.execute("SELECT channel FROM room_channels WHERE room=?", (room,)).fetchone()
        members = {
            actor for (actor,) in db.execute("SELECT actor FROM participants WHERE room=?", (room,))
        }
        expected_members = {pilot, *additional}
        if (
            channel is None
            or operator == pilot
            or self.work.records._is_introduction(db, room)
            or not self.work.handler_room(c, db, room)
            or members != expected_members
            or sheet is None
            or sheet.character_id != target.incarnation
            or grant.target_controllers != {target.token: pilot}
        ):
            raise WorkflowError("Recover the original ordinary scene and its exact recipient.")
        scene = self.game.scene(c, channel[0])
        self.game.unpaused(c)
        self.game.scene_unpaused(c, scene["id"])
        if (
            scene["id"] != grant.scope.scene_id
            or set(scene["participants"]) != expected_members | {self.bot.user_id}
            or protected_audience(c, self.store, scene["id"]) is not None
        ):
            raise WorkflowError("The original Handler Play scene or cast changed.")
        floor = db.execute("SELECT max(rowid) FROM dialogue WHERE room=?", (room,)).fetchone()[0]
        scope = {
            "grant_event": grant.source_event,
            "activation": persona.source_event,
            "target": target.token,
            "pilot": pilot,
            "scene_revision": scene["revision"],
            "game_revision": state.revision,
            "policy": policy,
            "stop": self.handler._stop_revision(c, scene["id"]),
            "floor": floor,
            "native_floor": self.handler._native_floor(c, scene["id"]),
            "native_contributions": next_contribution_ordinal(
                c, self.store.campaign_id, scene["id"]
            ),
        }
        if self.play in ("support", "mess", "off_duty", "punish"):
            try:
                access.require_specialist_rule(RULES[self.play])
            except ValueError as error:
                raise WorkflowError(str(error)) from None
            review = self.store.policy.m3_approval
            scope["review"] = [review.registry_sha256, review.reference]
        if self.play == "support":
            access.authorize(c, self.bot, "world")
            site = self._support_site(db, state.world, room, location)
            scope["site"] = {"id": site.id, "name": site.name, "cell": list(site.cell)}
        elif self.play in ("mess", "punish"):
            require_targetable(self.game, c, state, target)
            # Addressing a pending Rebel taunt would open separate mandatory work.
            if taunt_pending(state, grant.chooser_actor):
                raise WorkflowError("Resolve the pending Rebel Taunt through its original owners.")
        elif self.play == "off_duty":
            access.authorize(c, self.bot, "missions")
            scope["period"] = self._prepared_period(c, state, grant, period, authored_by)
        return control, scope, state.world, target

    def _prepared_period(self, c, state, grant, identity, operator):
        period = _off_duty(c, self.game, grant, identity)
        history, events = t.m3["m3_off_duty_history"], t.events
        source = c.scalar(
            sa.select(events.c.id)
            .join(history, history.c.event_id == events.c.id)
            .where(
                history.c.campaign_id == self.store.campaign_id,
                history.c.id == period.id,
                history.c.revision == 1,
                events.c.campaign_id == self.store.campaign_id,
                events.c.kind == "m3.off_duty_preparing",
                events.c.actor_id == str(self.bot.user_id),
                events.c.command_key.startswith(f"activity-handler:{operator}:"),
            )
        )
        if (
            period.phase != "preparing"
            or period.revision != 1
            or period.handler != self.bot.user_id
            or source is None
            or any(
                other.effect is not None
                and other.effect.off_duty == period.id
                and grant.targets[0] in other.targets
                for other in state.handler_plays
            )
        ):
            raise WorkflowError("Use the operator's fresh, unlinked signed Off-Duty preparation.")
        return {"id": period.id, "source": source}

    @staticmethod
    def _support_site(db, world, room, location):
        if world is None:
            raise WorkflowError("File a canonical campaign map for this Support introduction.")
        room_location = db.execute("SELECT location FROM rooms WHERE id=?", (room,)).fetchone()
        label = location_fields(room_location[0])["location_name"] if room_location else None
        sites = [site for site in world.locations if site.name == label]
        if len(sites) != 1:
            raise WorkflowError("Match the room to one exact canonical map location.")
        site = sites[0]
        if (
            (location is not None and site.id != location)
            or site.kind != "base"
            or not site.foundation_operational
            or site.ship is not None
            or site.cell in world.territory
        ):
            raise WorkflowError("Choose this room's stationary operational Foundation base.")
        return site

    @staticmethod
    def _support_preview(world, effect):
        npc = effect.npc
        if npc is None or npc.jobs != ("mechanic",):
            raise WorkflowError("This Support handoff requires the exact prepared mechanic.")
        try:
            introduced = introduce_npc(world, npc)
        except ValueError:
            raise WorkflowError("The approved employee cannot enter this canonical map.") from None
        if introduced != world.model_copy(update={"npcs": (*world.npcs, npc)}):
            raise WorkflowError(
                "This introduction needs separate review for its world consequences."
            )

    def _handoff(self, c, db, grant, approval):
        saved = approval["scope"]
        control, scope, world, target = self._scope(
            c,
            db,
            grant,
            approval["room"],
            authored_by=approval["actor"],
            location=saved.get("site", {}).get("id"),
            period=saved.get("period", {}).get("id"),
        )
        self._prove_transfer(c, control, scope, approval)
        effect = Effect.model_validate_json(json.dumps(approval["effect"]))
        if self.play == "support":
            npc = effect.npc
            if npc is None or effect != support_effect(
                grant,
                self.bot.user_id,
                effect.account,
                {"name": npc.name, "department": "mechanic", "description": npc.detail},
                scope["site"]["cell"],
            ):
                raise WorkflowError("The approved Support employee or site changed.")
            self._support_preview(world, effect)
        elif self.play == "mess" and effect != Effect(
            kind="tag", account=effect.account, target=target, tag=effect.tag
        ):
            raise WorkflowError("The approved Tag or recipient changed.")
        elif self.play == "off_duty" and effect != Effect(
            kind="off_duty", account=effect.account, off_duty=scope["period"]["id"]
        ):
            raise WorkflowError("The approved Off-Duty link changed.")
        return control

    def _previous_controller(self, c, control):
        return c.execute(
            sa.select(t.events.c.seq, t.events.c.payload_json)
            .where(
                t.events.c.campaign_id == self.store.campaign_id,
                t.events.c.kind == CONTROL,
                t.events.c.seq < control,
            )
            .order_by(t.events.c.seq.desc())
            .limit(1)
        ).first()

    def _prove_transfer(self, c, control, scope, approval):
        old = self._previous_controller(c, control)
        if (
            old is None
            or old.seq != approval["controller"]
            or int(json.loads(old.payload_json)["controller"]) != approval["actor"]
            or not self.handler.control.handler._member(c, approval["actor"])
            or scope != approval["scope"]
            or self.store.clock() > approval["expires"]
        ):
            raise WorkflowError("The original approval, handoff or scene changed.")

    def _signed_participant(self, c, viewer, approval):
        self.game.authorize(c, viewer, game=False)
        if viewer.ai_pilot or viewer.user_id not in (approval["actor"], approval["scope"]["pilot"]):
            raise WorkflowError("This approval belongs to its original operator and Pilot.")

    def _project(self, c, db, viewer, grant, events):
        if self.approved not in events:
            raise WorkflowError("This signed Handler approval is unavailable.")
        approval = events[self.approved]
        self._signed_participant(c, viewer, approval)
        if self.closed in events:
            return {"status": events[self.closed]["status"]}
        if receipt := self._receipt(c, grant):
            return {"status": "filed", "receipt": receipt}
        if viewer.user_id != approval["actor"]:
            self._handoff(c, db, grant, approval)
        status = next(
            label
            for event, label in (
                (self.chosen, "chosen"),
                (self.claimed, "claimed"),
                (self.released, "released"),
                (self.approved, "approved"),
            )
            if event in events
        )
        preview = {
            "status": status,
            "approval": approval["event"],
            "effect": approval["effect"],
        }
        if self.play == "support":
            preview["location"] = approval["scope"]["site"]
        return preview

    def view(self, viewer, grant):
        with self.store.transaction() as c, self.work.write() as db:
            return self._project(c, db, viewer, grant, self._events(c, grant))

    def correspondence(self, c, db, viewer):
        """Only the original signers get the UI preview or the matching receipt."""
        if viewer.ai_pilot:
            return []
        event = t.events
        scope_pilot = sa.func.json_extract(event.c.payload_json, "$.scope.pilot")
        grants = c.scalars(
            sa.select(sa.func.json_extract(event.c.payload_json, "$.grant"))
            .where(
                event.c.campaign_id == self.store.campaign_id,
                event.c.kind == self.approved,
                sa.or_(event.c.actor_id == str(viewer.user_id), scope_pilot == viewer.user_id),
                sa.func.json_extract(event.c.payload_json, "$.expires") >= self.store.clock(),
            )
            .order_by(event.c.seq.desc())
        )
        cards = []
        for grant in grants:
            events = self._events(c, grant)
            try:
                card = self._project(c, db, viewer, grant, events)
            except WorkflowError:
                continue
            actions = []
            if card.get("approval"):
                actions.append("withdraw")
                owner = events[self.approved]["scope"]["pilot"] == viewer.user_id
                if owner and card["status"] == "approved":
                    actions.append("release")
            # Receipts can include internal actor references. The Play inbox keeps its own
            # recipient-filtered result and the ceremony card needs only the state.
            receipt = card.pop("receipt", None)
            if receipt:
                card["native_state"] = receipt.get("state")
            if effect := card.get("effect"):
                card["effect"] = {
                    key: effect[key]
                    for key in ("account", "detail", "stakes", "tag")
                    if effect.get(key)
                }
                if npc := effect.get("npc"):
                    card["effect"]["npc"] = {key: npc[key] for key in ("name", "detail")}
            if location := card.get("location"):
                card["location"] = {"name": location["name"]}
            cards.append(card | {"id": grant, "play": self.play, "actions": actions})
        return cards

    def preparations(self, c, db, operator, candidates, fresh_period):
        """Project only existing source grants that can open this exact approval form."""
        result = {}
        for grant, room in candidates:
            if grant.offered_play != self.play or self.approved in self._events(c, grant.id):
                continue
            if self.play == "off_duty" and fresh_period is None:
                continue
            try:
                _, scope, _, _ = self._scope(
                    c,
                    db,
                    grant.id,
                    room,
                    operator=operator,
                    authored_by=operator,
                    period=fresh_period,
                )
            except (ValueError, WorkflowError):
                continue
            result[grant.id] = {
                "play": self.play,
                "room": room,
                "revision": scope["game_revision"],
                **({"site": scope["site"]} if self.play == "support" else {}),
                **({"period": scope["period"]["id"]} if self.play == "off_duty" else {}),
            }
        return result

    def _approval_fields(self, data):
        if data.keys() != {"action", "room", "revision", *self.approval_fields}:
            raise ValueError("Use the original Handler effect fields.")
        fields = {name: data[name] for name in self.approval_fields}
        if any(
            not isinstance(value, str) or not value.strip() or RULES_IN_PROSE.search(value)
            for value in fields.values()
        ):
            raise ValueError("Supply the exact original effect.")
        return fields

    def _prepare_approval(self, c, db, grant, room, revision, operator, fields):
        controller, scope, world, target = self._scope(
            c,
            db,
            grant,
            room,
            operator=operator,
            authored_by=operator,
            location=fields.get("location"),
            period=fields.get("period"),
        )
        if revision != scope["game_revision"]:
            raise WorkflowError("The original Handler Play changed. Reopen its form.")
        if self.play == "support":
            effect = support_effect(
                grant, self.bot.user_id, fields["account"], fields, scope["site"]["cell"]
            )
            self._support_preview(world, effect)
        elif self.play == "mess":
            effect = Effect(kind="tag", target=target, **fields)
        elif self.play == "off_duty":
            effect = Effect(
                kind="off_duty", account=fields["account"], off_duty=scope["period"]["id"]
            )
        else:
            effect = Effect(kind="expectation", **fields)
        return controller, scope, effect.model_dump(mode="json")

    def perform(self, viewer, grant, key, data):
        action = data.get("action")
        if action == "approve":
            if type(data.get("revision")) is not int or not isinstance(data.get("room"), str):
                raise ValueError("Use the original Handler effect fields.")
            fields = self._approval_fields(data)
        elif action not in ("release", "withdraw") or data.keys() != {"action", "approval"}:
            raise ValueError("Choose the exact signed Handler approval.")

        def authorize(c):
            self.game.authorize(c, viewer, game=False)
            if action == "approve" and not self.handler.control.allows(c, viewer):
                raise WorkflowError("Only the assigned original Handler operator may approve.")

        def operation(c):
            events = self._events(c, grant)
            with self.work.write() as db:
                if action == "approve":
                    if self.approved in events:
                        raise WorkflowError("This grant already has its single original approval.")
                    controller, scope, effect = self._prepare_approval(
                        c, db, grant, data["room"], data["revision"], viewer.user_id, fields
                    )
                    payload = dict(
                        grant=grant,
                        room=data["room"],
                        controller=controller,
                        scope=scope,
                        effect=effect,
                        expires=self.store.clock() + MAX_AGE_SECONDS,
                    )
                    event = self.store._audit(
                        c, viewer.user_id, f"{self.approved}:{grant}", self.approved, payload
                    )
                    return {"status": "approved", "approval": event}
                approval = events.get(self.approved)
                if approval is None or approval["event"] != data["approval"]:
                    raise WorkflowError("Recover the original signed approval.")
                self._signed_participant(c, viewer, approval)
                if self.closed in events or self._receipt(c, grant):
                    raise WorkflowError("This approved handoff is already closed.")
                if action == "withdraw":
                    self._close(c, grant, viewer.user_id, "withdrawn")
                    return {"status": "withdrawn"}
                if viewer.user_id != approval["scope"]["pilot"] or self.released in events:
                    raise WorkflowError("Only the original Pilot may release this approval once.")
                control = self._handoff(c, db, grant, approval)
                ready = self.store.clock() + QUIET_SECONDS
                if ready > approval["expires"]:
                    raise WorkflowError(
                        "The original approval is expiring. Leave this grant untouched."
                    )
                self.store._audit(
                    c,
                    viewer.user_id,
                    f"{self.released}:{grant}",
                    self.released,
                    dict(grant=grant, approval=approval["event"], controller=control, ready=ready),
                )
                return {"status": "released"}

        return self.store._write(
            viewer,
            f"handler-deferred-request:{viewer.user_id}:{key}",
            self.approved,
            {"id": grant, **data},
            operation,
            auto_audit=False,
            authorize=authorize,
        )

    def _close(self, c, grant, actor, status):
        self.store._audit(
            c, actor, f"{self.closed}:{grant}", self.closed, {"grant": grant, "status": status}
        )

    def _next(self, c):
        event = t.events
        stage = event.alias()
        grant_id = sa.func.json_extract(event.c.payload_json, "$.grant")

        def recorded(kind):
            return sa.exists(
                sa.select(stage.c.id).where(
                    stage.c.campaign_id == self.store.campaign_id,
                    stage.c.command_key == kind + ":" + grant_id,
                )
            )

        return c.scalar(
            sa.select(grant_id)
            .where(
                event.c.campaign_id == self.store.campaign_id,
                event.c.kind == self.released,
                sa.func.json_extract(event.c.payload_json, "$.ready") <= self.store.clock(),
                ~recorded(self.closed),
                sa.or_(~recorded(self.claimed), recorded(self.chosen))
                if self.recover_chosen
                else ~recorded(self.claimed),
                ~sa.exists(
                    sa.select(t.commands.c.interaction_key).where(
                        t.commands.c.campaign_id == self.store.campaign_id,
                        t.commands.c.interaction_key == self.dispatch_prefix + grant_id,
                    )
                ),
            )
            .order_by(event.c.seq)
            .limit(1)
        )

    def _verify(self, c, db, grant, events):
        approval, released = events.get(self.approved), events.get(self.released)
        if (
            approval is None
            or released is None
            or released["approval"] != approval["event"]
            or released["actor"] != approval["scope"]["pilot"]
            or released["ready"] > self.store.clock()
            or self.closed in events
            or self._receipt(c, grant)
            or released["controller"] != self._handoff(c, db, grant, approval)
        ):
            raise WorkflowError("This exact released Handler Play is no longer current.")
        return approval, released

    def _prompt(self, approval):
        effect = approval["effect"]
        if self.play == "support":
            npc = effect["npc"]
            return SupportPrompt(
                effect["account"],
                npc["name"],
                npc["jobs"][0],
                npc["detail"],
                approval["scope"]["site"]["name"],
            )
        if self.play == "mess":
            return MessTagPrompt(effect["account"], effect["tag"])
        if self.play == "off_duty":
            return OffDutyLinkPrompt(effect["account"])
        return ExpectationPrompt(effect["account"], effect["detail"], effect["stakes"])

    def claim(self):
        with self.store.transaction() as c, self.work.write() as db:
            grant = self._next(c)
            if grant is None:
                return
            events = self._events(c, grant)
            try:
                approval, released = self._verify(c, db, grant, events)
            except WorkflowError:
                self._close(c, grant, self.bot.user_id, "blocked")
                return
            if self.chosen not in events:
                self.store._audit(
                    c,
                    self.bot.user_id,
                    f"{self.claimed}:{grant}",
                    self.claimed,
                    {"approval": approval["event"], "release": released["event"]},
                )
                return grant, self._prompt(approval)
        self._dispatch(grant, approval)

    def apply(self, grant, packet, decision):
        with self.store.transaction() as c, self.work.write() as db:
            events = self._events(c, grant)
            claim = events.get(self.claimed)
            if (
                claim is None
                or self.closed in events
                or self.chosen in events
                or self._receipt(c, grant)
            ):
                return
            try:
                approval, released = self._verify(c, db, grant, events)
                if (
                    claim["actor"] != self.bot.user_id
                    or claim["approval"] != approval["event"]
                    or claim["release"] != released["event"]
                    or packet != self._prompt(approval)
                ):
                    raise WorkflowError("The original decision packet changed.")
            except WorkflowError:
                self._close(c, grant, self.bot.user_id, "blocked")
                return
            if not isinstance(decision, self.decision_type) or decision.choice != self.choice:
                waiting = isinstance(decision, self.decision_type) and decision.choice == "WAIT"
                self._close(c, grant, self.bot.user_id, "waiting" if waiting else "unavailable")
                return
            self.store._audit(
                c,
                self.bot.user_id,
                f"{self.chosen}:{grant}",
                self.chosen,
                {"claim": claim["event"], "choice": self.choice},
            )
        self._dispatch(grant, approval)

    def _dispatch(self, grant, approval):
        try:
            with ExitStack() as stack:

                def guard(c):
                    db = stack.enter_context(self.work.write())
                    events = self._events(c, grant)
                    current, released = self._verify(c, db, grant, events)
                    claim, choice = events.get(self.claimed), events.get(self.chosen)
                    if (
                        current != approval
                        or claim is None
                        or choice is None
                        or claim["actor"] != self.bot.user_id
                        or choice["actor"] != self.bot.user_id
                        or claim["approval"] != current["event"]
                        or claim["release"] != released["event"]
                        or choice["claim"] != claim["event"]
                        or choice["choice"] != self.choice
                    ):
                        raise WorkflowError("Recover the chosen exact Handler Play.")

                with self.store.source_guard(guard):
                    self._file(grant, approval)
        except WorkflowError:
            with self.store.transaction() as c:
                if self.closed not in self._events(c, grant) and not self._receipt(c, grant):
                    self._close(c, grant, self.bot.user_id, "blocked")

    def _file(self, grant, approval):
        HandlerPlayService(self.store).submit(
            self.bot,
            self.dispatch_prefix + grant,
            grant,
            approval["scope"]["game_revision"],
            self.play,
            Effect.model_validate_json(json.dumps(approval["effect"])),
        )
