"""File one scene DM and one unanswered reminder through the Activity outbox."""

import sqlite3
from contextlib import closing, nullcontext
from functools import partial

import sqlalchemy as sa
from activity_records import RELAY
from campaign_inbox import SCENE_ACTIVITY, SCENE_REMINDER
from handler_control import HandlerControl

from girlframe.database import tables
from girlframe.engine.ai_pilot_intake import is_ai_pilot_id
from girlframe.services.campaign_difficulty import opening
from girlframe.services.m2_state import load_state
from girlframe.services.onboarding import WorkflowError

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
        setup.records.on_scene_dialogue = partial(self.capture, setup)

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
        if response:
            db.execute(
                "DELETE FROM scene_awaiting_reply WHERE room = ? AND recipient = ?",
                (room, str(actor)),
            )
        policy = self.view(setup.store.campaign_id)
        if not policy["enabled"]:
            return
        try:
            with (
                nullcontext(connection)
                if connection is not None
                else setup.store.engine.connect() as c
            ):
                recipients = self._audience(setup, c, db, room) - {actor}
        except WorkflowError:
            return
        db.executemany(
            """INSERT INTO scene_awaiting_reply VALUES (?, ?, ?, ?)
               ON CONFLICT (room, recipient) DO UPDATE SET entry=excluded.entry,
                 revision=excluded.revision
               WHERE scene_awaiting_reply.revision != excluded.revision""",
            ((room, str(uid), entry, policy["revision"]) for uid in recipients),
        )

    @staticmethod
    def record(room, entry):
        return f"{room}:{entry}"

    def scan(self, campaign, path):
        policy = self.view(campaign)
        if not policy["enabled"] or not path.is_file():
            return
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as records:
            if not records.execute(
                "SELECT 1 FROM sqlite_master WHERE name = 'scene_awaiting_reply'"
            ).fetchone():
                return  # The campaign has not opened on this build yet.
            awaiting = records.execute(
                "SELECT room, recipient, entry FROM scene_awaiting_reply WHERE revision = ?",
                (policy["revision"],),
            ).fetchall()
        if not awaiting:
            return
        with closing(sqlite3.connect(self.path)) as db, db:
            now = self.notices.clock()
            for room, recipient, entry in awaiting:
                record = self.record(room, entry)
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
        room, _, entry = record.partition(":")
        with setup.store.engine.connect() as c, closing(sqlite3.connect(setup.records.path)) as db:
            try:
                if int(recipient) not in self._audience(setup, c, db, room):
                    return False
            except WorkflowError:
                return False
            policy = self.view(campaign)
            if not policy["enabled"]:
                return False
            # Check for a reply after the native context reads, as close to send as possible.
            return (
                db.execute(
                    """SELECT 1 FROM scene_awaiting_reply s JOIN dialogue d
                   ON d.rowid = s.entry AND d.room = s.room
                   WHERE (s.room, s.recipient, s.entry, s.revision) = (?, ?, ?, ?)""",
                    (room, recipient, entry, policy["revision"]),
                ).fetchone()
                is not None
            )
