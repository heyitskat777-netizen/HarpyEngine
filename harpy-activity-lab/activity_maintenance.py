"""Host-local barrier for an Activity process and its updater; no HTTP administration."""

import re
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from time import time
from uuid import uuid4

INSTANCE = re.compile(r"[0-9a-f-]{36}", re.ASCII)
SHA = re.compile(r"[0-9a-f]{40}", re.ASCII)
HEADER = "X-Harpy-Activity-Instance"
MAX_HEARTBEAT_AGE = 25


class MaintenanceError(RuntimeError):
    pass


@dataclass(frozen=True)
class Reservation:
    key: str
    sha: str
    epoch: str
    pid: int


@dataclass(frozen=True)
class CampaignStorage:
    root: Path
    database: Path
    registry: Path | None


class Gate:
    def __init__(self, path: Path, *, clock=time):
        self.path, self.clock = path, clock
        with self.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS host (
                id INTEGER PRIMARY KEY CHECK (id = 1), epoch TEXT, sha TEXT, pid INTEGER,
                ready REAL, baseline INTEGER NOT NULL, quiet REAL NOT NULL,
                reservation TEXT, legacy INTEGER NOT NULL
            )""")
            db.execute("INSERT OR IGNORE INTO host VALUES (1,NULL,NULL,NULL,NULL,0,0,NULL,0)")
            db.execute("""CREATE TABLE IF NOT EXISTS views (
                id TEXT PRIMARY KEY, principal TEXT, heard REAL NOT NULL, retired INTEGER NOT NULL
            )""")
            db.execute("CREATE TABLE IF NOT EXISTS inflight (id TEXT PRIMARY KEY)")
            db.execute("""CREATE TABLE IF NOT EXISTS storage (
                epoch TEXT PRIMARY KEY, root TEXT NOT NULL, database_path TEXT NOT NULL,
                registry_path TEXT
            )""")

    @contextmanager
    def transaction(self):
        with closing(sqlite3.connect(self.path, timeout=5, isolation_level=None)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise

    def start(
        self, sha: str, pid: int, reservation: str | None, *, storage: CampaignStorage | None = None
    ) -> str:
        if not SHA.fullmatch(sha) or pid <= 0:
            raise ValueError("Expected the exact validated release SHA and Activity PID.")
        epoch = uuid4().hex
        with self.transaction() as db:
            host = db.execute("SELECT * FROM host").fetchone()
            if host["reservation"] != reservation:
                raise MaintenanceError("Activity startup must match the host reservation.")
            if host["ready"] is not None and self.clock() - host["ready"] <= MAX_HEARTBEAT_AGE:
                raise MaintenanceError("Another Activity process still claims this gate.")
            if reservation is None:
                if host["sha"] not in (None, sha):
                    raise MaintenanceError("An ordinary restart must use the previous release.")
                # Cold restart does not establish that lost browser instances departed.
                db.execute("UPDATE host SET baseline=0")
            db.execute(
                "UPDATE host SET epoch=?,sha=?,pid=?,ready=NULL,quiet=?",
                (epoch, sha, pid, self.clock()),
            )
            db.execute("DELETE FROM storage")
            if storage is not None:
                db.execute(
                    "INSERT INTO storage VALUES (?,?,?,?)",
                    (
                        epoch,
                        str(storage.root),
                        str(storage.database),
                        str(storage.registry) if storage.registry is not None else None,
                    ),
                )
        return epoch

    def campaign_storage(self, epoch: str) -> CampaignStorage:
        with self.transaction() as db:
            row = db.execute(
                "SELECT root,database_path,registry_path FROM storage WHERE epoch=?", (epoch,)
            ).fetchone()
        if row is None:
            raise MaintenanceError("The running release did not attest to its campaign storage.")
        return CampaignStorage(Path(row[0]), Path(row[1]), Path(row[2]) if row[2] else None)

    def heartbeat(self, epoch: str) -> None:
        with self.transaction() as db:
            if not db.execute(
                "UPDATE host SET ready=? WHERE epoch=?", (self.clock(), epoch)
            ).rowcount:
                raise MaintenanceError("This process no longer owns Activity presence.")

    def stop(self, epoch: str) -> None:
        with self.transaction() as db:
            db.execute("UPDATE host SET ready=NULL WHERE epoch=?", (epoch,))

    def record_stopped(self, key: str, pid: int) -> None:
        with self.transaction() as db:
            state = self._status(db)
            if state["reservation"] != key:
                raise MaintenanceError("The process stop does not match the reservation.")
            if state["pid"] == pid:
                db.execute("UPDATE host SET ready=NULL")

    def _open(self, db):
        if db.execute("SELECT reservation FROM host").fetchone()[0] is not None:
            raise MaintenanceError("HarpyEngine is in maintenance. Reopen after it restarts.")

    @contextmanager
    def work(self, *, defer: bool = False):
        try:
            key = self.begin_work()
        except (MaintenanceError, sqlite3.Error):
            if not defer:
                raise
            yield False
            return
        try:
            yield True
        finally:
            self.finish_work(key)

    def begin_work(self) -> str:
        key = uuid4().hex
        with self.transaction() as db:
            self._open(db)
            db.execute("INSERT INTO inflight VALUES (?)", (key,))
        return key

    def finish_work(self, key: str) -> None:
        with self.transaction() as db:
            db.execute("DELETE FROM inflight WHERE id=?", (key,))

    def enter(self, document: str | None, principal: str | None = None) -> None:
        with self.transaction() as db:
            self._open(db)
            if not document:
                if principal:
                    db.execute("UPDATE host SET legacy=1")
                return
            if not INSTANCE.fullmatch(document):
                raise MaintenanceError("Reopen the Activity to register this view.")
            current = db.execute("SELECT * FROM views WHERE id=?", (document,)).fetchone()
            if current is None:
                db.execute(
                    "INSERT INTO views VALUES (?,?,?,0)", (document, principal, self.clock())
                )
                db.execute("UPDATE host SET quiet=?", (self.clock(),))
            elif current["retired"] or (
                principal is not None and current["principal"] not in (None, principal)
            ):
                raise MaintenanceError("This Activity view ended. Open a new Activity.")
            elif current["principal"] is not None and principal is None:
                # A provisional page load may precede reconnect. It is not an
                # authenticated heartbeat for an existing bound view.
                return
            else:
                db.execute(
                    "UPDATE views SET heard=?,principal=coalesce(principal,?) WHERE id=?",
                    (self.clock(), principal, document),
                )

    def refresh_view(self, document: str | None, principal: str | None, *, depart=False) -> None:
        if not document or not INSTANCE.fullmatch(document):
            raise MaintenanceError("No registered Activity view.")
        with self.transaction() as db:
            self._open(db)
            current = db.execute("SELECT * FROM views WHERE id=?", (document,)).fetchone()
            if current is None or current["principal"] not in (None, principal):
                raise MaintenanceError("Cannot verify the owner of this Activity view.")
            if depart:
                if not current["retired"]:
                    db.execute(
                        "UPDATE views SET retired=1,principal=coalesce(principal,?) WHERE id=?",
                        (principal, document),
                    )
                    db.execute("UPDATE host SET quiet=?", (self.clock(),))
            elif current["retired"]:
                raise MaintenanceError("This Activity view ended. Open a new Activity.")
            else:
                db.execute(
                    "UPDATE views SET heard=?,principal=coalesce(principal,?) WHERE id=?",
                    (self.clock(), principal, document),
                )

    def _status(self, db):
        result = dict(db.execute("SELECT * FROM host").fetchone())
        stamp = self.clock()
        active, unknown = db.execute(
            "SELECT count(*), count(CASE WHEN heard<? THEN 1 END) FROM views WHERE retired=0",
            (stamp - MAX_HEARTBEAT_AGE,),
        ).fetchone()
        result.update(
            active=active - unknown,
            unknown=unknown + bool(result["legacy"]),
            inflight=db.execute("SELECT count(*) FROM inflight").fetchone()[0],
            fresh=result["ready"] is not None and 0 <= stamp - result["ready"] <= MAX_HEARTBEAT_AGE,
        )
        return result

    def status(self):
        with self.transaction() as db:
            return self._status(db)

    def confirm_empty(self) -> None:
        """Operator attests to an externally confirmed empty, healthy installation."""
        with self.transaction() as db:
            state = self._status(db)
            self._open(db)
            if not state["fresh"] or state["active"] or state["inflight"]:
                raise MaintenanceError(
                    "A live view, operation, or missing health blocks confirmation."
                )
            # No automatic route can clear lost views. Retire their credentials permanently.
            db.execute("UPDATE views SET retired=1 WHERE retired=0")
            db.execute("UPDATE host SET baseline=1,legacy=0,quiet=?", (self.clock(),))

    def reserve(self, sha: str, quiet_seconds: int, *, current: str) -> Reservation | None:
        if not SHA.fullmatch(sha) or not SHA.fullmatch(current) or quiet_seconds < 1:
            raise ValueError(
                "Verified current and target SHAs and a positive quiet period are required."
            )
        with self.transaction() as db:
            self._open(db)
            state = self._status(db)
            if state["sha"] != current:
                raise MaintenanceError("Pointer and running build disagree.")
            if state["sha"] == sha and state["fresh"]:
                return None
            if not (
                state["baseline"]
                and state["fresh"]
                and not (state["active"] or state["unknown"] or state["inflight"])
                and self.clock() - state["quiet"] >= quiet_seconds
            ):
                raise MaintenanceError("Activity is active, unverified, or not yet quiet.")
            key = uuid4().hex
            db.execute("UPDATE host SET reservation=?", (key,))
            return Reservation(key, current, state["epoch"], state["pid"])

    def defer_before_stop(self, claim: Reservation) -> None:
        """Release only an untouched attempt, even if its readiness evidence expired."""
        with self.transaction() as db:
            state = self._status(db)
            if (state["reservation"], state["sha"], state["epoch"], state["pid"]) != (
                claim.key,
                claim.sha,
                claim.epoch,
                claim.pid,
            ) or state["inflight"]:
                raise MaintenanceError("Cannot release a changed reservation.")
            # Expired evidence does not make a future apply safe. The running service
            # must heartbeat again and establish a new quiet period before another try.
            db.execute("UPDATE host SET reservation=NULL,quiet=?", (self.clock(),))

    def recheck(self, key: str, *, sha: str, epoch: str | None = None) -> dict:
        with self.transaction() as db:
            state = self._status(db)
            if (
                state["reservation"] != key
                or not state["fresh"]
                or state["sha"] != sha
                or (epoch is not None and state["epoch"] != epoch)
                or state["active"]
                or state["unknown"]
                or state["inflight"]
            ):
                raise MaintenanceError(
                    "Maintenance evidence is stale or does not match this build."
                )
            return state

    def reopen(self, key: str, *, sha: str, epoch: str) -> None:
        with self.transaction() as db:
            state = self._status(db)
            if (
                state["reservation"] != key
                or not state["fresh"]
                or state["sha"] != sha
                or state["epoch"] != epoch
                or state["active"]
                or state["unknown"]
                or state["inflight"]
            ):
                raise MaintenanceError(
                    "Keep maintenance closed until the exact service is healthy."
                )
            db.execute("UPDATE host SET reservation=NULL,quiet=?", (self.clock(),))
