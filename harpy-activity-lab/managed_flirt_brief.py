"""Source-owned Brief on a high Flirt in the managed Activity."""

import json

import sqlalchemy as sa
from ordinary_handler_reply import (
    MAX_AGE_SECONDS,
    QUIET_SECONDS,
    HighFlirtBriefPrompt,
    SharedBriefDecision,
)
from signed_handler_selection import SignedHandlerSelection, canonical_roll_event

from girlframe.ai.observation import Observation
from girlframe.database import tables as t
from girlframe.engine.ai_pilot_intake import is_ai_pilot_id
from girlframe.engine.m2 import tier
from girlframe.engine.m3_actor_state import ActorRef
from girlframe.engine.m3_handler_play_state import Effect
from girlframe.engine.m3_handler_plays import available_plays
from girlframe.services.director_context import DirectorContextService
from girlframe.services.director_knowledge import DirectorKnowledgeService
from girlframe.services.m3_access import Access
from girlframe.services.m3_handler_plays import HandlerPlayService, _authority, _source
from girlframe.services.m3_scene_requisitions import audience as protected_audience
from girlframe.services.m3_sentinel import require_communication
from girlframe.services.onboarding import WorkflowError
from girlframe.services.read_only_bot import GuildViewer

KIND = "handler_brief"
CLAUSE = "flirt.high.handler"
CONSENT = "activity.handler_flirt_brief_consented"
NATIVE = "handler-high-flirt-brief:"


def require(ok):
    if not ok:
        raise WorkflowError("The original required Flirt Brief is unavailable.")


def channel_check(others):
    extra = ""
    if others:
        count = {1: "one other Pilot", 2: "two other Pilots"}.get(others, f"{others} other Pilots")
        extra = f" and {count}"
    return (
        "Channel check. That earlier transmission used the shared line "
        f"with both of you, me{extra}."
    )


def original_grant(game, c, viewer, action, card):
    store = game.store
    data = action["data"]
    result = data.get("result") or {}
    receipt = data.get("receipt") or {}
    body = json.loads(card["body_json"])
    require(isinstance(body, dict) and isinstance(receipt, dict) and isinstance(result, dict))
    source = body.get("handler_grant")
    require(
        viewer.user_id == store.policy.application_id == data["handler"]
        and card["actor_id"] == str(viewer.user_id)
        and action["state"] == "awaiting_choices"
        and card["kind"] == KIND
        and data.get("play") == "flirt"
        and receipt.get("action_id") == action["id"]
        and data.get("handler_play_m3") == source
        and isinstance(source, str)
        and result.get("tier") == "high"
        and type(result.get("total")) is int
        and tier(result["total"]) == "high"
        and result.get("extra") == "handler"
        and not any(data.get(k) for k in ("npc_flirt", "harpy_flirt", "clone_flirt"))
        and "intimacy" not in (result.get("question"), result.get("return_question"))
    )
    Access(store).authorize(c, viewer, "plays")
    state, grant = _source(c, game, source)
    _authority(c, game, state, grant)
    require(
        grant.source == "required"
        and grant.clause == CLAUSE
        and grant.source_action == action["id"]
        and grant.source_choice == card["id"]
        and grant.chooser_actor is None
        and grant.chooser_controller == viewer.user_id
        and grant.scope.scene_id == action["scene_id"]
        and grant.state == "pending"
        and grant.effect is None
        and "brief" in available_plays(state, grant)
    )
    people = {int(action["actor_id"]), int(data["prepared"]["target"])}
    require(len(people) == 2 and not any(is_ai_pilot_id(uid) for uid in people))
    bindings = data.get("character_ids") or game.legacy_action_bindings(c, action)
    require(all(isinstance(bindings.get(str(uid)), str) for uid in people))
    audience = {
        ActorRef(kind="pilot", entity=str(uid), incarnation=bindings[str(uid)]) for uid in people
    }
    require(
        len(grant.targets) == 2
        and set(grant.targets) == audience
        and grant.target_controllers == {ref.token: int(ref.entity) for ref in audience}
    )
    # Only the target's actual answer produces this grant. A reciprocal answer may
    # subsequently change the action's latest response without changing this source.
    choices, replies = t.m2["m2_choices"], t.m2["m2_responses"]
    require(
        c.scalar(
            sa.select(replies.c.choice_id)
            .join(
                choices,
                sa.and_(
                    choices.c.campaign_id == replies.c.campaign_id,
                    choices.c.id == replies.c.choice_id,
                    choices.c.actor_id == replies.c.actor_id,
                ),
            )
            .where(
                replies.c.campaign_id == store.campaign_id,
                replies.c.event_id == grant.source_event,
                replies.c.actor_id == str(data["prepared"]["target"]),
                choices.c.kind == "target_flirt",
                choices.c.state == "answered",
                choices.c.action_id == action["id"],
            )
        )
    )
    return state, grant


def shared_reminder(c, observer, scene, state, action, targets, handler):
    """Recover the earlier transmission itself, never the later Flirt's medium."""
    campaign = observer.store.campaign_id
    observed = observer._state(c, scene["id"])
    if observed.policy.scope != observer.reviewed_scope or not observer._consented(
        c, scene, observed
    ):
        return None
    events, inputs = t.events, t.director["inputs"]
    confirmed = c.scalar(
        sa.select(events.c.seq).where(
            events.c.campaign_id == campaign,
            events.c.kind.in_(("m2.play_confirmed", "m3.play_confirmed")),
            events.c.actor_id == action["actor_id"],
            sa.func.json_extract(events.c.payload_json, "$.action_id") == action["id"],
        )
    )
    if confirmed is None:
        return None
    # An ordinary background post can be represented as comms for a Pilot's soft
    # turn. Only signed director.input receipts prove the selected fictional mode.
    accepted = c.execute(
        sa.select(inputs.c.body_json, events.c.id)
        .join(
            events,
            sa.and_(
                events.c.campaign_id == inputs.c.campaign_id,
                events.c.actor_id == inputs.c.owner_id,
                sa.func.json_extract(events.c.payload_json, "$.source_id") == inputs.c.source_id,
                sa.func.json_extract(events.c.payload_json, "$.source_revision")
                == inputs.c.source_revision,
            ),
        )
        .where(
            inputs.c.campaign_id == campaign,
            inputs.c.scene_id == scene["id"],
            inputs.c.kind == "message",
            inputs.c.owner_id.in_(target.entity for target in targets),
            inputs.c.sequence > observed.capture_floor,
            events.c.kind == "director.input",
            sa.func.json_extract(events.c.payload_json, "$.status") == "accepted",
            sa.func.json_extract(events.c.payload_json, "$.scene_id") == scene["id"],
            events.c.seq < confirmed,
        )
        .order_by(events.c.seq.desc())
        .limit(1)
    ).first()
    if accepted is None:
        return None
    source = Observation.model_validate_json(accepted.body_json)
    if (
        source.actor not in targets
        or source.fictional_channel != "comms"
        or source.gm_addressed
        or source != observer._latest_source(c, source.source_id)
    ):
        return None

    knowledge = DirectorKnowledgeService(DirectorContextService(observer))
    listeners = [
        role
        for role in knowledge._actor_views(c, scene)
        if str(role.controller) in source.audience_ids
    ]
    audience = {role.ref for role in listeners}
    if (
        len(audience) != len(source.audience_ids)
        or set(source.audience_ids) != {str(uid) for uid in scene["participants"]}
        or source.cast_controllers != {role.ref.token: role.controller for role in listeners}
        or not {*targets, handler} <= audience
        or any(ref.kind != "pilot" for ref in audience - {handler})
    ):
        return None
    others = audience - {source.actor}
    require_communication(c, campaign, state, source.actor, tuple(others))
    if any(len(knowledge.heard(c, scene["id"], source.source_id, ref)) != 1 for ref in others):
        return None
    return {
        "event": accepted.id,
        "revision": source.source_revision,
        "consent": observed.consent_generation,
        "policy": observed.policy_revision,
        "activity_epoch": observed.activity_epoch,
        "wording": channel_check(len(audience - {*targets, handler})),
    }


class ManagedFlirtBriefs(SignedHandlerSelection):
    namespace = "flirt_brief"
    native_key = NATIVE
    decision_type = SharedBriefDecision

    def __init__(self, handler, observers):
        super().__init__(handler)
        self.observers = observers

    def prompt(self, scope):
        return HighFlirtBriefPrompt(scope["reminder"]["wording"])

    def allowed(self, packet, choice):
        return choice == "BRIEF"

    def file(self, identity, scope, choice, guard):
        with self.store.source_guard(guard):
            HandlerPlayService(self.store).submit(
                self.bot,
                NATIVE + identity,
                scope["grant"],
                scope["revision"],
                "brief",
                Effect(kind="brief", account=scope["reminder"]["wording"]),
            )

    def _scope(self, c, db, identity, pilot):
        _, persona, control = self.handler._actor(c)
        policy = self.handler._enabled(c, db)
        self.game.unpaused(c)
        choices = t.m2["m2_choices"]
        card = (
            c.execute(
                sa.select(choices).where(
                    choices.c.campaign_id == self.store.campaign_id,
                    choices.c.id == identity,
                    choices.c.actor_id == str(self.bot.user_id),
                    choices.c.kind == KIND,
                    choices.c.state == "pending",
                )
            )
            .mappings()
            .first()
        )
        require(card is not None)
        action = self.game.action(c, card["action_id"])
        state, grant = original_grant(self.game, c, self.bot, action, card)
        recipients = sorted(int(target.entity) for target in grant.targets)
        require(
            pilot in recipients
            and not action["parent_id"]
            and not action["data"].get("private_audience")
        )
        self.game.action_characters(c, action, state)
        channel = action["channel_id"]
        scene = self.game.scene(c, channel)
        lock = self.game.lock(c, channel)
        room = db.execute("SELECT room FROM room_channels WHERE channel=?", (channel,)).fetchone()
        require(
            room is not None
            and lock is not None
            and lock["state"] == "held"
            and lock["action_id"] == action["id"]
            and scene["id"] == action["scene_id"]
            and set(scene["participants"]) == set(action["data"]["participants"])
            and protected_audience(c, self.store, scene["id"]) is None
        )
        room = room[0]
        self.work.records.require_open(db, room)
        members = {
            actor for (actor,) in db.execute("SELECT actor FROM participants WHERE room=?", (room,))
        }
        require(
            set(recipients) <= members
            and members | {self.bot.user_id} == set(scene["participants"])
            and not self.work.records._is_introduction(db, room)
            and self.work.handler_room(c, db, room)
        )
        for uid in recipients:
            viewer = GuildViewer(uid, self.store.policy.guild_id, True, False)
            self.game.authorize(c, viewer, game=False)
        reminder = next(
            (
                note
                for observer in self.observers()
                if (
                    note := shared_reminder(
                        c,
                        observer,
                        scene,
                        state,
                        action,
                        grant.targets,
                        self.handler.enrollment.actor,
                    )
                )
                is not None
            ),
            None,
        )
        require(reminder is not None)
        return {
            "recipients": recipients,
            "grant": grant.id,
            "answered": grant.source_event,
            "revision": state.revision,
            "roll": canonical_roll_event(
                c, self.store.campaign_id, action, int(action["actor_id"])
            ),
            "choice_revision": card["revision"],
            "action_revision": action["revision"],
            "scene_revision": scene["revision"],
            "reminder": reminder,
            "activation": persona.source_event,
            "control": control,
            "policy": policy,
            "stop": self.handler._stop_revision(c, scene["id"]),
        }

    def _pending(self, c, viewer):
        choices, actions = t.m2["m2_choices"], t.m2["m2_actions"]
        pilot = str(viewer.user_id)
        target = sa.cast(sa.func.json_extract(actions.c.body_json, "$.prepared.target"), sa.String)
        candidates = c.scalars(
            sa.select(choices.c.id)
            .join(
                actions,
                sa.and_(
                    choices.c.campaign_id == actions.c.campaign_id,
                    choices.c.action_id == actions.c.id,
                ),
            )
            .where(
                choices.c.campaign_id == self.store.campaign_id,
                choices.c.actor_id == str(self.bot.user_id),
                choices.c.kind == KIND,
                choices.c.state == "pending",
                sa.or_(actions.c.actor_id == pilot, target == pilot),
            )
        ).all()
        prior = c.scalars(
            sa.select(sa.func.json_extract(t.events.c.payload_json, "$.choice")).where(
                t.events.c.campaign_id == self.store.campaign_id,
                t.events.c.kind == CONSENT,
                t.events.c.actor_id == pilot,
                sa.func.json_extract(t.events.c.payload_json, "$.expires") >= self.store.clock(),
            )
        ).all()
        return list(dict.fromkeys([*candidates, *prior]))

    def _consents(self, c, identity):
        rows = c.execute(
            sa.select(t.events.c.actor_id, t.events.c.id, t.events.c.payload_json).where(
                t.events.c.campaign_id == self.store.campaign_id,
                t.events.c.kind == CONSENT,
                sa.func.json_extract(t.events.c.payload_json, "$.choice") == identity,
            )
        )
        return {int(actor): json.loads(body) | {"approval": event} for actor, event, body in rows}

    def _project(self, c, db, viewer, identity):
        history = self._events(c, identity)
        own = self._consents(c, identity).get(viewer.user_id)
        base = {"id": identity, "play": "flirt-brief", "actions": []}
        if pending := history.get(self.disclosed):
            require(own is not None and viewer.user_id in pending["scope"]["recipients"])
        if own is not None and self.closed in history:
            return base | {"status": history[self.closed]["status"]}
        if own is not None and self._receipt(c, identity):
            return base | {"status": "filed"}
        scope = self._scope(c, db, identity, viewer.user_id)
        stamp = self._stamp(scope)
        preview = base | {"effect": {"account": scope["reminder"]["wording"]}}
        if own is None:
            return preview | {"status": "available", "scope": stamp, "actions": ["release"]}
        if own["expires"] < self.store.clock() or own["scope"] != stamp:
            return base | {"status": "blocked"}
        return preview | {
            "status": "released" if pending else "waiting_for_recipient",
            "approval": own["approval"],
            "actions": ["withdraw"],
        }

    def perform(self, viewer, identity, key, data):
        action = data.get("action")
        field = (
            {"release": "scope", "withdraw": "approval"}.get(action)
            if isinstance(action, str)
            else None
        )
        if field is None or data.keys() != {"action", field} or not isinstance(data[field], str):
            raise ValueError("Use the exact signed Flirt Brief decision.")

        def authorize(c):
            self.game.authorize(c, viewer, game=False)
            require(not viewer.ai_pilot and viewer != self.bot)

        def operation(c):
            history, consents = self._events(c, identity), self._consents(c, identity)
            require(self.closed not in history and not self._receipt(c, identity))
            own = consents.get(viewer.user_id)
            if action == "withdraw":
                require(own is not None and own["approval"] == data["approval"])
                self._audit(c, identity, self.closed, viewer.user_id, {"status": "withdrawn"})
                return {"status": "withdrawn"}
            require(own is None and self.disclosed not in history)
            with self.work.write() as db:
                scope = self._scope(c, db, identity, viewer.user_id)
                stamp = self._stamp(scope)
                require(stamp == data["scope"])
                now = self.store.clock()
                expires = now + MAX_AGE_SECONDS
                event = self.store._audit(
                    c,
                    viewer.user_id,
                    f"{CONSENT}:{identity}:{viewer.user_id}",
                    CONSENT,
                    {"choice": identity, "scope": stamp, "expires": expires},
                )
                [other] = set(scope["recipients"]) - {viewer.user_id}
                prior = consents.get(other)
                if prior and prior["scope"] == stamp and prior["expires"] >= now + QUIET_SECONDS:
                    self._audit(
                        c,
                        identity,
                        self.disclosed,
                        viewer.user_id,
                        {
                            "scope": scope,
                            "ready": now + QUIET_SECONDS,
                            "expires": min(expires, prior["expires"]),
                        },
                    )
                    return {"status": "released", "approval": event}
            return {"status": "waiting_for_recipient", "approval": event}

        return self.store._write(
            viewer,
            f"handler-flirt-brief-request:{viewer.user_id}:{key}",
            CONSENT,
            {"id": identity, **data},
            operation,
            auto_audit=False,
            authorize=authorize,
        )
