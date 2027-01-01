"""Disposable synthetic cast. Production dialogue, initiative, capture and receipt policies."""

import sqlite3
from contextlib import nullcontext
from types import SimpleNamespace as Record
from unittest.mock import patch

from activity_handler_launcher import _choose
from handler_scene_turns import HandlerSceneTurns, radio_outcome
from ordinary_handler_reply import SceneReplyPrompt

from girlframe.engine.m3_actor_state import ActorRef
from girlframe.services.m3_handler_creation import HandlerCreationService


class Rooms(HandlerSceneTurns):
    """The cast, review, audience and passage of time belong to this test table."""

    def __init__(self, pilots, voice, provider, run):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
          CREATE TABLE dialogue(room,actor,body,author_character,request_key,portrayal_json);
          CREATE TABLE room_handlers(room);
          CREATE TABLE room_channels(room);
          CREATE TABLE scene_archives(room);
        """)
        self.time, self.voice, self.provider, self.run = 0, voice, provider, run
        self.people = {p["callsign"]: i for i, p in enumerate(pilots, 11)}
        self.cast = {str(i): "pilot-" + str(i) for i in self.people.values()}
        self.state = Record(
            handler=1,
            handler_persona=Record(id="synthetic", owner=1, draft=Record(name="Anwen")),
            sheets={
                str(i): Record(callsign=name, character_id=self.cast[str(i)], frame_scrapped=False)
                for name, i in self.people.items()
            },
        )
        self.actor = ActorRef(kind="handler", entity="1", incarnation="rehearsal")
        work = Record(write=lambda: nullcontext(self.db), records=self)
        handler = Record(
            setup=Record(handler=Record(user_id=1)),
            store=Record(clock=lambda: self.time),
            work=work,
            policy_scope="fiction",
            enrollment=Record(actor=self.actor),
            _actor=lambda c: (self.state, None, None),
            _native_floor=lambda *a: False,
        )
        super().__init__(Record(handler=handler, withdrawn=lambda *a: False))

    def _defaults(self, c):
        return True

    def _opening(self, db, room):
        return False

    def _scene_id(self, c, db, room):
        return room

    def _audience(self, c, db, room, state):
        return {"id": room}, list(self.people.values()), self.cast, None, ()

    def _history(self, c, db, room, user):
        scope, _, cards = self.memory(user, room)
        return self.state, self.people, scope, cards, [room, scope]

    def memory(self, user, room, *, cue=""):
        return self._remembered(
            None, self.db, self.state, "fixture", 1, self.cast, user, 2**62, room, cue=cue
        )

    def _append_dialogue(self, db, user, key, name, room, line, subject, **kw):
        row = db.execute(
            "INSERT INTO dialogue VALUES(?,?,?,?,?,NULL)", (room, user, line, subject, key)
        )
        return {"entry": row.lastrowid}

    def answer(self, room, name, line, level=0):
        user = self.people[name]
        entry = self._append_dialogue(self.db, user, None, name, room, line, self.cast[str(user)])[
            "entry"
        ]
        scope, earlier, cards = self.memory(user, room, cue=line)
        last = self._last_opening(self.db, room, entry, scope, cards, self.state, room)
        if last:
            earlier = (*earlier[-3:], last)
        self.run.turn(room, "Anwen", level)
        prompt = SceneReplyPrompt(
            self.actor,
            str(entry),
            line,
            self.voice,
            "",
            ("SAY", "WAIT", "REPLY"),
            tuple(self.people),
            name,
            earlier,
            scope,
            tuple((x["status"], x["line"]) for x in cards if x["revision"]),
            automatic=True,
            promise_keys=tuple((x["reply"], x["revision"]) for x in cards if x["revision"]),
            next_break_busy=self._busy(
                None, self.db, self.state, "fixture", 1, self.cast, entry, room
            ),
        )
        choice = _choose(self.provider, prompt)
        status = radio_outcome(prompt, choice, self.state, user)
        if status not in ("committed", "aside", "waiting"):
            raise ValueError("Held Handler decision")
        if status != "waiting":
            posted = self._append_dialogue(
                self.db,
                1,
                "scene-handler:" + str(entry),
                "Anwen",
                room,
                choice.line,
                "handler:synthetic",
            )["entry"]
            self.db.execute(
                "INSERT INTO handler_scene_turns VALUES(?,?,?,?,?,?,?)",
                (entry, room, "", "", 0, status, posted),
            )
            self.db.execute(
                "INSERT INTO handler_memory_refs VALUES(?,?,?,?)",
                (posted, scope, room, self._fingerprint(scope, room, room, entry, choice.line)),
            )
            self._capture_commitment(self.db, prompt, choice, posted)
            self.run.shared(choice.line)
        self._receipt(None, self.db, prompt, choice, entry, room)
        return choice.line

    def quiet(self, room, level):
        for table in ("room_handlers", "room_channels"):
            self.db.execute(f"INSERT INTO {table} VALUES(?)", (room,))
        notes = Record(voice=self.voice, priority="", obligation="")
        with patch.object(HandlerCreationService, "active_notes", return_value=notes):
            self._schedule_openings(None, self.db)
            self.time += 125
            claim = self._claim_start(None, self.db)
            if not claim:
                return None
            (_, claimed), packet = claim
            if claimed != room:
                raise ValueError("Stale room")
            self.run.turn(room, "Anwen", level)
            choice = _choose(self.provider, packet)
            self._apply_start(None, self.db, room, packet, choice)
            status = self.db.execute(
                "SELECT status FROM handler_starts WHERE room=?", (room,)
            ).fetchone()[0]
            if status == "waiting":
                return None
            if status != "committed":
                raise ValueError("Opening held")
            self.run.shared(choice.line)
            return packet.source_listener, choice.line
