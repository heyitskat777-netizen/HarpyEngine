"""Audience-bound Handler lines after a filed ordinary Activity opening."""

from __future__ import annotations

import json
import sqlite3
from contextlib import ExitStack, closing
from hashlib import sha256

import sqlalchemy as sa
from ordinary_handler_reply import (
    MAX_AGE_SECONDS,
    QUIET_SECONDS,
    HandlerChoice,
    OpeningReplyPrompt,
    OrdinaryHandlerReplies,
    SharedBriefPrompt,
    binding_scope,
)

from girlframe.ai.contracts import RP_TEXT
from girlframe.ai.conversation import RULES_IN_PROSE
from girlframe.database import tables as t
from girlframe.engine.m3_actor_state import ActorRef
from girlframe.engine.m3_handler_play_state import Effect
from girlframe.services.m3_access import Access
from girlframe.services.m3_handler_creation import HandlerCreationService
from girlframe.services.m3_handler_plays import (
    MANAGED_SHARED_BRIEF,
    HandlerPlayService,
    _authority,
    _source,
)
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

            # A new connection can display filed openings but cannot send the backlog.
            self.previous_openings = frozenset(
                row[0]
                for row in db.execute(
                    "SELECT room FROM handler_opening_replies WHERE status='pending'"
                )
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
            """SELECT w.id, w.owner, w.payload, w.revision, d.rowid AS floor, d.body, d.created,
                      json_extract(w.result,'$.intent[4].gm') AS approved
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

    def _brief(self, c, db, scope, source, state, scene, *, saved=None):
        fields = json.loads(scope)
        characters = fields["audience"]
        room, owner = fields["room"], str(source["owner"])
        opening = json.loads(source["payload"])
        invited = set(opening["recipients"])
        accepted = {
            row["recipient"]: row["id"]
            for row in db.execute(
                """SELECT recipient, id FROM scene_invites
                   WHERE room=? AND issuer=? AND decision='accept'
                     AND request_key=? || recipient""",
                (room, owner, f"room-create:scene-brief:{source['id']}:"),
            )
        }
        if (
            set(characters) != invited | {owner}
            or set(accepted) != invited
            or characters.get(owner) != opening["pilot"]
            or not isinstance(source["approved"], str)
            or source["approved"].strip() != source["body"]
            or len(source["body"]) > 1200
        ):
            raise WorkflowError("Require the original accepted shared briefing audience.")
        viewer = self.handler.setup.handler
        Access(self.store).authorize(c, viewer, "plays")
        targets = {
            ActorRef(kind="pilot", entity=uid, incarnation=character).token: int(uid)
            for uid, character in characters.items()
        }
        matches = [
            item.id
            for item in state.handler_plays
            if item.source == "ordinary"
            and item.clause == "basic_handler_play"
            and item.offered_play == "brief"
            and item.scope.scene_id == scene
            and item.chooser_actor == self.handler.enrollment.actor
            and item.chooser_controller == viewer.user_id
            and len(item.targets) == len(targets)
            and {target.token for target in item.targets} == set(targets)
            and item.target_controllers == targets
            and item.state in ("pending", "complete")
            and (item.id == saved if saved else item.state == "pending")
        ]
        if len(matches) != 1:
            raise WorkflowError("Require one prepared Brief for every original addressed Pilot.")
        _, grant = _source(c, self.game, matches[0])
        _authority(c, self.game, state, grant)
        fields["brief"] = {"grant": grant.id, "event": grant.source_event, "invites": accepted}
        return json.dumps(fields, sort_keys=True), grant

    def _brief_line(self, c, grant, source, persona, turn):
        if turn is None or turn["status"] != "claimed" or grant.effect is None:
            return None
        key = MANAGED_SHARED_BRIEF + grant.id
        receipt = c.scalar(
            sa.select(t.commands.c.outcome_json)
            .join(t.events, t.events.c.command_key == t.commands.c.interaction_key)
            .where(
                t.commands.c.campaign_id == self.store.campaign_id,
                t.commands.c.interaction_key == key,
                t.events.c.campaign_id == self.store.campaign_id,
                t.events.c.id == grant.effect_event,
                t.events.c.kind == "m3.handler_play_applied",
            )
        )
        result = json.loads(receipt) if receipt else {}
        if (
            result.get("id") == grant.id
            and result.get("state") == "complete"
            and grant.state == "complete"
            and grant.effect == Effect(kind="brief", account=source["body"])
        ):
            return {"line": grant.effect.account, "callsign": persona.draft.name}
        return None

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
            self.store.transaction() as c,
            closing(sqlite3.connect(self.work.records.path)) as db,
        ):
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            self._access(c, db, viewer, room)
            scope, audience, source, persona, state, scene = self._scope(c, db, room)
            prior = db.execute(
                "SELECT scope, status FROM handler_opening_replies WHERE room=?", (room,)
            ).fetchone()
            grant = None
            prior_brief = json.loads(prior["scope"]).get("brief") if prior else None
            if prior is None or prior_brief:
                try:
                    scope, grant = self._brief(
                        c,
                        db,
                        scope,
                        source,
                        state,
                        scene,
                        saved=prior_brief["grant"] if prior_brief else None,
                    )
                except WorkflowError:
                    pass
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
            line = None
            if consent and self._allowed(db, room, scope, audience):
                if grant and prior and prior["scope"] == scope:
                    line = self._brief_line(c, grant, source, persona, prior)
                elif turn:
                    line = dict(turn)
            return {"scope": token, "opening": source["id"], "line": line, "consent": consent} | (
                {"brief": True} if grant else {}
            )

    def consent(self, viewer, room, data):
        if (
            data.keys() not in ({"scope", "consent"}, {"scope", "consent", "brief"})
            or type(data["consent"]) is not bool
            or ("brief" in data and data["brief"] is not True)
        ):
            raise ValueError("Choose shared Handler dialogue for the current opening.")
        with self.store.transaction() as c, self.work.write() as db:
            self._access(c, db, viewer, room)
            if self.handler.reply_policy is not None:
                db.execute(
                    """INSERT INTO handler_scene_stops VALUES (?,?,?,1)
                       ON CONFLICT(room,actor) DO UPDATE SET stopped=excluded.stopped,
                       revision=revision+1""",
                    (room, viewer.user_id, not data["consent"]),
                )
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
            scope, audience, source, _, state, scene = self._scope(c, db, room)
            prior = db.execute(
                "SELECT scope, status FROM handler_opening_replies WHERE room=?", (room,)
            ).fetchone()
            original = json.loads(prior["scope"]).get("brief") if prior else None
            if data.get("brief"):
                scope, _ = self._brief(
                    c,
                    db,
                    scope,
                    source,
                    state,
                    scene,
                    saved=original["grant"] if original else None,
                )
            if sha256(scope.encode()).hexdigest() != data["scope"]:
                raise WorkflowError("The shared opening or audience changed. Read it again.")
            if prior and (data.get("brief") or original):
                if prior["scope"] != scope:
                    raise WorkflowError("This room already has its one Handler opportunity.")
                if prior["status"] == "blocked":
                    raise WorkflowError("The original shared Handler opportunity closed.")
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
        brief = json.loads(row["scope"]).get("brief")
        if brief:
            scope, grant = self._brief(c, db, scope, source, state, scene, saved=brief["grant"])
            if grant.state != "pending":
                raise WorkflowError("The prepared native Brief is no longer pending.")
        if (
            row["scope"] != scope
            or self.store.clock() > row["expires"]
            or not self._same_floor(db, room, source)
            or self.handler._native_floor(c, scene) is not None
            or not self._allowed(db, room, scope, audience)
        ):
            raise WorkflowError("The original opening, audience, consent or floor changed.")
        actor = self.handler.enrollment.actor
        if brief:
            return SharedBriefPrompt(
                actor, source["id"], source["body"], "", "", revision=state.revision
            ), persona.draft.name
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
                if room in self.previous_openings:
                    raise WorkflowError("The Handler connection changed before this opening.")
                packet, _ = self._current(c, db, row)
            except WorkflowError:
                self._finish(db, room, "blocked")
                return None
            self._finish(db, room, "claimed")
            return room, packet

    def apply(self, room, packet, choice):
        if isinstance(packet, SharedBriefPrompt):
            return self._apply_brief(room, packet, choice)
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
                choice.choice == "SAY"
                and 1 <= len(line) <= RP_TEXT
                and not RULES_IN_PROSE.search(line)
            ):
                self._finish(db, room, "committed", line, label)
            else:
                self._finish(db, room, "invalid")

    def _apply_brief(self, room, packet, choice):
        def claimed(db):
            return db.execute(
                "SELECT * FROM handler_opening_replies WHERE room=? AND status='claimed'", (room,)
            ).fetchone()

        def verify(c, db, row):
            if row is None or self._current(c, db, row)[0] != packet:
                raise WorkflowError("The authorized shared briefing changed.")
            return json.loads(row["scope"])["brief"]["grant"]

        with self.store.transaction() as c, self.work.write() as db:
            row = claimed(db)
            if row is None:
                return
            brief = json.loads(row["scope"]).get("brief")
            if brief and c.scalar(
                sa.select(t.commands.c.interaction_key).where(
                    t.commands.c.campaign_id == self.store.campaign_id,
                    t.commands.c.interaction_key == MANAGED_SHARED_BRIEF + brief["grant"],
                )
            ):
                return
            try:
                identity = verify(c, db, row)
            except WorkflowError:
                db.execute(
                    "UPDATE handler_opening_replies SET status='blocked' "
                    "WHERE room=? AND status='claimed' AND json_type(scope,'$.brief')='object'",
                    (room,),
                )
                return
            if not isinstance(choice, HandlerChoice) or choice.line or choice.choice != "BRIEF":
                self._finish(db, room, "waiting" if choice == HandlerChoice("WAIT") else "invalid")
                return

        # Claim stays consumed. The native transaction alone persists the final receipt.
        try:
            with ExitStack() as stack:

                def guard(c):
                    locked = stack.enter_context(self.work.write())
                    if verify(c, locked, claimed(locked)) != identity:
                        raise WorkflowError("The original shared briefing grant changed.")

                with self.store.source_guard(guard):
                    HandlerPlayService(self.store).submit(
                        self.handler.setup.handler,
                        MANAGED_SHARED_BRIEF + identity,
                        identity,
                        packet.revision,
                        "brief",
                        Effect(kind="brief", account=packet.opening),
                    )
        except WorkflowError:
            with self.work.write() as db:
                self._finish(db, room, "blocked")
