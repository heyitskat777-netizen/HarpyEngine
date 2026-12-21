"""File only the original signed ranked Order or base Sensor answers."""

import json
from dataclasses import asdict
from uuid import UUID, uuid5

import sqlalchemy as sa
from deferred_handler_play import DeferredHandlerPlay
from ordinary_handler_reply import (
    RankedOrderDecision,
    RankedOrderPrompt,
    SensorAnswersDecision,
    SensorAnswersPrompt,
)
from signed_handler_selection import canonical_roll_event

from girlframe.ai.conversation import RULES_IN_PROSE
from girlframe.database import tables as t
from girlframe.engine.m2 import ChoiceAnswer, higher, sensor_question_text, sensors_off_list
from girlframe.engine.m3_actor_state import ActorRef
from girlframe.engine.m3_actors import fingerprint
from girlframe.services.m3_access import Access
from girlframe.services.m3_enforcement_initiative import _cast
from girlframe.services.m3_npc_orders import NpcOrderService, ranked_issuer
from girlframe.services.m3_scene_requisitions import audience as protected_audience
from girlframe.services.m3_sentinel import require_communication
from girlframe.services.onboarding import WorkflowError
from girlframe.services.read_only_bot import GuildViewer

RULES = {"order": "play.basic.receive_orders", "sensors": "play.basic.check_sensors"}
CONSEQUENCES = ("incomplete_information", "punishment_later")
COUNTS = {"low": 1, "mid": 2, "high": 3}


class BasicHandlerAction(DeferredHandlerPlay):
    options = {
        "order": ("ISSUE_ORDER", RankedOrderDecision, ("instruction",)),
        "sensors": ("ANSWER_SENSORS", SensorAnswersDecision, ("answers", "consequence", "known")),
    }

    def _scope(self, c, db, room, *, operator=None, author):
        state, persona, control = self.handler._actor(c, controller=operator)
        policy = self.handler._enabled(c, db)
        access = Access(self.store)
        access.authorize(c, self.bot, "plays")
        review = self.store.policy.m3_approval
        if review is None or not access.activity_specialist_enabled(RULES[self.play]):
            raise WorkflowError("This campaign has no reviewed grant for that managed Basic Play.")
        self.game.unpaused(c)
        self.work.records.require_open(db, room)
        channel = db.execute("SELECT channel FROM room_channels WHERE room=?", (room,)).fetchone()
        members = db.execute("SELECT actor FROM participants WHERE room=?", (room,)).fetchall()
        if (
            channel is None
            or len(members) != 1
            or self.work.records._is_introduction(db, room)
            or not self.work.handler_room(c, db, room)
        ):
            raise WorkflowError("Use an ordinary Handler scene with exactly the original Pilot.")
        pilot = members[0][0]
        sheet = state.sheets.get(str(pilot))
        scene = self.game.scene(c, channel[0])
        if (
            pilot in (author, self.bot.user_id)
            or sheet is None
            or pilot not in state.order
            or set(scene["participants"]) != {pilot, self.bot.user_id}
            or protected_audience(c, self.store, scene["id"]) is not None
        ):
            raise WorkflowError("The original ordinary scene, authority or audience changed.")
        self.game.authorize(
            c, GuildViewer(pilot, self.store.policy.guild_id, True, False), game=False
        )
        cast = _cast(self.game, c, state, int(channel[0]))
        target = ActorRef(kind="pilot", entity=str(pilot), incarnation=sheet.character_id)
        issuer, authority = ranked_issuer(state, cast, self.bot.user_id)
        if (
            issuer != self.handler.enrollment.actor
            or len(cast.roles) != 1
            or not any(role.actor == target and role.controller == pilot for role in cast.roles)
        ):
            raise WorkflowError("Recover the original appointed Handler and native recipient.")
        scope = {
            "activation": persona.source_event,
            "audience": fingerprint(cast),
            "authority": authority,
            "channel": int(channel[0]),
            "floor": db.execute("SELECT max(rowid) FROM dialogue WHERE room=?", (room,)).fetchone()[
                0
            ],
            "game_revision": state.revision,
            "issuer": issuer.model_dump(mode="json"),
            "native_floor": self.handler._native_floor(c, scene["id"]),
            "pilot": pilot,
            "policy": policy,
            "review": [review.registry_sha256, review.reviewer, review.reference],
            "scene": scene["id"],
            "scene_revision": scene["revision"],
            "stop": self.handler._stop_revision(c, scene["id"]),
            "target": target.model_dump(mode="json"),
        }
        lock = self.game.lock(c, channel[0])
        if self.play == "order":
            if (
                not higher(state, self.bot.user_id, pilot)
                or self.game.pending_actions(c)
                or lock
                and lock["state"] != "released"
            ):
                raise WorkflowError("Only a current superior may issue an Order in an idle scene.")
            require_communication(c, self.store.campaign_id, state, issuer, (target,))
            identity = str(
                uuid5(UUID(scene["id"]), f"ranked-order:{json.dumps(scope, sort_keys=True)}")
            )
        else:
            identity, proof = self._sensor_choice(c, state, scope, lock)
            scope.update(proof)
        return identity, control, scope, sheet.callsign

    def _sensor_choice(self, c, state, scope, lock):
        if not lock or lock["state"] != "held":
            raise WorkflowError("Use the original locked Check Sensors Play.")
        action = self.game.action(c, lock["action_id"])
        pending = self.game.pending(c, action["id"])
        body = action["data"]
        result = body.get("result", {})
        tier = result.get("tier")
        questions = result.get("questions", [])
        pilot = scope["pilot"]
        if (
            action["actor_id"] != str(pilot)
            or action["scene_id"] != scope["scene"]
            or action["parent_id"] is not None
            or action["state"] in ("complete", "aborted")
            or body.get("play") != "check_sensors"
            or body.get("handler") != self.bot.user_id
            or body.get("private_audience")
            or body.get("actor_basic")
            or set(body.get("participants", ())) != {pilot, self.bot.user_id}
            or not body.get("receipt")
            or tier not in COUNTS
            or len(questions) != COUNTS[tier]
            or len(pending) != 1
        ):
            raise WorkflowError(
                "Only the original base Sensor questions qualify for this response."
            )
        [decision] = pending
        if (
            decision["kind"] != "handler_sensors"
            or decision["state"] != "pending"
            or decision["actor_id"] != str(self.bot.user_id)
        ):
            raise WorkflowError("Wait for the original Handler-owned Sensor answers.")
        self.game.action_characters(c, action, state)
        rolled = canonical_roll_event(c, self.store.campaign_id, action, pilot)
        events, choices = t.events, t.m2["m2_choices"]
        asked = c.scalar(
            sa.select(events.c.id)
            .join(
                choices, choices.c.id == sa.func.json_extract(events.c.payload_json, "$.choice_id")
            )
            .where(
                events.c.campaign_id == self.store.campaign_id,
                events.c.kind == "m2.choice_resolved",
                events.c.actor_id == str(pilot),
                sa.func.json_extract(events.c.payload_json, "$.action_id") == action["id"],
                choices.c.campaign_id == self.store.campaign_id,
                choices.c.action_id == action["id"],
                choices.c.kind == "actor_sensors",
            )
        )
        if asked is None:
            raise WorkflowError("Recover the original Pilot's filed Sensor questions.")
        return decision["id"], {
            "action": action["id"],
            "action_revision": action["revision"],
            "asked": asked,
            "choice_revision": decision["revision"],
            "questions": questions,
            "rolled": rolled,
            "tier": tier,
        }

    def basic_preparations(self, c, db, operator, rooms):
        cards = {}
        for room in rooms:
            try:
                identity, _, scope, callsign = self._scope(
                    c, db, room, operator=operator, author=operator
                )
            except (ValueError, WorkflowError):
                continue
            if self.approved in self._events(c, identity):
                continue
            card = {
                "play": self.play,
                "room": room,
                "revision": scope["game_revision"],
                "pilot": callsign,
            }
            if self.play == "sensors":
                card.update(
                    questions=self._questions(scope), consequence=self._needs_consequence(scope)
                )
            cards[identity] = card
        return cards

    @staticmethod
    def _questions(scope):
        return [sensor_question_text(question) for question in scope["questions"]]

    @staticmethod
    def _needs_consequence(scope):
        return scope["tier"] == "high" and sensors_off_list(scope["questions"], "high")

    def _approval_fields(self, data):
        if self.play == "order":
            return super()._approval_fields(data)
        if (
            data.keys() != {"action", "room", "revision", *self.approval_fields}
            or data["known"] is not True
        ):
            raise ValueError(
                "Confirm which answers the original Handler knows and can share with this Pilot."
            )
        answers, consequence = data["answers"], data["consequence"]
        if (
            not isinstance(answers, dict)
            or not isinstance(consequence, str)
            or any(
                not isinstance(value, str) or not value.strip() or RULES_IN_PROSE.search(value)
                for value in answers.values()
            )
        ):
            raise ValueError("Supply the original Handler's authorized answers.")
        return {"answers": answers, "consequence": consequence}

    def _prepare_approval(self, c, db, grant, room, revision, operator, fields):
        identity, controller, scope, _ = self._scope(
            c, db, room, operator=operator, author=operator
        )
        if identity != grant or revision != scope["game_revision"]:
            raise WorkflowError("The original scene or native action changed. Reopen its form.")
        if self.play == "order":
            if len(fields["instruction"]) > 1200:
                raise ValueError("State the actual direct order in 1–1200 characters.")
            return controller, scope, fields
        consequence = fields["consequence"]
        if set(fields["answers"]) != {f"a{i}" for i in range(1, len(scope["questions"]) + 1)} or (
            consequence not in CONSEQUENCES if self._needs_consequence(scope) else bool(consequence)
        ):
            raise ValueError("Provide each exact answer and the required original Handler choice.")
        answer = ChoiceAnswer(
            fields=fields["answers"], options=(consequence,) if consequence else ()
        )
        return controller, scope, answer.model_dump(mode="json")

    def _handoff(self, c, db, grant, approval):
        identity, control, scope, _ = self._scope(c, db, approval["room"], author=approval["actor"])
        if identity != grant:
            raise WorkflowError("Recover the original ranked Order or Sensor choice.")
        self._prove_transfer(c, control, scope, approval)
        return control

    def _project(self, c, db, viewer, grant, events):
        result = super()._project(c, db, viewer, grant, events)
        if result.get("effect") is not None:
            result["approved_details"] = asdict(self._prompt(events[self.approved]))
        return result

    def _prompt(self, approval):
        effect = approval["effect"]
        if self.play == "order":
            return RankedOrderPrompt(effect["instruction"])
        return SensorAnswersPrompt(
            tuple(
                (question, effect["fields"][f"a{i}"])
                for i, question in enumerate(self._questions(approval["scope"]), 1)
            ),
            next(iter(effect["options"]), ""),
        )

    def _file(self, grant, approval):
        scope, effect = approval["scope"], approval["effect"]
        key = self.dispatch_prefix + grant
        if self.play == "order":
            NpcOrderService(self.game).issue(
                self.bot,
                key,
                scope["channel"],
                ActorRef.model_validate(scope["issuer"]),
                scope["pilot"],
                scope["game_revision"],
                effect["instruction"],
                origin_kind="ranked",
            )
        else:
            self.game.respond(
                self.bot,
                key,
                grant,
                scope["choice_revision"],
                ChoiceAnswer.model_validate_json(json.dumps(effect)),
            )
