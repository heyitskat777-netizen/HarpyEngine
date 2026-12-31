"""Local campaign directory, invitations, and personnel-file descriptions."""

import json
import re
import secrets
import sqlite3
from contextlib import closing
from hashlib import sha256
from time import time

from activity_artwork import UPLOAD_ID

from girlframe.services.onboarding import WorkflowError

LEGACY_LOCATIONS = {
    "hangar": {"id": "hangar", "name": "Hangar Deck", "area": "Foundation"},
    "outpost": {"id": "outpost", "name": "Outpost K-12", "area": "Mountain Sector"},
}
LOCATION_ALIASES = {
    label.casefold(): identity
    for identity, location in LEGACY_LOCATIONS.items()
    for label in (identity, location["name"])
}
RELAY = {
    "id": "relay",
    "name": "Relay operations",
    "location": "hangar",
    "location_name": LEGACY_LOCATIONS["hangar"]["name"],
    "kind": "engine",
}
ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
INVITE_LIFETIME = 86400
TEXT_DRAFT_LIMIT = 32_000
TEXT_DRAFT_FIELDS = 512
TEXT_DRAFT_BYTES = 512 * 1024
TEXT_DRAFT_BATCH = 16


def location_fields(stored):
    if not stored:
        return {"location": None, "location_name": None}
    if stored in LEGACY_LOCATIONS:
        return {"location": stored, "location_name": LEGACY_LOCATIONS[stored]["name"]}
    identity = sha256(stored.casefold().encode("utf-8")).hexdigest()[:24]
    return {"location": f"location-{identity}", "location_name": stored}


def scene_locations(rooms):
    locations = {}
    for room in rooms:
        if room.get("archived_at") is not None or (identity := room["location"]) is None:
            continue
        locations[identity] = LEGACY_LOCATIONS.get(
            identity, {"id": identity, "name": room["location_name"], "area": ""}
        )
    return sorted(locations.values(), key=lambda location: location["name"].casefold())


def scene_activity(rooms, pilot_callsigns, relay_pilots=()):
    """Project open scene locations and current pilot participants."""
    rooms = [
        RELAY | {"pilot_ids": relay_pilots},
        *(room for room in rooms if room["id"] != RELAY["id"]),
    ]
    active = []
    for room in rooms:
        if room.get("archived_at") is not None:
            continue
        pilots = [
            pilot_callsigns[identity]
            for identity in room.get("pilot_ids", ())
            if identity in pilot_callsigns
        ]
        if pilots:
            active.append(
                {
                    "id": room["id"],
                    "name": room["name"],
                    "location_name": room["location_name"],
                    "pilots": pilots,
                }
            )
    return active


def profile_assets(assets, descriptions):
    files = {"girl": [], "frame": []}
    for asset in assets:
        if asset["family"] not in files:
            continue
        description, revision = descriptions.get(asset["id"], (asset["description"], 0))
        files[asset["family"]].append(
            {
                "id": asset["id"],
                "name": asset["name"],
                "damaged": asset["damaged"],
                "void": asset["void"],
                "description": description,
                "description_revision": revision,
            }
        )
    return {"girl_assets": files["girl"], "assets": files["frame"]}


class ActivityRecords:
    def __init__(self, path, owner, *, campaign_codes=True):
        self.path = path
        self.owner = owner
        self.campaign_codes = campaign_codes
        self.on_scene_dialogue = None
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS rooms (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, location TEXT NOT NULL,
                    owner INTEGER NOT NULL, request_key TEXT NOT NULL UNIQUE
                );
                CREATE TABLE IF NOT EXISTS participants (
                    room TEXT NOT NULL, actor INTEGER NOT NULL, PRIMARY KEY (room, actor)
                );
                CREATE TABLE IF NOT EXISTS room_handlers (
                    room TEXT PRIMARY KEY, archived_actor INTEGER
                );
                CREATE TABLE IF NOT EXISTS scene_work (
                    id TEXT PRIMARY KEY, request_key TEXT NOT NULL UNIQUE,
                    owner INTEGER NOT NULL, room TEXT, kind TEXT NOT NULL,
                    payload TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 0,
                    draft TEXT, generation_key TEXT, generation_status TEXT, result TEXT
                );
                CREATE TABLE IF NOT EXISTS scene_briefs (
                    room TEXT NOT NULL, voice TEXT NOT NULL, transmission TEXT NOT NULL,
                    PRIMARY KEY (room, voice)
                );
                CREATE TABLE IF NOT EXISTS scene_archives (
                    room TEXT PRIMARY KEY, closed_at INTEGER NOT NULL,
                    dialogue_json TEXT NOT NULL, views_json TEXT NOT NULL,
                    pilots_json TEXT
                );
                CREATE TABLE IF NOT EXISTS room_channels (
                    room TEXT PRIMARY KEY, channel INTEGER NOT NULL UNIQUE
                );
                CREATE TABLE IF NOT EXISTS closure_requests (
                    room TEXT PRIMARY KEY, actor INTEGER NOT NULL, created INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS introduction_rooms (
                    room TEXT PRIMARY KEY, opening TEXT NOT NULL UNIQUE
                );
                CREATE TABLE IF NOT EXISTS invitations (
                    code TEXT PRIMARY KEY, recipient INTEGER, room TEXT NOT NULL,
                    expires INTEGER NOT NULL, request_key TEXT NOT NULL UNIQUE, issuer
                      INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS scene_invites (
                    id TEXT PRIMARY KEY, room TEXT NOT NULL, issuer INTEGER NOT NULL,
                    recipient TEXT NOT NULL, expires INTEGER NOT NULL,
                    request_key TEXT NOT NULL UNIQUE, decision TEXT
                );
                CREATE INDEX IF NOT EXISTS scene_invites_recipient ON scene_invites (recipient);
                CREATE TABLE IF NOT EXISTS descriptions (
                    actor INTEGER NOT NULL, character TEXT NOT NULL, asset TEXT NOT NULL,
                    text TEXT NOT NULL, revision INTEGER NOT NULL, PRIMARY KEY (actor,
                      character, asset)
                );
                CREATE TABLE IF NOT EXISTS artwork (
                    kind TEXT NOT NULL, subject TEXT NOT NULL, art_id TEXT NOT NULL,
                    PRIMARY KEY (kind, subject)
                );
                CREATE TABLE IF NOT EXISTS artwork_uploads (
                    id TEXT PRIMARY KEY, image BLOB NOT NULL, thumbnail BLOB
                );
                CREATE TABLE IF NOT EXISTS text_drafts (
                    actor INTEGER NOT NULL, field TEXT NOT NULL,
                    revision INTEGER NOT NULL, value TEXT,
                    PRIMARY KEY (actor, field)
                );
                CREATE TABLE IF NOT EXISTS dialogue (
                    room TEXT NOT NULL, actor INTEGER NOT NULL, callsign TEXT NOT NULL,
                    body TEXT NOT NULL, request_key TEXT NOT NULL UNIQUE, created INTEGER NOT NULL,
                    author_character TEXT, portrayal_json TEXT
                );
                CREATE TABLE IF NOT EXISTS scene_questions (
                    entry INTEGER PRIMARY KEY, author INTEGER NOT NULL, room TEXT NOT NULL,
                    role TEXT NOT NULL, listener TEXT NOT NULL, label TEXT NOT NULL,
                    audience TEXT NOT NULL, scene TEXT NOT NULL, attempt TEXT,
                    asked INTEGER NOT NULL, previous INTEGER UNIQUE, dismissed TEXT UNIQUE
                );
                CREATE INDEX IF NOT EXISTS questions_by_author
                    ON scene_questions(author, entry);
                CREATE TABLE IF NOT EXISTS pilot_room_cues (
                    source TEXT PRIMARY KEY, campaign TEXT NOT NULL, scene TEXT NOT NULL,
                    room TEXT NOT NULL, pilot TEXT NOT NULL, stamp TEXT NOT NULL,
                    accepted REAL NOT NULL, state TEXT NOT NULL, through TEXT, reply INTEGER
                );
                CREATE INDEX IF NOT EXISTS pilot_room_pending
                    ON pilot_room_cues (campaign, scene, pilot, state);
                CREATE TABLE IF NOT EXISTS scene_reads (
                    actor INTEGER NOT NULL, room TEXT NOT NULL, through INTEGER NOT NULL,
                    PRIMARY KEY (actor, room)
                );
                CREATE TABLE IF NOT EXISTS scene_awaiting_reply (
                    room TEXT NOT NULL, recipient TEXT NOT NULL, entry INTEGER NOT NULL,
                    revision INTEGER NOT NULL, source TEXT NOT NULL DEFAULT 'dialogue',
                    PRIMARY KEY (room, recipient)
                ) WITHOUT ROWID;
                CREATE TABLE IF NOT EXISTS scene_roll_cursor (
                    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                    revision INTEGER NOT NULL, through INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS private_messages (
                    id INTEGER PRIMARY KEY, sender TEXT NOT NULL, recipient TEXT NOT NULL,
                    callsign TEXT NOT NULL, body TEXT NOT NULL, created INTEGER NOT NULL,
                    request_key TEXT NOT NULL UNIQUE
                );
                CREATE INDEX IF NOT EXISTS private_messages_pair
                    ON private_messages (sender, recipient, id);
                CREATE INDEX IF NOT EXISTS private_messages_recipient
                    ON private_messages (recipient, sender, id);
                CREATE TABLE IF NOT EXISTS scene_intel (
                    id INTEGER PRIMARY KEY, room TEXT NOT NULL, sender TEXT NOT NULL,
                    callsign TEXT NOT NULL, body TEXT NOT NULL, created INTEGER NOT NULL,
                    request_key TEXT NOT NULL UNIQUE
                );
                CREATE TABLE IF NOT EXISTS scene_intel_recipients (
                    recipient TEXT NOT NULL, report INTEGER NOT NULL, PRIMARY KEY
                      (recipient, report)
                );
                """
            )
            db.execute("BEGIN IMMEDIATE")
            dialogue_columns = {row[1] for row in db.execute("PRAGMA table_info(dialogue)")}
            if "author_character" not in dialogue_columns:
                db.execute("ALTER TABLE dialogue ADD COLUMN author_character TEXT")
            if "portrayal_json" not in dialogue_columns:
                db.execute("ALTER TABLE dialogue ADD COLUMN portrayal_json TEXT")
            if not any(
                row[1] == "source" for row in db.execute("PRAGMA table_info(scene_awaiting_reply)")
            ):
                db.execute(
                    "ALTER TABLE scene_awaiting_reply ADD COLUMN source TEXT NOT NULL "
                    "DEFAULT 'dialogue'"
                )
            if not any(
                row[1] == "pilots_json" for row in db.execute("PRAGMA table_info(scene_archives)")
            ):
                db.execute("ALTER TABLE scene_archives ADD COLUMN pilots_json TEXT")

    def directory(self, viewer, pilot_callsigns, *, handler_id=None):
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            rooms = db.execute(
                """SELECT r.id, r.name, r.location, r.owner, rc.channel, a.closed_at AS archived_at,
                          i.room IS NOT NULL AS restricted_group,
                          i.room IS NOT NULL AND rc.room IS NULL AS introduction,
                          EXISTS(SELECT 1 FROM closure_requests q WHERE q.room=r.id) AS suggested,
                          h.room IS NOT NULL AS handler_present,
                          (h.room IS NOT NULL AND ? IS NOT NULL AND
                            (a.room IS NULL OR h.archived_actor = ?)) AS handler_joined,
                          a.pilots_json, p.actor IS NOT NULL AS joined
                   FROM rooms r
                   LEFT JOIN room_channels rc ON rc.room = r.id
                   LEFT JOIN scene_archives a ON a.room = r.id
                   LEFT JOIN introduction_rooms i ON i.room = r.id
                   LEFT JOIN room_handlers h ON h.room = r.id
                   LEFT JOIN participants p ON p.room = r.id AND p.actor = ?
                   WHERE (a.room IS NULL AND i.room IS NULL) OR p.actor IS NOT NULL
                      OR handler_joined
                   ORDER BY r.rowid""",
                (handler_id, handler_id, viewer.user_id),
            ).fetchall()
            occupants = {}
            for room, actor in db.execute("SELECT room, actor FROM participants ORDER BY actor"):
                occupants.setdefault(room, []).append(str(actor))
            legacy_callsigns = {}
            for room, actor, callsign in db.execute(
                """SELECT p.room, p.actor,
                          (SELECT d.callsign FROM dialogue d WHERE d.room = p.room AND
                            d.actor = p.actor AND d.portrayal_json IS NULL
                           ORDER BY d.rowid DESC LIMIT 1)
                   FROM participants p
                   JOIN scene_archives a ON a.room = p.room AND a.pilots_json IS NULL
                   JOIN participants viewer ON viewer.room = p.room AND viewer.actor = ?""",
                (viewer.user_id,),
            ):
                if name := callsign or pilot_callsigns.get(str(actor)):
                    legacy_callsigns.setdefault(room, []).append(name)
        return [
            {
                "id": row["id"],
                "name": row["name"],
                **location_fields(row["location"]),
                "restricted_group": bool(row["restricted_group"]),
                "closure_requested": bool(
                    row["suggested"]
                    and row["archived_at"] is None
                    and (row["joined"] or row["handler_joined"])
                ),
                "can_suggest_close": bool(
                    row["joined"]
                    and row["owner"] != viewer.user_id
                    and not row["suggested"]
                    and row["archived_at"] is None
                ),
                "kind": "introduction" if row["introduction"] else "lobby",
                "joined": bool(row["joined"] or row["handler_joined"]),
                "handler_present": bool(row["handler_present"]),
                "handler_joined": bool(row["handler_joined"]),
                "can_invite": not row["restricted_group"]
                and row["owner"] == viewer.user_id
                and row["archived_at"] is None,
                "can_end": row["owner"] == viewer.user_id and row["archived_at"] is None,
                "archived_at": row["archived_at"],
                **(
                    {
                        "archived_pilots": json.loads(row["pilots_json"])
                        if row["pilots_json"] is not None
                        else legacy_callsigns.get(row["id"], [])
                    }
                    if row["archived_at"] is not None
                    else {}
                ),
                "pilot_ids": occupants.get(row["id"], []),
                "_channel": row["channel"] if row["joined"] or row["handler_joined"] else None,
            }
            for row in rooms
        ]

    def archived_channel(self, viewer, target):
        """Resolve only the original archived room. Never allocate or reopen it."""
        with closing(sqlite3.connect(self.path)) as db:
            self.require_member(db, viewer, target)
            row = db.execute(
                """SELECT channel FROM room_channels JOIN scene_archives USING(room)
                   WHERE room=?""",
                (target,),
            ).fetchone()
            return row[0] if row else None

    def play_room(self, viewer, target, *, allocate=False, handler_id=None):
        with closing(sqlite3.connect(self.path)) as db, db:
            if allocate:
                db.execute("BEGIN IMMEDIATE")
            self.require_member(db, viewer, target, handler_id=handler_id)
            self.require_open(db, target)
            if allocate and self._is_introduction(db, target):
                raise WorkflowError("This introductory scene is reserved for roleplay.")
            room = db.execute(
                (
                    "SELECT name, (SELECT channel FROM room_channels WHERE room = rooms.id) "
                    "FROM rooms WHERE id = ?"
                ),
                (target,),
            ).fetchone()
            if not room:
                raise WorkflowError("Room unavailable.")
            name, channel = room
            if allocate and channel is None:
                while channel is None:
                    candidate = (1 << 62) | secrets.randbits(62)
                    inserted = db.execute(
                        "INSERT OR IGNORE INTO room_channels (room, channel) VALUES (?, ?)",
                        (target, candidate),
                    )
                    if inserted.rowcount:
                        channel = candidate
        return name, channel

    def has_channel(self, channel):
        with closing(sqlite3.connect(self.path)) as db:
            return (
                db.execute(
                    """SELECT 1 FROM room_channels rc WHERE channel = ? AND NOT EXISTS
                       (SELECT 1 FROM scene_archives a WHERE a.room = rc.room)""",
                    (channel,),
                ).fetchone()
                is not None
            )

    def bound_rooms(self):
        with closing(sqlite3.connect(self.path)) as db:
            return {
                channel: (room, name)
                for channel, room, name in db.execute(
                    """SELECT rc.channel, r.id, r.name FROM room_channels rc JOIN rooms r
                      ON r.id = rc.room
                       WHERE NOT EXISTS (SELECT 1 FROM scene_archives a WHERE a.room = r.id)"""
                )
            }

    @staticmethod
    def _is_introduction(db, room):
        # Only legacy, unbound narrative windows are roleplay-only.
        return db.execute(
            """SELECT opening FROM introduction_rooms i WHERE room=?
               AND NOT EXISTS (SELECT 1 FROM room_channels rc WHERE rc.room=i.room)""",
            (room,),
        ).fetchone()

    def narrative_room(self, room):
        with closing(sqlite3.connect(self.path)) as db:
            return bool(self._is_introduction(db, room))

    def suggest_close(self, viewer, target):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if target in ("campaign", RELAY["id"]) or self.room(db, target) == viewer.user_id:
                raise WorkflowError("Choose a created scene hosted by another participant.")
            self.require_member(db, viewer, target)
            self.require_open(db, target)
            db.execute(
                "INSERT OR IGNORE INTO closure_requests VALUES (?, ?, ?)",
                (target, viewer.user_id, int(time())),
            )
            return {"room": target, "closure_requested": True}

    @staticmethod
    def _opening(db, room):
        return db.execute(
            "SELECT opening FROM introduction_rooms WHERE room = ?", (room,)
        ).fetchone()

    def introduction_source(self, room):
        with closing(sqlite3.connect(self.path)) as db:
            row = self._opening(db, room)
            return row[0] if row else None

    def introduction_room(self, opening):
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute(
                """SELECT i.room, a.closed_at FROM introduction_rooms i
                   LEFT JOIN scene_archives a ON a.room = i.room WHERE i.opening = ?""",
                (opening,),
            ).fetchone()
            return {"id": row[0], "archived_at": row[1]} if row else None

    def introduction_notice_pending(self, viewer, room):
        with closing(sqlite3.connect(self.path)) as db:
            return bool(
                db.execute(
                    """SELECT 1 FROM introduction_rooms i JOIN participants p ON p.room = i.room
                   LEFT JOIN scene_archives a ON a.room = i.room
                   WHERE i.room = ? AND p.actor = ? AND a.room IS NULL""",
                    (room, viewer.user_id),
                ).fetchone()
            )

    def file_introduction(
        self,
        viewer,
        opening,
        location,
        participants,
        entries,
        *,
        announce=False,
        connection=None,
        channel=None,
    ):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute(
                "SELECT room FROM introduction_rooms WHERE opening = ?", (opening,)
            ).fetchone()
            if previous:
                return previous[0]
            room = secrets.token_hex(8)
            db.execute(
                "INSERT INTO rooms VALUES (?, ?, ?, ?, ?)",
                (room, "Cadre introduction", location, viewer.user_id, "introduction:" + opening),
            )
            db.execute("INSERT INTO introduction_rooms VALUES (?, ?)", (room, opening))
            db.executemany(
                "INSERT INTO participants VALUES (?, ?)", ((room, uid) for uid in participants)
            )
            db.executemany(
                """INSERT INTO dialogue (room, actor, callsign, body, request_key, created,
                     author_character) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                ((room, *entry) for entry in entries),
            )
            if channel is not None:
                db.execute("INSERT INTO room_channels VALUES (?,?)", (room, channel))
            if announce and self.on_scene_dialogue:
                entry = db.execute(
                    "SELECT min(rowid) FROM dialogue WHERE room = ?", (room,)
                ).fetchone()[0]
                self.on_scene_dialogue(
                    db, room, entry, viewer.user_id, response=False, connection=connection
                )
            return room

    def introduction_brief_entry(self, room):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute("SELECT min(rowid) FROM dialogue WHERE room = ?", (room,)).fetchone()[
                0
            ]

    def active_group_rooms(self, audience):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute(
                """SELECT count(DISTINCT p.room) FROM participants p
                   LEFT JOIN scene_archives a ON a.room = p.room
                   WHERE a.room IS NULL AND p.actor IN (SELECT value FROM json_each(?))""",
                (json.dumps(list(audience)),),
            ).fetchone()[0]

    @staticmethod
    def room_fields(data):
        if data.keys() not in ({"name"}, {"name", "location"}):
            raise ValueError
        name, location = data["name"], data.get("location")
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
            raise WorkflowError("Enter a room name of 1 to 80 characters.")
        if location is not None and not isinstance(location, str):
            raise ValueError
        location = " ".join((location or "").split())
        if len(location) > 80:
            raise WorkflowError("Enter a location of at most 80 characters.")
        return name.strip(), location

    def create_room(self, viewer, key, data, *, recipients=(), include_handler=False):
        name, location = self.room_fields(data)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            return self._create_room(
                db,
                viewer,
                key,
                name,
                location,
                recipients=recipients,
                include_handler=include_handler,
            )

    def _create_room(self, db, viewer, key, name, location, *, recipients, include_handler):
        normalized = location.casefold()
        if normalized in LOCATION_ALIASES:
            location = LOCATION_ALIASES[normalized]
        elif location:
            for (saved,) in db.execute("SELECT location FROM rooms ORDER BY rowid"):
                if saved.casefold() == normalized:
                    location = saved
                    break
        prefix = f"room-create:{key}:"
        row = db.execute(
            """SELECT r.id, r.name, r.location, r.owner, h.room IS NOT NULL
               FROM rooms r LEFT JOIN room_handlers h ON h.room = r.id
               WHERE r.request_key = ?""",
            (key,),
        ).fetchone()
        if row:
            if tuple(row)[1:] != (name, location, viewer.user_id, include_handler):
                raise WorkflowError("This room request already has a different result.")
            invites = [
                {"id": identity, "recipient": recipient}
                for identity, recipient in db.execute(
                    """SELECT id, recipient FROM scene_invites
                       WHERE room = ? AND substr(request_key, 1, ?) = ?
                       ORDER BY recipient""",
                    (row[0], len(prefix), prefix),
                )
            ]
            if [item["recipient"] for item in invites] != sorted(recipients):
                raise WorkflowError("This room request already has different invitees.")
            return {"room": row[0]} | ({"invitations": invites} if invites else {})
        room = secrets.token_hex(8)
        db.execute(
            "INSERT INTO rooms VALUES (?, ?, ?, ?, ?)",
            (room, name, location, viewer.user_id, key),
        )
        db.execute("INSERT INTO participants VALUES (?, ?)", (room, viewer.user_id))
        if include_handler:
            db.execute("INSERT INTO room_handlers (room) VALUES (?)", (room,))
        invites = [
            self.new_scene_invite(db, viewer, room, recipient, prefix + recipient)
            for recipient in sorted(recipients)
        ]
        return {"room": room} | ({"invitations": invites} if invites else {})

    def room(self, db, target):
        if target in ("campaign", RELAY["id"]):
            return self.owner
        row = db.execute("SELECT owner FROM rooms WHERE id = ?", (target,)).fetchone()
        if row is None:
            raise WorkflowError("Room unavailable.")
        return row[0]

    @staticmethod
    def _handler_access(db, target, handler_id):
        # Open rooms admit the on-duty role. Closed rooms retain their original Handler.
        return (
            handler_id is not None
            and db.execute(
                """SELECT 1 FROM room_handlers h LEFT JOIN scene_archives a ON a.room = h.room
               WHERE h.room = ? AND (a.room IS NULL OR h.archived_actor = ?)""",
                (target, handler_id),
            ).fetchone()
            is not None
        )

    def handler_access(self, target, handler_id):
        with closing(sqlite3.connect(self.path)) as db:
            return self._handler_access(db, target, handler_id)

    def handler_scene_participants(self, channel):
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute(
                """SELECT p.actor FROM room_handlers h
                   JOIN room_channels rc ON rc.room = h.room
                   JOIN participants p ON p.room = h.room
                   LEFT JOIN scene_archives a ON a.room = h.room
                   WHERE rc.channel = ? AND a.room IS NULL""",
                (channel,),
            )
            return {row[0] for row in rows} or None

    def require_member(self, db, viewer, target, *, handler_id=None):
        if (
            target != RELAY["id"]
            and not db.execute(
                "SELECT 1 FROM participants WHERE room = ? AND actor = ?",
                (target, viewer.user_id),
            ).fetchone()
            and not self._handler_access(db, target, handler_id)
        ):
            raise WorkflowError("Enter this room to read its transcript.")

    @staticmethod
    def require_open(db, target):
        if db.execute("SELECT 1 FROM scene_archives WHERE room = ?", (target,)).fetchone():
            raise WorkflowError("This scene is archived and read-only.")

    @staticmethod
    def dialogue(db, target, *, limit=75):
        rows = db.execute(
            """SELECT dialogue.rowid AS id, callsign, body, created, artwork.art_id AS portrait,
                      CASE WHEN author_character IS NULL THEN actor END AS legacy_author,
                      json_extract(portrayal_json, '$.by') AS portrayed_by
               FROM dialogue
               LEFT JOIN artwork ON artwork.subject = author_character AND artwork.kind =
                   CASE WHEN author_character GLOB 'handler:*' THEN 'handler' ELSE 'pilot' END
               WHERE room = ? ORDER BY dialogue.rowid DESC LIMIT ?""",
            (target, limit),
        ).fetchall()
        entries = []
        for row in reversed(rows):
            entry = dict(row)
            if entry["portrayed_by"] is None:
                del entry["portrayed_by"]
            entries.append(entry)
        return entries

    def transcript(self, viewer, target, *, handler_id=None):
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            self.require_member(db, viewer, target, handler_id=handler_id)
            archived = db.execute(
                "SELECT closed_at, dialogue_json, views_json FROM scene_archives WHERE room = ?",
                (target,),
            ).fetchone()
            if archived:
                result = {
                    "archived_at": archived["closed_at"],
                    "entries": json.loads(archived["dialogue_json"]),
                    **json.loads(archived["views_json"]).get(str(viewer.user_id), {}),
                }
            else:
                result = {"entries": self.dialogue(db, target)}
                if db.execute(
                    "SELECT 1 FROM room_handlers WHERE room = ?", (target,)
                ).fetchone() or (self._is_introduction(db, target)):
                    result["reply_sources"] = [
                        row[0]
                        for row in db.execute(
                            """SELECT rowid FROM dialogue WHERE room = ? AND actor = ?
                               AND portrayal_json IS NULL
                               ORDER BY rowid DESC LIMIT 75""",
                            (target, viewer.user_id),
                        )
                    ]
            brief = self.opening_brief(db, target)
            return result | ({"brief": brief} if brief else {})

    def opening_brief(self, db, target):
        fields = "d.rowid AS id, d.callsign, d.body, d.created"
        rows = db.execute(
            f"""SELECT {fields}, b.voice FROM scene_briefs b
                JOIN dialogue d ON d.request_key = b.transmission
                WHERE b.room = ? ORDER BY d.rowid""",
            (target,),
        ).fetchall()
        if not rows and self._opening(db, target):
            rows = db.execute(
                f"SELECT {fields}, 'handler' AS voice FROM dialogue d "
                "WHERE d.room = ? AND d.portrayal_json IS NULL ORDER BY d.rowid LIMIT 1",
                (target,),
            ).fetchall()
        return [dict(row) for row in rows]

    def _append_dialogue(
        self,
        db,
        actor,
        key,
        callsign,
        room,
        text,
        character=None,
        *,
        portrayal=None,
        response=True,
        connection=None,
    ):
        result = db.execute(
            """INSERT INTO dialogue (room, actor, callsign, body, request_key,
              created, author_character, portrayal_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                room,
                actor,
                callsign,
                text,
                key,
                int(time()),
                character,
                json.dumps(portrayal) if portrayal is not None else None,
            ),
        )
        if self.on_scene_dialogue:
            self.on_scene_dialogue(
                db, room, result.lastrowid, actor, response=response, connection=connection
            )
        return {"entry": result.lastrowid}

    def unread_page(self, viewer, room):
        """Return one page of authorized dialogue without private author identifiers."""
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            self.require_member(db, viewer, room)
            self.require_open(db, room)
            rows = db.execute(
                """SELECT d.rowid AS id, d.callsign, d.body, d.created, art.art_id AS portrait,
                          json_extract(d.portrayal_json, '$.by') AS portrayed_by
                   FROM dialogue d
                   LEFT JOIN artwork art ON art.subject = d.author_character AND art.kind =
                       CASE WHEN d.author_character GLOB 'handler:*' THEN 'handler' ELSE 'pilot' END
                   WHERE d.room = ? AND d.rowid > coalesce(
                       (SELECT through FROM scene_reads WHERE actor = ? AND room = ?), 0)
                   ORDER BY d.rowid LIMIT 75""",
                (room, viewer.user_id, room),
            )
            return [dict(row) for row in rows]

    def handover_dialogue(self, viewer, room_ids, *, relay_joined=False, page_unread=False):
        """Keep the newest preview and the first unread page in a busy room."""
        if not room_ids:
            return {}
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute(
                """WITH recent AS (
                       SELECT d.room, d.rowid AS id, d.callsign, d.created, art.art_id,
                              json_extract(d.portrayal_json, '$.by') AS portrayed_by,
                              ROW_NUMBER() OVER (PARTITION BY d.room ORDER BY d.rowid
                                DESC) AS position,
                       count(*) FILTER (WHERE d.rowid > coalesce(seen.through, 0))
                           OVER (PARTITION BY d.room) AS unread
                       FROM json_each(?) requested
                       JOIN dialogue d ON d.room = requested.value
                       LEFT JOIN rooms r ON r.id = d.room
                       LEFT JOIN scene_reads seen ON seen.room = d.room AND seen.actor = ?
                       LEFT JOIN participants p ON p.room = r.id AND p.actor = ?
                       LEFT JOIN scene_archives a ON a.room = d.room
                       LEFT JOIN artwork art ON art.subject = d.author_character AND art.kind =
                         CASE WHEN d.author_character GLOB 'handler:*'
                              THEN 'handler' ELSE 'pilot' END
                       WHERE a.room IS NULL AND (p.actor IS NOT NULL OR (d.room = ? AND ?))
                   )
                   SELECT room, id, callsign, created, art_id, portrayed_by,
                          CASE WHEN ? AND unread > 75 AND position = unread - 74
                               THEN unread - 75 END AS more_unread
                   FROM recent
                   WHERE position = 1 OR CASE WHEN ? AND unread > 75
                       THEN position BETWEEN unread - 74 AND unread ELSE position <= 75 END
                   ORDER BY room, id""",
                (
                    json.dumps(list(dict.fromkeys(room_ids))),
                    viewer.user_id,
                    viewer.user_id,
                    RELAY["id"],
                    relay_joined,
                    page_unread,
                    page_unread,
                ),
            ).fetchall()
        scenes = {}
        for room, identity, callsign, created, portrait, portrayed_by, more in rows:
            scenes.setdefault(room, []).append(
                {"id": identity, "callsign": callsign, "created": created, "portrait": portrait}
                | ({"portrayed_by": portrayed_by} if portrayed_by is not None else {})
                | ({"more_unread": more} if more else {})
            )
        return scenes

    def scene_read_positions(self, viewer):
        with closing(sqlite3.connect(self.path)) as db:
            return dict(
                db.execute(
                    "SELECT room, through FROM scene_reads WHERE actor = ?", (viewer.user_id,)
                )
            )

    def mark_scene_read(self, viewer, room, entry, *, next_only=False):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self.require_open(db, room)
            self.require_member(db, viewer, room)
            if not db.execute(
                "SELECT 1 FROM dialogue WHERE room = ? AND rowid = ?", (room, entry)
            ).fetchone():
                raise WorkflowError("This entry is outside the current scene.")
            if next_only:
                through = db.execute(
                    "SELECT through FROM scene_reads WHERE actor=? AND room=?",
                    (viewer.user_id, room),
                ).fetchone()
                previous = through[0] if through else 0
                if entry > previous:
                    first = db.execute(
                        "SELECT min(rowid) FROM dialogue WHERE room=? AND rowid>?",
                        (room, previous),
                    ).fetchone()[0]
                    if entry != first:
                        raise WorkflowError("Refresh the first unread entry before continuing.")
            return db.execute(
                """INSERT INTO scene_reads (actor, room, through) VALUES (?, ?, ?)
                   ON CONFLICT (actor, room) DO UPDATE SET through=max(through, excluded.through)
                   RETURNING through""",
                (viewer.user_id, room, entry),
            ).fetchone()[0]

    def archived_receipts(self, viewer, archived_rooms):
        """Read filed mail from the same private snapshot as the archived transcript."""
        if not archived_rooms:
            return []
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute(
                """SELECT a.room, a.closed_at, json_extract(a.views_json, ?)
                   FROM scene_archives a
                   JOIN participants p ON p.room = a.room AND p.actor = ?
                   ORDER BY a.closed_at DESC, a.rowid DESC""",
                (f'$."{viewer.user_id}"', viewer.user_id),
            ).fetchall()
        return [
            receipt | {"room": room, "archived_at": closed_at, "pending": []}
            for room, closed_at, projection in rows
            if room in archived_rooms and projection is not None
            for receipt in json.loads(projection).get("receipts", [])
            if receipt["state"] == "complete"
        ]

    def archive(self, viewer, target, freeze, *, handler_id=None):
        if target in ("campaign", RELAY["id"]):
            raise WorkflowError("Only scenes created with Start Scene can be archived.")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            if self.room(db, target) != viewer.user_id:
                raise WorkflowError("Only the scene host can end this scene.")
            saved = db.execute(
                "SELECT closed_at FROM scene_archives WHERE room = ?", (target,)
            ).fetchone()
            if saved:
                return {"room": target, "archived_at": saved[0]}
            bound = db.execute(
                "SELECT channel FROM room_channels WHERE room = ?", (target,)
            ).fetchone()
            members = [
                row[0]
                for row in db.execute("SELECT actor FROM participants WHERE room = ?", (target,))
            ]
            entries = self.dialogue(db, target, limit=-1)
            for entry in entries:
                entry.pop("legacy_author")
            handler_only = handler_id not in members and self._handler_access(
                db, target, handler_id
            )
            readers = [*members, handler_id] if handler_only else members
            views, pilots = freeze(bound[0] if bound else None, readers)
            if handler_only:
                pilots.pop(str(handler_id), None)
            for actor, callsign in db.execute(
                """SELECT d.actor, d.callsign FROM dialogue d
                   JOIN participants p ON p.room = d.room AND p.actor = d.actor
                   WHERE d.room = ? AND d.portrayal_json IS NULL ORDER BY d.rowid DESC""",
                (target,),
            ):
                pilots.setdefault(str(actor), callsign)
            closed_at = int(time())
            db.execute(
                """INSERT INTO scene_archives (room, closed_at, dialogue_json, views_json,
                  pilots_json)
                   VALUES (?, ?, ?, ?, ?)""",
                (
                    target,
                    closed_at,
                    json.dumps(entries),
                    json.dumps(views),
                    json.dumps(sorted(set(pilots.values()))),
                ),
            )
            db.execute(
                "UPDATE room_handlers SET archived_actor = ? WHERE room = ?",
                (handler_id, target),
            )
            db.execute("DELETE FROM scene_awaiting_reply WHERE room = ?", (target,))
            return {"room": target, "archived_at": closed_at}

    def post_dialogue(
        self,
        viewer,
        key,
        callsign,
        target,
        text,
        *,
        character,
        room_cue=None,
        reviewed_channel=None,
        handler_id=None,
        after_post=None,
    ):
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 1200:
            raise WorkflowError("Enter dialogue or narration of 1 to 1200 characters.")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if reviewed_channel is None:
                self.require_member(db, viewer, target, handler_id=handler_id)
            elif (
                target != RELAY["id"]
                and not db.execute(
                    "SELECT 1 FROM room_channels WHERE room = ? AND channel = ?",
                    (target, reviewed_channel),
                ).fetchone()
            ):
                raise WorkflowError("The reviewed scene is unavailable.")
            previous = db.execute(
                "SELECT rowid, room, actor, body FROM dialogue WHERE request_key = ?",
                (key,),
            ).fetchone()
            if previous:
                if previous[1:] != (target, viewer.user_id, text.strip()):
                    raise WorkflowError("This dialogue request already has a different result.")
                return {"entry": previous[0]}
            self.require_open(db, target)
            receipt = self._append_dialogue(
                db,
                viewer.user_id,
                key,
                callsign,
                target,
                text.strip(),
                character,
            )
            if room_cue is not None:
                room_cue(db, viewer, target, key)
        if after_post is not None:
            after_post(receipt["entry"])
        return receipt

    def latest_dialogue(self, target):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute(
                """SELECT max(rowid) FROM dialogue WHERE room = ?
                AND NOT EXISTS (SELECT 1 FROM scene_archives WHERE room = ?)""",
                (target, target),
            ).fetchone()[0]

    def private_updates(self, participant, aliases=()):
        recipients = tuple(dict.fromkeys((participant, *aliases)))
        placeholders = ",".join("?" for _ in recipients)
        with closing(sqlite3.connect(self.path)) as db:
            return dict(
                db.execute(
                    f"SELECT sender, max(id) FROM private_messages "
                    f"WHERE recipient IN ({placeholders}) GROUP BY sender",
                    recipients,
                )
            )

    def private_thread(self, participant, contact, participant_aliases=(), contact_aliases=()):
        actors = tuple(dict.fromkeys((participant, *participant_aliases)))
        peers = tuple(dict.fromkeys((contact, *contact_aliases)))
        a, b = ",".join("?" for _ in actors), ",".join("?" for _ in peers)
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute(
                f"""SELECT id, sender, callsign, body, created FROM private_messages
                   WHERE (sender IN ({a}) AND recipient IN ({b})) OR (sender IN ({b}) AND
                     recipient IN ({a}))
                   ORDER BY id DESC LIMIT 75""",
                (*actors, *peers, *peers, *actors),
            ).fetchall()
        return {"entries": [dict(row) for row in reversed(rows)]}

    def private_message_for(self, entry, recipients, *, since):
        return self.private_notice_sender(entry, recipients, since=since) is not None

    def private_notice_sender(self, entry, recipients, *, since):
        """Read the saved sender label only for the recipient, never the message body."""
        placeholders = ",".join("?" for _ in recipients)
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute(
                f"""SELECT callsign FROM private_messages
                    WHERE id = ? AND recipient IN ({placeholders}) AND created >= ?""",
                (entry, *recipients, since),
            ).fetchone()
        return row[0] if row else None

    def send_private(self, key, sender, contact, text):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            return self._send_private(db, key, sender, contact, text)

    @staticmethod
    def _send_private(db, key, sender, contact, text):
        """The native Communications writer on an active Activity transaction."""
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 1200:
            raise WorkflowError("Enter a message of 1 to 1200 characters.")
        message = (sender["id"], contact, text.strip())
        previous = db.execute(
            "SELECT id, sender, recipient, body FROM private_messages WHERE request_key = ?",
            (key,),
        ).fetchone()
        if previous:
            if previous[1:] != message:
                raise WorkflowError("This message request already has a different result.")
            return {"entry": previous[0]}
        result = db.execute(
            """INSERT INTO private_messages (sender, recipient, body, callsign,
              created, request_key)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (*message, sender["label"], int(time()), key),
        )
        return {"entry": result.lastrowid}

    def intel_mail(self, character):
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            return [
                dict(row)
                for row in db.execute(
                    """SELECT i.id, i.callsign, i.body, i.created
                       FROM scene_intel_recipients r JOIN scene_intel i ON i.id = r.report
                       WHERE r.recipient = ? ORDER BY i.id DESC""",
                    (character,),
                )
            ]

    def share_intel(self, viewer, key, room, sender, recipients, text):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self.require_member(db, viewer, room)
            previous = db.execute(
                "SELECT id, room, sender, body FROM scene_intel WHERE request_key = ?",
                (key,),
            ).fetchone()
            if previous:
                previous_id, *request = previous
                if request != [room, sender.character_id, text] or recipients != {
                    row[0]
                    for row in db.execute(
                        "SELECT recipient FROM scene_intel_recipients WHERE report = ?",
                        (previous_id,),
                    )
                }:
                    raise WorkflowError("This intel request already has a different result.")
                return {"report": previous_id}
            self.require_open(db, room)
            report = db.execute(
                """INSERT INTO scene_intel (room, sender, callsign, body, created, request_key)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (room, sender.character_id, sender.callsign, text, int(time()), key),
            ).lastrowid
            db.executemany(
                "INSERT INTO scene_intel_recipients (recipient, report) VALUES (?, ?)",
                ((recipient, report) for recipient in recipients),
            )
            return {"report": report}

    def issue_scene_invite(self, viewer, key, room, recipient):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if (
                room == "campaign"
                or recipient == str(viewer.user_id)
                or self.room(db, room) != viewer.user_id
            ):
                raise WorkflowError("Only the scene host may invite another pilot.")
            if self._opening(db, room):
                raise WorkflowError("This scene is private to the Session Zero group.")
            self.require_open(db, room)
            previous = db.execute(
                "SELECT id, room, issuer, recipient FROM scene_invites WHERE request_key = ?",
                (key,),
            ).fetchone()
            if previous:
                if previous[1:] != (room, viewer.user_id, recipient):
                    raise WorkflowError("This invitation request already has a different result.")
                return {"id": previous[0], "recipient": recipient}
            if db.execute(
                "SELECT 1 FROM participants WHERE room = ? AND actor = ?", (room, int(recipient))
            ).fetchone():
                raise WorkflowError("This pilot has already joined the scene.")
            open_invite = db.execute(
                """SELECT id FROM scene_invites
                   WHERE room = ? AND recipient = ? AND expires > ? AND decision IS NULL""",
                (room, recipient, int(time())),
            ).fetchone()
            if open_invite:
                return {"id": open_invite[0], "recipient": recipient}
            return self.new_scene_invite(db, viewer, room, recipient, key)

    @staticmethod
    def new_scene_invite(db, viewer, room, recipient, key):
        identity = secrets.token_hex(16)
        db.execute(
            "INSERT INTO scene_invites VALUES (?, ?, ?, ?, ?, ?, NULL)",
            (identity, room, viewer.user_id, recipient, int(time()) + INVITE_LIFETIME, key),
        )
        return {"id": identity, "recipient": recipient}

    def scene_invites(self, viewer):
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute(
                """SELECT i.id, i.room, COALESCE(r.name, ?) AS name
                   FROM scene_invites i LEFT JOIN rooms r ON r.id = i.room
                   LEFT JOIN scene_archives a ON a.room = i.room
                   LEFT JOIN participants p ON p.room = i.room AND p.actor = ?
                   WHERE i.recipient = ? AND i.decision IS NULL AND i.expires > ?
                   AND a.room IS NULL AND p.actor IS NULL
                   AND (i.room = ? OR r.id IS NOT NULL)""",
                (RELAY["name"], viewer.user_id, str(viewer.user_id), int(time()), RELAY["id"]),
            )
            return [dict(row) for row in rows]

    def decide_scene_invite(self, viewer, identity, decision):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            record = db.execute(
                "SELECT room, expires, decision FROM scene_invites WHERE id = ? AND recipient = ?",
                (identity, str(viewer.user_id)),
            ).fetchone()
            if record is None:
                raise WorkflowError("Scene invitation unavailable.")
            room, expires, saved = record
            if saved == decision:
                return {"room": room, "decision": saved}
            if saved is not None or expires <= time():
                raise WorkflowError("This scene invitation is closed.")
            self.require_open(db, room)
            if decision == "accept" and room != RELAY["id"]:
                db.execute(
                    "INSERT OR IGNORE INTO participants VALUES (?, ?)", (room, viewer.user_id)
                )
            db.execute("UPDATE scene_invites SET decision = ? WHERE id = ?", (decision, identity))
            return {"room": room, "decision": decision}

    def issue(self, viewer, key, data):
        if data.keys() != {"target"} or not isinstance(data["target"], str):
            raise ValueError
        target = data["target"]
        if target == "campaign" and not self.campaign_codes:
            raise WorkflowError("Campaign access comes from Discord sign-in and the server role.")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if self.room(db, target) != viewer.user_id:
                raise WorkflowError("Only the room host can issue an invitation.")
            if self._opening(db, target):
                raise WorkflowError("This scene is private to the Session Zero group.")
            self.require_open(db, target)
            row = db.execute(
                "SELECT code, room, expires, issuer FROM invitations WHERE request_key = ?",
                (key,),
            ).fetchone()
            if row:
                if (row[1], row[3]) != (target, viewer.user_id):
                    raise WorkflowError("This invitation request already has a different result.")
                return {"code": row[0], "expires": row[2]}
            code = "".join(secrets.choice(ALPHABET) for _ in range(12))
            expires = int(time()) + INVITE_LIFETIME
            db.execute(
                "INSERT INTO invitations VALUES (?, NULL, ?, ?, ?, ?)",
                (code, target, expires, key, viewer.user_id),
            )
            return {"code": code, "expires": expires}

    def redeem(self, viewer, data):
        if data.keys() != {"code"} or not isinstance(data["code"], str):
            raise ValueError
        code = data["code"].strip().replace("-", "").upper()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = (
                db.execute(
                    "SELECT room, expires, issuer, recipient FROM invitations WHERE code = ?",
                    (code,),
                ).fetchone()
                if re.fullmatch(r"[A-Z2-9]{12}", code)
                else None
            )
            if row is None or row[1] <= time() or row[3] not in (None, viewer.user_id):
                raise WorkflowError("This binding code is unavailable or expired.")
            room, _, issuer, recipient = row
            self.require_open(db, room)
            if room == "campaign" and not self.campaign_codes:
                raise WorkflowError(
                    "Campaign access comes from Discord sign-in and the server role."
                )
            if viewer.user_id == issuer:
                raise WorkflowError("Send this binding code to another test account.")
            if recipient is None:
                db.execute(
                    "UPDATE invitations SET recipient = ? WHERE code = ?",
                    (viewer.user_id, code),
                )
            if room not in ("campaign", RELAY["id"]):
                db.execute(
                    "INSERT OR IGNORE INTO participants VALUES (?, ?)",
                    (room, viewer.user_id),
                )
            return {"target": room}

    def asset_descriptions(self, viewer, character):
        with closing(sqlite3.connect(self.path)) as db:
            return {
                asset: (text, revision)
                for asset, text, revision in db.execute(
                    (
                        "SELECT asset, text, revision FROM descriptions WHERE actor = ? AND "
                        "character = ?"
                    ),
                    (viewer.user_id, character),
                )
            }

    def remember_discord_name(self, user, name):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS discord_names "
                "(user_id TEXT PRIMARY KEY, name TEXT NOT NULL)"
            )
            db.execute(
                "INSERT INTO discord_names VALUES (?,?) ON CONFLICT(user_id) DO UPDATE SET "
                "name=excluded.name WHERE name<>excluded.name",
                (user, name),
            )

    def discord_names(self):
        with closing(sqlite3.connect(self.path)) as db:
            if not db.execute(
                "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='discord_names'"
            ).fetchone():
                return {}
            return dict(db.execute("SELECT user_id,name FROM discord_names"))

    def artwork(self):
        with closing(sqlite3.connect(self.path)) as db:
            return {
                (kind, subject): art_id
                for kind, subject, art_id in db.execute("SELECT kind, subject, art_id FROM artwork")
            }

    def text_drafts(self, viewer):
        with closing(sqlite3.connect(self.path)) as db:
            return {
                field: {"revision": revision, "value": value}
                for field, revision, value in db.execute(
                    "SELECT field, revision, value FROM text_drafts WHERE actor = ?",
                    (viewer.user_id,),
                )
            }

    def save_text_drafts(self, viewer, fields):
        if not isinstance(fields, dict) or not 0 < len(fields) <= TEXT_DRAFT_BATCH:
            raise ValueError("Choose the current draft fields.")
        for field, entry in fields.items():
            if not (
                isinstance(field, str)
                and 0 < len(field) <= 1200
                and not any(ord(char) < 32 for char in field)
                and isinstance(entry, dict)
                and entry.keys() == {"revision", "value"}
                and type(entry["revision"]) is int
                and 0 <= entry["revision"] < 2**53
                and (
                    entry["value"] is None
                    or isinstance(entry["value"], str)
                    and len(entry["value"]) <= TEXT_DRAFT_LIMIT
                )
            ):
                raise ValueError("Choose the current draft fields.")
            # SQLite and JSON must agree on the text we can store.
            field.encode("utf-8")
            if entry["value"] is not None:
                entry["value"].encode("utf-8")
        owner = viewer.user_id
        records = {}
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            count, size = db.execute(
                """SELECT count(value), coalesce(sum(length(CAST(value AS BLOB))), 0)
                   FROM text_drafts WHERE actor = ?""",
                (owner,),
            ).fetchone()
            for field, edit in fields.items():
                current = db.execute(
                    "SELECT revision, value FROM text_drafts WHERE actor = ? AND field = ?",
                    (owner, field),
                ).fetchone()
                revision, value = current or (0, None)
                if edit["revision"] == revision and edit["value"] != value:
                    size += len((edit["value"] or "").encode()) - len((value or "").encode())
                    count += (edit["value"] is not None) - (value is not None)
                    if count > TEXT_DRAFT_FIELDS or size > TEXT_DRAFT_BYTES:
                        raise WorkflowError("The server draft archive is full.")
                    revision, value = revision + 1, edit["value"]
                    db.execute(
                        "INSERT OR REPLACE INTO text_drafts VALUES (?, ?, ?, ?)",
                        (owner, field, revision, value),
                    )
                records[field] = {"revision": revision, "value": value}
        return records

    def uploaded_artwork(self, art_id, *, thumbnail=False):
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute(
                """SELECT CASE WHEN ? THEN COALESCE(thumbnail, image) ELSE image END
                   FROM artwork_uploads WHERE id = ?""",
                (thumbnail, art_id),
            ).fetchone()
        return row[0] if row else None

    def select_artwork(self, viewer, kind, subject, artwork, previous, *, upload=None):
        identity = (kind, subject)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if kind == "scene" and (
                subject == "campaign" or self.room(db, subject) != viewer.user_id
            ):
                raise WorkflowError("Only the scene host can select scene artwork.")
            if kind == "scene":
                self.require_open(db, subject)
            row = db.execute(
                "SELECT art_id FROM artwork WHERE kind = ? AND subject = ?", identity
            ).fetchone()
            current = row[0] if row else None
            if upload is None and current == artwork:
                return {"artwork": current}
            if upload is not None and current and UPLOAD_ID.fullmatch(current):
                saved = db.execute(
                    "SELECT image, thumbnail FROM artwork_uploads WHERE id = ?", (current,)
                ).fetchone()
                if saved == upload:
                    return {"artwork": current}
            if current != previous:
                raise WorkflowError("Refresh before saving. The artwork has changed.")
            if upload is not None:
                artwork = f"upload-{secrets.token_hex(16)}"
                db.execute("INSERT INTO artwork_uploads VALUES (?, ?, ?)", (artwork, *upload))
            if artwork is None:
                db.execute("DELETE FROM artwork WHERE kind = ? AND subject = ?", identity)
            else:
                db.execute(
                    "INSERT OR REPLACE INTO artwork VALUES (?, ?, ?)",
                    (*identity, artwork),
                )
            if (
                current
                and UPLOAD_ID.fullmatch(current)
                and not db.execute(
                    """SELECT 1 FROM scene_archives, json_each(dialogue_json) AS entry
                   WHERE json_extract(entry.value, '$.portrait') = ? LIMIT 1""",
                    (current,),
                ).fetchone()
            ):
                db.execute("DELETE FROM artwork_uploads WHERE id = ?", (current,))
        return {"artwork": artwork}

    def describe_asset(self, viewer, character, asset, data):
        if data.keys() != {"asset", "description", "revision"} or data["asset"] != asset:
            raise ValueError
        text = data["description"]
        if not isinstance(text, str) or len(text) > 700 or type(data["revision"]) is not int:
            raise ValueError
        if not character:
            raise WorkflowError("This assignment has no saved character.")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            identity = (viewer.user_id, character, asset)
            row = db.execute(
                (
                    "SELECT text, revision FROM descriptions WHERE actor = ? AND character = ? "
                    "AND asset = ?"
                ),
                identity,
            ).fetchone()
            revision = row[1] if row else 0
            if row and row[0] == text:
                return {"revision": revision}
            if revision != data["revision"]:
                raise WorkflowError("Refresh the asset before saving. Its description has changed.")
            db.execute(
                "INSERT OR REPLACE INTO descriptions VALUES (?, ?, ?, ?, ?)",
                (*identity, text, revision + 1),
            )
            return {"revision": revision + 1}
