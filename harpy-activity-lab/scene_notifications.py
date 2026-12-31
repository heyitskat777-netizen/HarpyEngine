"""Daily, recipient-scoped activity and decision reminders."""

import json
import sqlite3
from contextlib import closing, nullcontext
from datetime import datetime
from functools import partial
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import sqlalchemy as sa
from activity_records import RELAY
from activity_scene_receipts import committed_rolls
from campaign_inbox import DAILY_DIGEST, DELIVERY_WINDOW, delivery_state, pending_interactions
from handler_control import HandlerControl
from scene_plays import play_filing_operator

from girlframe.database import tables
from girlframe.engine.ai_pilot_intake import is_ai_pilot_id
from girlframe.services.campaign_difficulty import opening
from girlframe.services.m2_state import load_state
from girlframe.services.onboarding import WorkflowError
from girlframe.services.read_only_bot import GuildViewer

DEFAULT_ZONE = "America/Chicago"
DIGEST_WINDOW = 15 * 60
DAILY_DECISIONS = frozenset(
    (
        "battlefield",
        "bond",
        "enrollment",
        "handler_relationship",
        "live_bond",
        "mission",
        "mission_review",
        "off_duty",
        "play",
        "play_work",
    )
)


def digest_slot(now, zone):
    local = datetime.fromtimestamp(now, ZoneInfo(zone))
    start = local.replace(hour=18, minute=0, second=0, microsecond=0).timestamp()
    if start <= now < start + DIGEST_WINDOW:
        return local.date().isoformat(), int(start)


class SceneNotifications:
    def __init__(self, notices, *, relay_channel):
        self.notices, self.path = notices, notices.path
        self.relay_channel = relay_channel
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS scene_update_settings (
                    campaign TEXT PRIMARY KEY, revision INTEGER NOT NULL, enabled INTEGER NOT NULL,
                    minimum INTEGER NOT NULL, send_time TEXT NOT NULL, baseline INTEGER NOT NULL,
                    first_day TEXT NOT NULL, last_day TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS daily_digest_settings (
                    campaign TEXT PRIMARY KEY, timezone TEXT NOT NULL, baseline REAL NOT NULL
                );
            """)

    def _settings(self, db, campaign):
        row = db.execute(
            """SELECT coalesce(s.revision, 0), coalesce(s.enabled, 1), d.timezone, d.baseline
               FROM daily_digest_settings d LEFT JOIN scene_update_settings s USING (campaign)
               WHERE d.campaign=?""",
            (campaign,),
        ).fetchone()
        if row is None:
            db.execute(
                "INSERT OR IGNORE INTO daily_digest_settings VALUES (?, ?, ?)",
                (campaign, DEFAULT_ZONE, self.notices.clock()),
            )
            return self._settings(db, campaign)
        return dict(revision=row[0], enabled=bool(row[1]), timezone=row[2], baseline=row[3])

    def policy(self, campaign):
        with closing(sqlite3.connect(self.path)) as db, db:
            return self._settings(db, campaign)

    @staticmethod
    def public(policy):
        return {key: policy[key] for key in ("revision", "enabled", "timezone")}

    def view(self, campaign):
        return self.public(self.policy(campaign))

    def save(self, campaign, data):
        if data.keys() not in ({"revision", "enabled"}, {"revision", "enabled", "timezone"}):
            raise ValueError("Use the current scene notification setting.")
        revision, enabled = data["revision"], data["enabled"]
        if type(revision) is not int or revision < 0 or type(enabled) is not bool:
            raise ValueError("Use the current scene notification setting.")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            current = self._settings(db, campaign)
            zone = data.get("timezone", current["timezone"])
            if not isinstance(zone, str) or len(zone) > 80:
                raise ValueError("Use an IANA time zone such as America/Chicago.")
            try:
                ZoneInfo(zone)
            except (ValueError, ZoneInfoNotFoundError) as error:
                raise ValueError("Use an IANA time zone such as America/Chicago.") from error
            if (current["enabled"], current["timezone"]) == (enabled, zone) and (
                current["revision"] in (revision, revision + 1)
            ):
                return self.public(current)
            if current["revision"] != revision:
                raise WorkflowError("Scene notification settings changed. Reopen the current form.")
            db.execute(
                """INSERT INTO scene_update_settings VALUES (?, ?, ?, 1, '18:00', 0, '', '')
                   ON CONFLICT (campaign) DO UPDATE SET revision=excluded.revision,
                   enabled=excluded.enabled""",
                (campaign, revision + 1, enabled),
            )
            baseline = (
                self.notices.clock() if current["enabled"] != enabled else current["baseline"]
            )
            db.execute(
                "UPDATE daily_digest_settings SET timezone=?, baseline=? WHERE campaign=?",
                (zone, baseline, campaign),
            )
            return dict(revision=revision + 1, enabled=enabled, timezone=zone)

    def attach(self, setup):
        with closing(sqlite3.connect(setup.records.path)) as db, db:
            self._prepare_records(db)
        self.observe_rolls(setup)
        setup.records.on_scene_dialogue = partial(self.capture, setup)

    @staticmethod
    def _prepare_records(db):
        db.execute("""CREATE TABLE IF NOT EXISTS daily_scene_activity (
            room TEXT NOT NULL, recipient TEXT NOT NULL, entry INTEGER NOT NULL,
            source TEXT NOT NULL, observed REAL NOT NULL,
            PRIMARY KEY (room, recipient, entry, source)
        )""")
        db.execute("""CREATE INDEX IF NOT EXISTS daily_scene_activity_recipient
                      ON daily_scene_activity (recipient, observed)""")

    def observe_rolls(self, setup):
        policy = self.policy(setup.store.campaign_id)
        with (
            setup.store.engine.connect() as c,
            closing(sqlite3.connect(setup.records.path)) as db,
            db,
        ):
            db.execute("BEGIN IMMEDIATE")
            self._prepare_records(db)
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
                room = (
                    RELAY["id"]
                    if channel == self.relay_channel
                    and not setup.relay_reserved_for_introduction(c)
                    else None
                )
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
                author = operator if operator is not None else int(roll["rolled_by"])
                if self._human_author(setup, c, author):
                    self._file_activity(
                        db,
                        room,
                        roll["seq"],
                        "roll",
                        allowed - {actor, author},
                        observed=datetime.fromisoformat(roll["created"]).timestamp(),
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

    @staticmethod
    def _human_author(setup, c, actor):
        store = setup.store
        if actor == store.policy.application_id or is_ai_pilot_id(actor):
            return False
        state = load_state(c, store.campaign_id)
        handler = state.handler
        if handler == store.policy.application_id:
            handler = HandlerControl(store).current(c)[1]
        if str(actor) not in state.sheets and actor != handler:
            return False
        return bool(
            c.scalar(
                sa.select(tables.members.c.active).where(
                    tables.members.c.campaign_id == store.campaign_id,
                    tables.members.c.user_id == str(actor),
                )
            )
        )

    def capture(self, setup, db, room, entry, actor, *, response, connection):
        """Record only pointers and the original eligible human audience."""
        policy = self.policy(setup.store.campaign_id)
        if not policy["enabled"]:
            return
        with (
            nullcontext(connection) if connection is not None else setup.store.engine.connect() as c
        ):
            if not self._human_author(setup, c, actor):
                return
            try:
                recipients = self._audience(setup, c, db, room) - {actor}
            except WorkflowError:
                return
            self._file_activity(db, room, entry, "dialogue", recipients)

    def _file_activity(self, db, room, entry, source, recipients, *, observed=None):
        stamp = self.notices.clock() if observed is None else observed
        db.executemany(
            "INSERT OR IGNORE INTO daily_scene_activity VALUES (?, ?, ?, ?, ?)",
            ((room, str(uid), entry, source, stamp) for uid in recipients),
        )

    def recipient_status(self, campaign, viewer):
        if not self.view(campaign)["enabled"]:
            return None
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute(
                """SELECT first_attempt, next_attempt, finished, outcome, created FROM notices
                   WHERE campaign=? AND recipient=? AND kind=? ORDER BY created DESC LIMIT 1""",
                (campaign, str(viewer.user_id), DAILY_DIGEST),
            ).fetchone()
        if row is None:
            return None
        first, due, finished, outcome, created = row
        now = self.notices.clock()
        if not finished and first is None and created < now - DELIVERY_WINDOW:
            return "unconfirmed"
        return delivery_state(now, first, due, finished, outcome)

    def scan(self, setup, missions, arena, policy, slot):
        campaign = str(setup.store.campaign_id)
        with setup.store.engine.connect() as c:
            users = c.scalars(
                sa.select(tables.members.c.user_id).where(
                    tables.members.c.campaign_id == campaign,
                    tables.members.c.active.is_(True),
                )
            ).all()
        for user in users:
            if self.eligible(setup, missions, arena, str(user), policy, slot):
                self.notices.file(campaign, DAILY_DIGEST, self.record(slot), (user,))

    @staticmethod
    def record(slot):
        day, start = slot
        return f"{day}:{start}"

    def pending(self, setup, missions, arena, item):
        _, _, record, recipient = item
        policy = self.policy(setup.store.campaign_id)
        slot = digest_slot(self.notices.clock(), policy["timezone"])
        return (
            policy["enabled"]
            and slot is not None
            and self.record(slot) == record
            and self.eligible(setup, missions, arena, recipient, policy, slot)
        )

    def eligible(self, setup, missions, arena, recipient, policy, slot):
        uid = int(recipient)
        if is_ai_pilot_id(uid) or uid == setup.store.policy.application_id:
            return False
        campaign = str(setup.store.campaign_id)
        record = self.record(slot)
        checkpoint = self.notices.digest_checkpoint(recipient, record)
        if checkpoint is None:
            return False
        _, cutoff = slot
        zone = ZoneInfo(policy["timezone"])
        local = datetime.fromtimestamp(cutoff, zone)
        day_start = local.replace(hour=0).timestamp()
        immediate = self.notices.recent_actions(campaign, recipient, day_start)
        play_actions = {key.rpartition(":")[0] for kind, key in immediate if kind == "play"}
        since = max(policy["baseline"], checkpoint)
        viewer = GuildViewer(uid, setup.store.policy.guild_id, True, False)
        with setup.store.engine.connect() as c, closing(sqlite3.connect(setup.records.path)) as db:
            try:
                setup.game.authorize(c, viewer, game=False)
                setup.game.unpaused(c)
            except WorkflowError:
                return False
            entries = db.execute(
                """SELECT room,entry,source FROM daily_scene_activity
                   WHERE recipient=? AND observed>=? AND observed<? ORDER BY observed DESC""",
                (recipient, since, cutoff),
            )
            for room, entry, source in entries:
                if source == "roll":
                    roll = next(iter(committed_rolls(c, campaign, entry - 1, entry)), None)
                    if (
                        roll
                        and roll["id"] not in play_actions
                        and self._roll_audience(setup, c, db, room, roll, recipient=uid)
                    ):
                        return True
                elif db.execute(
                    "SELECT 1 FROM dialogue WHERE rowid=? AND room=?", (entry, room)
                ).fetchone():
                    try:
                        if uid in self._audience(setup, c, db, room):
                            return True
                    except WorkflowError:
                        continue
        # The first local day is a baseline for already existing assignments.
        if datetime.fromtimestamp(policy["baseline"], zone).date() == local.date():
            return False
        items = pending_interactions(setup, missions, arena, viewer)
        return any(kind in DAILY_DECISIONS for kind, _ in items - immediate)
