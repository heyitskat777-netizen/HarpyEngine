"""Audience-bound Handler lines after a filed ordinary Activity opening."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from hashlib import sha256

import sqlalchemy as sa
from ordinary_handler_reply import (
    MAX_AGE_SECONDS,
    QUIET_SECONDS,
    HandlerChoice,
    OpeningReplyPrompt,
    OrdinaryHandlerReplies,
    binding_scope,
)

from girlframe.ai.conversation import RULES_IN_PROSE
from girlframe.database import tables as t
from girlframe.services.m3_handler_creation import HandlerCreationService
from girlframe.services.m3_scene_requisitions import audience as protected_audience
from girlframe.services.onboarding import WorkflowError
from girlframe.services.read_only_bot import GuildViewer


class ManagedHandlerScenes:
    def __init__(self, handler: OrdinaryHandlerReplies):
        self.handler = handler
        self.store, self.work, self.game = handler.store, handler.work, handler.game
        with self.work.write() as db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS handler_opening_consents (
                       room TEXT NOT NULL, actor INTEGER NOT NULL, scope TEXT NOT NULL,
                       PRIMARY KEY (room, actor)
                   )"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS handler_opening_replies (
                       room TEXT PRIMARY KEY, scope TEXT NOT NULL, ready REAL NOT NULL,
                       expires REAL NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
                       line TEXT, callsign TEXT
                   )"""
            )

    def _scope(self, c, db, room):
        state, persona, control = self.handler._actor(c)
        epoch = self.handler._enabled(c, db)
        self.game.unpaused(c)
        records = self.work.records
        records.require_open(db, room)
        channel = db.execute("SELECT channel FROM room_channels WHERE room=?", (room,)).fetchone()
        if (
            not channel
            or records._is_introduction(db, room)
            or not self.work.handler_room(c, db, room)
        ):
            raise WorkflowError("Use an ordinary Activity room with its appointed Handler.")
        scene = self.game.scene(c, channel[0])
        self.game.scene_unpaused(c, scene["id"])
        human = {
            actor for (actor,) in db.execute("SELECT actor FROM participants WHERE room=?", (room,))
        }
        facilitator = self.handler.enrollment.facilitator
        if (
            len(human) < 2
            or set(scene["participants"]) != human | {self.handler.setup.handler.user_id}
            or protected_audience(c, self.store, scene["id"]) is not None
        ):
            raise WorkflowError("Use the exact current shared scene audience.")
        characters = {}
        for actor in sorted(human):
            self.game.authorize(
                c, GuildViewer(actor, self.store.policy.guild_id, True, False), game=False
            )
            sheet = state.sheets.get(str(actor))
            if sheet is None or sheet.character_id is None:
                raise WorkflowError("Require current Pilot characters for the shared scene.")
            characters[str(actor)] = sheet.character_id
        actions = t.m2["m2_actions"]
        if (
            c.scalar(
                sa.select(actions.c.id)
                .where(
                    actions.c.campaign_id == self.store.campaign_id,
                    actions.c.scene_id == scene["id"],
                )
                .limit(1)
            )
            is not None
        ):
            raise WorkflowError("This scene has native Play activity.")
        source = db.execute(
            """SELECT w.id, w.revision, d.rowid AS floor, d.body, d.created
               FROM scene_work w
               JOIN scene_briefs b ON b.room=? AND b.voice='gm'
               JOIN dialogue d ON d.request_key=b.transmission AND d.room=b.room
               WHERE w.kind='opening' AND json_extract(w.result,'$.status')='filed'
                 AND json_extract(w.result,'$.room')=b.room
                 AND json_extract(w.result,'$.intent[0]')=? AND d.actor=?
                 AND b.transmission='scene-work:' || w.id || ':gm'""",
            (room, facilitator, facilitator),
        ).fetchone()
        if source is None or not source["body"].strip() or RULES_IN_PROSE.search(source["body"]):
            raise WorkflowError("Require the Facilitator's filed shared opening.")
        scope = json.dumps(
            {
                "binding": binding_scope(self.handler.enrollment.binding),
                "actor": self.handler.enrollment.actor.token,
                "activation": persona.source_event,
                "controller": control,
                "policy": epoch,
                "room": room,
                "scene": scene["id"],
                "revision": scene["revision"],
                "stop": self.handler._stop_revision(c, scene["id"]),
                "audience": characters,
                "source": [source["id"], source["revision"], source["floor"]],
                "source_hash": sha256(source["body"].encode()).hexdigest(),
            },
            sort_keys=True,
        )
        return scope, human, source, persona, state, scene["id"]

    @staticmethod
    def _allowed(db, room, scope, audience):
        granted = {
            actor
            for (actor,) in db.execute(
                "SELECT actor FROM handler_opening_consents WHERE room=? AND scope=?", (room, scope)
            )
        }
        return granted == audience

    @staticmethod
    def _same_floor(db, room, source):
        return (
            db.execute("SELECT max(rowid) FROM dialogue WHERE room=?", (room,)).fetchone()[0]
            == source["floor"]
        )

    def _access(self, c, db, viewer, room):
        self.game.authorize(c, viewer, game=False)
        self.work.records.require_member(db, viewer, room)
        if viewer.ai_pilot or viewer.user_id == self.handler.setup.handler.user_id:
            raise WorkflowError("Only an actual recipient can choose shared Handler dialogue.")

    def view(self, viewer, room):
        with (
            self.store.engine.connect() as c,
            closing(sqlite3.connect(self.work.records.path)) as db,
        ):
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            self._access(c, db, viewer, room)
            scope, audience, source, _, _, _ = self._scope(c, db, room)
            token = sha256(scope.encode()).hexdigest()
            turn = db.execute(
                """SELECT line, callsign FROM handler_opening_replies
                   WHERE room=? AND scope=? AND status='committed'""",
                (room, scope),
            ).fetchone()
            consent = (
                db.execute(
                    "SELECT 1 FROM handler_opening_consents WHERE room=? AND actor=? AND scope=?",
                    (room, viewer.user_id, scope),
                ).fetchone()
                is not None
            )
            line = dict(turn) if turn and self._allowed(db, room, scope, audience) else None
            return {"scope": token, "opening": source["id"], "line": line, "consent": consent}

    def consent(self, viewer, room, data):
        if data.keys() != {"scope", "consent"} or type(data["consent"]) is not bool:
            raise ValueError("Choose shared Handler dialogue for the current opening.")
        with self.store.transaction() as c, self.work.write() as db:
            self._access(c, db, viewer, room)
            if not data["consent"]:
                db.execute(
                    "DELETE FROM handler_opening_consents WHERE room=? AND actor=?",
                    (room, viewer.user_id),
                )
                db.execute(
                    """UPDATE handler_opening_replies SET status='blocked'
                       WHERE room=? AND status IN ('pending','claimed')""",
                    (room,),
                )
                return {"consent": False}
            scope, audience, source, _, _, scene = self._scope(c, db, room)
            if sha256(scope.encode()).hexdigest() != data["scope"]:
                raise WorkflowError("The shared opening or audience changed. Read it again.")
            now = self.store.clock()
            if (
                not self._same_floor(db, room, source)
                or self.handler._native_floor(c, scene) is not None
                or now - source["created"] > MAX_AGE_SECONDS
            ):
                raise WorkflowError("The shared opening no longer owns the floor.")
            db.execute(
                """INSERT INTO handler_opening_consents VALUES (?,?,?)
                   ON CONFLICT(room,actor) DO UPDATE SET scope=excluded.scope""",
                (room, viewer.user_id, scope),
            )
            if self._allowed(db, room, scope, audience):
                if db.execute(
                    "SELECT 1 FROM ordinary_handler_replies WHERE room=?", (room,)
                ).fetchone():
                    raise WorkflowError("This room already has its one Handler opportunity.")
                ready = now + QUIET_SECONDS
                db.execute(
                    """INSERT INTO handler_opening_replies (room,scope,ready,expires)
                       VALUES (?,?,?,?) ON CONFLICT(room) DO NOTHING""",
                    (room, scope, ready, ready + MAX_AGE_SECONDS),
                )
            return {"consent": True}

    def _current(self, c, db, row):
        room = row["room"]
        scope, audience, source, persona, state, scene = self._scope(c, db, room)
        if (
            row["scope"] != scope
            or self.store.clock() > row["expires"]
            or not self._same_floor(db, room, source)
            or self.handler._native_floor(c, scene) is not None
            or not self._allowed(db, room, scope, audience)
        ):
            raise WorkflowError("The original opening, audience, consent or floor changed.")
        actor = self.handler.enrollment.actor
        notes = HandlerCreationService(self.store).active_notes(c, state, actor)
        return OpeningReplyPrompt(
            actor,
            source["id"],
            source["body"],
            notes.voice if notes else "",
            (notes.priority or notes.obligation) if notes else "",
        ), persona.draft.name

    @staticmethod
    def _finish(db, room, status, line=None, label=None):
        db.execute(
            "UPDATE handler_opening_replies SET status=?, line=?, callsign=? WHERE room=?",
            (status, line, label, room),
        )

    def claim(self):
        with self.store.transaction() as c, self.work.write() as db:
            row = db.execute(
                """SELECT * FROM handler_opening_replies
                   WHERE status='pending' AND ready<=? ORDER BY ready, room LIMIT 1""",
                (self.store.clock(),),
            ).fetchone()
            if row is None:
                return None
            room = row["room"]
            try:
                packet, _ = self._current(c, db, row)
            except WorkflowError:
                self._finish(db, room, "blocked")
                return None
            self._finish(db, room, "claimed")
            return room, packet

    def apply(self, room, packet, choice):
        with self.store.transaction() as c, self.work.write() as db:
            row = db.execute(
                "SELECT * FROM handler_opening_replies WHERE room=? AND status='claimed'", (room,)
            ).fetchone()
            if row is None:
                return
            try:
                latest, label = self._current(c, db, row)
                if latest != packet:
                    raise WorkflowError("The authorized opening choice changed.")
            except WorkflowError:
                self._finish(db, room, "blocked")
                return
            if not isinstance(choice, HandlerChoice) or not isinstance(choice.line, str):
                self._finish(db, room, "invalid")
                return
            line = choice.line.strip()
            if choice.choice == "WAIT" and not line:
                self._finish(db, room, "waiting")
            elif (
                choice.choice == "SAY" and 1 <= len(line) <= 360 and not RULES_IN_PROSE.search(line)
            ):
                self._finish(db, room, "committed", line, label)
            else:
                self._finish(db, room, "invalid")
