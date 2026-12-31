"""One ordinary, public-in-room Handler turn. Private requests use their own native route."""

import json
import logging
import sqlite3
from contextlib import closing
from hashlib import sha256
from uuid import uuid4

import sqlalchemy as sa
from activity_artwork import current_handler_subject
from ordinary_handler_reply import (
    MAX_AGE_SECONDS,
    QUIET_SECONDS,
    HandlerChoice,
    SceneReplyPrompt,
)
from scene_questions import (
    PUBLIC_CLARIFICATIONS,
    REQUEST,
    SECOND_PERSON,
    Listener,
    addressed_person,
)

from girlframe.ai.conversation import RULES_IN_PROSE
from girlframe.ai.observation import SceneObservationState
from girlframe.database import tables as t
from girlframe.engine.ai_pilot_intake import is_ai_pilot_id
from girlframe.services.activity_human_floor import has_pending_point
from girlframe.services.activity_pilot_queue import BACKGROUND_SOURCE
from girlframe.services.m2_state import load_state
from girlframe.services.m3_handler_creation import HandlerCreationService
from girlframe.services.m3_scene_requisitions import audience as protected_audience
from girlframe.services.onboarding import WorkflowError
from girlframe.services.read_only_bot import GuildViewer

LOG = logging.getLogger(__name__)


def require(condition):
    if not condition:
        raise WorkflowError("This line is not eligible for an automatic Handler reply.")


def radio_outcome(prompt, choice, state, author):
    """Validate a new choice against the original shared cue and current cast."""
    if not isinstance(choice, HandlerChoice) or choice.choice not in prompt.choices:
        return "unconfirmed"
    line = choice.line
    if not isinstance(line, str):
        return "unconfirmed"
    if choice.choice == "WAIT":
        return "waiting" if line == "" else "unconfirmed"
    if choice.choice == "CLARIFY_PUBLIC":
        return "clarified" if line in PUBLIC_CLARIFICATIONS else "held"
    if not line.strip() or len(line) > 360 or RULES_IN_PROSE.search(line):
        return "unconfirmed"
    if line.strip().casefold() in {item.casefold() for item in PUBLIC_CLARIFICATIONS}:
        return "held"
    request = REQUEST.search(line)
    recipient = addressed_person(line, state, explicit=not request)
    if recipient not in (None, str(author)):
        return "held"
    if (
        request
        and recipient is None
        and not (prompt.source_listener and choice.choice == "REPLY" and SECOND_PERSON.search(line))
    ):
        return "held"
    return "aside" if choice.choice == "SAY" and "REPLY" in prompt.choices else "committed"


def interjections(db, room, entry, cast, state):
    """Only fresh, undirected lines by the same shared cast leave the cue in place."""
    rows = db.execute(
        """SELECT rowid,actor,body,author_character,portrayal_json FROM dialogue
           WHERE room=? AND rowid>? ORDER BY rowid LIMIT 25""",
        (room, entry),
    ).fetchall()
    require(len(rows) < 25)
    for row in rows:
        require(
            row["author_character"] is not None
            and cast.get(str(row["actor"])) == row["author_character"]
            and not is_ai_pilot_id(row["actor"])
            and row["portrayal_json"] is None
            and 0 < len(row["body"]) <= 1000
            and addressed_person(row["body"], state) is None
            and not REQUEST.search(row["body"])
        )
    return tuple(BACKGROUND_SOURCE + str(row[0]) for row in rows)


class HandlerSceneTurns:
    def __init__(self, policy):
        self.policy = policy
        self.handler = policy.handler
        self.setup, self.store = self.handler.setup, self.handler.store
        self.work = self.handler.work
        self.connection = uuid4().hex
        with self.work.write() as db:
            # Keep only a reference and a fingerprint. The dialogue ledger owns the message.
            db.execute("""CREATE TABLE IF NOT EXISTS handler_scene_turns (
                entry INTEGER PRIMARY KEY, room TEXT NOT NULL, connection TEXT NOT NULL,
                stamp TEXT NOT NULL, ready REAL NOT NULL, status TEXT NOT NULL,
                reply INTEGER)""")
            db.execute("""CREATE TABLE IF NOT EXISTS handler_scene_rotation (
                room TEXT PRIMARY KEY, ordinal INTEGER NOT NULL, last_entry INTEGER NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS handler_scene_stops (
                room TEXT NOT NULL, actor INTEGER NOT NULL, stopped INTEGER NOT NULL,
                revision INTEGER NOT NULL, PRIMARY KEY(room, actor))""")

    def room_post(self, viewer, key, data, *, pilot_mode):
        return self.setup.perform(
            viewer,
            key,
            "room-post",
            data,
            pilot_mode=pilot_mode,
            after_dialogue=lambda entry: self.capture(viewer, data["target"], data["text"], entry),
        )

    def capture(self, viewer, room, text, entry, *, followup=None):
        text = text.strip()
        if viewer.ai_pilot or len(text) > 1000 or is_ai_pilot_id(viewer.user_id):
            return
        try:
            if followup and followup.role == "pilot":
                return self._pilot(viewer, room, text, entry, followup=followup)
            if room == "relay" or not self.setup.records.handler_access(
                room, self.setup.handler.user_id
            ):
                if followup:
                    return
                return self._pilot(viewer, room, text, entry)
            with self.store.transaction() as c, self.work.write() as db:
                self.setup.game.authorize(c, viewer, game=False)
                self.setup.records.require_member(db, viewer, room)
                # An explicit address never falls back to a different character.
                state = load_state(c, self.store.campaign_id)
                recipient = addressed_person(text, state)
                if followup and recipient is None:
                    if (
                        followup.token != self.handler.enrollment.actor.token
                        or followup.scene != self._scene_id(c, db, room)
                    ):
                        return
                    recipient = "handler"
                addressed = recipient == "handler"
                pilots = self.policy.pilots
                eligible = False
                if pilots is not None:
                    try:
                        scene = pilots.scene(c, viewer, room)
                        eligible = pilots.settings(c, viewer, scene)["ready"]
                    except WorkflowError:
                        pass
                if recipient == "":
                    if "?" not in text:
                        return
                    if not eligible:
                        self._scope(c, db, room, entry)
                    return Listener("held", "", "", self._scene_id(c, db, room))
                return_to_pilot = False
                if recipient is None and not REQUEST.search(text):
                    queued = db.execute(
                        """SELECT * FROM handler_scene_turns WHERE room=? AND entry<?
                           AND connection=? AND status='pending' ORDER BY entry LIMIT 1""",
                        (room, entry, self.connection),
                    ).fetchone()
                    if queued:
                        pending, _ = self._current(c, db, queued, wait_for_quiet=False)
                        if pending and "REPLY" in pending.choices:
                            # An aside may wake an independent Pilot, but it cannot
                            # replace the Handler's still-valid queued reply.
                            if not eligible:
                                return
                            return_to_pilot = True
                if not return_to_pilot and (addressed or recipient is None):
                    try:
                        packet, stamp, _ = self._scope(c, db, room, entry)
                        require(packet.opening == text)
                    except WorkflowError:
                        if addressed or not eligible:
                            return
                    else:
                        handler_turn = True
                        if eligible and not addressed:
                            # Each fresh, undirected line invites one actor. The native
                            # Pilot queue retains its own fair selection and legal menu.
                            count = sum(
                                int(actor.entity) in scene["participants"]
                                for actor in pilots.roster(c)
                            )
                            previous = db.execute(
                                """SELECT ordinal,last_entry FROM handler_scene_rotation
                                   WHERE room=?""",
                                (room,),
                            ).fetchone()
                            if previous and previous[1] >= entry:
                                return
                            ordinal = previous[0] if previous else 0
                            handler_turn = ordinal % (count + 1) == 0
                            db.execute(
                                "INSERT OR REPLACE INTO handler_scene_rotation VALUES (?,?,?)",
                                (room, ordinal + 1, entry),
                            )
                        if handler_turn:
                            db.execute(
                                """INSERT OR IGNORE INTO handler_scene_turns
                                   VALUES (?,?,?,?,?,'pending',NULL)""",
                                (
                                    entry,
                                    room,
                                    self.connection,
                                    stamp,
                                    self.store.clock() + QUIET_SECONDS,
                                ),
                            )
                            return Listener(
                                "handler",
                                packet.actor.token,
                                "Handler",
                                self._scene_id(c, db, room),
                                direct=addressed and followup is None,
                            )
            return self._pilot(viewer, room, text, entry)
        except WorkflowError:
            return
        except (sa.exc.SQLAlchemyError, sqlite3.Error, ValueError):
            # A post is an independent human receipt. Never expose its contents in a log.
            LOG.warning("The new room post was saved without an automatic reply.")

    def _scene_id(self, c, db, room):
        channel = db.execute("SELECT channel FROM room_channels WHERE room=?", (room,)).fetchone()
        return self.setup.game.scene(c, channel[0], check_slot=False)["id"]

    def _pilot(self, viewer, room, text, entry, *, followup=None):
        if self.policy.pilots is not None:
            return self.policy.pilots.capture(viewer, room, text, entry, followup=followup)

    def status(self, c, viewer, room):
        if room == "relay" or viewer.ai_pilot:
            return {}
        with closing(sqlite3.connect(self.work.records.path)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            if not self.work.records._handler_access(db, room, self.setup.handler.user_id):
                return {}
            try:
                self.work.records.require_member(db, viewer, room)
                if self.work.records._is_introduction(db, room):
                    return {}
            except WorkflowError:
                return {}
            row = db.execute(
                "SELECT revision,stopped FROM handler_scene_stops WHERE room=? AND actor=?",
                (room, viewer.user_id),
            ).fetchone()
            info = {
                "handler_stop_revision": row[0] if row else 0,
                "handler_opt_out": bool(row and row[1]),
            }
            try:
                state, _, _ = self.handler._actor(c)
                self.handler._enabled(c, db)
                self._audience(c, db, room, state)
            except WorkflowError:
                return info
            return info | {"handler_here": True}

    def membership(self, viewer, data):
        if data.keys() != {"target", "participate", "revision"} or (
            type(data["participate"]) is not bool
            or type(data["revision"]) is not int
            or not isinstance(data["target"], str)
            or viewer.ai_pilot
            or is_ai_pilot_id(viewer.user_id)
            or viewer.user_id == self.setup.handler.user_id
        ):
            raise ValueError("Use the current scene reply setting.")
        room = data["target"]
        with self.store.transaction() as c, self.work.write() as db:
            self.setup.game.authorize(c, viewer, game=False)
            self.work.records.require_member(db, viewer, room)
            self.work.records.require_open(db, room)
            require(self.policy.current() and self.store._binding_matches(c) and room != "relay")
            require(self.work.records._handler_access(db, room, self.setup.handler.user_id))
            require(not self.work.records._is_introduction(db, room))
            row = db.execute(
                "SELECT revision,stopped FROM handler_scene_stops WHERE room=? AND actor=?",
                (room, viewer.user_id),
            ).fetchone()
            rev, stopped = tuple(row) if row else (0, False)
            if rev != data["revision"] or bool(stopped) != data["participate"]:
                raise WorkflowError("Refresh the scene to see the current reply setting.")
            db.execute(
                """INSERT INTO handler_scene_stops VALUES (?,?,?,?)
                   ON CONFLICT(room,actor) DO UPDATE SET stopped=excluded.stopped,
                   revision=excluded.revision""",
                (room, viewer.user_id, not data["participate"], rev + 1),
            )
            return {"participate": data["participate"], "revision": rev + 1}

    def _audience(self, c, db, room, state):
        work, game = self.work, self.setup.game
        require(self.handler.enrollment.ready())
        game.unpaused(c)
        work.records.require_open(db, room)
        require(not work.records._is_introduction(db, room) and work.handler_room(c, db, room))
        channel = db.execute("SELECT channel FROM room_channels WHERE room=?", (room,)).fetchone()
        require(channel)
        scene = game.scene(c, channel[0], check_slot=False)
        game.scene_unpaused(c, scene["id"])
        lock = game.lock(c, channel[0])
        require(not lock or lock["state"] == "released")
        require(protected_audience(c, self.store, scene["id"]) is None)
        if self.policy.pilots is not None:
            observer = self.policy.pilots.observer
            require(not has_pending_point(c, observer, observer._scene(c, scene["id"])))
        people = {r[0] for r in db.execute("SELECT actor FROM participants WHERE room=?", (room,))}
        bot = self.setup.handler.user_id
        require(
            set(scene["participants"]) == people | {bot} and bot not in people and len(people) >= 2
        )
        cast = {}
        for user in sorted(people):
            sheet = state.sheets.get(str(user))
            require(sheet and sheet.character_id)
            if not is_ai_pilot_id(user):
                game.authorize(
                    c, GuildViewer(user, self.store.policy.guild_id, True, False), game=False
                )
            else:
                require(
                    self.policy.pilots
                    and any(
                        int(actor.entity) == user and actor.incarnation == sheet.character_id
                        for actor in self.policy.pilots.roster(c)
                    )
                )
            cast[str(user)] = sheet.character_id
        # Preserve refusals from before campaign defaults and changes made while a call runs.
        table = t.director["state"]
        raw = c.scalar(
            sa.select(table.c.body_json).where(
                table.c.campaign_id == self.store.campaign_id, table.c.scene_id == scene["id"]
            )
        )
        observation = (
            SceneObservationState.model_validate_json(raw) if raw else SceneObservationState()
        )
        require(
            not observation.policy_revision
            or (
                observation.policy.mode == "shadow"
                and observation.policy.scope == "background_activity_pilots"
                and all(observation.consents.get(str(actor)) != 0 for actor in people)
            )
        )
        excluded = self.policy.withdrawn(c, scene["id"])
        require(not any(str(actor) in excluded for actor in people))
        stops = [
            tuple(row)
            for row in db.execute(
                """SELECT actor,stopped,revision FROM handler_scene_stops
                   WHERE room=? ORDER BY actor""",
                (room,),
            )
        ]
        require(not any(stopped and actor in people for actor, stopped, _ in stops))
        require(
            not db.execute(
                """SELECT 1 FROM handler_opening_replies WHERE room=? AND status IN
               ('blocked','pending','claimed')""",
                (room,),
            ).fetchone()
        )
        require(
            not db.execute(
                """SELECT 1 FROM ordinary_handler_replies
                   WHERE room=? AND status IN ('pending','claimed')""",
                (room,),
            ).fetchone()
        )
        return scene, people, cast, observation, stops

    def _scope(self, c, db, room, entry):
        state, persona, control = self.handler._actor(c)
        epoch = self.handler._enabled(c, db)
        scene, people, cast, observation, stops = self._audience(c, db, room, state)
        latest = db.execute(
            """SELECT rowid, actor, body, author_character, portrayal_json FROM dialogue
               WHERE room=? AND rowid=?""",
            (room, entry),
        ).fetchone()
        require(
            latest
            and latest["actor"] in people
            and not is_ai_pilot_id(latest["actor"])
            and latest["portrayal_json"] is None
            and 0 < len(latest["body"]) <= 1000
        )
        require(cast[str(latest["actor"])] == latest["author_character"])
        actor = self.handler.enrollment.actor
        notes = HandlerCreationService(self.store).active_notes(c, state, actor)
        # The exact audience is already verified above. Labels are distinct
        # within that audience and against the campaign-wide address index.
        listeners = tuple(
            state.sheets[str(user)].callsign
            for user in sorted(people)
            if addressed_person(state.sheets[str(user)].callsign, state) == str(user)
        )
        source_listener = state.sheets[str(latest["actor"])].callsign
        address = addressed_person(latest["body"], state)
        request = REQUEST.search(latest["body"]) is not None
        owed = address == "handler" and request
        generation = observation.generation
        if owed:
            newer = interjections(db, room, entry, cast, state)
            if newer:
                inputs = t.director["inputs"]
                # An ordinary Pilot capture mirrors the same shared line once. It
                # does not change Handler authority. Other observation changes do.
                generation -= c.scalar(
                    sa.select(sa.func.count())
                    .select_from(inputs)
                    .where(
                        inputs.c.campaign_id == self.store.campaign_id,
                        inputs.c.scene_id == scene["id"],
                        inputs.c.source_id.in_(newer),
                        inputs.c.source_revision == 1,
                        inputs.c.kind == "message",
                    )
                )
        else:
            require(
                not db.execute(
                    "SELECT 1 FROM dialogue WHERE room=? AND rowid>? LIMIT 1", (room, entry)
                ).fetchone()
            )
        choices = ("SAY", "WAIT")
        if owed:
            choices += ("REPLY",)
        elif address is None and not request and len(listeners) >= 2:
            choices += ("CLARIFY_PUBLIC",)
        # No history, private messages, profile fields, orders, GM notes or actor IDs in the packet.
        packet = SceneReplyPrompt(
            actor,
            str(entry),
            latest["body"],
            notes.voice if notes else "",
            (notes.priority or notes.obligation) if notes else "",
            choices,
            listeners,
            source_listener if source_listener in listeners else "",
        )
        stamp = sha256(
            json.dumps(
                [
                    self.connection,
                    self.handler.policy_scope,
                    actor.token,
                    control,
                    self.handler._stop_revision(c, scene["id"]),
                    self.handler._native_floor(c, scene["id"]),
                    epoch,
                    persona.source_event,
                    scene["id"],
                    scene["revision"],
                    cast,
                    stops,
                    generation,
                    observation.policy_revision,
                    observation.consent_generation,
                    room,
                    entry,
                    latest["actor"],
                    packet.opening,
                    packet.voice,
                    packet.foundation_priority,
                    packet.choices,
                    packet.listeners,
                    packet.source_listener,
                ],
                sort_keys=True,
            ).encode()
        ).hexdigest()
        return packet, stamp, state

    def _current(self, c, db, turn, *, wait_for_quiet=True):
        try:
            now = self.store.clock()
            require(
                turn["connection"] == self.connection
                and now <= turn["ready"] + MAX_AGE_SECONDS
                and (not wait_for_quiet or turn["ready"] <= now)
            )
            packet, stamp, state = self._scope(c, db, turn["room"], turn["entry"])
            require(stamp == turn["stamp"])
            return packet, state
        except (WorkflowError, ValueError):
            return None, None

    def claim(self):
        with self.store.transaction() as c, self.work.write() as db:
            turn = db.execute(
                """SELECT * FROM handler_scene_turns WHERE connection=? AND status='pending'
                   AND ready<=? ORDER BY ready, entry LIMIT 1""",
                (self.connection, self.store.clock()),
            ).fetchone()
            if not turn:
                return None
            packet, _ = self._current(c, db, turn)
            db.execute(
                "UPDATE handler_scene_turns SET status=? WHERE entry=?",
                ("claimed" if packet else "blocked", turn["entry"]),
            )
            if packet:
                return turn["entry"], packet

    def apply(self, entry, packet, choice):
        with self.store.transaction() as c, self.work.write() as db:
            turn = db.execute(
                """SELECT * FROM handler_scene_turns WHERE entry=? AND connection=?
                   AND status='claimed'""",
                (entry, self.connection),
            ).fetchone()
            if not turn:
                return
            current, state = self._current(c, db, turn)
            status, posted = "blocked", None
            if current is not None and current == packet:
                status = "unconfirmed"
                author = db.execute(
                    "SELECT actor FROM dialogue WHERE rowid=?", (entry,)
                ).fetchone()[0]
                status = radio_outcome(current, choice, state, author)
                if status in ("committed", "clarified", "aside"):
                    bot = self.setup.handler.user_id
                    posted = self.work.records._append_dialogue(
                        db,
                        bot,
                        f"scene-handler:{entry}",
                        state.handler_persona.draft.name,
                        turn["room"],
                        choice.line,
                        current_handler_subject(state, bot) or "handler",
                        response=False,
                        connection=c,
                    )["entry"]
            db.execute(
                "UPDATE handler_scene_turns SET status=?,reply=? WHERE entry=?",
                (status, posted, entry),
            )
