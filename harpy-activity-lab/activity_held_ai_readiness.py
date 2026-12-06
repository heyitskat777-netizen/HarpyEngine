"""Private, opt-in readiness for an already sealed same-build operator hold.

The host controller owns the gate directory/ACL, verified backup and process
dispatch. This protocol neither issues a launch grant nor releases admission.
Only the final verifier for the optional credential transaction consumes it.
"""

import os
import re
import sqlite3
import stat
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

import sqlalchemy as sa
from activity_maintenance import MAX_HEARTBEAT_AGE, SHA, Gate, MaintenanceError
from campaign_registry import SNOWFLAKE, CampaignRegistry

from girlframe.database import tables
from girlframe.discord_adapter.config import BotPolicy
from girlframe.services.director_observation import DirectorObservationService
from girlframe.services.onboarding import OnboardingStore, WorkflowError

_HEX = re.compile(r"[0-9a-f]{32}", re.ASCII)
_DIGEST = re.compile(r"[0-9a-f]{64}", re.ASCII)
_MAX_AGE = 300
_DENIED = "Held AI configuration could not be verified."

# Stored in the existing host-private gate, not in a campaign DB or on HTTP.
_SCHEMA = """CREATE TABLE IF NOT EXISTS operator_ai_readiness (
    token TEXT PRIMARY KEY, nonce TEXT NOT NULL, sha TEXT NOT NULL, seal TEXT NOT NULL,
    application TEXT NOT NULL, campaign TEXT NOT NULL, want_configured INTEGER NOT NULL,
    stopped_epoch TEXT NOT NULL, stopped_pid INTEGER NOT NULL, armed REAL NOT NULL,
    epoch TEXT, pid INTEGER, sampled REAL,
    configured INTEGER, scope_matches INTEGER, assistance_off INTEGER
)"""


@dataclass(frozen=True)
class HeldAIRequest:
    token: str
    nonce: str
    sha: str
    seal: str
    application: str
    campaign: str
    configured: bool


def _need(ok):
    if not ok:
        raise MaintenanceError(_DENIED)


def _matches(value, pattern):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _uuid(value):
    try:
        return str(UUID(value))
    except (TypeError, ValueError, AttributeError):
        raise MaintenanceError(_DENIED) from None


def _exists(db, name):
    return (
        db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name=?", (name,)).fetchone()
        is not None
    )


def _row(db, token):
    if not _exists(db, "operator_ai_readiness"):
        return None
    return db.execute("SELECT * FROM operator_ai_readiness WHERE token=?", (token,)).fetchone()


def _request(row):
    _need(type(row["want_configured"]) is int and row["want_configured"] in (0, 1))
    return HeldAIRequest(
        row["token"],
        row["nonce"],
        row["sha"],
        row["seal"],
        row["application"],
        row["campaign"],
        bool(row["want_configured"]),
    )


def _held(db, request):
    _need(
        _matches(request.token, _HEX)
        and _matches(request.nonce, _HEX)
        and _matches(request.sha, SHA)
        and _matches(request.seal, _DIGEST)
        and _matches(request.application, SNOWFLAKE)
        and _uuid(request.campaign) == request.campaign
        and type(request.configured) is bool
        and _exists(db, "operator_cutover")
    )
    op = db.execute(
        "SELECT previous, target, phase, backup_digest FROM operator_cutover WHERE token=?",
        (request.token,),
    ).fetchone()
    host = db.execute("SELECT * FROM host WHERE id=1").fetchone()
    _need(
        op is not None
        and tuple(op) == (request.sha, request.sha, "sealed", request.seal)
        and host is not None
        and (host["reservation"], host["sha"]) == (request.token, request.sha)
        and not db.execute("SELECT 1 FROM inflight LIMIT 1").fetchone()
    )
    return host


def arm(
    gate: Gate,
    *,
    token: str,
    sha: str,
    seal: str,
    application: str,
    campaign: str,
    configured: bool,
    replaces: HeldAIRequest | None = None,
) -> HeldAIRequest:
    """Called with the shared ownership lock after the verified stop and before launch.

    A rollback must re-arm with the exact prior request after restoring its protected
    slot and stopping any candidate. The nonce never travels in process arguments.
    """
    request = HeldAIRequest(token, uuid4().hex, sha, seal, application, campaign, configured)
    _local(gate.path)
    with gate.transaction() as db:
        host = _held(db, request)
        _need(
            host["ready"] is None
            and _matches(host["epoch"], _HEX)
            and type(host["pid"]) is int
            and host["pid"] > 0
        )
        row = _row(db, token)
        if replaces is None:
            _need(row is None)
        else:
            _need(
                row is not None
                and _request(row) == replaces
                and (token, sha, seal, application, campaign)
                == (
                    replaces.token,
                    replaces.sha,
                    replaces.seal,
                    replaces.application,
                    replaces.campaign,
                )
            )
            db.execute("DELETE FROM operator_ai_readiness WHERE token=?", (token,))
        db.execute(_SCHEMA)
        db.execute(
            "INSERT INTO operator_ai_readiness "
            "(token, nonce, sha, seal, application, campaign, want_configured, "
            "stopped_epoch, stopped_pid, armed) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                token,
                request.nonce,
                sha,
                seal,
                application,
                campaign,
                int(configured),
                host["epoch"],
                host["pid"],
                gate.clock(),
            ),
        )
    return request


def _within(now, stamp, age):
    return type(stamp) in (int, float) and 0 <= now - stamp <= age


def _running(db, request, epoch, pid, now):
    host = _held(db, request)
    row = _row(db, request.token)
    _need(
        row is not None
        and _request(row) == request
        and _matches(epoch, _HEX)
        and type(pid) is int
        and pid > 0
        and (host["epoch"], host["pid"]) == (epoch, pid)
        and epoch != row["stopped_epoch"]
        and pid != row["stopped_pid"]
        and _within(now, host["ready"], MAX_HEARTBEAT_AGE)
        and _within(now, row["armed"], _MAX_AGE)
    )
    return row


def verify_held_ai_readiness(db, request: HeldAIRequest, *, epoch: str, pid: int, now: float):
    """Optional final verifier, in the operator's existing guarded gate transaction.

    The caller must retain the ownership lock, match the OS-observed held process
    and use its canonical hold/backup checks too. Rechecking this unchanged held
    generation is safe during recovery; reopening or rotating the nonce ends it.
    This function can never release maintenance or call a provider.
    """
    row = _running(db, request, epoch, pid, now)
    _need(
        (row["epoch"], row["pid"]) == (epoch, pid)
        and _within(now, row["sampled"], _MAX_AGE)
        and row["sampled"] >= row["armed"]
        and all(type(row[key]) is int for key in ("configured", "scope_matches", "assistance_off"))
        and (row["configured"], row["scope_matches"], row["assistance_off"])
        == (int(request.configured), 1, 1)
    )


def _local(path):
    # Permit neither redirected campaign storage nor paths outside the native binding.
    _need(path.is_absolute() and path.resolve(strict=True) == path)
    for item in (path, *path.parents):
        s = item.lstat()
        _need(
            not stat.S_ISLNK(s.st_mode)
            and not getattr(s, "st_file_attributes", 0)
            & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        )
    _need(path.is_file() and path.stat().st_nlink == 1)
    return path


def _canonical_off(runtime: Path, catalog: CampaignRegistry, request: HeldAIRequest, guild):
    _need(catalog.path == _local(runtime / "activity-campaigns.sqlite3"))
    rows = [
        b for b in catalog.bindings(request.application, guild) if _uuid(b.id) == request.campaign
    ]
    _need(len(rows) == 1 and rows[0].application_id == request.application)
    binding = rows[0]
    campaign = UUID(request.campaign)
    sandbox = runtime / "playtest-campaigns" / f"activity-{campaign.hex}"
    policy = BotPolicy.model_validate_json(_local(sandbox / "synthetic-policy.json").read_bytes())
    _need(
        (policy.sandbox, policy.campaign_id, str(policy.application_id), str(policy.guild_id))
        == (sandbox, campaign, request.application, binding.guild_id)
    )
    database = _local(sandbox / "missions.sqlite3")

    def connect():
        db = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=3)
        db.execute("PRAGMA query_only=ON")
        return db

    engine = sa.create_engine("sqlite://", creator=connect)
    try:
        store = OnboardingStore(engine, policy, managed_activity=True)
        observer = DirectorObservationService(store)
        with engine.connect() as conn:
            registered = conn.execute(
                sa.select(tables.campaigns.c.guild_id).where(
                    tables.campaigns.c.id == request.campaign
                )
            ).scalar_one_or_none()
            _need(registered is not None and str(registered) == binding.guild_id)
            state = observer._activity_policy(conn, reviewed=True)
    finally:
        engine.dispose()
    return (
        state.get("enabled") is False
        and type(state.get("revision")) is int
        and state["revision"] >= 0
    )


def report_startup(
    gate: Gate,
    *,
    token: str,
    epoch: str,
    runtime: Path,
    catalog: CampaignRegistry,
    application: str,
    guild: str | None,
    ai_host,
    provider_parsed: bool,
):
    """Run once from the app's first held heartbeat using its actual in-memory host."""
    pid = os.getpid()
    try:
        uri = _local(gate.path).as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=3)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            row = _row(db, token)
            if row is None:
                return  # Ordinary startup/cutover. No schema or receipt is created.
            request = _request(row)
            row = _running(db, request, epoch, pid, gate.clock())
            _need(row["sampled"] is None and application == request.application)
        _need(provider_parsed is True)
        configured = ai_host.for_campaign(request.campaign) is not None
        scope_matches = set(ai_host.campaigns) == ({request.campaign} if configured else set())
        assistance_off = _canonical_off(runtime, catalog, request, guild)
        with gate.transaction() as db:
            sampled = gate.clock()
            row = _running(db, request, epoch, pid, sampled)
            _need(row["sampled"] is None)
            db.execute(
                "UPDATE operator_ai_readiness SET epoch=?, pid=?, sampled=?, configured=?, "
                "scope_matches=?, assistance_off=? WHERE token=? AND nonce=?",
                (
                    epoch,
                    pid,
                    sampled,
                    int(configured),
                    int(scope_matches),
                    int(assistance_off),
                    token,
                    request.nonce,
                ),
            )
    except (
        MaintenanceError,
        OSError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        OverflowError,
        RuntimeError,
        WorkflowError,
        sqlite3.Error,
        sa.exc.SQLAlchemyError,
    ):
        # No exception details, candidate inputs, or credentials are emitted. A
        # missing/invalid receipt must fail verification, not open admission.
        return
