"""Explicitly enrolled Handler dialogue for ordinary Activity rooms."""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
from threading import Thread
from typing import Literal
from uuid import UUID

import sqlalchemy as sa
from activity_scene_work import PRIVATE_HANDLER_CONSENT as CONSENT_FIELD
from campaign_registry import CampaignBinding
from handler_control import HandlerControl

from girlframe.ai.conversation import RULES_IN_PROSE
from girlframe.database import tables as t
from girlframe.engine.m3_actor_state import ActorRef
from girlframe.engine.m3_handler_consequences import active_handler
from girlframe.services.handler_setup import HandlerService
from girlframe.services.m2_state import load_state
from girlframe.services.m3_handler_creation import HandlerCreationService
from girlframe.services.m3_scene_requisitions import audience as protected_audience
from girlframe.services.onboarding import WorkflowError
from girlframe.services.read_only_bot import GuildViewer
from girlframe.services.scene_safety import EVENT as SCENE_STOP

QUIET_SECONDS = 120
MAX_AGE_SECONDS = 600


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


@dataclass(frozen=True)
class OpeningReplyPrompt:
    actor: ActorRef
    source: str
    opening: str
    voice: str
    foundation_priority: str
    choices: tuple[str, ...] = ("SAY", "WAIT")


@dataclass(frozen=True)
class HandlerChoice:
    choice: Literal["SAY", "WAIT"]
    line: str = ""


@dataclass(frozen=True)
class HandlerActivityEnrollment:
    binding: CampaignBinding
    actor: ActorRef
    facilitator: int
    choose: Callable[[OrdinaryReplyPrompt | OpeningReplyPrompt], HandlerChoice]
    provider_scope: str | None = None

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
            if data["enabled"] != enabled:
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
        revision, enabled = self._policy(db)
        facilitator = GuildViewer(
            self.enrollment.facilitator, self.store.policy.guild_id, True, False
        )
        if not enabled or not self._facilitator(c, facilitator):
            raise WorkflowError("The current Facilitator has not enabled Handler activity.")
        return revision

    def _actor(self, c):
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
            or controlled_by != bot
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
        if (
            row["kind"] != "reply"
            or row["result"]
            or row["revision"] != 0
            or row["generation_key"] is not None
            or not payload.get(CONSENT_FIELD)
            or payload["cue"] != "question"
            or not payload["source"]
            or pilot == bot
        ):
            raise WorkflowError(
                "Require an unchanged, consented question with its own transmission."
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
            """SELECT rowid AS id, actor, callsign, body, author_character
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
        notes = HandlerCreationService(self.store).active_notes(c, state, self.enrollment.actor)
        prompt = OrdinaryReplyPrompt(
            self.enrollment.actor,
            row["id"],
            source["body"],
            payload["text"],
            notes.voice if notes else "",
            (notes.priority or notes.obligation) if notes else "",
        )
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
            },
            sort_keys=True,
        )
        return stamp, prompt, persona.draft.name, sheet.character_id

    def admit(self, c, db, identity):
        row = self.work.record(db, identity)
        stamp, _, _, _ = self._scope(c, db, row)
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
        return work, packet, label, recipient

    def claim(self):
        with self.store.transaction() as c, self.work.write() as db:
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
                _, packet, _, _ = self._current_request(c, db, record)
            except WorkflowError:
                self._finish(db, identity, "blocked")
                return None
            self._finish(db, identity, "claimed")
            return identity, packet

    def apply(self, identity, packet, choice):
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
                and (not text or len(text) > 360 or RULES_IN_PROSE.search(text))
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


def start_handler_activity_worker(snapshot, activity_work, *, interval=1):
    from activity_pilot_worker import WorkerStop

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
                    if work is None or active.retired or active.resetting:
                        continue
                    claim = work.claim()
                    executor = work
                    if claim is None:
                        executor = active.shared_handler
                        claim = executor.claim()
                if claim is None or stop.is_set():
                    continue
                identity, packet = claim
                try:
                    choice = work.enrollment.choose(packet)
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
