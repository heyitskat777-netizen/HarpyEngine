"""Explicitly enrolled Handler dialogue for ordinary Activity rooms."""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Callable
from contextlib import ExitStack, closing
from dataclasses import dataclass
from hashlib import sha256
from itertools import combinations
from threading import Thread
from typing import Literal
from uuid import UUID

import sqlalchemy as sa
from activity_scene_work import HANDLER_ESCALATION_CONSENT
from activity_scene_work import PRIVATE_HANDLER_CONSENT as CONSENT_FIELD
from campaign_registry import CampaignBinding
from handler_control import HandlerControl
from pydantic import Field, ValidationError

from girlframe.ai.contracts import RP_TEXT, Contract
from girlframe.ai.conversation import RULES_IN_PROSE
from girlframe.database import tables as t
from girlframe.engine.m3_actor_state import ActorRef
from girlframe.engine.m3_handler_consequences import active_handler
from girlframe.engine.m3_handler_play_state import Effect
from girlframe.services.director_context import next_contribution_ordinal
from girlframe.services.handler_setup import HandlerService
from girlframe.services.m2_state import load_state
from girlframe.services.m3_access import Access
from girlframe.services.m3_handler_creation import HandlerCreationService
from girlframe.services.m3_handler_plays import HandlerPlayService, _authority, _source
from girlframe.services.m3_scene_requisitions import audience as protected_audience
from girlframe.services.onboarding import WorkflowError
from girlframe.services.read_only_bot import GuildViewer
from girlframe.services.scene_safety import EVENT as SCENE_STOP

QUIET_SECONDS = 120
MAX_AGE_SECONDS = 600
ESCALATION_REQUESTED = "activity.handler_escalation_requested"


def binding_scope(binding: CampaignBinding) -> tuple[str | None, ...]:
    """The display title has no role in a campaign binding."""
    return (
        str(UUID(binding.id)),
        binding.application_id,
        binding.guild_id,
        binding.role_id,
        binding.channel_id,
        binding.handler_id,
        binding.facilitator_id,
    )


@dataclass(frozen=True)
class OrdinaryReplyPrompt:
    actor: ActorRef
    request: str
    transmission: str
    question: str
    voice: str
    foundation_priority: str
    choices: tuple[str, ...] = ("SAY", "WAIT")
    cue: Literal["question", "report"] = "question"


@dataclass(frozen=True)
class OpeningReplyPrompt:
    actor: ActorRef
    source: str
    opening: str
    voice: str
    foundation_priority: str
    choices: tuple[str, ...] = ("SAY", "WAIT")


@dataclass(frozen=True)
class SceneReplyPrompt(OpeningReplyPrompt):
    """A single new shared transmission, without a private request or native effect."""

    listeners: tuple[str, ...] = ()
    source_listener: str = ""
    earlier_replies: tuple[str, ...] = ()
    memory_scope: str = ""  # Local verification only. Never sent to the chooser model.
    promises: tuple[tuple[str, str], ...] = ()
    initiate: bool = False
    automatic: bool = False
    # Parallel to promises. Local keys are never exposed to a model.
    promise_keys: tuple[tuple[int, int], ...] = ()
    say_to_keep: str = ""
    next_break_busy: bool = False
    missed_break: bool = False


@dataclass(frozen=True)
class SharedBriefPrompt(OpeningReplyPrompt):
    revision: int = 0
    choices: tuple[str, ...] = ("BRIEF", "WAIT")


class SharedBriefDecision(Contract):
    choice: Literal["BRIEF", "WAIT"]


@dataclass(frozen=True)
class HighFlirtBriefPrompt:
    wording: str


@dataclass(frozen=True)
class EscalationPrompt(OrdinaryReplyPrompt):
    choices: tuple[str, ...] = ("ESCALATE", "WAIT")
    cue: Literal["question", "report"] = "report"


class EscalationChoice(Contract):
    choice: Literal["ESCALATE", "WAIT"]
    account: str = Field(default="", max_length=360)
    detail: str = Field(default="", max_length=360)
    stakes: str = Field(default="", max_length=360)


@dataclass(frozen=True)
class ExpectationPrompt:
    account: str
    detail: str
    stakes: str


class ExpectationDecision(Contract):
    choice: Literal["EXPECTATION", "WAIT"]


@dataclass(frozen=True)
class SupportPrompt:
    account: str
    name: str
    department: str
    description: str
    location: str


class SupportDecision(Contract):
    choice: Literal["SUPPORT", "WAIT"]


@dataclass(frozen=True)
class MessTagPrompt:
    account: str
    tag: str


class MessTagDecision(Contract):
    choice: Literal["TAG", "WAIT"]


@dataclass(frozen=True)
class OffDutyLinkPrompt:
    account: str


class OffDutyLinkDecision(Contract):
    choice: Literal["LINK_OFF_DUTY", "WAIT"]


@dataclass(frozen=True)
class PunishPrompt:
    account: str
    options: tuple[tuple[str, str], ...]


class PunishDecision(Contract):
    choice: Literal["QUALITY_TIME", "REDUCED_SOCIALIZATION", "STRICT_REGULATIONS", "WAIT"]


@dataclass(frozen=True)
class DiscoveryPrompt:
    order: str


class DiscoveryDecision(Contract):
    choice: Literal["DISCOVER", "WAIT"]


@dataclass(frozen=True)
class ObservationPrompt:
    options: tuple[str, ...]
    count: int

    def selections(self):
        return {"+".join(values): values for values in combinations(self.options, self.count)}


class ObservationDecision(Contract):
    choice: str


@dataclass(frozen=True)
class RankedOrderPrompt:
    instruction: str


class RankedOrderDecision(Contract):
    choice: Literal["ISSUE_ORDER", "WAIT"]


@dataclass(frozen=True)
class SensorAnswersPrompt:
    answers: tuple[tuple[str, str], ...]
    consequence: str


class SensorAnswersDecision(Contract):
    choice: Literal["ANSWER_SENSORS", "WAIT"]


@dataclass(frozen=True)
class HandlerChoice:
    choice: Literal["SAY", "BRIEF", "WAIT", "REPLY", "CLARIFY_PUBLIC"]
    line: str = ""
    commitment: str = ""
    say_to_keep: str = ""
    receipt_for: int = 0
    evidence: str = ""


HandlerPrompt = (
    OrdinaryReplyPrompt
    | OpeningReplyPrompt
    | HighFlirtBriefPrompt
    | ExpectationPrompt
    | SupportPrompt
    | MessTagPrompt
    | OffDutyLinkPrompt
    | PunishPrompt
    | DiscoveryPrompt
    | ObservationPrompt
    | RankedOrderPrompt
    | SensorAnswersPrompt
)
ActivityDecision = (
    HandlerChoice
    | SharedBriefDecision
    | EscalationChoice
    | ExpectationDecision
    | SupportDecision
    | MessTagDecision
    | OffDutyLinkDecision
    | PunishDecision
    | DiscoveryDecision
    | ObservationDecision
    | RankedOrderDecision
    | SensorAnswersDecision
)


@dataclass(frozen=True)
class HandlerActivityEnrollment:
    binding: CampaignBinding
    actor: ActorRef
    facilitator: int
    choose: Callable[
        [HandlerPrompt],
        ActivityDecision | None,
    ]
    provider_scope: str | None = None
    ready: Callable[[], bool] = lambda: True

    def __post_init__(self):
        if (
            self.actor.kind != "handler"
            or self.actor.entity != self.binding.application_id
            or self.binding.handler_id != self.binding.application_id
            or self.binding.channel_id is None
            or self.facilitator == int(self.binding.application_id)
            or (
                self.binding.facilitator_id is not None
                and str(self.facilitator) != self.binding.facilitator_id
            )
        ):
            raise ValueError(
                "Enroll the appointed Handler and Facilitator of one channel-bound campaign."
            )

    def matches(self, binding: CampaignBinding) -> bool:
        return binding_scope(self.binding) == binding_scope(binding)


class OrdinaryHandlerReplies:
    reply_policy = None

    def __init__(self, setup, enrollment: HandlerActivityEnrollment, current: Callable[[], bool]):
        self.setup = setup
        self.store, self.game, self.work = setup.store, setup.game, setup.scene_work
        self.enrollment, self.current = enrollment, current
        scope = binding_scope(enrollment.binding), enrollment.actor.token, enrollment.facilitator
        self.policy_scope = json.dumps(
            scope if enrollment.provider_scope is None else (*scope, enrollment.provider_scope)
        )
        self.control = HandlerControl(self.store)
        if not self.store.managed_activity or self.store.campaign_id != str(
            UUID(enrollment.binding.id)
        ):
            raise ValueError("Require the explicitly enrolled managed Activity store.")
        with self.work.write() as db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS handler_activity_policy (
                       singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                       revision INTEGER NOT NULL, enabled INTEGER NOT NULL, scope TEXT NOT NULL
                   )"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS ordinary_handler_replies (
                       work_id TEXT PRIMARY KEY, room TEXT NOT NULL UNIQUE, scope TEXT NOT NULL,
                       ready REAL NOT NULL, expires REAL NOT NULL,
                       status TEXT NOT NULL DEFAULT 'pending', entry INTEGER
                   )"""
            )

            # Keep delivered lines and signed policy across startup. An unclaimed
            # request from a previous connection must not be sent by a new one.
            self.previous_questions = frozenset(
                row[0]
                for row in db.execute(
                    "SELECT work_id FROM ordinary_handler_replies WHERE status='pending'"
                )
            )

    def _policy(self, db):
        row = db.execute("SELECT revision, enabled, scope FROM handler_activity_policy").fetchone()
        return (row[0], bool(row[1] and row[2] == self.policy_scope)) if row else (0, False)

    def _facilitator(self, c, viewer):
        return (
            viewer.user_id == self.enrollment.facilitator
            and not viewer.ai_pilot
            and self.work.clearance(c, viewer)[0]
        )

    def policy(self, viewer):
        with (
            self.store.engine.connect() as c,
            closing(sqlite3.connect(self.work.records.path)) as db,
        ):
            self.game.authorize(c, viewer, game=False)
            revision, enabled = self._policy(db)
            if self.reply_policy is not None:
                _, enabled = self.reply_policy.handler_policy(c, db)
            return {
                "revision": revision,
                "enabled": enabled,
                "facilitator": self._facilitator(c, viewer),
            }

    def configure(self, viewer, data):
        if (
            data.keys() != {"revision", "enabled"}
            or type(data["revision"]) is not int
            or type(data["enabled"]) is not bool
        ):
            raise ValueError("Use the current Handler activity policy.")
        with self.store.transaction() as c, self.work.write() as db:
            if not self.current() or not self._facilitator(c, viewer):
                raise WorkflowError(
                    "Only the current enrolled Facilitator can set Handler activity."
                )
            revision, enabled = self._policy(db)
            if data["revision"] != revision:
                raise WorkflowError("The Handler activity policy changed.")
            # Persist an explicit first Stop even if approval has never been given.
            if revision == 0 or data["enabled"] != enabled:
                if data["enabled"]:
                    self._actor(c)
                revision, enabled = revision + 1, data["enabled"]
                db.execute(
                    """INSERT INTO handler_activity_policy VALUES (1,?,?,?)
                       ON CONFLICT(singleton) DO UPDATE SET revision=excluded.revision,
                       enabled=excluded.enabled, scope=excluded.scope""",
                    (revision, enabled, self.policy_scope),
                )
            return {"revision": revision, "enabled": enabled}

    def _enabled(self, c, db):
        # Campaign permission grants the connection only. Every native dispatch
        # continues to require its own exact operator, actor, grant and signed release.
        if self.reply_policy is None:
            revision, enabled = self._policy(db)
        else:
            revision, enabled = self.reply_policy.handler_policy(c, db)
        facilitator = GuildViewer(
            self.enrollment.facilitator, self.store.policy.guild_id, True, False
        )
        if not enabled or not self._facilitator(c, facilitator):
            raise WorkflowError("The current Facilitator has not enabled Handler activity.")
        return revision

    def _actor(self, c, *, controller=None):
        if not self.current() or not self.store._binding_matches(c):
            raise WorkflowError("The original campaign binding is unavailable.")
        state = load_state(c, self.store.campaign_id)
        actor, persona = active_handler(state), state.handler_persona
        control_revision, controlled_by = self.control.current(c)
        bot = self.store.policy.application_id
        viewer = self.setup.handler
        if (
            actor != self.enrollment.actor
            or persona is None
            or persona.owner != bot
            or self.enrollment.actor.entity != str(bot)
            or controlled_by != (bot if controller is None else controller)
            or viewer.user_id != bot
            or viewer.ai_pilot
            or viewer.is_administrator
        ):
            raise WorkflowError(
                "Require the current activated AI Handler and its original control."
            )
        HandlerService(self.store).authorize(c, viewer)
        if not c.scalar(
            sa.select(t.events.c.id).where(
                t.events.c.campaign_id == self.store.campaign_id,
                t.events.c.id == persona.source_event,
                t.events.c.kind == "m3.handler_activated",
                t.events.c.actor_id == str(bot),
            )
        ):
            raise WorkflowError("Require the original native Handler activation.")

        return state, persona, control_revision

    def _stop_revision(self, c, scene):
        return c.scalar(
            sa.select(sa.func.max(t.events.c.seq)).where(
                t.events.c.campaign_id == self.store.campaign_id,
                sa.or_(
                    t.events.c.kind == "safety.changed",
                    sa.and_(
                        t.events.c.kind == SCENE_STOP,
                        sa.func.json_extract(t.events.c.payload_json, "$.scene") == scene,
                    ),
                ),
            )
        )

    def _native_floor(self, c, scene):
        # Pilot comms and reviewed dialogue use this signed engine input ledger.
        event = t.events
        return c.scalar(
            sa.select(sa.func.max(event.c.seq)).where(
                event.c.campaign_id == self.store.campaign_id,
                event.c.kind == "director.input",
                sa.func.json_extract(event.c.payload_json, "$.scene_id") == scene,
                sa.func.json_extract(event.c.payload_json, "$.status") == "accepted",
            )
        )

    def _scope(self, c, db, row):
        state, persona, control_revision = self._actor(c)
        epoch = self._enabled(c, db)
        viewer = self.setup.handler
        bot = viewer.user_id
        payload, room, pilot = json.loads(row["payload"]), row["room"], row["owner"]
        escalation = payload.get(HANDLER_ESCALATION_CONSENT) is True
        cue = payload["cue"]
        if (
            row["kind"] != "reply"
            or row["result"]
            or row["revision"] != 0
            or row["generation_key"] is not None
            or (not escalation and not payload.get(CONSENT_FIELD))
            or cue not in (("report",) if escalation else ("question", "report"))
            or not payload["source"]
            or pilot == bot
        ):
            raise WorkflowError(
                "Require an unchanged, consented question or report with its own transmission."
            )
        self.work.current(c, db, viewer, row, 0)
        if self.setup.records._is_introduction(db, room):
            raise WorkflowError("Use an ordinary scene.")
        if {r[0] for r in db.execute("SELECT actor FROM participants WHERE room=?", (room,))} != {
            pilot
        }:
            raise WorkflowError("A private reply requires exactly the consenting Pilot.")
        channel = db.execute("SELECT channel FROM room_channels WHERE room=?", (room,)).fetchone()
        if channel is None:
            raise WorkflowError("The original Activity room has no native scene.")
        scene = self.game.scene(c, channel[0])
        if (
            set(scene["participants"]) != {pilot, bot}
            or protected_audience(c, self.store, scene["id"]) is not None
        ):
            raise WorkflowError("The native scene cast or scope changed.")
        sheet = state.sheets.get(str(pilot))
        pilot_viewer = GuildViewer(pilot, self.store.policy.guild_id, True, False)
        self.game.authorize(c, pilot_viewer, game=False)
        if sheet is None or sheet.character_id != payload["pilot"]:
            raise WorkflowError("The original Pilot's character changed.")
        source = db.execute(
            """SELECT rowid AS id, actor, callsign, body, author_character, request_key
               FROM dialogue WHERE room=? ORDER BY rowid DESC LIMIT 1""",
            (room,),
        ).fetchone()
        if (
            source is None
            or source["actor"] != pilot
            or source["author_character"] != sheet.character_id
            or {key: source[key] for key in ("id", "callsign", "body")} != payload["source"]
        ):
            raise WorkflowError("The consenting Pilot no longer owns the current floor.")

        self.game.scene_unpaused(c, scene["id"])
        stop = self._stop_revision(c, scene["id"])
        notes = (
            None
            if escalation
            else HandlerCreationService(self.store).active_notes(c, state, self.enrollment.actor)
        )
        prompt_type = EscalationPrompt if escalation else OrdinaryReplyPrompt
        prompt = prompt_type(
            self.enrollment.actor,
            row["id"],
            source["body"],
            payload["text"],
            notes.voice if notes else "",
            (notes.priority or notes.obligation) if notes else "",
            cue=cue,
        )
        native = {}
        if escalation:
            Access(self.store).authorize(c, viewer, "plays")
            target = ActorRef(kind="pilot", entity=str(pilot), incarnation=sheet.character_id)
            grants = [
                item.id
                for item in state.handler_plays
                if item.state == "pending"
                and item.source == "ordinary"
                and item.clause == "basic_handler_play"
                and item.offered_play == "escalate"
                and item.scope.scene_id == scene["id"]
                and item.targets == (target,)
                and item.chooser_actor == self.enrollment.actor
                and item.chooser_controller == bot
            ]
            if len(grants) != 1:
                raise WorkflowError("Require one pending Escalate grant for this original Pilot.")
            _, grant = _source(c, self.game, grants[0])
            _authority(c, self.game, state, grant)
            native = {
                "grant": grant.id,
                "grant_event": grant.source_event,
                "game_revision": state.revision,
                "source_receipt": source["request_key"],
                "native_contributions": next_contribution_ordinal(
                    c, self.store.campaign_id, scene["id"]
                ),
            }
        stamp = json.dumps(
            {
                "binding": binding_scope(self.enrollment.binding),
                "actor": self.enrollment.actor.token,
                "activation": persona.source_event,
                "control": control_revision,
                "scene": scene["id"],
                "scene_revision": scene["revision"],
                "room": room,
                "pilot": pilot,
                "character": sheet.character_id,
                "turn": source["id"],
                "native_floor": self._native_floor(c, scene["id"]),
                "work": row["id"],
                "request_hash": sha256(row["payload"].encode()).hexdigest(),
                "stop": stop,
                "policy": epoch,
                **native,
            },
            sort_keys=True,
        )
        return stamp, prompt, persona.draft.name, sheet.character_id

    def admit(self, c, db, identity):
        row = self.work.record(db, identity)
        stamp, prompt, _, _ = self._scope(c, db, row)
        if db.execute(
            "SELECT 1 FROM handler_opening_replies WHERE room=?", (row["room"],)
        ).fetchone():
            raise WorkflowError("This room already has its one Handler opportunity.")
        ready = self.store.clock() + QUIET_SECONDS
        changed = db.execute(
            """INSERT INTO ordinary_handler_replies (work_id,room,scope,ready,expires)
               VALUES (?,?,?,?,?) ON CONFLICT(room) DO NOTHING""",
            (identity, row["room"], stamp, ready, ready + MAX_AGE_SECONDS),
        )
        if changed.rowcount != 1:
            raise WorkflowError("This room already has its one consented Handler opportunity.")
        if isinstance(prompt, EscalationPrompt):
            self.store._audit(
                c,
                row["owner"],
                "handler-escalation-consent:" + identity,
                ESCALATION_REQUESTED,
                {"work": identity, "scope": stamp},
            )

    @staticmethod
    def _finish(db, identity, status, entry=None):
        db.execute(
            "UPDATE ordinary_handler_replies SET status=?, entry=? WHERE work_id=?",
            (status, entry, identity),
        )

    def _current_request(self, c, db, record):
        if self.store.clock() > record["expires"]:
            raise WorkflowError("The original quiet opportunity expired.")
        work = self.work.record(db, record["work_id"])
        stamp, packet, label, recipient = self._scope(c, db, work)
        if record["scope"] != stamp:
            raise WorkflowError("The original source, consent or authority changed.")
        if isinstance(packet, EscalationPrompt):
            identity = record["work_id"]
            proof = c.scalar(
                sa.select(t.events.c.payload_json).where(
                    t.events.c.campaign_id == self.store.campaign_id,
                    t.events.c.kind == ESCALATION_REQUESTED,
                    t.events.c.command_key == "handler-escalation-consent:" + identity,
                    t.events.c.actor_id == str(work["owner"]),
                )
            )
            if not proof or json.loads(proof) != {"work": identity, "scope": stamp}:
                raise WorkflowError("The signed escalation request changed.")
        return work, packet, label, recipient

    def claim(self):
        with self.store.transaction() as c, self.work.write() as db:
            self._recover_escalations(c, db)
            now = self.store.clock()
            record = db.execute(
                """SELECT * FROM ordinary_handler_replies
                   WHERE status='pending' AND ready<=? ORDER BY ready, work_id LIMIT 1""",
                (now,),
            ).fetchone()
            if record is None:
                return None
            identity = record["work_id"]
            try:
                if identity in self.previous_questions:
                    raise WorkflowError("The Handler connection changed before this request.")
                _, packet, _, _ = self._current_request(c, db, record)
            except WorkflowError:
                self._finish(db, identity, "blocked")
                return None
            self._finish(db, identity, "claimed")
            return identity, packet

    def apply(self, identity, packet, choice):
        if isinstance(packet, EscalationPrompt):
            return self._apply_escalation(identity, packet, choice)
        # The engine lock fences safety and actor changes until the existing Activity
        # store commits both the private line and the ledger. The engine write is empty.
        with self.store.transaction() as c, self.work.write() as db:
            record = db.execute(
                "SELECT * FROM ordinary_handler_replies WHERE work_id=? AND status='claimed'",
                (identity,),
            ).fetchone()
            if record is None:
                return
            try:
                work, latest, label, recipient = self._current_request(c, db, record)
                if latest != packet:
                    raise WorkflowError("The authorized Handler input changed.")
            except WorkflowError:
                self._finish(db, identity, "blocked")
                return
            if (
                not isinstance(choice, HandlerChoice)
                or choice.choice not in packet.choices
                or not isinstance(choice.line, str)
            ):
                self._finish(db, identity, "invalid")
                return
            text = choice.line.strip()
            if (choice.choice == "WAIT" and text) or (
                choice.choice == "SAY"
                and (not text or len(text) > RP_TEXT or RULES_IN_PROSE.search(text))
            ):
                self._finish(db, identity, "invalid")
                return
            if choice.choice == "WAIT":
                self._finish(db, identity, "waiting")
                return
            key = "ordinary-handler:" + identity
            entry = self.setup.records._send_private(
                db,
                key,
                {"id": f"handler-{self.enrollment.actor.entity}", "label": label},
                f"pilot-{recipient}",
                text,
            )["entry"]
            receipt = {"status": "filed", "room": work["room"], "work": identity}
            db.execute(
                "UPDATE scene_work SET result=?, revision=revision+1 WHERE id=?",
                (
                    json.dumps(
                        {
                            "status": "filed",
                            "room": work["room"],
                            "receipt": receipt,
                            "intent": [self.setup.handler.user_id, key, 0, "private_reply", {}],
                        }
                    ),
                    identity,
                ),
            )
            self._finish(db, identity, "committed", entry)

    @staticmethod
    def _escalation_key(identity):
        return "handler-escalation:" + identity

    def _recover_escalations(self, c, db):
        # The native receipt is authoritative if the process ended before filing Activity work.
        rows = db.execute(
            """SELECT work_id, room, scope FROM ordinary_handler_replies
               WHERE status='claimed' AND json_type(scope,'$.grant')='text'"""
        ).fetchall()
        for row in rows:
            key = self._escalation_key(row["work_id"])
            receipt = c.scalar(
                sa.select(t.commands.c.outcome_json).where(
                    t.commands.c.campaign_id == self.store.campaign_id,
                    t.commands.c.interaction_key == key,
                )
            )
            if receipt:
                result = json.loads(receipt)
                if (
                    result.get("state") == "complete"
                    and result.get("id") == json.loads(row["scope"])["grant"]
                ):
                    self._file_escalation(db, row, result)

    def _file_escalation(self, db, row, result):
        identity = row["work_id"]
        receipt = {"status": "filed", "work": identity, "room": row["room"], "grant": result["id"]}
        db.execute(
            "UPDATE scene_work SET result=?, revision=revision+1 WHERE id=? AND result IS NULL",
            (
                json.dumps(
                    receipt
                    | {
                        "receipt": receipt,
                        "intent": [
                            self.setup.handler.user_id,
                            self._escalation_key(identity),
                            0,
                            "escalate",
                            {},
                        ],
                    }
                ),
                identity,
            ),
        )
        self._finish(db, identity, "committed")

    def _apply_escalation(self, identity, packet, choice):
        if not isinstance(choice, EscalationChoice):
            choice = None
        fields = (
            (choice.account.strip(), choice.detail.strip(), choice.stakes.strip()) if choice else ()
        )
        effect = None
        if choice and choice.choice == "ESCALATE":
            try:
                if not any(RULES_IN_PROSE.search(value) for value in fields):
                    effect = Effect(
                        kind="escalate", account=fields[0], detail=fields[1], stakes=fields[2]
                    )
            except ValidationError:
                pass

        def verify(c, db):
            row = db.execute(
                "SELECT * FROM ordinary_handler_replies WHERE work_id=? AND status='claimed'",
                (identity,),
            ).fetchone()
            if row is None:
                raise WorkflowError("The original Handler escalation is unavailable.")
            _, latest, _, _ = self._current_request(c, db, row)
            if latest != packet:
                raise WorkflowError("The signed escalation request changed.")
            return row

        with self.store.transaction() as c, self.work.write() as db:
            self._recover_escalations(c, db)
            try:
                row = verify(c, db)
            except WorkflowError:
                db.execute(
                    "UPDATE ordinary_handler_replies SET status='blocked' "
                    "WHERE work_id=? AND status='claimed'",
                    (identity,),
                )
                return
            scope = json.loads(row["scope"])
            if effect is None:
                waiting = choice is not None and choice.choice == "WAIT" and not any(fields)
                self._finish(db, identity, "waiting" if waiting else "invalid")
                return

        # Native submit owns the engine transaction. Hold the Activity source lock until
        # that transaction has committed, then acknowledge its durable receipt.
        try:
            with ExitStack() as stack:

                def guard(c):
                    db = stack.enter_context(self.work.write())
                    current = verify(c, db)
                    if current["scope"] != row["scope"]:
                        raise WorkflowError("The original escalation scope changed.")

                with self.store.source_guard(guard):
                    HandlerPlayService(self.store).submit(
                        self.setup.handler,
                        self._escalation_key(identity),
                        scope["grant"],
                        scope["game_revision"],
                        "escalate",
                        effect,
                    )
        except WorkflowError:
            with self.work.write() as db:
                db.execute(
                    "UPDATE ordinary_handler_replies SET status='blocked' "
                    "WHERE work_id=? AND status='claimed'",
                    (identity,),
                )
            return
        with self.store.transaction() as c, self.work.write() as db:
            self._recover_escalations(c, db)


def start_handler_activity_worker(snapshot, activity_work, *, interval=1):
    from activity_pilot_worker import WorkerStop

    from girlframe.ai.model_transport import ModelInvalidResponse, ModelUnavailable

    stop = WorkerStop()

    def run():
        while not stop.wait(interval):
            active = snapshot()
            if active is None:
                continue
            with activity_work() as allowed:
                if not allowed or stop.is_set():
                    continue
                with active.work_lock:
                    work = active.ordinary_handler
                    if (
                        work is None
                        or active.retired
                        or active.resetting
                        or not work.enrollment.ready()
                    ):
                        continue
                    try:
                        claim = None
                        with stop.commit():
                            for executor in active.deferred_plays.values():
                                claim = executor.claim()
                                if claim is not None:
                                    break
                    except WorkflowError:
                        if stop.is_set():
                            return
                        raise
                    if claim is None:
                        executor = work
                        claim = executor.claim()
                    if claim is None:
                        executor = active.shared_handler
                        claim = executor.claim()
                    for selection in (
                        active.scene_replies.managed_turns if active.scene_replies else None,
                        active.handler_discovery,
                        active.handler_observation,
                        active.handler_flirt_brief,
                    ):
                        if claim is None and selection is not None:
                            executor = selection
                            with stop.commit():
                                claim = executor.claim()
                if claim is None or stop.is_set():
                    continue
                identity, packet = claim
                try:
                    try:
                        choice = work.enrollment.choose(packet)
                    except ModelInvalidResponse:
                        logging.getLogger(__name__).warning(
                            "Handler returned an unconfirmed reply. Held for review."
                        )
                        continue
                    except ModelUnavailable:
                        # The durable claim holds this turn. Other work remains independent.
                        logging.getLogger(__name__).warning(
                            "Handler provider unavailable. Reply held for review."
                        )
                        continue
                    with active.work_lock, stop.commit():
                        executor.apply(identity, packet, choice)
                except Exception:
                    # A lost result leaves a consumed claim for operator review.
                    if not stop.is_set():
                        logging.getLogger(__name__).warning(
                            "The Activity Handler worker stopped with an unconfirmed reply."
                        )
                    return

    worker = Thread(target=run, daemon=True, name="activity-handler")
    worker.start()
    return stop, worker
