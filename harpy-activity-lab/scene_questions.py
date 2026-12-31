"""Read-only reply evidence and explicit, author-owned links between ordinary posts.

These references never wake a worker. Only a newly confirmed human post can do so.
The dialogue ledger remains the sole copy of the question in the Activity database.
"""

import json
import logging
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256

import sqlalchemy as sa

from girlframe.engine.ai_pilot_intake import is_ai_pilot_id
from girlframe.engine.m3_actor_state import ActorRef
from girlframe.services.activity_pilot_queue import BACKGROUND_SOURCE, T
from girlframe.services.m2_state import load_state
from girlframe.services.m3_scene_requisitions import audience as protected_audience
from girlframe.services.onboarding import WorkflowError

LOG = logging.getLogger(__name__)
ADDRESS = re.compile(r"^(@?)([^,:\n]{1,60})[,:]")
MISSING = "This question is no longer available. Refresh the scene."
PUBLIC_CLARIFICATIONS = ("Who should I ask?", "Who was that for?", "Who should answer?")
REQUEST = re.compile(
    r"\?|\bplease\b|^\s*(?:check|tell|confirm|report|tell me|show me|give me|could you|"
    r"would you|can you|will you)\b",
    re.I,
)
SECOND_PERSON = re.compile(r"\b(?:you|your|yours|yourself)\b", re.I)


@dataclass(frozen=True)
class Listener:
    role: str
    token: str
    label: str
    scene: str
    attempt: str | None = None
    direct: bool = True


def resolve_address(text, people, *, explicit=False):
    """A known addressee, an unsafe explicit address, or an undirected line."""
    text = text.lstrip()
    match = ADDRESS.match(text)
    written = match[2].strip().casefold() if match else None
    matches = {identity for label, identity in people if label and label.casefold() == written}
    if match:
        parts = re.split(r"\s+(?:and|or|&|/)\s+", written)
        names = {label.casefold() for label, _ in people if label}
        if ((matches or text.startswith("@")) and text[match.end() :].lstrip().startswith("@")) or (
            len(parts) > 1 and all(part.lstrip("@") in names for part in parts)
        ):
            return ""
    if not matches and (not explicit or text.startswith("@")):
        # Also recognize a leading @name followed by a space. Do not redirect a
        # partial match to one of two possible listeners.
        for label, identity in people:
            if label and (prefix := re.match(r"^@?" + re.escape(label) + r"(?:\s+|$)", text, re.I)):
                if re.match(r"^(?:@|(?:and|or|&|/)\s)", text[prefix.end() :], re.I):
                    return ""
                matches.add(identity)
    # A name at the end of a question beats conversational inference. Hold
    # conflicting addresses instead of letting either role take someone else's turn.
    tail = re.search(r",\s*@?([^,:\n?]{1,60})\s*\?\s*$", text)
    if tail and not explicit and (matches or not text.startswith("@")):
        name = tail[1].strip().casefold()
        matches.update(identity for label, identity in people if label and label.casefold() == name)
    if len(matches) == 1:
        return next(iter(matches))
    return "" if matches or text.startswith("@") else None


def addressed_person(text, state, *, explicit=False):
    people = [(sheet.callsign, str(uid)) for uid, sheet in state.sheets.items()]
    people.append(("Handler", "handler"))
    if state.handler_persona:
        people.append((state.handler_persona.draft.name, "handler"))
    return resolve_address(text, people, explicit=explicit)


def reply_matches(text, state, author):
    """A native reply cannot address a different listener, even after an interruption."""
    return addressed_person(text, state) in (None, str(author))


def audience(db, state, room):
    # The cast is checked again in both the source and destination. A new
    # character in an old seat is a different listener. Never export relay text.
    if room == "relay":
        members = sorted(state.sheets)
    else:
        members = [
            str(row[0])
            for row in db.execute(
                "SELECT actor FROM participants WHERE room=? ORDER BY actor", (room,)
            )
        ]
    if not members or any(uid not in state.sheets for uid in members):
        raise WorkflowError(MISSING)
    roster = [(uid, state.sheets[uid].character_id) for uid in members]
    if db.execute("SELECT 1 FROM room_handlers WHERE room=?", (room,)).fetchone():
        if not state.handler_persona:
            raise WorkflowError(MISSING)
        roster.append(("handler", state.handler_persona.source_event))
    return sha256(json.dumps([room == "relay", roster]).encode()).hexdigest()


class SceneQuestions:
    def __init__(self, policy):
        self.policy = policy
        self.setup, self.store = policy.setup, policy.store
        self.records = self.setup.records

    def followup(self, viewer, room, text, entry):
        """A short second-person question can continue an answered, visible exchange."""
        if not SECOND_PERSON.search(text) or "?" not in text or "@" in text:
            return None
        try:
            with (
                self.store.engine.connect() as c,
                closing(sqlite3.connect(self.records.path)) as db,
            ):
                db.row_factory = sqlite3.Row
                db.execute("BEGIN")
                self.records.require_member(db, viewer, room)
                self.records.require_open(db, room)
                state = load_state(c, self.store.campaign_id)
                if addressed_person(text, state) is not None:
                    return None
                previous = db.execute(
                    """SELECT q.*, d.author_character FROM scene_questions q
                       JOIN dialogue d ON d.rowid=q.entry AND d.actor=q.author AND d.room=q.room
                       WHERE q.room=? AND q.author=? AND q.entry<? ORDER BY q.entry DESC LIMIT 1""",
                    (room, viewer.user_id, entry),
                ).fetchone()
                if not previous or previous["dismissed"] or not previous["asked"]:
                    return None
                row = dict(previous)
                sheet = state.sheets.get(str(viewer.user_id))
                if (
                    not sheet
                    or row["author_character"] != sheet.character_id
                    or not self._source_visible(c, db, state, viewer, row, row["audience"])
                ):
                    return None
                listeners, scene = self._listeners(c, db, viewer, room)
                if listeners.get(row["listener"]) != row["label"]:
                    return None
                if self._status(c, db, row, scene, viewer, {}) != "answered":
                    return None
                # One same-cast aside may intervene. A competing address, portrayal,
                # or request must never yield another person's turn to this actor.
                after = row.get("reply_entry", row["entry"])
                lines = db.execute(
                    """SELECT actor, body, portrayal_json, author_character FROM dialogue
                       WHERE room=? AND rowid>? AND rowid<? ORDER BY rowid LIMIT 2""",
                    (room, after, entry),
                ).fetchall()
                if len(lines) > 1:
                    return None
                for actor, body, portrayal, character in lines:
                    other = state.sheets.get(str(actor))
                    if (
                        not other
                        or character != other.character_id
                        or portrayal is not None
                        or actor == viewer.user_id
                        or REQUEST.search(body)
                        or addressed_person(body, state) is not None
                    ):
                        return None
                return Listener(
                    row["role"], row["listener"], row["label"], row["scene"], direct=False
                )
        except (sqlite3.Error, sa.exc.SQLAlchemyError, WorkflowError, ValueError):
            return None

    def remember(self, viewer, room, entry, target, parent):
        if target is None:
            return
        try:
            with (
                self.store.engine.connect() as c,
                closing(sqlite3.connect(self.records.path)) as db,
                db,
            ):
                state = load_state(c, self.store.campaign_id)
                db.execute("BEGIN IMMEDIATE")
                self.records.require_member(db, viewer, room)
                source = db.execute(
                    """SELECT body, author_character FROM dialogue
                       WHERE rowid=? AND room=? AND actor=? AND portrayal_json IS NULL""",
                    (entry, room, viewer.user_id),
                ).fetchone()
                sheet = state.sheets.get(str(viewer.user_id))
                if not source or not sheet or source[1] != sheet.character_id:
                    return
                scope = audience(db, state, room)
                previous = parent["entry"] if parent else None
                body = source[0]
                if parent and parent["status"] == "incoming":
                    # A quoted question in the player's reply is not a second question.
                    body = body[len(parent["text"]) :]
                if (
                    previous is not None
                    and not db.execute(
                        """SELECT 1 FROM scene_questions WHERE entry=? AND author=?
                       AND (listener=? OR listener='') AND audience=? AND dismissed IS NULL""",
                        (previous, viewer.user_id, target.token, scope),
                    ).fetchone()
                ):
                    previous = None
                db.execute(
                    """INSERT INTO scene_questions
                       (entry, author, room, role, listener, label,
                        audience, scene, attempt, asked, previous)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        entry,
                        viewer.user_id,
                        room,
                        target.role,
                        target.token,
                        target.label,
                        scope,
                        target.scene,
                        target.attempt,
                        target.direct and "?" in body,
                        previous,
                    ),
                )
        except (sqlite3.Error, sa.exc.SQLAlchemyError, WorkflowError, ValueError):
            # The human post is already committed. Never ask the player to resend it.
            LOG.warning("Could not index a saved scene question.")

    def _listeners(self, c, db, viewer, room):
        listeners = {}
        pilot_scene = None
        pilots = self.policy.pilots
        turns = self.policy.managed_turns
        if turns and room != "relay":
            try:
                state, _, _ = self.policy.handler._actor(c)
                self.policy.handler._enabled(c, db)
                turns._audience(c, db, room, state)
                listeners[self.policy.handler.enrollment.actor.token] = "Handler"
            except WorkflowError:
                pass
        if pilots and self.policy.pilot_ready():
            try:
                row = pilots.scene(c, viewer, room)
                self.setup.game.scene_unpaused(c, row["id"])
                if pilots.settings(c, viewer, row)["ready"]:
                    roster = {a.token for a in pilots.roster(c)}
                    for view in pilots.knowledge._actor_views(c, row):
                        if view.ref.token in roster and int(view.ref.entity) in row["participants"]:
                            listeners[view.ref.token] = view.label
                    pilot_scene = row
            except WorkflowError:
                pass
        return listeners, pilot_scene

    def _status(self, c, db, row, pilot_scene, viewer, history):
        room, entry = row["room"], row["entry"]
        latest = db.execute("SELECT max(rowid) FROM dialogue WHERE room=?", (room,)).fetchone()[0]
        interrupted = (
            latest != entry
            or db.execute("SELECT 1 FROM scene_archives WHERE room=?", (room,)).fetchone()
        )
        if row["role"] == "handler":
            turns = self.policy.managed_turns
            turn = db.execute(
                "SELECT * FROM handler_scene_turns WHERE entry=? AND room=?",
                (entry, room),
            ).fetchone()
            if not turn:
                return "unconfirmed"
            status = turn["status"]
            if status in ("committed", "clarified", "aside") and turn["reply"]:
                reply = db.execute(
                    """SELECT body FROM dialogue WHERE rowid=? AND room=? AND actor=?
                       AND request_key=? AND portrayal_json IS NULL""",
                    (turn["reply"], room, self.setup.handler.user_id, f"scene-handler:{entry}"),
                ).fetchone()
                if not reply:
                    return "unconfirmed"
                if status == "clarified":
                    if not row["asked"] and reply[0] in PUBLIC_CLARIFICATIONS:
                        return "waiting"
                    return "unconfirmed"
                if status == "aside":
                    return "waiting"
                row["reply"] = reply[0]
                row["reply_entry"] = turn["reply"]
                return "answered"
            if status == "held":
                return "held"
            if status == "waiting":
                return "waiting"
            if status in ("claimed", "unconfirmed"):
                return "unconfirmed"
            if status == "blocked" or turn["connection"] != turns.connection:
                return "interrupted"
            if interrupted and not turns._current(c, db, turn, wait_for_quiet=False)[0]:
                return "interrupted"
            return "pending"

        source = BACKGROUND_SOURCE + str(entry)
        attempt = row["attempt"]
        records = {
            key: json.loads(raw)
            for key, raw in c.execute(
                sa.select(T.c.id, T.c.body_json).where(
                    T.c.campaign_id == self.store.campaign_id,
                    T.c.scene_id == row["scene"],
                    T.c.id.in_([source, attempt, attempt + ":outcome"]),
                )
            )
        }
        if source not in records or records[source].get("recipient") != (row["listener"] or None):
            return "unconfirmed"
        if attempt in records:
            outcome = records.get(attempt + ":outcome", {})
            claim = records[attempt]
            if claim.get("turn", {}).get("source_id") != source:
                return "unconfirmed"
            actor = ActorRef.model_validate(claim["actor"]).token
            if row["listener"] and row["listener"] != actor:
                return "unconfirmed"
            row["listener"] = actor
            if (
                outcome.get("state") != "done"
                or outcome.get("turn") != claim["turn"]
                or outcome.get("actor") != claim["actor"]
            ):
                return "unconfirmed"
            if (
                outcome["decision"] == "SAY"
                and outcome.get("delivery") == "npc-delivery:" + attempt
            ):
                # Ask the normal viewer timeline to recheck scene consent, retirement
                # and visibility. Never use unscreened delivery text from the journal.
                scene = row["scene"]
                if scene not in history:
                    try:
                        timeline = self.policy.pilots.session.timeline(viewer, scene)
                        history[scene] = {item["id"]: item for item in timeline["entries"]}
                    except WorkflowError:
                        history[scene] = {}
                item = history[scene].get(outcome["delivery"])
                if not item or item.get("actor") != claim["actor"] or not item.get("text"):
                    return "unconfirmed"
                row["reply"] = item["text"]
                return "answered"
            if outcome["decision"] == "SAY":
                return "unconfirmed"
            return "waiting" if outcome["decision"] == "WAIT" else "interrupted"
        if interrupted or not pilot_scene or pilot_scene["id"] != row["scene"]:
            return "interrupted"
        pilots = self.policy.pilots
        state = pilots.observer._state(c, row["scene"])
        if records[source].get("guard") != pilots._guard(c, pilot_scene, state):
            return "interrupted"
        return "pending"

    def _source_visible(self, c, db, state, viewer, row, scope):
        room, scene = row["room"], row["scene"]
        try:
            self.records.require_member(db, viewer, room)
            self.setup.game.scene_unpaused(c, scene)
            if (
                audience(db, state, room) != scope
                or self.policy.withdrawn(c, scene)
                or protected_audience(c, self.store, scene) is not None
            ):
                return False
        except WorkflowError:
            return False
        if row["role"] == "handler":
            return not db.execute(
                "SELECT 1 FROM handler_scene_stops WHERE room=? AND stopped=1", (room,)
            ).fetchone()
        return True

    def visible(self, c, viewer, room, *, only=None):
        if viewer.ai_pilot or is_ai_pilot_id(viewer.user_id):
            return []
        self.setup.game.authorize(c, viewer, game=False)
        self.setup.game.unpaused(c)
        with closing(sqlite3.connect(self.records.path)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            self.records.require_member(db, viewer, room)
            self.records.require_open(db, room)
            if self.records._is_introduction(db, room):
                return []
            if not db.execute(
                "SELECT 1 FROM scene_questions WHERE author=? LIMIT 1", (viewer.user_id,)
            ).fetchone():
                return []
            state = load_state(c, self.store.campaign_id)
            sheet = state.sheets.get(str(viewer.user_id))
            scope = audience(db, state, room)
            # A later unrelated conversation must not age an open question out
            # of the normal 75-line transcript window.
            rows = db.execute(
                """SELECT q.*, d.body, d.author_character FROM scene_questions q
                   JOIN dialogue d ON d.rowid=q.entry AND d.actor=q.author AND d.room=q.room
                   WHERE q.author=? AND q.dismissed IS NULL AND d.portrayal_json IS NULL
                     AND q.audience=? AND (? IS NULL OR q.entry=?)
                     AND NOT EXISTS (SELECT 1 FROM scene_questions next WHERE next.previous=q.entry)
                   ORDER BY q.entry DESC""",
                (viewer.user_id, scope, only, only),
            )
            listeners, pilot_scene = self._listeners(c, db, viewer, room)
            if not listeners:
                return []
            result, history, allowed = [], {}, {}
            for saved in rows:
                row = dict(saved)
                if (
                    not sheet
                    or sheet.character_id != row["author_character"]
                    or (row["listener"] and listeners.get(row["listener"]) != row["label"])
                    or (row["role"] == "pilot" and pilot_scene is None)
                ):
                    continue
                original = row["room"]
                if original != room:
                    if "relay" in (room, original) or row["role"] == "held":
                        continue
                    key = (original, row["scene"], row["role"])
                    if key not in allowed:
                        allowed[key] = self._source_visible(c, db, state, viewer, row, scope)
                    if not allowed[key]:
                        continue
                if row["role"] == "held":
                    status, label = "held", "No single listener"
                else:
                    status = self._status(c, db, row, pilot_scene, viewer, history)
                    label = listeners.get(row["listener"])
                if not label:
                    continue
                if status == "answered":
                    if "?" not in row.get("reply", ""):
                        continue
                    status = "incoming"
                    text = f"{label}, you asked “{row['reply']}”"
                elif row["asked"] and (status != "pending" or original == room):
                    text = row["body"]
                else:
                    continue
                result.append(
                    {
                        "entry": row["entry"],
                        "label": label,
                        "text": text,
                        "status": status,
                        "earlier_scene": original != room,
                    }
                )
            return result

    def check(self, viewer, room, source, text=None):
        if type(source) is not int or not 0 < source < 2**63 or not isinstance(room, str):
            raise ValueError
        with self.store.engine.connect() as c:
            c.exec_driver_sql("BEGIN")
            items = self.visible(c, viewer, room, only=source)
        allowed = {"waiting", "interrupted", "incoming"}
        if text is None:
            allowed.add("held")
        if not items or items[0]["status"] not in allowed:
            raise WorkflowError(MISSING)
        if text is not None:
            original = items[0]["text"]
            if (
                not isinstance(text, str)
                or len(text.strip()) > 1000
                or not text.startswith(original + " ")
                or not text[len(original) :].strip()
            ):
                raise WorkflowError("Keep the original question and add a new follow-up.")
        return items[0]

    def dismiss(self, viewer, key, data):
        if data.keys() != {"target", "question"}:
            raise ValueError
        source = data["question"]
        if type(source) is not int or not 0 < source < 2**63 or not isinstance(data["target"], str):
            raise ValueError
        with closing(sqlite3.connect(self.records.path)) as db, db:
            if db.execute(
                "SELECT 1 FROM scene_questions WHERE author=? AND entry=? AND dismissed=?",
                (viewer.user_id, source, key),
            ).fetchone():
                return {"closed": True}
            self.check(viewer, data["target"], source)
            changed = db.execute(
                """UPDATE scene_questions SET dismissed=? WHERE entry=? AND author=?
                   AND dismissed IS NULL AND NOT EXISTS
                       (SELECT 1 FROM scene_questions WHERE previous=?)""",
                (key, source, viewer.user_id, source),
            )
            if changed.rowcount != 1:
                raise WorkflowError(MISSING)
        return {"closed": True}
