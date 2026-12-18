"""A durable, process-bound receipt for accepted authenticated gameplay posts."""

import json
import sqlite3
from contextlib import closing, contextmanager, nullcontext
from hashlib import sha256
from math import isfinite
from time import monotonic
from uuid import uuid4

from activity_maintenance import MaintenanceError, WaitingForActivity

WINDOW = 120
POLICY = "accepted-human-player-post-v1"
BOUNDARY = -2
SCHEMA = {
    "player_post_clock": """CREATE TABLE player_post_clock (
        id INTEGER PRIMARY KEY CHECK(id=1), sha TEXT NOT NULL, epoch TEXT NOT NULL,
        pid INTEGER NOT NULL, revision INTEGER NOT NULL, last REAL NOT NULL
    )""",
    "player_post_pending": """CREATE TABLE player_post_pending (
        attempt TEXT PRIMARY KEY, receipt TEXT NOT NULL
    )""",
    "player_post_accepted": """CREATE TABLE player_post_accepted (
        receipt TEXT PRIMARY KEY
    )""",
    "player_post_hold": """CREATE TABLE player_post_hold (
        token TEXT PRIMARY KEY, revision INTEGER NOT NULL
    )""",
}


def schema(db, *, create=False):
    found = dict(
        db.execute(
            "SELECT name,sql FROM sqlite_master WHERE name IN (?,?,?,?)",
            tuple(SCHEMA),
        )
    )
    if not found and create:
        for ddl in SCHEMA.values():
            db.execute(ddl)
        return True
    return found == SCHEMA


def uptime(gate):
    return getattr(gate, "post_clock", monotonic)()


def arm(gate, epoch):
    """Called only by the supported served Activity before listening for traffic."""
    with gate.transaction() as db:
        state = gate._status(db)
        if state["epoch"] != epoch or not schema(db, create=True):
            raise MaintenanceError("Player-post tracking could not be established.")
        previous = db.execute("SELECT revision FROM player_post_clock WHERE id=1").fetchone()
        now = uptime(gate)
        if not isfinite(now) or now < 0:
            raise MaintenanceError("The elapsed-time clock is unavailable.")
        # A new process (including after reboot) starts with a fresh full window.
        # Pending outcomes and replay receipts are deliberately durable.
        db.execute(
            "INSERT OR REPLACE INTO player_post_clock VALUES (1,?,?,?,?,?)",
            (state["sha"], epoch, state["pid"], previous[0] + 1 if previous else 0, now),
        )


def snapshot(gate, db, state, *, inspect_writers=True):
    if not schema(db):
        return "player-post-evidence-unverified", None
    row = db.execute(
        "SELECT sha,epoch,pid,revision,last FROM player_post_clock WHERE id=1"
    ).fetchone()
    now = uptime(gate)
    generation = state["sha"], state["epoch"], state["pid"]
    if (
        not state["fresh"]
        or row is None
        or tuple(row[:3]) != generation
        or type(row["revision"]) is not int
        or row["revision"] < 0
        or not isfinite(now)
        or type(row["last"]) not in (int, float)
        or not isfinite(row["last"])
        or not 0 <= row["last"] <= now
    ):
        return "player-post-evidence-unverified", None
    if db.execute("SELECT 1 FROM player_post_pending LIMIT 1").fetchone():
        return "player-post-outcome-unverified", None
    if inspect_writers and state["inflight"]:
        return "work-in-flight", None
    if now - row["last"] < WINDOW:
        return "recent-player-post", None
    return None, (*generation, row["revision"])


def _finish(gate, attempt, receipt, accepted):
    with gate.transaction() as db:
        if accepted:
            now = uptime(gate)
            if (
                not isfinite(now)
                or db.execute("SELECT 1 FROM player_post_clock WHERE last>?", (now,)).fetchone()
            ):
                raise MaintenanceError("The elapsed-time clock changed.")
            if db.execute(
                "INSERT OR IGNORE INTO player_post_accepted VALUES (?)", (receipt,)
            ).rowcount:
                db.execute(
                    "UPDATE player_post_clock SET last=?, revision=revision+1 WHERE id=1", (now,)
                )
        db.execute("DELETE FROM player_post_pending WHERE attempt=?", (attempt,))


@contextmanager
def posting(gate, campaign, actor, channel, key, rejected, *, committed=None):
    """Retain an intent across the separate native and guard database commits."""
    receipt = sha256(json.dumps([str(campaign), str(actor), channel, key]).encode()).hexdigest()
    attempt = uuid4().hex
    replay = committed is not None and committed()
    with gate.transaction() as db:
        gate._open(db)
        state = gate._status(db)
        if (
            not schema(db)
            or not state["inflight"]
            or not db.execute(
                """SELECT 1 FROM player_post_clock
                WHERE id=1 AND sha=? AND epoch=? AND pid=?""",
                (state["sha"], state["epoch"], state["pid"]),
            ).fetchone()
        ):
            raise MaintenanceError("The player-post write fence is unavailable.")
        db.execute("INSERT INTO player_post_pending VALUES (?,?)", (attempt, receipt))
    try:
        yield
    except rejected:
        # Even a nominal validation error can follow a commit. Re-read the
        # native receipt before deciding whether this was an accepted post.
        accepted = not replay and committed is not None and committed()
        _finish(gate, attempt, receipt, accepted)
        raise
    else:
        if committed is not None and not committed():
            raise MaintenanceError("The native player-post receipt is unavailable.")
        _finish(gate, attempt, receipt, not replay)


def native_post_committed(setup, channel, key, actor, *, choice_id=None):
    """Check the native receipt without opening or returning any post text."""
    import sqlalchemy as sa

    from girlframe.database import tables

    record_checks = {
        "room-post": "SELECT 1 FROM dialogue WHERE request_key=?",
        "communication": "SELECT 1 FROM private_messages WHERE request_key=?",
        "share-intel": "SELECT 1 FROM scene_intel WHERE request_key=?",
    }
    if statement := record_checks.get(channel):
        with closing(sqlite3.connect(setup.records.path.as_uri() + "?mode=ro", uri=True)) as db:
            return db.execute(statement, (key,)).fetchone() is not None
    event_kinds = {
        "intro-post": "session_zero.introductory_post",
        "neural-message": "m3.janus_mind_message",
        "neural-choice": "m3.choice_resolved",
    }
    if kind := event_kinds.get(channel):
        events = tables.events.c
        query = sa.select(events.id).where(
            events.campaign_id == setup.store.campaign_id,
            events.command_key == key,
            events.actor_id == str(actor),
            events.kind == kind,
        )
        if choice_id is not None:
            query = query.where(
                sa.func.json_extract(events.payload_json, "$.choice_id") == choice_id
            )
    else:
        commands = tables.commands.c
        query = sa.select(commands.interaction_key).where(
            commands.campaign_id == setup.store.campaign_id,
            commands.interaction_key == key,
            sa.func.json_extract(commands.outcome_json, "$.source_id").is_not(None),
        )
    with setup.store.engine.connect() as connection:
        return connection.scalar(query.limit(1)) is not None


def human_post(gate, setup, viewer, *, handler_mode, channel, key, rejected, committed=None):
    if gate is None or handler_mode or viewer.ai_pilot:
        return nullcontext()
    return posting(
        gate, setup.store.campaign_id, viewer.user_id, channel, key, rejected, committed=committed
    )


def check_hold(gate, db, state, hold):
    reason, revision = snapshot(gate, db, state)
    saved = db.execute(
        "SELECT revision FROM player_post_hold WHERE token=?", (hold.key,)
    ).fetchone()
    if reason or saved is None or revision != (hold.sha, hold.epoch, hold.pid, saved[0]):
        raise WaitingForActivity(reason or "player-post-fence-changed")
