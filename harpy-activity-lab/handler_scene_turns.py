"""One ordinary, public-in-room Handler turn. Private requests use their own native route."""

import json
import logging
import re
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

from girlframe.ai.contracts import RP_TEXT
from girlframe.ai.conversation import RULES_IN_PROSE
from girlframe.ai.observation import SceneObservationState
from girlframe.ai.scene_recall import earlier_replies
from girlframe.database import tables as t
from girlframe.engine.ai_pilot_intake import is_ai_pilot_id
from girlframe.services.activity_human_floor import has_pending_point
from girlframe.services.activity_pilot_queue import BACKGROUND_SOURCE
from girlframe.services.campaign_difficulty import opening
from girlframe.services.m2_state import load_state
from girlframe.services.m3_handler_creation import HandlerCreationService
from girlframe.services.m3_scene_requisitions import audience as protected_audience
from girlframe.services.onboarding import WorkflowError
from girlframe.services.read_only_bot import GuildViewer

LOG = logging.getLogger(__name__)


def require(condition):
    if not condition:
        raise WorkflowError("This line is not eligible for an automatic Handler reply.")


def due_next(line):
    # Quoted speech is content, never a scheduling instruction.
    prose = re.sub(r'["“][^"”]*["”]', "", line)
    return bool(
        re.search(
            r"\bnext\s+(?:(?:quiet|off[- ]duty)\s+)?(?:break|rest|downtime)\b"
            r"|\bnext\s+off[- ]duty\b",
            prose,
            re.I,
        )
    )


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
    if not line.strip() or len(line) > RP_TEXT or RULES_IN_PROSE.search(line):
        return "unconfirmed"
    if line.strip().casefold() in {item.casefold() for item in PUBLIC_CLARIFICATIONS}:
        return "held"
    if (
        prompt.next_break_busy
        and due_next(line)
        and re.search(r"\bI(?:['’]ll| will| promise to)\b", line, re.I)
    ):
        # A conflicting agreement must not reach the ledger even if untagged.
        return "held"
    request = REQUEST.search(line)
    recipient = addressed_person(line, state, explicit=not request, incoming=False)
    if request and addressed_person(line, state) not in (None, str(author)):
        return "held"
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


def immediate_company(quote):
    """A duration by itself does not defer a shared moment to the next room."""
    return bool(
        re.fullmatch(
            r"i(?:['’]ll| will| promise to) (?:sit|stay|wait) (?:here )?with you"
            r"(?: (?:for )?(?:a (?:minute|moment|while|bit)|a few minutes|now|right now))?[.!]?",
            quote.strip(),
            re.I,
        )
    )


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
            db.execute("""CREATE TABLE IF NOT EXISTS handler_memory_grants (
                actor INTEGER PRIMARY KEY, revision INTEGER NOT NULL, binding TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS handler_memory_refs (
                reply INTEGER PRIMARY KEY, scope TEXT NOT NULL, scene TEXT NOT NULL,
                fingerprint TEXT NOT NULL)""")
            db.execute("""CREATE INDEX IF NOT EXISTS handler_memory_recent
                          ON handler_memory_refs(scope,reply)""")
            db.execute("""CREATE TABLE IF NOT EXISTS handler_promises(
                reply INTEGER PRIMARY KEY,scope TEXT NOT NULL,status TEXT NOT NULL,
                revision INTEGER NOT NULL, asked INTEGER NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS handler_quiet(
                room TEXT NOT NULL,actor INTEGER NOT NULL,revision INTEGER NOT NULL,
                scope TEXT NOT NULL,PRIMARY KEY(room,actor))""")
            db.execute("""CREATE TABLE IF NOT EXISTS handler_starts(
                room TEXT PRIMARY KEY, stamp TEXT NOT NULL,ready REAL NOT NULL,
                status TEXT NOT NULL,reply INTEGER)""")

            db.execute("""CREATE TABLE IF NOT EXISTS handler_auto_grants(
                actor INTEGER PRIMARY KEY,revision INTEGER NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS handler_missed_breaks(
                reply INTEGER PRIMARY KEY, opportunities INTEGER NOT NULL,
                waits INTEGER NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS handler_auto_terms(
                reply INTEGER PRIMARY KEY,start INTEGER, size INTEGER,
                spoken_start INTEGER, spoken_size INTEGER)""")
            db.execute("""CREATE TABLE IF NOT EXISTS handler_opening_links(
                reply INTEGER PRIMARY KEY,pledge INTEGER NOT NULL,signature TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS handler_receipts(
                reply INTEGER PRIMARY KEY,entry INTEGER NOT NULL,room TEXT NOT NULL,
                scene TEXT NOT NULL,kind TEXT NOT NULL,fingerprint TEXT NOT NULL)""")

    @staticmethod
    def _automatic(db, cast):
        return bool(cast) and all(
            db.execute(
                """SELECT 1 WHERE NOT EXISTS (
                  SELECT 1 FROM handler_memory_grants g LEFT JOIN handler_auto_grants a
                  ON g.actor=a.actor AND g.revision=a.revision
                  WHERE g.actor=? AND a.actor IS NULL)""",
                (int(user),),
            ).fetchone()
            for user in cast
        )

    @staticmethod
    def _terms(text):
        stop = {
            "the",
            "your",
            "have",
            "with",
            "that",
            "from",
            "this",
            "will",
            "when",
            "about",
            "they",
            "there",
            "then",
            "first",
            "next",
            "break",
            "after",
            "before",
            "been",
            "just",
            "you",
            "for",
            "and",
            "our",
            "was",
            "already",
            "time",
            "quiet",
            "here",
            "back",
            "promise",
            "thank",
            "thanks",
            "gave",
            "received",
            "brought",
            "handed",
            "returned",
            "get",
            "got",
            "bring",
            "return",
            "again",
            "anwen",
        }
        return set(re.findall(r"[a-z]{3,}", text.casefold())) - stop

    def _capture_commitment(self, db, current, choice, posted):
        # Never store the pilot's request, a paraphrase, or undispatched dialogue.
        quote = choice.commitment.strip()
        if (
            not current.automatic
            or not quote
            or len(quote) > 320
            or immediate_company(quote)
            or choice.line.count(quote) != 1
            or not re.match(r"^I(?:['’]ll| will| promise to)\s+\w+", quote, re.I)
            or not self._terms(quote)
            or re.search(
                r"\b(?:maybe|might|could|try|if|unless|possibly|perhaps|not|won't)\b",
                quote.split('"')[0].split("“")[0],
                re.I,
            )
            or len([s for s, _ in current.promises if s == "open"]) >= 6
        ):
            return
        start = choice.line.index(quote)
        prefix = choice.line[:start].strip()
        if prefix and not (
            prefix.endswith((".", "!", "?"))
            or prefix.casefold() == current.source_listener.casefold() + ","
        ):
            return
        if choice.line[start + len(quote) :].strip() and not quote.endswith(
            (".", "!", "?", "”", '"')
        ):
            return
        words = choice.say_to_keep.strip()
        if words:
            if (
                len(words) > 160
                or not re.search(r"""["“‘']""" + re.escape(words) + r"""["”’']""", quote)
                or words not in current.opening
                or not re.search(r"\b(say|ask|tell|speak)\b", quote, re.I)
                or not re.search(r"\b(break|quiet|off[- ]duty|rest|downtime)\b", quote, re.I)
            ):
                words = ""
        if "?" in quote and not words:
            return
        if any(self._terms(quote) == self._terms(old) for _, old in current.promises):
            return
        db.execute(
            "INSERT INTO handler_promises VALUES(?,?,'open',1,0)", (posted, current.memory_scope)
        )
        db.execute(
            "INSERT INTO handler_auto_terms VALUES(?,?,?,?,?)",
            (posted, start, len(quote), quote.find(words) if words else 0, len(words)),
        )

    def _receipt(self, c, db, current, choice, entry, room):
        index = choice.receipt_for
        if (
            not current.automatic
            or type(index) is not int
            or not 1 <= index <= len(current.promise_keys)
        ):
            return
        status, pledge = current.promises[index - 1]
        proof = choice.evidence.strip()
        if (
            status != "open"
            or not proof
            or proof not in current.opening
            or not re.search(
                r"\b(?:received|handed|gave|brought|returned|got|kept|read|finished|delivered|signed|showed|sent|heard|told|did|gave|held|sat|took|put|left)\b",
                proof,
                re.I,
            )
            or re.search(
                r"\?|\b(?:never|not|would|could|might|if|unless|maybe|almost|before|haven't|without|yet|still|pretend|example|suppose|wish|hope|quote)\b|n['’]t\b",
                current.opening,
                re.I,
            )
            or not self._terms(proof).intersection(self._terms(pledge))
        ):
            return
        reply, rev = current.promise_keys[index - 1]
        self._settle(
            db,
            reply,
            current.memory_scope,
            rev,
            entry,
            room,
            self._scene_id(c, db, room),
            current.opening,
            "pilot",
        )

    def _settle(self, db, reply, scope, revision, entry, room, scene, line, kind):
        result = db.execute(
            """UPDATE handler_promises SET status='fulfilled',revision=revision+1
                WHERE reply=? AND scope=? AND revision=? AND status='open'""",
            (reply, scope, revision),
        )
        if result.rowcount:
            db.execute(
                "INSERT INTO handler_receipts VALUES(?,?,?,?,?,?)",
                (
                    reply,
                    entry,
                    room,
                    scene,
                    kind,
                    self._fingerprint(scope, scene, room, entry, line),
                ),
            )

    def _verified_receipt(self, c, db, scope, receipt, bot, user, character, state):
        if (
            self.policy.withdrawn(c, receipt["scene"])
            or db.execute(
                "SELECT 1 FROM handler_scene_stops WHERE room=? AND stopped=1", (receipt["room"],)
            ).fetchone()
        ):
            return False
        row = db.execute(
            """SELECT body,actor,author_character,portrayal_json FROM dialogue
                              WHERE room=? AND rowid=?""",
            (receipt["room"], receipt["entry"]),
        ).fetchone()
        actor, subject = (
            (user, character)
            if receipt["kind"] == "pilot"
            else (bot, current_handler_subject(state, bot))
        )
        return bool(
            row
            and row["actor"] == actor
            and row["author_character"] == subject
            and row["portrayal_json"] is None
            and self._fingerprint(
                scope, receipt["scene"], receipt["room"], receipt["entry"], row["body"]
            )
            == receipt["fingerprint"]
        )

    def _grant(self, c, db, state, user, control):
        sheet = state.sheets.get(str(user))
        binding = ""
        if sheet and sheet.character_id and not sheet.frame_scrapped and not is_ai_pilot_id(user):
            binding = sha256(
                json.dumps([self.handler.policy_scope, control, sheet.character_id, user]).encode()
            ).hexdigest()
        row = db.execute(
            "SELECT revision,binding FROM handler_memory_grants WHERE actor=?", (user,)
        ).fetchone()
        return (
            row[0] if row else 0,
            bool(binding and (row[1] == binding if row else self._defaults(c))),
            binding,
        )

    def _remembered(self, c, db, state, control, epoch, cast, user, entry, room, *, cue=""):
        # A consent change, fresh body, different provider or different audience
        # changes the lookup key. No scan of pre-consent dialogue or other pairs.
        grants = []
        for person in sorted(map(int, cast)):
            revision, enabled, binding = self._grant(c, db, state, person, control)
            if not enabled:
                return "", (), ()
            grants.append((binding, revision))
        if self.work.records._opening(db, room):
            intro = opening(c, self.store.campaign_id)
            if not intro or intro.facilitator_only:
                return "", (), ()
        scope = sha256(json.dumps([grants, user, epoch]).encode()).hexdigest()
        bot = self.setup.handler.user_id
        rows = db.execute(
            """SELECT m.reply,m.scene,m.fingerprint,h.room,h.entry,d.body,d.author_character,
                      x.status,x.revision,x.asked
               FROM handler_memory_refs m JOIN handler_scene_turns h ON h.reply=m.reply
               JOIN dialogue d ON d.rowid=m.reply AND d.room=h.room
               JOIN dialogue p ON p.rowid=h.entry AND p.room=h.room
               LEFT JOIN handler_promises x ON x.reply=m.reply AND x.scope=m.scope
               WHERE m.scope=? AND m.reply<? AND d.actor=? AND p.actor=?
               AND p.author_character=? AND p.portrayal_json IS NULL
               AND d.portrayal_json IS NULL AND d.request_key='scene-handler:' || h.entry
               AND h.status IN ('committed','aside')
               AND ((x.status IS NULL AND m.reply IN (
                  SELECT reply FROM handler_memory_refs WHERE scope=?
                  AND reply<? ORDER BY reply DESC LIMIT ?)) OR x.status='open' OR
                  m.reply IN (SELECT reply FROM handler_promises WHERE scope=? AND
                      status='fulfilled' AND reply<? ORDER BY reply DESC LIMIT 4))
               ORDER BY m.reply DESC""",
            # Only an actual shared turn can look further back. The promise UI,
            # scheduling and receipt positions retain their original windows.
            (
                scope,
                entry,
                bot,
                user,
                cast[str(user)],
                scope,
                entry,
                24 if cue else 4,
                scope,
                entry,
            ),
        ).fetchall()
        lines, cards = [], []
        latest = ""
        eligibility = {}
        for row in reversed(rows):
            line = row["body"]
            if (
                row["author_character"] != current_handler_subject(state, bot)
                or self._fingerprint(scope, row["scene"], row["room"], row["entry"], line)
                != row["fingerprint"]
            ):
                continue
            # Recheck consent once per source room inside this transaction.
            source = row["scene"], row["room"]
            if source not in eligibility:
                eligibility[source] = (
                    not self.policy.withdrawn(c, row["scene"])
                    and not db.execute(
                        "SELECT 1 FROM handler_scene_stops WHERE room=? AND stopped=1",
                        (row["room"],),
                    ).fetchone()
                )
            if not eligibility[source] or row["status"] == "released":
                continue
            words = ""
            receipt = db.execute(
                "SELECT * FROM handler_receipts WHERE reply=?", (row["reply"],)
            ).fetchone()
            if receipt and not self._verified_receipt(
                c, db, scope, receipt, bot, user, cast[str(user)], state
            ):
                continue
            if not row["status"]:
                lines.append(line)
                if cue:
                    if row is rows[0] and row["room"] == room:
                        latest = line
                    continue
            part = db.execute(
                "SELECT * FROM handler_auto_terms WHERE reply=?", (row["reply"],)
            ).fetchone()
            if part:
                line = line[part["start"] : part["start"] + part["size"]]
                words = line[part["spoken_start"] : part["spoken_start"] + part["spoken_size"]]
            cards.append(
                dict(
                    automatic=bool(part),
                    settled_by=receipt["kind"] if receipt else "",
                    say_to_keep=words,
                    reply=row["reply"],
                    line=line,
                    status=row["status"] or "recent",
                    revision=row["revision"] or 0,
                    asked=bool(row["asked"]),
                )
            )
        if cue:
            if any(card["status"] == "open" for card in cards):
                return (
                    scope,
                    earlier_replies(cue, lines, latest=latest, limit=12, max_bytes=16384),
                    cards,
                )
            return scope, earlier_replies(cue, lines, latest=latest), cards
        return scope, tuple(lines), cards

    @staticmethod
    def _fingerprint(scope, scene, room, entry, line):
        return sha256(json.dumps([scope, scene, room, entry, line]).encode()).hexdigest()

    def _history(self, c, db, room, user):
        state, persona, control = self.handler._actor(c)
        epoch = self.handler._enabled(c, db)
        scene, people, cast, obs, stops = self._audience(c, db, room, state)
        require(user in people and self.policy.current())
        scope, recent, cards = self._remembered(
            c, db, state, control, epoch, cast, user, 2**63 - 1, room
        )
        require(scope)
        stamp = [
            scope,
            persona.source_event,
            scene["id"],
            scene["revision"],
            stops,
            obs.generation,
            obs.policy_revision,
            obs.consent_generation,
            self.handler._stop_revision(c, scene["id"]),
        ]
        return state, people, scope, cards, stamp

    def _can_start(self, c, db, room, scene):
        return (
            not self.work.records._opening(db, room)
            and not self.handler._native_floor(c, scene)
            and not db.execute("SELECT 1 FROM dialogue WHERE room=? LIMIT 1", (room,)).fetchone()
        )

    def _promise_view(self, c, db, room, user):
        _, _, scope, cards, stamp = self._history(c, db, room, user)
        info = {"handler_promises": cards}
        if self._can_start(c, db, room, stamp[2]):
            row = db.execute(
                "SELECT revision,scope FROM handler_quiet WHERE room=? AND actor=?", (room, user)
            ).fetchone()
            info.update(
                handler_quiet=row[1] == scope if row else self._defaults(c),
                handler_quiet_revision=row[0] if row else 0,
            )
        return info

    def _preference(self, c, db, room, user, data):
        rev = data.get("revision")
        require(type(rev) is int)
        if "promise" in data:
            require(
                data.keys() == {"target", "promise", "revision", "status"}
                and type(data["promise"]) is int
                and type(data["status"]) is str
            )
            _, _, scope, cards, _ = self._history(c, db, room, user)
            card = next((x for x in cards if x["reply"] == data["promise"]), None)
            require(card and card["revision"] == rev)
            status = data["status"]
            if status == "reopen" and card["settled_by"]:
                db.execute("DELETE FROM handler_receipts WHERE reply=?", (card["reply"],))
                db.execute(
                    "UPDATE handler_promises SET status='open',asked=0,revision=revision+1 "
                    "WHERE reply=?",
                    (card["reply"],),
                )
                return {"status": "open", "revision": rev + 1}
            require(status in (("open",) if not rev else ("fulfilled", "released")))
            if not rev:
                require(sum(x["status"] == "open" for x in cards) < 6)
                db.execute(
                    "INSERT INTO handler_promises VALUES(?,?,?,1,0)",
                    (data["promise"], scope, status),
                )
            else:
                require(card["status"] == "open")
                db.execute(
                    "UPDATE handler_promises SET status=?,revision=revision+1 "
                    "WHERE reply=? AND scope=?",
                    (status, data["promise"], scope),
                )
            return {"status": status, "revision": rev + 1}
        require(data.keys() == {"target", "quiet", "revision"} and type(data["quiet"]) is bool)
        row = db.execute(
            "SELECT revision,scope FROM handler_quiet WHERE room=? AND actor=?", (room, user)
        ).fetchone()
        require(rev == (row[0] if row else 0))
        scope = ""
        if data["quiet"]:
            _, _, scope, _, stamp = self._history(c, db, room, user)
            require(
                self._can_start(c, db, room, stamp[2])
                and (row[1] != scope if row else not self._defaults(c))
            )
        else:
            require(row[1] if row else self._defaults(c))
        db.execute(
            "INSERT OR REPLACE INTO handler_quiet VALUES(?,?,?,?)", (room, user, rev + 1, scope)
        )
        if scope:
            try:
                _, _, _, _, token = self._initiative(c, db, room)
            except (WorkflowError, ValueError):
                pass
            else:
                db.execute(
                    """INSERT OR IGNORE INTO handler_starts
                              VALUES(?,?,?,'pending',NULL)""",
                    (room, token, self.store.clock() + QUIET_SECONDS),
                )
        else:
            db.execute("DELETE FROM handler_starts WHERE room=? AND status='pending'", (room,))
        return {"quiet": data["quiet"], "revision": rev + 1}

    def _busy(self, c, db, state, control, epoch, cast, entry, room):
        # Only a scheduling constraint crosses turns. Never send another pilot's words.
        for member in cast:
            _, _, cards = self._remembered(
                c, db, state, control, epoch, cast, int(member), entry, room
            )
            if any(
                card["status"] == "open" and not card["asked"] and due_next(card["line"])
                for card in cards
            ):
                return True
        return False

    def _initiative(self, c, db, room, *, scheduling=False):
        state, _, _ = self.handler._actor(c)
        scene, people, _, _, _ = self._audience(c, db, room, state)
        require(self._can_start(c, db, room, scene["id"]))
        options, grants, listeners = [], [], []
        for user in sorted(people):
            _, _, scope, cards, stamp = self._history(c, db, room, user)
            row = db.execute(
                "SELECT revision,scope FROM handler_quiet WHERE room=? AND actor=?", (room, user)
            ).fetchone()
            require(row[1] == scope if row else self._defaults(c))
            grants.append((stamp, row[0] if row else 0))
            name = state.sheets[str(user)].callsign
            require(addressed_person(name, state) == str(user))
            listeners.append(name)
            for card in cards:
                if card["status"] == "open" and not card["asked"]:
                    options.append(
                        (
                            card["reply"],
                            user,
                            scope,
                            name,
                            card["line"],
                            card["revision"],
                            card["say_to_keep"],
                        )
                    )
        require(options)

        def breaks(item):
            row = db.execute(
                "SELECT opportunities, waits FROM handler_missed_breaks WHERE reply=?", (item[0],)
            ).fetchone()
            return (row[0], row[1]) if row else (0, 0)

        # A deadline wins over flexible work. After a wait rotate equally urgent work.
        ranked = sorted(
            options,
            key=lambda item: (not due_next(item[4]), breaks(item)[1], -breaks(item)[0], item[0]),
        )
        reply, user, scope, name, line, rev, words = ranked[0]
        deadlines = tuple(item[0] for item in ranked if due_next(item[4]))
        missed = bool(breaks(ranked[0])[0])
        actor = self.handler.enrollment.actor
        notes = HandlerCreationService(self.store).active_notes(c, state, actor)
        packet = SceneReplyPrompt(
            actor,
            room,
            "",
            notes.voice if notes else "",
            (notes.priority or notes.obligation) if notes else "",
            ("SAY", "WAIT"),
            tuple(listeners),
            name,
            (),
            scope,
            (("open", line),),
            True,
            promise_keys=((reply, rev),),
            say_to_keep=words,
            missed_break=missed,
        )
        token = sha256(
            json.dumps(
                [
                    grants,
                    room,
                    reply,
                    user,
                    name,
                    line,
                    rev,
                    words,
                    missed,
                    deadlines,
                    listeners,
                    packet.voice,
                    packet.foundation_priority,
                ],
                sort_keys=True,
            ).encode()
        ).hexdigest()
        result = packet, state, user, reply, token
        return (*result, deadlines) if scheduling else result

    def _valid_start(self, c, db, row):
        try:
            require(row["ready"] <= self.store.clock() <= row["ready"] + MAX_AGE_SECONDS)
            data = self._initiative(c, db, row["room"], scheduling=True)
            require(row["stamp"] == data[4])
            return data
        except (WorkflowError, ValueError):
            return None

    def _defaults(self, c):
        from girlframe.services.campaign_bible import DEFAULTS

        return bool(
            c.scalar(
                sa.select(t.events.c.id)
                .where(
                    t.events.c.campaign_id == self.store.campaign_id,
                    t.events.c.kind == DEFAULTS,
                )
                .limit(1)
            )
        )

    def _schedule_openings(self, c, db):
        # The same transaction and room primary key prevent duplicate starts across polls.
        if not db.execute(
            "SELECT 1 FROM handler_promises WHERE status='open' AND asked=0 LIMIT 1"
        ).fetchone():
            return
        rooms = db.execute(
            """SELECT h.room FROM room_handlers h JOIN room_channels ch ON ch.room=h.room
               LEFT JOIN handler_starts s ON s.room=h.room
               LEFT JOIN scene_archives a ON a.room=h.room
               WHERE a.room IS NULL AND s.room IS NULL
               AND NOT EXISTS(SELECT 1 FROM dialogue d WHERE d.room=h.room)
               AND NOT EXISTS(SELECT 1 FROM handler_quiet q WHERE q.room=h.room AND q.scope='')"""
        ).fetchall()
        for (room,) in rooms:
            try:
                _, _, _, _, token = self._initiative(c, db, room)
            except (WorkflowError, ValueError):
                continue
            db.execute(
                "INSERT OR IGNORE INTO handler_starts VALUES(?,?,?,'pending',NULL)",
                (room, token, self.store.clock() + QUIET_SECONDS),
            )

    def _claim_start(self, c, db):
        self._schedule_openings(c, db)
        row = db.execute(
            """SELECT * FROM handler_starts WHERE status='pending'
            AND ready<=? ORDER BY ready LIMIT 1""",
            (self.store.clock(),),
        ).fetchone()
        if not row:
            return None
        data = self._valid_start(c, db, row)
        db.execute(
            "UPDATE handler_starts SET status=? WHERE room=?",
            ("claimed" if data else "blocked", row["room"]),
        )
        if data:
            return ("quiet", row["room"]), data[0]

    def _last_opening(self, db, room, entry, scope, cards, state, scene):
        # A bare acceptance belongs to the immediately preceding offer only.
        row = db.execute(
            """SELECT s.reply, a.pledge, a.signature, d.body, d.author_character
               FROM handler_starts s JOIN handler_opening_links a ON a.reply=s.reply
               JOIN dialogue d ON d.rowid=s.reply AND d.room=s.room
               WHERE s.status='committed' AND s.room=? AND d.actor=?
               AND d.portrayal_json IS NULL AND d.request_key='handler-start:' || s.room
               AND d.rowid=(SELECT MAX(rowid) FROM dialogue WHERE room=? AND rowid<?)""",
            (room, self.setup.handler.user_id, room, entry),
        ).fetchone()
        if (
            row
            and row["author_character"]
            == current_handler_subject(state, self.setup.handler.user_id)
            and any(x["reply"] == row["pledge"] and x["asked"] for x in cards)
            and self._fingerprint(scope, scene, room, row["pledge"], row["body"])
            == row["signature"]
        ):
            return row["body"]
        return ""

    def _apply_start(self, c, db, room, packet, choice):
        row = db.execute(
            "SELECT * FROM handler_starts WHERE room=? AND status='claimed'", (room,)
        ).fetchone()
        if not row:
            return
        status, posted = "blocked", None
        data = self._valid_start(c, db, row)
        if data and packet == data[0]:
            _, state, user, reply, _, deadlines = data
            status = radio_outcome(packet, choice, state, user)
            if status == "committed":
                bot = self.setup.handler.user_id
                posted = self.work.records._append_dialogue(
                    db,
                    bot,
                    f"handler-start:{room}",
                    state.handler_persona.draft.name,
                    room,
                    choice.line,
                    current_handler_subject(state, bot) or "handler",
                    response=False,
                    connection=c,
                )["entry"]
                db.execute(
                    "UPDATE handler_promises SET asked=1, revision=revision+1 WHERE reply=?",
                    (reply,),
                )
                signature = self._fingerprint(
                    packet.memory_scope, self._scene_id(c, db, room), room, reply, choice.line
                )
                db.execute(
                    "INSERT INTO handler_opening_links VALUES (?,?,?)", (posted, reply, signature)
                )
                if packet.say_to_keep:
                    phrase = packet.say_to_keep.casefold()
                    actual = choice.line.strip().casefold()
                    if actual in (phrase, packet.source_listener.casefold() + ", " + phrase):
                        self._settle(
                            db,
                            reply,
                            packet.memory_scope,
                            packet.promise_keys[0][1] + 1,
                            posted,
                            room,
                            self._scene_id(c, db, room),
                            choice.line,
                            "spoken",
                        )
            if status in ("waiting", "committed"):
                for due in deadlines:
                    if status == "committed" and due == reply:
                        continue
                    db.execute(
                        """INSERT INTO handler_missed_breaks VALUES(?,1,?)
                           ON CONFLICT(reply) DO UPDATE SET opportunities=opportunities+1,
                           waits=waits+excluded.waits""",
                        (due, int(due == reply)),
                    )
        db.execute(
            "UPDATE handler_starts SET status=?,reply=? WHERE room=?", (status, posted, room)
        )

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
            if room == "relay" or not (
                self.setup.records.handler_access(room, self.setup.handler.user_id)
                or self.setup.records.introduction_source(room)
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
            if not self.work.handler_room(c, db, room):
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
                state, _, control = self.handler._actor(c)
                revision, enabled, binding = self._grant(c, db, state, viewer.user_id, control)
                if binding:
                    info.update(
                        handler_memory=enabled,
                        handler_memory_revision=revision,
                        handler_automatic=enabled and self._automatic(db, (viewer.user_id,)),
                    )
                self.handler._enabled(c, db)
                self._audience(c, db, room, state)
            except WorkflowError:
                return info
            if enabled:
                try:
                    info.update(self._promise_view(c, db, room, viewer.user_id))
                except WorkflowError:
                    pass
            return info | {"handler_here": True}

    def membership(self, viewer, data):
        setting = "memory" if "memory" in data else "participate"
        special = "quiet" in data or "promise" in data
        if (
            not special
            and (
                (
                    data.keys() != {"target", setting, "revision"}
                    and not (
                        data.keys() == {"target", "memory", "revision", "automatic"}
                        and data["memory"] is True
                        and data["automatic"] is True
                    )
                )
                or type(data[setting]) is not bool
            )
        ) or (
            type(data.get("revision")) is not int
            or not isinstance(data.get("target"), str)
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
            require(self.work.handler_room(c, db, room))
            require(not self.work.records._is_introduction(db, room))
            if special:
                return self._preference(c, db, room, viewer.user_id, data)
            if setting == "memory":
                state, _, control = self.handler._actor(c)
                rev, enabled, binding = self._grant(c, db, state, viewer.user_id, control)
                require(binding and rev == data["revision"])
                upgrade = enabled and data.get("automatic") is True
                require(upgrade or enabled != data["memory"])
                if data["memory"]:
                    self.handler._enabled(c, db)
                    _, _, cast, _, _ = self._audience(c, db, room, state)
                    require(str(viewer.user_id) in cast)
                if upgrade:
                    require(not self._automatic(db, (viewer.user_id,)))
                    db.execute(
                        "INSERT OR REPLACE INTO handler_auto_grants VALUES(?,?)",
                        (viewer.user_id, rev),
                    )
                    return {"automatic": True, "revision": rev}
                db.execute(
                    """INSERT INTO handler_memory_grants VALUES (?,?,?)
                    ON CONFLICT(actor) DO UPDATE SET revision=excluded.revision,
                    binding=excluded.binding""",
                    (viewer.user_id, rev + 1, binding if data["memory"] else ""),
                )
                if data.get("automatic"):
                    db.execute(
                        "INSERT OR REPLACE INTO handler_auto_grants VALUES(?,?)",
                        (viewer.user_id, rev + 1),
                    )
                return {"memory": data["memory"], "revision": rev + 1}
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
        bound = work.records._opening(db, room)
        if bound:
            # An introduction has a frozen audience, not an ordinary room invitation.
            # Its facilitator can be a non-playing reader. Pilots enter on first post.
            intro = opening(c, self.store.campaign_id)
            require(
                intro
                and intro.single_intro_scene
                and intro.handler == bot
                and intro.handler_control != "player"
                and intro.scene == bound[0] == scene["id"]
                and intro.channel == channel[0]
                and set(intro.audience) == people
            )
            people.discard(bot)
            if intro.facilitator_only:
                people.discard(intro.facilitator)
            require(people and set(scene["participants"]) <= people | {bot})
        else:
            require(
                set(scene["participants"]) == people | {bot}
                and bot not in people
                and len(people) >= 2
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
        if self.work.records._opening(db, room):
            require(latest["actor"] in scene["participants"])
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
        scope, earlier, cards = "", (), []
        if source_listener in listeners:
            scope, earlier, cards = self._remembered(
                c, db, state, control, epoch, cast, latest["actor"], entry, room, cue=latest["body"]
            )
        if scope:
            last = self._last_opening(db, room, entry, scope, cards, state, scene["id"])
            if last:
                earlier = (*earlier, last)
        packet = SceneReplyPrompt(
            actor,
            str(entry),
            latest["body"],
            notes.voice if notes else "",
            (notes.priority or notes.obligation) if notes else "",
            choices,
            listeners,
            source_listener if source_listener in listeners else "",
            earlier,
            scope,
            tuple((x["status"], x["line"]) for x in cards if x["revision"]),
            automatic=bool(scope and self._automatic(db, cast)),
            next_break_busy=bool(
                scope
                and self._automatic(db, cast)
                and self._busy(c, db, state, control, epoch, cast, entry, room)
            ),
            promise_keys=tuple((x["reply"], x["revision"]) for x in cards if x["revision"]),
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
                    packet.memory_scope,
                    packet.earlier_replies,
                    packet.promises,
                    packet.automatic,
                    packet.next_break_busy,
                    packet.promise_keys,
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
                return self._claim_start(c, db)
            packet, _ = self._current(c, db, turn)
            db.execute(
                "UPDATE handler_scene_turns SET status=? WHERE entry=?",
                ("claimed" if packet else "blocked", turn["entry"]),
            )
            if packet:
                return turn["entry"], packet

    def apply(self, entry, packet, choice):
        with self.store.transaction() as c, self.work.write() as db:
            if isinstance(entry, tuple) and entry[0] == "quiet":
                return self._apply_start(c, db, entry[1], packet, choice)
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
                    if current.memory_scope and status in ("committed", "aside"):
                        scene_id = self._scene_id(c, db, turn["room"])
                        db.execute(
                            "INSERT INTO handler_memory_refs VALUES (?,?,?,?)",
                            (
                                posted,
                                current.memory_scope,
                                scene_id,
                                self._fingerprint(
                                    current.memory_scope, scene_id, turn["room"], entry, choice.line
                                ),
                            ),
                        )
                        self._capture_commitment(db, current, choice, posted)
                if status in ("committed", "aside", "waiting") and current.automatic:
                    self._receipt(c, db, current, choice, entry, turn["room"])
            db.execute(
                "UPDATE handler_scene_turns SET status=?,reply=? WHERE entry=?",
                (status, posted, entry),
            )
