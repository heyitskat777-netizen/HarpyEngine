"""Durable per-campaign schedule and daily delivery through the existing DM outbox."""

import json
import re
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa
from campaign_inbox import SCENE_UPDATE, SceneUpdateReady

from girlframe.database import tables
from girlframe.engine.ai_pilot_intake import is_ai_pilot_id
from girlframe.services.campaign_difficulty import opening
from girlframe.services.m2_state import load_state
from girlframe.services.onboarding import WorkflowError
from girlframe.services.read_only_bot import GuildViewer

SEND_TIME = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")
DEFAULT = {"revision": 0, "enabled": False, "minimum": 1, "send_time": "00:00"}


class DailySceneUpdates:
    def __init__(self, notices):
        self.notices = notices
        self.path = notices.path
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS scene_update_settings (
                campaign TEXT PRIMARY KEY, revision INTEGER NOT NULL, enabled INTEGER NOT NULL,
                minimum INTEGER NOT NULL, send_time TEXT NOT NULL, baseline INTEGER NOT NULL,
                first_day TEXT NOT NULL, last_day TEXT NOT NULL
            )""")

    @staticmethod
    def _settings(db, campaign):
        db.row_factory = sqlite3.Row
        row = db.execute(
            "SELECT * FROM scene_update_settings WHERE campaign = ?", (campaign,)
        ).fetchone()
        if row is None:
            return DEFAULT | {"baseline": 0, "first_day": "", "last_day": ""}
        return dict(row) | {"enabled": bool(row["enabled"])}

    def settings(self, campaign):
        with closing(sqlite3.connect(self.path)) as db:
            return self._settings(db, campaign)

    def view(self, campaign):
        settings = self.settings(campaign)
        return {key: settings[key] for key in DEFAULT}

    def save(self, campaign, data, scene_position, *, now=None):
        enabled, minimum, send_time, revision = (
            data[key] for key in ("enabled", "minimum", "send_time", "revision")
        )
        if (
            type(enabled) is not bool
            or type(minimum) is not int
            or not 1 <= minimum <= 2**31 - 1
            or not isinstance(send_time, str)
            or not SEND_TIME.fullmatch(send_time)
            or type(revision) is not int
            or revision < 0
        ):
            raise ValueError("Set a minimum of one message and a valid UTC send time.")
        if now is None:
            now = datetime.now(UTC)
        desired = {"enabled": enabled, "minimum": minimum, "send_time": send_time}
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            current = self._settings(db, campaign)
            if current["revision"] in (revision, revision + 1) and all(
                current[key] == value for key, value in desired.items()
            ):
                return desired | {"revision": current["revision"]}
            if current["revision"] != revision:
                raise WorkflowError("Daily scene update settings changed. Reopen the current form.")
            day = now.date()
            if now.strftime("%H:%M") > send_time:
                day += timedelta(days=1)
            db.execute(
                """INSERT INTO scene_update_settings VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT (campaign) DO UPDATE SET revision=excluded.revision,
                   enabled=excluded.enabled, minimum=excluded.minimum,
                   send_time=excluded.send_time, baseline=excluded.baseline,
                   first_day=excluded.first_day""",
                (
                    campaign,
                    revision + 1,
                    enabled,
                    minimum,
                    send_time,
                    current["baseline"] if current["enabled"] else scene_position,
                    day.isoformat(),
                    current["last_day"],
                ),
            )
        return desired | {"revision": revision + 1}

    def due(self, now):
        day = now.date().isoformat()
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            return [
                dict(row)
                for row in db.execute(
                    """SELECT * FROM scene_update_settings
                       WHERE enabled AND first_day <= ? AND last_day < ? AND send_time <= ?
                       ORDER BY send_time, campaign""",
                    (day, day, now.strftime("%H:%M")),
                )
            ]

    def enqueue(self, schedule, day, through, recipients):
        campaign = schedule["campaign"]
        record = json.dumps({"day": day, "revision": schedule["revision"], "through": through})
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute(
                """UPDATE scene_update_settings SET last_day = ?
                   WHERE campaign = ? AND revision = ? AND enabled AND last_day < ?""",
                (day, campaign, schedule["revision"], day),
            ).rowcount:
                self.notices.file_in_transaction(db, campaign, SCENE_UPDATE, record, recipients)

    def delivered(self, campaign):
        with closing(sqlite3.connect(self.path)) as db:
            return dict(
                db.execute(
                    """SELECT recipient, max(json_extract(record, '$.through')) FROM notices
                   WHERE campaign = ? AND kind = ? AND outcome = 'sent' GROUP BY recipient""",
                    (campaign, SCENE_UPDATE),
                )
            )

    @staticmethod
    def pilots(setup, recipient=None):
        store = setup.store
        with store.engine.connect() as c:
            state = load_state(c, store.campaign_id)
            intro = opening(c, store.campaign_id)
            table = tables.members
            query = sa.select(table.c.user_id).where(
                table.c.campaign_id == store.campaign_id,
                table.c.active.is_(True),
                table.c.user_id.in_(state.sheets),
            )
            if recipient is not None:
                query = query.where(table.c.user_id == recipient)
            ids = c.scalars(query).all()
        return [
            GuildViewer(int(uid), store.policy.guild_id, True, False)
            for uid in ids
            if uid != str(store.policy.application_id) and not is_ai_pilot_id(int(uid))
        ], intro.scene if intro else None

    @staticmethod
    def unread(setup, owner, after, through, introduction):
        try:
            relay = setup.relay_member(owner)
        except WorkflowError:
            relay = False
        return setup.records.unread_scene_messages(
            owner,
            after,
            through,
            relay=relay,
            introduction=introduction,
        )

    def scan_campaign(self, setup, schedule, day):
        through = setup.records.dialogue_position()
        campaign = setup.store.campaign_id
        recipients = []
        if through > schedule["baseline"]:
            delivered = self.delivered(campaign)
            pilots, introduction = self.pilots(setup)
            for pilot in pilots:
                after = max(schedule["baseline"], delivered.get(str(pilot.user_id), 0))
                if after < through:
                    messages, _ = self.unread(setup, pilot, after, through, introduction)
                    if messages >= schedule["minimum"]:
                        recipients.append(pilot.user_id)
        self.enqueue(schedule, day, through, recipients)

    def pending(self, setup, item):
        campaign, _, record, recipient = item
        settings = self.settings(campaign)
        filed = json.loads(record)
        if (
            not settings["enabled"]
            or settings["revision"] != filed["revision"]
            or settings["last_day"] != filed["day"]
        ):
            return False
        pilots, introduction = self.pilots(setup, recipient)
        if not pilots:
            return False
        after = max(settings["baseline"], self.delivered(campaign).get(recipient, 0))
        messages, scenes = self.unread(setup, pilots[0], after, filed["through"], introduction)
        return SceneUpdateReady(messages, scenes) if messages >= settings["minimum"] else False
