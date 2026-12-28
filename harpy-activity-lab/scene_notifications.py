"""File one scene DM and one unanswered reminder through the Activity outbox."""

import json
import sqlite3
from contextlib import closing, nullcontext
from functools import partial

import sqlalchemy as sa
from activity_records import RELAY
from activity_scene_receipts import committed_rolls
from campaign_inbox import SCENE_ACTIVITY, SCENE_REMINDER, delivery_state
from handler_control import HandlerControl
from scene_plays import play_filing_operator

from girlframe.database import tables
from girlframe.engine.ai_pilot_intake import is_ai_pilot_id
from girlframe.services.campaign_difficulty import opening
from girlframe.services.m2_state import load_state
from girlframe.services.onboarding import WorkflowError
from girlframe.services.read_only_bot import GuildViewer

REMINDER_DELAY = 24 * 60 * 60
DEFAULT = {"revision": 0, "enabled": True}


class SceneNotifications:
    def __init__(self, notices, *, relay_channel):
        self.notices, self.path = notices, notices.path
        self.relay_channel = relay_channel
        with closing(sqlite3.connect(self.path)) as db, db:
            # Reuse the saved campaign preference. Retain legacy schedule data on disk.
            db.execute("""CREATE TABLE IF NOT EXISTS scene_update_settings (
                campaign TEXT PRIMARY KEY, revision INTEGER NOT NULL, enabled INTEGER NOT NULL,
                minimum INTEGER NOT NULL, send_time TEXT NOT NULL, baseline INTEGER NOT NULL,
                first_day TEXT NOT NULL, last_day TEXT NOT NULL
            )""")

    @staticmethod
    def _settings(db, campaign):
        row = db.execute(
            "SELECT revision, enabled FROM scene_update_settings WHERE campaign = ?", (campaign,)
        ).fetchone()
        return {"revision": row[0], "enabled": bool(row[1])} if row else DEFAULT.copy()

    def view(self, campaign):
        with closing(sqlite3.connect(self.path)) as db:
            return self._settings(db, campaign)

    def save(self, campaign, data):
        revision, enabled = data["revision"], data["enabled"]
        if type(revision) is not int or revision < 0 or type(enabled) is not bool:
            raise ValueError("Use the current scene notification setting.")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            current = self._settings(db, campaign)
            if current["revision"] in (revision, revision + 1) and current["enabled"] == enabled:
                return current
            if current["revision"] != revision:
                raise WorkflowError("Scene notification settings changed. Reopen the current form.")
            db.execute(
                """INSERT INTO scene_update_settings VALUES (?, ?, ?, 1, '00:00', 0, '', '')
                   ON CONFLICT (campaign) DO UPDATE SET revision=excluded.revision,
                   enabled=excluded.enabled""",
                (campaign, revision + 1, enabled),
            )
            return {"revision": revision + 1, "enabled": enabled}

    def attach(self, setup):
        self.observe_rolls(setup)
        setup.records.on_scene_dialogue = partial(self.capture, setup)

    @staticmethod
    def dormant_rolls_pending(campaign, records_path, native_path):
        if not records_path.is_file() or not native_path.is_file():
            return False
        with closing(sqlite3.connect(records_path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            if not db.execute(
                "SELECT 1 FROM sqlite_master WHERE name = 'scene_roll_cursor'"
            ).fetchone():
                return False
            cursor = db.execute("SELECT through FROM scene_roll_cursor").fetchone()
        if cursor is None:
            return False
        with closing(sqlite3.connect(native_path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            return (
                db.execute(
                    "SELECT 1 FROM events WHERE campaign_id = ? AND seq > ? LIMIT 1",
                    (campaign, cursor[0]),
                ).fetchone()
                is not None
            )

    def observe_rolls(self, setup):
        policy = self.view(setup.store.campaign_id)
        with (
            setup.store.engine.connect() as c,
            closing(sqlite3.connect(setup.records.path)) as db,
            db,
        ):
            db.execute("BEGIN IMMEDIATE")
            self._observe_rolls(setup, c, db, policy)

    def _observe_rolls(self, setup, c, db, policy):
        campaign = setup.store.campaign_id
        events = tables.events
        through = (
            c.scalar(sa.select(sa.func.max(events.c.seq)).where(events.c.campaign_id == campaign))
            or 0
        )
        cursor = db.execute("SELECT revision, through FROM scene_roll_cursor").fetchone()
        revision = policy["revision"]
        if cursor is None or cursor[0] != revision:
            # An upgrade or a preference change starts at the current ledger head.
            db.execute(
                "INSERT OR REPLACE INTO scene_roll_cursor VALUES (1, ?, ?)", (revision, through)
            )
            return
        if through <= cursor[1]:
            return
        if policy["enabled"]:
            for roll in committed_rolls(c, campaign, cursor[1], through):
                channel = int(roll["channel_id"])
                room = RELAY["id"] if channel == self.relay_channel else None
                if room is None:
                    bound = db.execute(
                        "SELECT room FROM room_channels WHERE channel = ?", (channel,)
                    ).fetchone()
                    if bound is None:
                        continue
                    room = bound[0]
                allowed = self._roll_audience(setup, c, db, room, roll)
                actor = int(roll["actor_id"])
                operator = play_filing_operator(roll["filed_key"])
                response = (
                    actor
                    if operator is None
                    and actor in allowed
                    and roll["rolled_by"] == roll["actor_id"]
                    else None
                )
                self._file_activity(
                    db, room, roll["seq"], "roll", allowed - {actor, operator}, revision, response
                )
        db.execute("UPDATE scene_roll_cursor SET through = ? WHERE singleton = 1", (through,))

    def _roll_audience(self, setup, c, db, room, roll, *, recipient=None):
        channel = int(roll["channel_id"])
        bound = db.execute("SELECT channel FROM room_channels WHERE room = ?", (room,)).fetchone()
        if not (
            (room == RELAY["id"] and channel == self.relay_channel)
            or (bound is not None and bound[0] == channel)
        ):
            return set()
        try:
            if setup.game.scene(c, channel, check_slot=False)["id"] != roll["scene_id"]:
                return set()
            current = self._audience(setup, c, db, room)
        except WorkflowError:
            return set()
        participants = json.loads(roll["body_json"])["participants"]
        if recipient is not None:
            current.intersection_update({recipient})
        allowed = set()
        for uid in current:
            viewer = GuildViewer(uid, setup.store.policy.guild_id, True, False)
            if uid not in participants:
                handler = setup.handler.user_id
                if not (
                    handler in participants
                    and setup.records._handler_access(db, room, handler)
                    and HandlerControl(setup.store).allows(c, viewer)
                ):
                    continue
                # The same on-duty perspective used by the scene transcript.
                viewer = setup.handler
            try:
                receipt = setup.game.inspect(viewer, roll["id"]).get("receipt")
            except WorkflowError:
                continue
            if receipt and receipt["id"] == roll["roll_id"]:
                allowed.add(uid)
        return allowed

    def _audience(self, setup, c, db, room):
        store, game, records = setup.store, setup.game, setup.records
        records.require_open(db, room)
        game.unpaused(c)
        app = store.policy.application_id
        active_members = {
            int(uid)
            for uid in c.scalars(
                sa.select(tables.members.c.user_id).where(
                    tables.members.c.campaign_id == store.campaign_id,
                    tables.members.c.active.is_(True),
                )
            )
            if int(uid) != app and not is_ai_pilot_id(int(uid))
        }
        if room == RELAY["id"]:
            if setup.relay_reserved_for_introduction(c):
                return set()
            scene = game.scene(c, self.relay_channel, check_slot=False)
            game.scene_unpaused(c, scene["id"])
            participants = set(scene["participants"])
        else:
            row = db.execute(
                """SELECT rc.channel, i.opening
                   FROM rooms r LEFT JOIN room_channels rc ON rc.room = r.id
                   LEFT JOIN introduction_rooms i ON i.room = r.id WHERE r.id = ?""",
                (room,),
            ).fetchone()
            if row is None:
                return set()
            channel, intro = row
            participants = {
                uid
                for (uid,) in db.execute("SELECT actor FROM participants WHERE room = ?", (room,))
            }
            if intro:
                current = opening(c, store.campaign_id)
                if current is None or current.scene != intro:
                    return set()
                scene = game.scene(c, current.channel, check_slot=False)
                if scene["id"] != intro:
                    return set()
                game.scene_unpaused(c, intro)
                return active_members.intersection(participants, current.audience)
            if channel is not None:
                scene = game.scene(c, channel, check_slot=False)
                game.scene_unpaused(c, scene["id"])
        state = load_state(c, store.campaign_id)
        pilots = participants.intersection(int(uid) for uid in state.sheets)
        if state.handler is not None:
            control = HandlerControl(store)
            controller = control.current(c)[1] if state.handler == app else state.handler
            if (room == RELAY["id"] and controller in participants) or records._handler_access(
                db, room, state.handler
            ):
                pilots.add(controller)
        return active_members.intersection(pilots)

    def capture(self, setup, db, room, entry, actor, *, response, connection):
        """Save the original recipients in the same transaction as the transmission."""
        policy = self.view(setup.store.campaign_id)
        recipients = set()
        if policy["enabled"]:
            with (
                nullcontext(connection)
                if connection is not None
                else setup.store.engine.connect() as c
            ):
                # Consume rolls preceding this transmission before it cancels its author's notice.
                self._observe_rolls(setup, c, db, policy)
                try:
                    recipients = self._audience(setup, c, db, room) - {actor}
                except WorkflowError:
                    pass
        self._file_activity(
            db, room, entry, "dialogue", recipients, policy["revision"], actor if response else None
        )

    @staticmethod
    def _file_activity(db, room, entry, source, recipients, revision, response):
        if response is not None:
            db.execute(
                "DELETE FROM scene_awaiting_reply WHERE room = ? AND recipient = ?",
                (room, str(response)),
            )
        db.executemany(
            """INSERT INTO scene_awaiting_reply (room, recipient, entry, revision, source)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT (room, recipient) DO UPDATE SET entry=excluded.entry,
                 revision=excluded.revision, source=excluded.source
               WHERE scene_awaiting_reply.revision != excluded.revision""",
            ((room, str(uid), entry, revision, source) for uid in recipients),
        )

    @staticmethod
    def record(room, entry, source="dialogue"):
        return f"{room}:{entry}" if source == "dialogue" else f"{room}:roll:{entry}"

    def recipient_status(self, setup, viewer, joined):
        """Read this member's current alerts without filing, claiming or resetting one."""
        if not joined:
            return {}
        campaign, who = str(setup.store.campaign_id), str(viewer.user_id)
        with closing(sqlite3.connect(self.path)) as notices:
            policy = self._settings(notices, campaign)
            if not policy["enabled"]:
                return {}
            with closing(sqlite3.connect(setup.records.path)) as records:
                pending = records.execute(
                    """SELECT room, entry, source FROM scene_awaiting_reply
                       WHERE recipient=? AND revision=? AND room IN (SELECT value FROM json_each(?))
                       AND NOT EXISTS (SELECT 1 FROM scene_archives a
                                       WHERE a.room=scene_awaiting_reply.room)""",
                    (who, policy["revision"], json.dumps(joined)),
                ).fetchall()
            keys = {self.record(room, entry, source): room for room, entry, source in pending}
            if not keys:
                return {}
            statuses = {}
            now = self.notices.clock()
            for key, kind, first, due, finished, outcome in notices.execute(
                """SELECT record, kind, first_attempt, next_attempt, finished, outcome
                   FROM notices WHERE campaign=? AND recipient=? AND kind IN (?, ?)
                   AND record IN (SELECT value FROM json_each(?))""",
                (campaign, who, SCENE_ACTIVITY, SCENE_REMINDER, json.dumps(list(keys))),
            ):
                label = "alert" if kind == SCENE_ACTIVITY else "reminder"
                statuses.setdefault(keys[key], {})[label] = delivery_state(
                    now, first, due, finished, outcome
                )
            return statuses

    def scan(self, campaign, path):
        policy = self.view(campaign)
        if not policy["enabled"] or not path.is_file():
            return
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as records:
            columns = {row[1] for row in records.execute("PRAGMA table_info(scene_awaiting_reply)")}
            if not columns:
                return  # The campaign has not opened on this build yet.
            source = "source" if "source" in columns else "'dialogue'"
            awaiting = records.execute(
                f"SELECT room, recipient, entry, {source} FROM scene_awaiting_reply "
                "WHERE revision = ?",
                (policy["revision"],),
            ).fetchall()
        if not awaiting:
            return
        with closing(sqlite3.connect(self.path)) as db, db:
            now = self.notices.clock()
            for room, recipient, entry, source in awaiting:
                record = self.record(room, entry, source)
                initial = db.execute(
                    """SELECT outcome, next_attempt FROM notices
                       WHERE (campaign, kind, record, recipient) = (?, ?, ?, ?)""",
                    (campaign, SCENE_ACTIVITY, record, recipient),
                ).fetchone()
                if initial is None:
                    self.notices.file_in_transaction(
                        db, campaign, SCENE_ACTIVITY, record, (recipient,)
                    )
                elif (
                    initial[0] == "sent"
                    and initial[1] <= now - REMINDER_DELAY
                    and not db.execute(
                        """SELECT 1 FROM notices
                           WHERE (campaign, kind, record, recipient) = (?, ?, ?, ?)""",
                        (campaign, SCENE_REMINDER, record, recipient),
                    ).fetchone()
                ):
                    self.notices.file_in_transaction(
                        db, campaign, SCENE_REMINDER, record, (recipient,)
                    )

    def pending(self, setup, item):
        campaign, _, record, recipient = item
        room, _, source = record.partition(":")
        entry = source.removeprefix("roll:")
        is_roll = entry != source
        if not entry.isascii() or not entry.isdecimal() or len(entry) > 19:
            return False
        entry = int(entry)
        self.observe_rolls(setup)
        with setup.store.engine.connect() as c, closing(sqlite3.connect(setup.records.path)) as db:
            uid = int(recipient)
            if is_roll:
                roll = next(iter(committed_rolls(c, campaign, entry - 1, entry)), None)
                if roll is None or not self._roll_audience(setup, c, db, room, roll, recipient=uid):
                    return False
            else:
                try:
                    if uid not in self._audience(setup, c, db, room):
                        return False
                except WorkflowError:
                    return False
            policy = self.view(campaign)
            if not policy["enabled"]:
                return False
            # Check for a reply after the native context reads, as close to send as possible.
            return (
                db.execute(
                    """SELECT 1 FROM scene_awaiting_reply s
                       WHERE (s.room, s.recipient, s.entry, s.revision, s.source) = (?, ?, ?, ?, ?)
                       AND (s.source = 'roll' OR EXISTS (
                         SELECT 1 FROM dialogue d WHERE d.rowid = s.entry AND d.room = s.room
                       ))""",
                    (room, recipient, entry, policy["revision"], "roll" if is_roll else "dialogue"),
                ).fetchone()
                is not None
            )
