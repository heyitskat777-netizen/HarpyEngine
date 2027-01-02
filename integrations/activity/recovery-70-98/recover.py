"""Attended #70 maintenance recovery. No launch, stop, network request or replay."""

import argparse
import ctypes
import hashlib
import json
import os
import socket
import sqlite3
import subprocess
import sys
import time
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

OLD = "735228ac6b9fe0b9e63e688ac0c90faac1dc4897"
NEW = "12df2831fe26f2fc30544102d8dc25b71f366127"
PINS = {
    OLD: "a99bea01f5649dc259da1e877e83fb50650df350547b4b0b6dff006993c25b4f",
    NEW: "b2a523fd28ea328e5518430cc15bccc4afa22fc80ba60676770699e407ec24c3",
}
TABLE = "attended_recovery_70_98"
FINDINGS = {
    "operation": {"abandoned-exact-operation"},
    "commands": {"no-dispatch", "all-reconciled"},
    "provider": {"no-dispatch", "all-reconciled"},
    "maintenance": {"exclusive-window"},
}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def encode(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def direct(path):
    require(
        path.is_absolute()
        and path.resolve(strict=True) == path
        and not path.is_symlink()
        and not path.is_junction(),
        "indirect path",
    )
    if not path.is_dir():
        require(path.is_file() and path.stat().st_nlink == 1, "unexpected file")
    return path


def read(path):
    return direct(path).read_bytes()


def unique(pairs):
    require(len(dict(pairs)) == len(pairs), "duplicate fields")
    return dict(pairs)


def load(raw):
    return json.loads(raw, object_pairs_hook=unique)


def modules(releases):
    # Import only exact, previously reviewed standard-library-only modules.
    direct(releases)
    for build, digest in PINS.items():
        root = direct(releases / build)
        require(sha(read(root / "activity-release.json")) == digest, "manifest pin")
    root = releases / OLD
    raw_manifest = read(root / "activity-release.json")
    require(sha(raw_manifest) == PINS[OLD], "old manifest changed")
    files = load(raw_manifest)["files"]
    for name in (
        "activity_maintenance",
        "activity_release",
        "activity_player_posts",
        "activity_updater",
    ):
        rel = f"harpy-activity-lab/{name}.py"
        raw = read(root / rel)
        require(sha(raw) == files[rel] and name not in sys.modules, "untrusted helper")
        module = sys.modules[name] = type(sys)(name)
        module.__file__ = str(root / rel)
        exec(compile(raw, module.__file__, "exec"), module.__dict__)  # noqa: S102 - exact manifest-pinned module bytes
    import activity_updater as native

    return native


def windows_absence(pid, native):
    require(sys.platform == "win32" and not native.alive(pid), "host PID not proven gone")
    # Keep command lines inside the probe. The service task must already be inhibited.
    script = r"""
    $ErrorActionPreference = 'Stop'
    $tasks = @(Get-ScheduledTask -TaskName 'HarpyEngine Activity Lab' -TaskPath '\')
    if ($tasks.Count -ne 1 -or $tasks[0].State -ne 'Disabled' -or $tasks[0].Settings.Enabled -ne $false) {exit 2}
    $service = New-Object -ComObject Schedule.Service
    $service.Connect()
    $job = $service.GetFolder('\').GetTask('HarpyEngine Activity Lab')
    if ($job.Enabled -ne $false -or $job.GetInstances(0).Count -ne 0) {exit 6}
    $ps = @(Get-CimInstance Win32_Process)
    if (!$ps.Count) {exit 3}
    foreach ($p in $ps) {
      if ($p.Name -match '^python(w|[0-9.]*)?\.exe$' -and
          (!$p.CommandLine -or $p.CommandLine -match 'mission_lab|guarded_update_cli|activity_updater|stage_verified_main')) {exit 4}
    }
    $ls = @(Get-NetTCPConnection -State Listen)
    if (!$ls.Count -or @($ls | Where-Object LocalPort -eq 8799).Count) {exit 5}
    'absent'
    """
    system = ctypes.create_unicode_buffer(32768)
    count = ctypes.windll.kernel32.GetSystemDirectoryW(system, len(system))
    require(0 < count < len(system), "unknown Windows system directory")
    exe = Path(system.value) / "WindowsPowerShell/v1.0/powershell.exe"
    result = subprocess.run(
        [str(exe), "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        timeout=30,
        check=True,
    )
    require(result.stdout.strip() == b"absent" and not result.stderr, "absence not proven")


@contextmanager
def exclude_listener():
    # mission_lab binds before Gate.start. Hold the port without accepting connections.
    with socket.socket() as guard:
        guard.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        guard.bind(("127.0.0.1", 8799))
        yield


def integrity(db):
    require(
        [tuple(r) for r in db.execute("PRAGMA integrity_check")] == [("ok",)]
        and not db.execute("PRAGMA foreign_key_check").fetchone(),
        "SQLite integrity",
    )


def state_digest(db):
    return sha(encode(list(db.iterdump())))


def gate_snapshot(db, path, case, prepare, native):
    backup = case / "maintenance.sqlite3"
    restored = case / "restore.sqlite3"
    if prepare:
        # A second connection can snapshot the preimage under BEGIN IMMEDIATE.
        native.snapshot_database(path, backup)
        native.copy_verified(backup, restored, native.db_digest(backup))
    pin = sha(read(backup))
    require(sha(read(restored)) == pin, "gate backup changed")
    with closing(sqlite3.connect(restored.as_uri() + "?mode=ro&immutable=1", uri=True)) as copy:
        integrity(copy)
        require(state_digest(copy) == state_digest(db), "gate state changed")
    return pin


def validate(db, op, runtime, native):
    import activity_player_posts as posts

    integrity(db)
    (host,) = list(db.execute("SELECT * FROM host"))
    require(
        host["id"] == 1
        and host["sha"] == OLD
        and host["reservation"] is None
        and host["pid"] > 0
        and UUID(host["epoch"]).hex == host["epoch"],
        "host mismatch",
    )
    require(host["ready"] is None or time.time() - host["ready"] > 25, "fresh heartbeat")
    require(posts.schema(db), "post schema")
    (clock,) = list(db.execute("SELECT sha,epoch,pid FROM player_post_clock"))
    require(tuple(clock) == (OLD, host["epoch"], host["pid"]), "post generation mismatch")
    require(not db.execute("SELECT 1 FROM player_post_pending").fetchone(), "unsettled post")
    require(
        [tuple(r) for r in db.execute("SELECT * FROM inflight")] == [(op,)]
        and UUID(op).hex == op
        and UUID(op).version == 4,
        "expected exactly one UUID4",
    )
    require(
        [tuple(r) for r in db.execute("PRAGMA table_info(inflight)")]
        == [(0, "id", "TEXT", 0, None, 1)],
        "unexpected inflight schema",
    )
    require(
        not db.execute(
            "SELECT 1 FROM sqlite_schema WHERE name=? OR (type='trigger' AND tbl_name='inflight')",
            (TABLE,),
        ).fetchone(),
        "prior recovery or unreviewed trigger",
    )
    (storage,) = list(db.execute("SELECT * FROM storage"))
    require(storage["epoch"] == host["epoch"] and Path(storage["root"]) == runtime, "storage mismatch")
    windows_absence(host["pid"], native)
    return host, storage


def backup_runtime(control, config, native, storage, case, prepare):
    runtime = direct(Path(config["runtime"]))
    releases = direct(Path(config["releases"]))
    # Use native backup + isolated restore + exact old engine open. No nested Gate transaction.
    from activity_maintenance import CampaignStorage

    class Isolated(native.Host):
        def env(self, sha, reservation):
            return {
                k: v
                for k, v in super().env(sha, reservation).items()
                if k
                in {
                    "SystemRoot",
                    "SYSTEMROOT",
                    "WINDIR",
                    "TEMP",
                    "TMP",
                    "PATH",
                    "HARPY_ACTIVITY_GATE",
                    "HARPY_ACTIVITY_RELEASE_ROOT",
                    "HARPY_ACTIVITY_ENGINE_ROOT",
                    "HARPY_ACTIVITY_BUILD_SHA",
                    "PYTHONDONTWRITEBYTECODE",
                }
            }

    host = Isolated.__new__(Isolated)
    host.runtime, host.control, host.releases = runtime, control, releases
    info = CampaignStorage(runtime, *(Path(s) if s else None for s in tuple(storage)[2:]))
    host.gate = SimpleNamespace(
        path=control / "maintenance.sqlite3", campaign_storage=lambda epoch: info
    )
    if prepare:
        directory, pin = host.verified_backup(OLD, NEW, storage["epoch"], case)
    else:
        (directory,) = case.glob("backup-*")
        pin = sha(read(direct(directory) / "backup.json"))
    record = native.verified_manifest(directory, pin)
    native.verify_store_checksums(directory / "stores", record["stores"])
    return pin, record["stores"]


def evidence(case, plan):
    proof = {}
    for category, allowed in FINDINGS.items():
        item = load(read(case / (category + ".json")))
        require(
            set(item) == {"operation", "category", "plan", "finding", "source_sha256"}
            and item["category"] == category
            and item["operation"] == plan["operation"]
            and item["plan"] == sha(encode(plan))
            and item["finding"] in allowed,
            f"missing or uncertain {category} review",
        )
        source = read(case / (category + ".proof"))
        require(source.strip() and sha(source) == item["source_sha256"], "missing or changed proof")
        if category == "operation":
            require(plan["operation"].encode() in source, "operation is not identified in the evidence")
        proof[category] = item
    require(len({v["source_sha256"] for v in proof.values()}) == len(proof), "duplicate proof")
    return proof


def approval_receipt(case, requested, op):
    # Attended evidence only. The controller operator authenticates the owner out of band.
    raw = read(case / "owner-authorization.txt")
    require(raw.strip(), "no authorization record")
    consent = {
        "decision": requested,
        "operation": op,
        "source_sha256": sha(raw),
        "action": "approve-retirement-only",
    }
    require(load(read(case / "owner.json")) == consent, "owner receipt mismatch")
    return consent


def record(db, payload):
    # All schema, evidence and retirement changes roll back together on any failure.
    op = payload["plan"]["operation"]
    db.execute(
        f"CREATE TABLE {TABLE}(id TEXT PRIMARY KEY, receipt TEXT NOT NULL, recorded_utc TEXT NOT NULL)"
    )
    for action in ("UPDATE", "DELETE", "INSERT"):
        db.execute(f"""CREATE TRIGGER {TABLE}_{action} BEFORE {action} ON {TABLE}
                       WHEN EXISTS(SELECT 1 FROM {TABLE})
                       BEGIN SELECT RAISE(ABORT,'immutable recovery receipt'); END""")
    db.execute(f"INSERT INTO {TABLE} VALUES(?,?,datetime('now'))", (op, encode(payload).decode()))
    require(db.execute("DELETE FROM inflight WHERE id=?", (op,)).rowcount == 1, "operation changed")
    require(
        not db.execute("SELECT 1 FROM inflight").fetchone()
        and db.execute(f"SELECT receipt FROM {TABLE} WHERE id=?", (op,)).fetchone()[0]
        == encode(payload).decode(),
        "readback",
    )
    integrity(db)


def run(native, control, case, op, mode, approval=None):
    require(mode in ("prepare", "review", "apply"), "mode")
    prepare = mode == "prepare"
    direct(control)
    gate = direct(control / "maintenance.sqlite3")
    identity = gate.stat()
    host_file = control / "host.json"
    host_raw = read(host_file)
    config = load(host_raw)
    runtime, releases = [direct(Path(config[x])) for x in ("runtime", "releases")]
    require(config["activity_port"] == 8799, "port mismatch")
    require(
        not runtime.is_relative_to(control)
        and not control.is_relative_to(runtime)
        and not runtime.is_relative_to(releases)
        and not releases.is_relative_to(runtime),
        "overlapping runtime",
    )
    direct(case.parent)
    for root in (control, runtime, releases):
        require(not case.is_relative_to(root) and not root.is_relative_to(case), "case placement")
    require(UUID(op).hex == op and UUID(op).version == 4, "exact UUID4 required")
    if prepare:
        case.mkdir(mode=0o700)
    direct(case)

    def inputs():
        require(
            read(host_file) == host_raw
            and gate.samefile(control / "maintenance.sqlite3")
            and os.path.samestat(gate.stat(), identity),
            "control changed",
        )
        require(load(read(control / "active.json")) == {"sha": OLD}, "active release changed")
        for build, pin in PINS.items():
            folder = releases / build
            require(sha(read(folder / "activity-release.json")) == pin, "release pin")
            native.verify_install(folder, build)
        return {
            "host": sha(read(host_file)),
            "active": sha(read(control / "active.json")),
            "runtime": sha(encode(native.source_checksums(runtime))),
            "tool": sha(read(Path(__file__).resolve())),
        }

    with ExitStack() as locks:
        for name in ("watch.lock", "queue.lock"):
            path = control / name
            if path.exists() or path.is_symlink():
                direct(path)
            require(locks.enter_context(native.queue_lock(path)), "updater busy")
        locks.enter_context(exclude_listener())
        # Use the existing native lock implementation without running Gate.__init__ DDL.
        with native.Gate.transaction(SimpleNamespace(path=gate)) as db:
            host, storage = validate(db, op, runtime, native)
            before = inputs()
            gate_pin = gate_snapshot(db, gate, case, prepare, native)
            backup_pin, stores = backup_runtime(control, config, native, storage, case, prepare)
            plan = {
                "operation": op,
                "releases": PINS,
                "control": str(control),
                "case": str(case),
                "pid": host["pid"],
                "epoch": host["epoch"],
                "gate": gate_pin,
                "backup": backup_pin,
                "inputs": before,
            }
            path = case / "plan.json"
            if not prepare:
                require(read(path) == encode(plan), "plan changed")
                proof = evidence(case, plan)
                decision = {"plan": plan, "proof": proof, "action": "retire-one-never-replay"}
                requested = sha(encode(decision))
            if mode == "apply":
                require(approval == requested, "wrong decision pin")
                consent = approval_receipt(case, requested, op)
                # Exclude active SQLite writers until commit, including in WAL mode.
                for name, entry in sorted(stores.items()):
                    if entry["kind"] == "sqlite":
                        file = direct(runtime / name)
                        conn = locks.enter_context(
                            closing(
                                sqlite3.connect(
                                    file.as_uri() + "?mode=rw",
                                    uri=True,
                                    timeout=0,
                                    isolation_level=None,
                                )
                            )
                        )
                        conn.execute("BEGIN IMMEDIATE")
                        integrity(conn)
                require(
                    proof == evidence(case, plan)
                    and read(path) == encode(plan)
                    and approval_receipt(case, requested, op) == consent,
                    "review changed",
                )
                record(db, dict(decision, approval=approval, owner_receipt=consent))
            require(inputs() == before, "input drift")
            windows_absence(host["pid"], native)
            if mode == "apply":
                require(
                    approval_receipt(case, requested, op) == consent
                    and evidence(case, plan) == proof
                    and read(path) == encode(plan)
                    and sha(read(case / "maintenance.sqlite3")) == gate_pin
                    and sha(read(case / "restore.sqlite3")) == gate_pin
                    and backup_runtime(control, config, native, storage, case, False)[0] == backup_pin,
                    "recovery inputs changed",
                )
            if prepare:
                with path.open("xb") as out:
                    out.write(encode(plan))
                    out.flush()
                    os.fsync(out.fileno())
                return sha(encode(plan))
            return requested


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("prepare", "review", "apply"))
    p.add_argument("control", type=Path)
    p.add_argument("case", type=Path)
    p.add_argument("operation")
    p.add_argument("--approved-digest")
    args = p.parse_args()
    require(
        sys.flags.isolated and sys.dont_write_bytecode and sys.version_info >= (3, 12, 4),
        "use pinned Python -I -B",
    )
    require(sys.platform == "win32", "attended Windows host only")
    require((args.mode == "apply") == bool(args.approved_digest), "approval scope")
    cfg = load(read(direct(args.control) / "host.json"))
    require(Path(cfg["python"]) == Path(sys.executable), "wrong controller interpreter")
    native = modules(Path(cfg["releases"]))
    result = run(native, args.control, args.case, args.operation, args.mode, args.approved_digest)
    if args.mode == "apply":
        gate = direct(args.control / "maintenance.sqlite3")
        with closing(sqlite3.connect(gate.as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("BEGIN")
            integrity(db)
            (row,) = db.execute(f"SELECT id,receipt FROM {TABLE}")
            require(
                row[0] == args.operation
                and load(row[1])["approval"] == result
                and not db.execute("SELECT 1 FROM inflight").fetchone(),
                "postcommit discrepancy",
            )
    print(args.mode, result)


if __name__ == "__main__":
    try:
        main()
    except (
        ValueError,
        OSError,
        KeyError,
        TypeError,
        RuntimeError,
        sqlite3.Error,
        subprocess.SubprocessError,
    ) as error:
        reason = (
            str(error)
            if type(error) is ValueError and not isinstance(error, json.JSONDecodeError)
            else ""
        )
        print(
            "HOLD. Preserve the case and check native state before any further action.",
            type(error).__name__,
            reason,
            file=sys.stderr,
        )
        sys.exit(2)
