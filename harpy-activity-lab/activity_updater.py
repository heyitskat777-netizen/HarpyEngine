"""Trusted host-side staging and apply tooling for the existing three-hour task."""

import argparse
import ctypes
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
from contextlib import closing, contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from uuid import uuid4
from zipfile import ZipFile

from activity_maintenance import SHA, Gate, MaintenanceError, WaitingForActivity
from activity_release import MANIFEST, digest, stage, verify_install

WORKFLOW = ".github/workflows/activity-release.yml"
REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", re.ASCII)
REQUIRED = {
    "verification / offline-foundation": {
        "Lint, format and applicable types",
        "Full regression — final candidate",
        "Runtime rules contract",
        "Publishable file and manifest check",
    },
    "verification / offline-activity": {
        "Verify checkout provenance",
        "Standalone Activity tests",
        "Activity integration tests",
    },
    "package": {"Build SHA-bound Activity and engine"},
}
FOCUSED_REQUIRED = {
    "verification / offline-foundation": {
        "Select verification scope",
        "Lint, format and applicable types",
        "Focused expected gameplay",
        "Runtime rules contract",
        "Publishable file and manifest check",
    },
    "verification / offline-activity": {
        "Verify checkout provenance",
        "Focused Activity regression",
    },
    "package": REQUIRED["package"],
}
DATABASE_SUFFIXES = {".db", ".sqlite", ".sqlite3"}
SIDECARS = ("-journal", "-wal", "-shm")
BACKUP_FORMAT = "harpyengine-activity-update-backup-v1"


class EvidencePending(MaintenanceError):
    def __init__(self, sha):
        self.sha = sha
        super().__init__("The current main revision has no completed release evidence.")


class StopNotAttempted(MaintenanceError):
    """The service adapter proved it refused the stop before touching the process."""


class LaunchNotStarted(MaintenanceError):
    """The host adapter proved the scheduler did not leave a candidate process."""


@contextmanager
def queue_lock(path):
    """A crashed updater process cannot strand a lock or take over a live attempt."""
    with path.open("a+b") as file:
        file.seek(0)
        try:
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True  # Closing the handle releases the OS lock.


def verified_run(run, jobs, *, repository: str, sha: str) -> None:
    if (
        not SHA.fullmatch(sha)
        or run.get("path") != WORKFLOW
        or run.get("event") not in {"push", "workflow_dispatch"}
        or run.get("head_branch") != "main"
        or run.get("head_sha") != sha
        or (run.get("head_repository") or {}).get("full_name") != repository
        or run.get("status") != "completed"
        or run.get("conclusion") != "success"
    ):
        raise MaintenanceError("There is no successful release run for this main SHA.")
    targets = [job for job in jobs if job.get("name") == "release-target"]
    required = REQUIRED
    if targets or run["event"] == "workflow_dispatch":
        major = run["event"] == "workflow_dispatch"
        marker = "Major release selected" if major else "Minor release selected"
        required = (REQUIRED if major else FOCUSED_REQUIRED) | {
            "release-target": {"Require main release target", marker},
        }
        opposite = "Minor release selected" if major else "Major release selected"
        if any(
            step.get("name") == opposite and step.get("conclusion") == "success"
            for job in targets
            for step in job.get("steps", ())
        ):
            raise MaintenanceError("Release has conflicting CI scopes.")
    for name, steps in required.items():
        matches = [job for job in jobs if job.get("name") == name]
        if not (
            len(matches) == 1
            and matches[0].get("status") == "completed"
            and matches[0].get("conclusion") == "success"
        ):
            raise MaintenanceError(f"Missing verified job {name}.")
        passed = {
            step["name"]
            for step in matches[0].get("steps", ())
            if step.get("conclusion") == "success"
        }
        if not steps <= passed:
            raise MaintenanceError(f"Missing release verification steps for {name}.")


def gh(path: str) -> bytes:
    return subprocess.check_output(["gh", "api", path], timeout=180)


def release_evidence(repository: str, *, api=gh) -> tuple[str, dict, dict]:
    if not REPO.fullmatch(repository):
        raise ValueError("Use the explicitly trusted GitHub owner/repository.")
    prefix = f"repos/{repository}"
    sha = json.loads(api(prefix + "/git/ref/heads/main"))["object"]["sha"]
    if not SHA.fullmatch(sha):
        raise ValueError("GitHub returned an invalid main SHA.")
    runs = json.loads(
        api(prefix + f"/actions/workflows/activity-release.yml/runs?branch=main&head_sha={sha}")
    )["workflow_runs"]
    runs = [
        row
        for row in runs
        if row.get("head_sha") == sha and row.get("event") in {"push", "workflow_dispatch"}
    ]
    if not runs:
        raise EvidencePending(sha)
    # An explicit major verification supersedes the minor attempt for that exact SHA.
    run = max(
        runs,
        key=lambda row: (
            row["event"] == "workflow_dispatch",
            row["run_number"],
            row["run_attempt"],
        ),
    )
    if run.get("status") != "completed" or run.get("conclusion") != "success":
        raise EvidencePending(sha)
    workflow = prefix + f"/actions/runs/{run['id']}"
    jobs = json.loads(api(workflow + f"/attempts/{run['run_attempt']}/jobs?per_page=100"))["jobs"]
    verified_run(run, jobs, repository=repository, sha=sha)
    name = f"harpy-activity-{sha}"
    artifact_name = f"{name}-attempt-{run['run_attempt']}"
    artifacts = json.loads(api(workflow + "/artifacts?per_page=100"))["artifacts"]
    possible = [row for row in artifacts if row["name"] == artifact_name and not row["expired"]]
    if len(possible) != 1:
        raise MaintenanceError("The verified run attempt must own exactly one pinned package.")
    return sha, run, possible[0]


def release_receipt(repository, sha, run, artifact, manifest):
    return {
        "repository": repository,
        "ref": "refs/heads/main",
        "sha": sha,
        "manifest": manifest,
        "run": run["id"],
        "attempt": run["run_attempt"],
        "artifact": artifact["id"],
        "digest": artifact["digest"],
    }


def stage_main(repository: str, releases: Path, *, api=gh, receipt=None) -> tuple[str, Path]:
    sha, run, artifact = release_evidence(repository, api=api)
    name = f"harpy-activity-{sha}"
    prefix = f"repos/{repository}"
    raw = api(prefix + f"/actions/artifacts/{artifact['id']}/zip")
    if artifact.get("digest") != f"sha256:{digest(raw)}":
        raise MaintenanceError("The downloaded Actions artifact failed checksum verification.")
    with ZipFile(io.BytesIO(raw)) as wrapper, TemporaryDirectory(dir=releases) as work:
        expected = f"{name}.zip"
        if wrapper.namelist() != [expected]:
            raise MaintenanceError("The artifact does not contain its one exact package.")
        bundle = Path(work) / expected
        bundle.write_bytes(wrapper.read(expected))
        with ZipFile(bundle) as package:
            expected = digest(package.read(MANIFEST))
        result = stage(bundle, releases, sha)
        if result.resolve() != releases.resolve() / sha or db_digest(result / MANIFEST) != expected:
            raise MaintenanceError("Installed manifest differs from the qualified bundle.")
    # If main moved during download, leave this immutable artifact staged but do not apply it.
    if sha != json.loads(api(prefix + "/git/ref/heads/main"))["object"]["sha"]:
        raise MaintenanceError("Main moved while staging. Wait for its new verified package.")
    if receipt is not None:
        receipt.update(release_receipt(repository, sha, run, artifact, expected))
    return sha, result


def write_json(path: Path, value) -> None:
    temporary = path.with_name(f".{path.name}-{uuid4().hex}.tmp")
    with temporary.open("x", encoding="utf-8") as file:
        json.dump(value, file, sort_keys=True)
        file.flush()
        os.fsync(file.fileno())
    temporary.replace(path)


def runtime_files(runtime: Path) -> dict[str, Path]:
    if runtime.resolve(strict=True) != runtime or not runtime.is_dir():
        raise MaintenanceError("The campaign runtime must be a known local directory.")

    def unreadable(error):
        raise error

    files = {}
    for directory, directories, filenames in runtime.walk(on_error=unreadable):
        # Check directories before the iterator descends into them. In particular,
        # a Windows junction need not be reported as a symbolic link.
        for name in (*directories, *filenames):
            path = directory / name
            found = path.lstat()
            if stat.S_ISLNK(found.st_mode) or (
                getattr(found, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            ):
                raise MaintenanceError("A linked campaign path cannot be inventoried safely.")
            if name in directories and stat.S_ISDIR(found.st_mode):
                continue
            if not stat.S_ISREG(found.st_mode) or found.st_nlink != 1:
                raise MaintenanceError("An unaccounted campaign file prevents the update.")
            files[path.relative_to(runtime).as_posix()] = path
    return files


def db_digest(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def check_db(path: Path) -> None:
    # Snapshots are self-contained and contain no external WAL or journal.
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise MaintenanceError("An Activity database failed integrity verification.")


def copy_verified(source: Path, target: Path, checksum: str) -> None:
    """Copy durable evidence to another volume without sacrificing the source."""
    with source.open("rb") as reader, target.open("xb") as writer:
        shutil.copyfileobj(reader, writer)
        writer.flush()
        os.fsync(writer.fileno())
    if db_digest(target) != checksum:
        raise MaintenanceError("The copied file does not match its source.")


def source_checksums(runtime: Path) -> dict[str, str]:
    # Readers can update SQLite's shared-memory index, or create an empty WAL.
    # The persistent database and all committed WAL bytes must stay stable.
    return {
        name: db_digest(path)
        for name, path in runtime_files(runtime).items()
        if not (
            name.lower().endswith("-shm")
            or (name.lower().endswith("-wal") and path.stat().st_size == 0)
        )
    }


def sqlite_store(path: Path) -> bool:
    if path.suffix.lower() in DATABASE_SUFFIXES:
        return True
    with path.open("rb") as file:
        return file.read(16) == b"SQLite format 3\x00"


def snapshot_database(source: Path, target: Path) -> None:
    deadline = monotonic() + 120

    def progress(_status, _remaining, _total):
        if monotonic() >= deadline:
            raise MaintenanceError("A campaign SQLite store did not finish its snapshot.")

    with (
        closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as reader,
        closing(sqlite3.connect(target)) as writer,
    ):
        reader.backup(writer, pages=512, progress=progress)
        if writer.execute("PRAGMA journal_mode=DELETE").fetchone() != ("delete",):
            raise MaintenanceError("The snapshot could not be sealed as a standalone store.")
    with target.open("r+b") as file:
        os.fsync(file.fileno())


def backup(runtime: Path, destination: Path, *, previous: str, candidate: str, required=()) -> str:
    if destination.resolve().is_relative_to(runtime):
        raise MaintenanceError("Keep the private backup outside the campaign runtime.")
    if os.name == "nt" and sys.version_info < (3, 12, 4):
        raise MaintenanceError("Windows backup requires private directory support in Python.")
    if (
        os.name == "nt"
        and ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(destination.anchor)) != 3
    ):  # DRIVE_FIXED
        raise MaintenanceError("Keep the verified backup on a fixed local Windows drive.")
    files = runtime_files(runtime)
    sidecars = {
        name: name[: -len(suffix)]
        for name in files
        for suffix in SIDECARS
        if name.lower().endswith(suffix)
    }
    databases = {
        name for name, path in files.items() if name not in sidecars and sqlite_store(path)
    }
    if not any(Path(name).name == "missions.sqlite3" for name in databases):
        raise MaintenanceError("No actual campaign database is bound to this runtime.")
    if not set(required) <= databases or not set(sidecars.values()) <= databases:
        raise MaintenanceError("A required campaign store or SQLite sidecar is unaccounted for.")

    destination.mkdir(mode=0o700)
    rows = {}
    for name, source in files.items():
        if name in sidecars:
            continue
        target = destination / "stores" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if name in databases:
            snapshot_database(source, target)
            kind = "sqlite"
        else:
            copy_verified(source, target, db_digest(source))
            kind = "file"
        rows[name] = {"kind": kind, "sha256": db_digest(target)}
    manifest = destination / "backup.json"
    write_json(
        manifest,
        {
            "format": BACKUP_FORMAT,
            "created_at": datetime.now(UTC).isoformat(),
            "source_release": previous,
            "target_release": candidate,
            "stores": rows,
        },
    )
    return db_digest(manifest)


def verify_store_checksums(root: Path, rows: dict) -> None:
    files = runtime_files(root)
    if files.keys() != rows.keys() or any(
        db_digest(path) != rows[name]["sha256"] for name, path in files.items()
    ):
        raise MaintenanceError("The backup inventory or store checksums do not match.")


def verified_manifest(source: Path, manifest_sha: str) -> dict:
    manifest = source / "backup.json"
    if manifest.resolve(strict=True) != manifest:
        raise MaintenanceError("The private backup manifest does not match its verified digest.")
    raw = manifest.read_bytes()
    if digest(raw) != manifest_sha:
        raise MaintenanceError("The private backup manifest does not match its verified digest.")
    record = json.loads(raw)
    if record["format"] != BACKUP_FORMAT or not record["stores"]:
        raise MaintenanceError("The private backup inventory is incomplete.")
    return record


def restore(runtime: Path, source: Path, quarantine: Path, *, manifest_sha: str) -> dict:
    record = verified_manifest(source, manifest_sha)
    rows = record["stores"]
    verify_store_checksums(source / "stores", rows)
    originals = runtime_files(runtime)
    replacements = {}
    try:
        # Preserve all failed contents and prepare every checked replacement before
        # touching a database. Control and runtime can be on different volumes.
        for name, old in sorted(originals.items()):
            held = quarantine / name
            held.parent.mkdir(parents=True, exist_ok=True)
            copy_verified(old, held, db_digest(old))
        for name, entry in rows.items():
            live = runtime / name
            live.parent.mkdir(parents=True, exist_ok=True)
            temp = live.with_name(f".harpy-{uuid4().hex}.restore")
            replacements[live] = temp
            copy_verified(source / "stores" / name, temp, entry["sha256"])
            if entry["kind"] == "sqlite":
                check_db(temp)
        for old in originals.values():
            if old not in replacements:
                old.unlink()
        for live, temp in replacements.items():
            temp.replace(live)
        verify_store_checksums(runtime, rows)
    finally:
        for temp in replacements.values():
            temp.unlink(missing_ok=True)
    return record


def alive(pid: int) -> bool:
    if os.name == "nt":
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
        kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
        handle = kernel.OpenProcess(0x00100000, False, pid)
        if not handle:
            if ctypes.get_last_error() == 87:  # ERROR_INVALID_PARAMETER, no such PID
                return False
            raise MaintenanceError("Cannot verify whether the Activity PID exited.")
        try:
            return kernel.WaitForSingleObject(handle, 0) != 0
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


def wait_for(test, *, timeout=60):
    until = monotonic() + timeout
    while monotonic() < until:
        if result := test():
            return result
        sleep(0.15)
    raise MaintenanceError("Timed out waiting for the exact Activity process.")


def transition_preflight(control: Path, releases: Path, sha: str, expected_manifest: str):
    """Report the exact proposed release pair without reserving or opening admission."""
    if not SHA.fullmatch(sha) or not re.fullmatch(r"[0-9a-f]{64}", expected_manifest):
        raise ValueError("Preflight requires the staged SHA and verified manifest SHA-256.")
    result = {"candidate": sha, "candidate_manifest": expected_manifest}
    staged = releases / sha
    try:
        verify_install(staged, sha)
        if db_digest(staged / MANIFEST) != expected_manifest:
            raise ValueError("Staged manifest differs from the verified artifact.")
    except (OSError, ValueError, KeyError, TypeError):
        return result | {
            "state": "candidate-unverified",
            "action": "Stage the exact verified artifact.",
        }

    pointer = control / "active.json"
    unavailable = result | {
        "state": "serving-release-unverified",
        "action": "Ask the operator to reconcile the serving release and local pointer.",
    }
    try:
        original = pointer.read_bytes()
        current = json.loads(original)["sha"]
        if not SHA.fullmatch(current):
            return unavailable
        serving = releases / current
        serving_manifest = db_digest(serving / MANIFEST)
        verify_install(serving, current)
        state = Gate.read_status(control / "maintenance.sqlite3")
        if state["reservation"]:
            return result | {"state": "maintenance-in-progress"}
        if (
            not state["fresh"]
            or state["sha"] != current
            or not state["pid"]
            or not alive(state["pid"])
            or pointer.read_bytes() != original
            or db_digest(serving / MANIFEST) != serving_manifest
        ):
            return unavailable
    except (MaintenanceError, OSError, ValueError, KeyError, TypeError, sqlite3.Error):
        return unavailable

    result |= {
        "serving": current,
        "serving_epoch": state["epoch"],
        "serving_pid": state["pid"],
        "rollback": current,
        "rollback_manifest": serving_manifest,
    }
    if sha == current:
        return result | {"state": "already-running"}
    # Diagnostic only. The repository helper's prerequisites cannot establish
    # which verifier is installed, or grant authority to use it.
    admission = "harpy-activity-lab/activity_launch_admission.py"
    missing = [
        side
        for side, root in (("serving", serving), ("candidate", staged))
        if not (root / admission).is_file()
    ]
    if missing:
        result.update(
            launcher_blocker="repository-launcher-contract-incomplete",
            missing_file=admission,
            missing_from=missing,
        )
    return result | {
        "state": "waiting-for-authorization",
        "reason": "trusted-launcher-verifier-unavailable",
        "action": "Have the trusted host reviewer qualify this exact transition and rollback.",
    }


class Host:
    """An explicit launcher contract. Keep tunnel, settings and secrets outside builds."""

    def __init__(self, control: Path, config: dict):
        self.control, self.config = control.resolve(), config
        self.runtime = Path(config["runtime"]).resolve()
        self.releases = Path(config["releases"]).resolve()
        if (
            self.runtime.is_relative_to(self.releases)
            or self.releases.is_relative_to(self.runtime)
            or self.control.is_relative_to(self.runtime)
            or self.control.is_relative_to(self.releases)
        ):
            raise ValueError("Separate the installed release trees, runtime, and private control.")
        self.gate = Gate(self.control / "maintenance.sqlite3")
        self.pointer = self.control / "active.json"
        self.target = config.get("update_target")
        self.selection = self.control / "update-selection.json"
        self.staged = self.control / "staged-main.json"
        if "update_target" in config and not re.fullmatch(
            r"[A-Za-z0-9_-]{1,64}", self.target or ""
        ):
            raise MaintenanceError("Invalid update target.")
        if self.target:
            from activity_player_posts import POLICY, WINDOW

            policy = config.get("quiet_policy", "vacancy")
            if policy not in ("vacancy", POLICY):
                raise MaintenanceError("Unknown quiet policy.")
            self.gate.require_posts = policy == POLICY
            self.window = (
                WINDOW if self.gate.require_posts else max(180, config.get("quiet_seconds", 180))
            )

    def selected(self):
        value = (
            json.loads(self.selection.read_bytes())
            if self.selection.exists()
            else {"target": self.target, "channel": "main"}
        )
        if not self.target and not self.selection.exists() and not self.staged.exists():
            return value
        if (
            not self.target
            or value["target"] != self.target
            or value["channel"] not in ("main", "beta", "paused")
            or value["channel"] == "main"
            and self.config.get("allow_main", True) is not True
        ):
            raise MaintenanceError("Selection does not belong to this target.")
        if value["channel"] == "beta":
            self.verify_beta(value["sha"], value["manifest"])
        return value

    def verify_beta(self, sha, expected):
        pins = self.config.get("beta_manifests", {})
        if (
            not self.target
            or not SHA.fullmatch(sha)
            or not re.fullmatch("[a-f0-9]{64}", expected)
            or pins.get(sha) != expected
        ):
            raise MaintenanceError("This exact beta package is not allowed on this target.")
        root = self.releases / sha
        verify_install(root, sha)
        if root.resolve() != root or db_digest(root / MANIFEST) != expected:
            raise MaintenanceError("The selected beta package changed.")

    def failure_path(self, ticket):
        # A replacement run for identical installed bytes cannot clear a failed build.
        identity = [
            ticket.get("target"),
            ticket.get("channel", "main"),
            ticket["sha"],
            ticket["manifest"],
        ]
        return self.control / ("failed-release-" + digest(json.dumps(identity).encode()) + ".json")

    def remember_failure(self, ticket):
        path = self.failure_path(ticket)
        if not path.exists():
            write_json(path, ticket | {"failed": True})

    def clear_intent(self):
        path = self.control / "queued-release.json"
        if path.is_file():
            previous = json.loads(path.read_bytes())
            if previous.get("failed"):
                self.remember_failure(previous)
        write_json(path, {})

    def select(self, channel, sha=None):
        if not self.target or channel not in ("main", "beta", "paused"):
            raise MaintenanceError("A configured target is required.")
        if channel == "main" and self.config.get("allow_main", True) is not True:
            raise MaintenanceError("MAIN is not allowed on this target.")
        with queue_lock(self.control / "queue.lock") as locked:
            if not locked or self.gate.status()["reservation"]:
                raise MaintenanceError("Maintenance in progress.")
            choice = {"target": self.target, "channel": channel}
            if channel == "beta":
                expected = self.config.get("beta_manifests", {}).get(sha, "")
                self.verify_beta(sha, expected)
                choice.update(sha=sha, manifest=expected)
            # Invalidate any previous intent before changing selection. Never arm.
            self.clear_intent()
            write_json(self.selection, choice)
            return choice

    def authorized(self, pair):
        # No trusted host verifier is distributed with the repository.
        return False

    def review(self, ticket):
        pair = transition_preflight(self.control, self.releases, ticket["sha"], ticket["manifest"])
        if pair["state"] != "waiting-for-authorization":
            return pair
        if self.authorized(ticket | pair) is not True:
            if pair.get("launcher_blocker"):
                pair["action"] = "Ask the host owner to reconcile the missing module before review."
            return pair
        reason = self.gate.preview_quiet(self.window)
        return pair | {
            "state": "waiting-for-vacancy" if reason else "ready-for-final-checks",
            "reason": reason,
            "action": "Wait for continuous quiet and drained writers."
            if reason
            else "Revalidate at native cutover.",
        }

    def update_status(self):
        status = self._status()
        status.setdefault(
            "action",
            {
                "already-running": "No change needed.",
                "maintenance-in-progress": "Wait for the current attempt.",
            }.get(status["state"]),
        )
        status["blocker"] = (
            None
            if status["state"] in ("already-running", "ready-for-final-checks")
            else status["state"]
        )
        status["diagnostic"] = status.get("reason") or status["state"]
        return status

    def _status(self):
        summary = {"target": self.target, "channel": None, "running": None, "staged": None}
        try:
            state = self.gate.status()
            if state["fresh"] and state["pid"] and alive(state["pid"]):
                summary["running"] = state["sha"]
            choice = self.selected()
            summary.update(channel=choice["channel"])
            if choice["channel"] == "paused":
                return summary | {"state": "paused", "action": "Select main or an allowed beta."}
            if choice["channel"] == "beta":
                ticket = choice
            elif self.staged.exists():
                ticket = json.loads(self.staged.read_bytes())
                if ticket["target"] != self.target:
                    raise MaintenanceError("Staged target changed.")
            else:
                return summary | {
                    "state": "nothing-staged",
                    "action": "Stage a verified MAIN release.",
                }
            summary["staged"] = ticket["sha"]
            if ticket.get("restage"):
                return summary | {
                    "state": "restage-required",
                    "reason": ticket["restage"],
                    "action": "Stage current MAIN again.",
                }
            result = self.review(ticket)
            if choice["channel"] == "beta" and result["state"] in (
                "waiting-for-authorization",
                "waiting-for-vacancy",
                "ready-for-final-checks",
            ):
                result = result | {
                    "state": "beta-selected",
                    "reason": "beta-cutover-unavailable",
                    "action": "Keep staged until the trusted beta transition is qualified.",
                }
            queued = self.control / "queued-release.json"
            if self.failure_path(ticket).exists() or (
                queued.exists() and json.loads(queued.read_bytes()) == ticket | {"failed": True}
            ):
                return summary | {
                    "state": "apply-failed-review-required",
                    "action": "Review the failed attempt and restore evidence.",
                }
            return summary | result
        except (MaintenanceError, OSError, ValueError, KeyError, TypeError, sqlite3.Error):
            return summary | {
                "state": "control-unverified",
                "action": "Check target, policy and installed package.",
            }

    def env(self, sha, reservation):
        release = self.releases / sha
        result = os.environ | {
            "HARPY_ACTIVITY_BUILD_SHA": sha,
            "HARPY_ACTIVITY_GATE": str(self.gate.path),
            "HARPY_ACTIVITY_ENGINE_ROOT": str(release),
            "HARPY_ACTIVITY_RUNTIME_ROOT": str(self.runtime),
            "HARPY_ACTIVITY_RELEASE_ROOT": str(release),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        result.pop("HARPY_ACTIVITY_RESERVATION", None)
        # Do not let an ambient checkout or unittest path supply a serviced module.
        result.pop("PYTHONPATH", None)
        result.pop("PYTHONSAFEPATH", None)
        if reservation is not None:
            result["HARPY_ACTIVITY_RESERVATION"] = reservation
        return result

    def start(self, sha, key) -> int:
        output = subprocess.check_output(
            self.config["start"],
            cwd=self.control,
            env=self.env(sha, key),
            stdin=subprocess.DEVNULL,
            timeout=60,
        )
        result = json.loads(output)
        if result == {"started": False}:
            raise LaunchNotStarted("The candidate task stopped without an Activity process.")
        pid = result["pid"]
        if type(pid) is not int or pid <= 0:
            raise MaintenanceError("Launcher did not report the exact Activity PID.")
        return pid

    def stop(self, pid):
        result = subprocess.run(
            self.config["stop"],
            cwd=self.control,
            env=os.environ | {"HARPY_ACTIVITY_EXPECT_PID": str(pid)},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            check=True,
            timeout=60,
        )
        if result.stdout.strip() == b'{"stopped":false}':
            raise StopNotAttempted("The adapter refused the update before stopping the Activity.")
        wait_for(lambda: not alive(pid))

    def ready(self, sha, key, pid, *, prior_epoch):
        def ready():
            if not alive(pid):
                raise MaintenanceError("The reported Activity is not running.")
            state = self.gate.status()
            if not (
                state["fresh"]
                and state["sha"] == sha
                and state["pid"] == pid
                and state["epoch"] != prior_epoch
            ):
                return None
            current = self.gate.recheck(key, sha=sha, epoch=state["epoch"], before_stop=False)
            if self.gate.campaign_storage(current["epoch"]).root != self.runtime:
                raise MaintenanceError("The starting Activity uses a different campaign runtime.")
            return current

        return wait_for(ready)["epoch"]

    def verified_backup(self, current, candidate, epoch, record):
        storage = self.gate.campaign_storage(epoch)
        if (
            storage.root != self.runtime
            or (storage.database is not None and not storage.database.is_relative_to(self.runtime))
            or (storage.database is None and storage.registry is None)
        ):
            raise MaintenanceError("The running Activity uses an unaccounted campaign runtime.")
        required = (
            {storage.database.relative_to(self.runtime).as_posix()} if storage.database else set()
        )
        if storage.registry is not None:
            if storage.registry != self.runtime / "activity-campaigns.sqlite3":
                raise MaintenanceError(
                    "The running Activity uses an unaccounted campaign registry."
                )
            required.add(storage.registry.relative_to(self.runtime).as_posix())

        before = source_checksums(self.runtime)
        timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        checkpoint = record / ("backup-" + timestamp)
        manifest_sha = backup(
            self.runtime, checkpoint, previous=current, candidate=candidate, required=required
        )
        with TemporaryDirectory(prefix="verify-", dir=record) as temporary:
            restored = Path(temporary) / "runtime"
            restored.mkdir(mode=0o700)
            manifest = restore(
                restored, checkpoint, restored.parent / "quarantine", manifest_sha=manifest_sha
            )
            expected = {name for name in before if not name.lower().endswith(SIDECARS)}
            if (
                manifest["source_release"] != current
                or manifest["target_release"] != candidate
                or manifest["stores"].keys() != expected
            ):
                raise MaintenanceError("The backup does not cover the original runtime inventory.")
            env = self.env(current, None)
            env.pop("HARPY_ACTIVITY_GATE")
            env["HARPY_ACTIVITY_RUNTIME_ROOT"] = str(restored)
            verification = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(self.releases / current / "harpy-activity-lab" / "mission_lab.py"),
                    "--verify-restored-runtime",
                    str(self.runtime),
                ],
                cwd=self.control,
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                check=True,
                timeout=120,
            )
            if json.loads(verification.stdout) != {"verified_build": current}:
                raise MaintenanceError("The current release did not verify the restored stores.")
            verify_store_checksums(restored, manifest["stores"])
            verify_store_checksums(checkpoint / "stores", manifest["stores"])
        if db_digest(checkpoint / "backup.json") != manifest_sha:
            raise MaintenanceError("The backup manifest changed during verification.")
        if source_checksums(self.runtime) != before:
            raise MaintenanceError("Campaign stores changed during backup verification.")
        return checkpoint, manifest_sha

    def revalidate_main(self, ticket, pair, api):
        repository = self.config["repository"]
        try:
            sha, run, artifact = release_evidence(repository, api=api)
            receipt = release_receipt(repository, sha, run, artifact, ticket["manifest"])
            # The ref can advance during the jobs and artifact queries.
            head = json.loads(api(f"repos/{repository}/git/ref/heads/main"))["object"]["sha"]
        except (KeyError, TypeError, ValueError, OSError, RuntimeError, subprocess.SubprocessError):
            raise WaitingForActivity("release-evidence-unavailable") from None
        if head != sha or sha != ticket["sha"] or receipt != ticket["receipt"]:
            raise WaitingForActivity("release-evidence-changed")
        for build, expected in (
            (pair["serving"], pair["rollback_manifest"]),
            (sha, receipt["manifest"]),
        ):
            root = self.releases / build
            verify_install(root, build)
            if root.resolve() != root or db_digest(root / MANIFEST) != expected:
                raise MaintenanceError("Release changed before stop.")
        if (
            self.selected() != {"target": self.target, "channel": "main"}
            or json.loads(self.staged.read_bytes()) != ticket
            or json.loads((self.control / "queued-release.json").read_bytes()) != ticket
            or json.loads(self.pointer.read_bytes())["sha"] != pair["serving"]
            or self.failure_path(ticket).exists()
        ):
            raise WaitingForActivity("release-evidence-changed")
        if self.authorized(ticket | pair) is not True:
            raise WaitingForActivity("authorization-unverified")

    def apply(self, sha, *, quiet_seconds=180, ticket=None, current_main=None, api=gh):
        if self.target:
            if (
                not ticket
                or ticket["sha"] != sha
                or ticket.get("target") != self.target
                or ticket.get("channel") != "main"
                or self.failure_path(ticket).exists()
                or ticket != json.loads(self.staged.read_bytes())
                or self.selected()["channel"] != "main"
            ):
                raise MaintenanceError("A qualified MAIN ticket is required.")
            quiet_seconds = self.window
            pair = self.review(ticket)
            if pair["state"] != "ready-for-final-checks":
                raise WaitingForActivity(pair.get("reason") or pair["state"])
        if not (self.control / "enable-auto-apply").is_file():
            raise MaintenanceError("Automatic apply is disabled. Staging is still available.")
        if not SHA.fullmatch(sha):
            raise ValueError("Apply requires the exact verified main SHA.")
        verify_install(self.releases / sha, sha)
        current = json.loads(self.pointer.read_bytes())["sha"]
        if not SHA.fullmatch(current):
            raise ValueError("Recover the exact currently installed release pointer.")
        verify_install(self.releases / current, current)
        if self.target and pair["serving"] != current:
            raise MaintenanceError("Serving release changed.")
        claim = self.gate.reserve(sha, quiet_seconds, current=current)
        if claim is None:
            return "already-running"
        key, previous_pid, previous_epoch = claim.key, claim.pid, claim.epoch
        record = self.control / ("attempt-" + key)
        status = {
            "previous": current,
            "candidate": sha,
            "pid": previous_pid,
            "epoch": previous_epoch,
        }
        failure_phase = "deferred"
        try:
            if self.target and (pair["serving_epoch"], pair["serving_pid"]) != (
                previous_epoch,
                previous_pid,
            ):
                raise WaitingForActivity("release-evidence-changed")
            record.mkdir(mode=0o700)
            write_json(record / "status.json", status | {"phase": "reserved"})
            self.gate.recheck(key, sha=current, epoch=previous_epoch)
            failure_phase = "backup-failed"
            checkpoint, manifest_sha = self.verified_backup(current, sha, previous_epoch, record)
            status.update(backup=checkpoint.name, manifest_sha256=manifest_sha)
            failure_phase = "deferred"
            write_json(record / "status.json", status | {"phase": "stopping"})
            if self.target:
                if current_main is not None and current_main() != sha:
                    raise WaitingForActivity("main-advanced")
                self.revalidate_main(ticket, pair, api)
            TaskLaunch(self).authorize_stop(previous_pid)
            final = self.gate.recheck(key, sha=current, epoch=previous_epoch)
            if final["pid"] != previous_pid:
                raise MaintenanceError("Serving process changed before shutdown.")
            if not (self.control / "enable-auto-apply").is_file():
                raise MaintenanceError("Automatic apply was disabled before stop.")
            if not alive(previous_pid):
                raise MaintenanceError("The reserved Activity process exited before shutdown.")
        except BaseException as error:
            self.gate.defer_before_stop(claim)
            if record.is_dir():
                with suppress(OSError):
                    write_json(record / "status.json", status | {"phase": failure_phase})
            if (
                failure_phase == "backup-failed"
                and isinstance(error, Exception)
                and not isinstance(error, MaintenanceError)
            ):
                raise MaintenanceError(
                    "Campaign backup or restore verification failed before shutdown."
                ) from None
            raise
        try:
            self.stop(previous_pid)
            self.gate.record_stopped(key, previous_pid)
        except StopNotAttempted:
            try:
                if not alive(previous_pid):
                    raise MaintenanceError("The original Activity is no longer running.")
                # The bridge proved no stop was attempted. Changed presence
                # must defer this ticket, not strand an untouched reservation.
                waiting = self.gate.waiting_reason(
                    self.gate.status() | {"reservation": None}, quiet_seconds
                )
                self.gate.defer_before_stop(claim)
            except Exception:
                with suppress(OSError):
                    write_json(record / "status.json", status | {"phase": "manual-recovery"})
                raise MaintenanceError(
                    "Cannot verify the original Activity after the stop refusal."
                ) from None
            with suppress(OSError):
                write_json(record / "status.json", status | {"phase": "deferred"})
            if waiting:
                raise WaitingForActivity(waiting) from None
            raise
        except Exception:
            with suppress(OSError):
                write_json(record / "status.json", status | {"phase": "manual-recovery"})
            raise MaintenanceError(
                "Cannot verify Activity shutdown. Maintenance is closed."
            ) from None
        candidate_pid = None
        starting = False
        try:
            write_json(self.pointer, {"sha": sha})
            write_json(record / "status.json", status | {"phase": "switching"})
            # A separately verified migration wrapper may operate only on this quiesced runtime.
            if self.config.get("migrate"):
                subprocess.run(
                    self.config["migrate"],
                    cwd=self.control,
                    env=self.env(sha, key),
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    check=True,
                    timeout=600,
                )
            starting = True
            candidate_pid = self.start(sha, key)
            new_epoch = self.ready(sha, key, candidate_pid, prior_epoch=previous_epoch)
            self.gate.reopen(key, sha=sha, epoch=new_epoch)
        except Exception as error:
            if starting and candidate_pid is None and not isinstance(error, LaunchNotStarted):
                # The launcher may have spawned a process before failing to report it.
                # Do not overwrite databases under an unproved process. Recover locally.
                with suppress(OSError):
                    write_json(record / "status.json", status | {"phase": "manual-recovery"})
                raise MaintenanceError(
                    "Cannot prove the candidate stopped. Maintenance is closed."
                ) from None
            try:
                if candidate_pid:
                    if alive(candidate_pid):
                        state = self.gate.status()
                        write_json(
                            record / "status.json",
                            status
                            | {
                                "phase": "stopping-candidate",
                                "candidate_epoch": state["epoch"],
                                "candidate_pid": candidate_pid,
                            },
                        )
                        self.stop(candidate_pid)
                    self.gate.record_stopped(key, candidate_pid)
                verify_install(self.releases / current, current)
                restore(
                    self.runtime, checkpoint, record / "failed-stores", manifest_sha=manifest_sha
                )
                write_json(self.pointer, {"sha": current})
                write_json(
                    record / "status.json",
                    status | {"phase": "restored", "restored_epoch": self.gate.status()["epoch"]},
                )
                restored_pid = self.start(current, key)
                recovered = self.ready(current, key, restored_pid, prior_epoch=previous_epoch)
                self.gate.reopen(key, sha=current, epoch=recovered)
            except Exception:
                with suppress(OSError):
                    write_json(record / "status.json", status | {"phase": "manual-recovery"})
                raise MaintenanceError(
                    "Rollback could not be verified. Maintenance is closed."
                ) from None
            write_json(record / "status.json", status | {"phase": "rolled-back", "sha": current})
            raise MaintenanceError(
                "Candidate failed. The previous build and data were restored."
            ) from None
        write_json(record / "status.json", status | {"phase": "applied", "sha": sha})
        return "applied"

    @property
    def apply_enabled(self) -> bool:
        return (self.control / "enable-auto-apply").is_file()

    def queue_stage(self, *, enqueue: bool, api=None):
        """Verify and record an exact main artifact. No service operation runs here."""
        with queue_lock(self.control / "queue.lock") as locked:
            if not locked:
                return {"state": "maintenance-in-progress"}
            choice = self.selected()
            if choice["channel"] != "main":
                return self.update_status()
            queued = self.control / "queued-release.json"
            # An interrupted or failed new verification cannot silently reauthorise old main.
            if enqueue:
                self.clear_intent()
            try:
                kwargs = {"api": api} if api is not None else {}
                if self.target:
                    receipt = {}
                    kwargs["receipt"] = receipt
                sha, install = stage_main(self.config["repository"], self.releases, **kwargs)
            except EvidencePending as error:
                return {"main_sha": error.sha, "state": "waiting-for-exact-release-ci"}
            enabled = enqueue and self.apply_enabled
            ticket = {"sha": sha, "manifest": db_digest(install / MANIFEST)}
            if self.target:
                if (
                    receipt["sha"] != sha
                    or receipt["manifest"] != ticket["manifest"]
                    or receipt["repository"] != self.config["repository"]
                ):
                    raise MaintenanceError("Staged receipt changed.")
                ticket.update(target=self.target, channel="main", receipt=receipt)
                write_json(self.staged, ticket)
            if self.failure_path(ticket).exists():
                return {"main_sha": sha, "state": "apply-failed-review-required"}
            if enabled:
                write_json(queued, ticket)
            return {
                "main_sha": sha,
                "state": "staged-queued" if enabled else "staged-not-applied",
            }

    def queue_once(self, *, current_main=None, api=gh):
        """Evaluate presence first; optionally confirm a still-current candidate before apply."""
        with queue_lock(self.control / "queue.lock") as locked:
            if not locked:
                return {"state": "maintenance-in-progress"}
            if self.selected()["channel"] != "main":
                return self.update_status()
            path = self.control / "queued-release.json"
            result = {"state": "no-queued-release"}
            if not self.apply_enabled:
                result["state"] = "apply-disabled"
            elif path.is_file() and (ticket := json.loads(path.read_bytes())):
                sha = ticket.get("sha", "")
                try:
                    if not SHA.fullmatch(sha) or db_digest(
                        self.releases / sha / MANIFEST
                    ) != ticket.get("manifest"):
                        raise ValueError
                    result["main_sha"] = sha
                    if ticket.get("failed") or self.failure_path(ticket).exists():
                        result["state"] = "apply-failed-review-required"
                    elif self.gate.status()["reservation"]:
                        result["state"] = "maintenance-in-progress"
                    elif self.target or "target" in ticket:
                        if (
                            not self.target
                            or ticket.get("target") != self.target
                            or ticket.get("channel") != "main"
                            or ticket != json.loads(self.staged.read_bytes())
                        ):
                            raise MaintenanceError("Re-stage this target.")
                        plan = self.review(ticket)
                        result.update(plan)
                        if plan["state"] == "already-running":
                            write_json(path, {})
                        elif plan["state"] == "ready-for-final-checks":
                            head = (
                                current_main()
                                if current_main
                                else release_evidence(self.config["repository"], api=api)[0]
                            )
                            if head != sha:
                                write_json(path, {})
                                raise WaitingForActivity("main-advanced")
                            result["state"] = self.apply(
                                sha, ticket=ticket, current_main=current_main, api=api
                            )
                            write_json(path, {})
                    else:
                        quiet = self.config.get("quiet_seconds", 180)
                        state = self.gate.status()
                        wait = self.gate.waiting_reason(state, quiet)
                        if wait and (state["sha"] != sha or not state["fresh"]):
                            raise WaitingForActivity(wait)
                        if current_main is not None and state["sha"] != sha:
                            if sha != current_main():
                                write_json(path, {})
                                raise WaitingForActivity("main-advanced")
                        result["state"] = self.apply(sha, quiet_seconds=quiet)
                        write_json(path, {})
                except WaitingForActivity as error:
                    if self.target and error.reason in (
                        "main-advanced",
                        "release-evidence-changed",
                        "release-evidence-unavailable",
                    ):
                        if self.staged.exists() and json.loads(self.staged.read_bytes()) == ticket:
                            write_json(self.staged, ticket | {"restage": error.reason})
                        self.clear_intent()
                        result.update(
                            state="restage-required",
                            reason=error.reason,
                            action="Stage current MAIN again.",
                        )
                    else:
                        result.update(state="queued-waiting", reason=error.reason)
                except (
                    MaintenanceError,
                    OSError,
                    KeyError,
                    ValueError,
                    TypeError,
                    sqlite3.Error,
                    subprocess.SubprocessError,
                ):
                    result["state"] = "apply-failed-review-required"
                    if "sha" in ticket and "manifest" in ticket:
                        self.remember_failure(ticket)
                    write_json(path, ticket | {"failed": True})
            status = self.control / "queue-status.json"
            recorded = json.loads(status.read_bytes()) if status.is_file() else {}
            if result["state"] == "no-queued-release" and recorded.get("state") in (
                "applied",
                "already-running",
            ):
                return recorded
            if recorded != result:
                write_json(status, result)
            return result

    def watch_queue(self, *, current_main=None, api=gh):
        with queue_lock(self.control / "watch.lock") as locked:
            if not locked:
                return
            while self.apply_enabled:
                try:
                    result = self.queue_once(current_main=current_main, api=api)
                    if result["state"] in (
                        "waiting-for-authorization",
                        "paused",
                        "beta-selected",
                        "candidate-unverified",
                        "restage-required",
                        "apply-failed-review-required",
                    ):
                        return
                except (MaintenanceError, OSError, KeyError, ValueError, TypeError, sqlite3.Error):
                    # A broken control store is never treated as an empty Activity.
                    with suppress(OSError):
                        write_json(
                            self.control / "queue-status.json", {"state": "control-unavailable"}
                        )
                sleep(2)


class TaskLaunch:
    """Hand a reserved launch to an existing Windows task with no inherited environment."""

    def __init__(self, host: Host):
        self.host = host
        self.intent = host.control / "task-launch.json"

    def verified_attempt(self, reservation, *, verify_files=False):
        if not re.fullmatch(r"[a-f0-9]{32}", reservation or ""):
            raise MaintenanceError("The task operation requires the active reservation.")
        try:
            directory = self.host.control / ("attempt-" + reservation)
            status_path = directory / "status.json"
            if status_path.resolve(strict=True) != status_path:
                raise ValueError("Linked attempt status.")
            attempt = json.loads(status_path.read_bytes())
            if not re.fullmatch(r"backup-\d{8}T\d{12}Z", attempt["backup"]):
                raise ValueError("Invalid backup path.")
            checkpoint = directory / attempt["backup"]
            manifest = verified_manifest(checkpoint, attempt["manifest_sha256"])
            if (manifest["source_release"], manifest["target_release"]) != (
                attempt["previous"],
                attempt["candidate"],
            ):
                raise ValueError("The backup is for another release.")
            if verify_files:
                verify_store_checksums(checkpoint / "stores", manifest["stores"])
            return attempt
        except (KeyError, OSError, TypeError, ValueError, MaintenanceError):
            raise MaintenanceError("The task operation requires its verified backup.") from None

    def authorize_stop(self, pid):
        state = self.host.gate.status()
        key = state["reservation"]
        attempt = self.verified_attempt(key)
        if attempt["phase"] == "stopping":
            current = attempt["previous"], attempt["epoch"], attempt["pid"]
            if self.verified_attempt(key, verify_files=True) != attempt:
                raise MaintenanceError("The verified backup approval changed before stop.")
            state = self.host.gate.recheck(key, sha=current[0], epoch=current[1])
            if not (self.host.control / "enable-auto-apply").is_file():
                raise MaintenanceError("Automatic apply was disabled before stop.")
        elif attempt["phase"] == "stopping-candidate":
            current = attempt["candidate"], attempt["candidate_epoch"], attempt["candidate_pid"]
        else:
            raise MaintenanceError("The update has not authorized a service stop.")
        if (
            (state["sha"], state["epoch"], state["pid"]) != current
            or pid != state["pid"]
            or state["inflight"]
            or json.loads(self.host.pointer.read_bytes())["sha"] != state["sha"]
        ):
            raise MaintenanceError("The backup approval does not match the service to stop.")
        return state

    def launch_approval(self, state, sha, verified):
        attempt = self.verified_attempt(state["reservation"])
        if attempt != verified:
            raise MaintenanceError("The verified backup approval changed before launch.")
        if state["ready"] is not None or state["active"] or state["unknown"] or state["inflight"]:
            raise MaintenanceError("The previous Activity shutdown has not been confirmed.")
        phase = attempt["phase"]
        if phase == "switching":
            allowed = sha == attempt["candidate"] and (
                state["sha"],
                state["epoch"],
                state["pid"],
            ) == (attempt["previous"], attempt["epoch"], attempt["pid"])
        elif phase == "restored":
            allowed = (
                sha == attempt["previous"]
                and state["epoch"] == attempt["restored_epoch"]
                and state["sha"] in (attempt["previous"], attempt["candidate"])
            )
        else:
            allowed = False
        if not allowed:
            raise MaintenanceError("The launch does not match the verified update or restore.")
        return {"attempt_phase": phase, "manifest_sha256": attempt["manifest_sha256"]}

    def prepare(self, sha, reservation, *, cancel=False):
        if not SHA.fullmatch(sha or "") or not re.fullmatch(r"[a-f0-9]{32}", reservation or ""):
            raise MaintenanceError("The scheduled launch requires the active reservation.")
        if json.loads(self.host.pointer.read_bytes())["sha"] != sha:
            raise MaintenanceError("The scheduled launch does not match the active pointer.")
        verified = self.verified_attempt(reservation, verify_files=True) if not cancel else None
        with self.host.gate.transaction() as db:
            state = self.host.gate._status(db)
            if state["reservation"] != reservation:
                raise MaintenanceError("The scheduled launch cannot use this reservation.")
            record = {"sha": sha, "reservation": reservation, "previous_epoch": state["epoch"]}
            if verified is not None:
                record.update(self.launch_approval(state, sha, verified))
            write_json(self.intent, record | {"phase": "cancelled" if cancel else "pending"})
            return record

    def claim(self):
        launcher = Path(self.host.config["private_launcher"]).resolve(strict=True)
        if launcher.suffix.lower() != ".ps1" or (
            db_digest(launcher) != self.host.config["private_launcher_sha256"].lower()
        ):
            raise MaintenanceError("The private launcher no longer matches the reviewed copy.")
        sha = json.loads(self.host.pointer.read_bytes())["sha"]
        if not SHA.fullmatch(sha):
            raise MaintenanceError("The active release pointer is invalid.")
        root = self.host.releases / sha
        verify_install(root, sha)
        reservation = self.host.gate.status()["reservation"]
        verified = self.verified_attempt(reservation, verify_files=True) if reservation else None
        with self.host.gate.transaction() as db:
            state = self.host.gate._status(db)
            if json.loads(self.host.pointer.read_bytes())["sha"] != sha:
                raise MaintenanceError("The active pointer changed during launcher verification.")
            key = state["reservation"]
            if key != reservation:
                raise MaintenanceError("The active maintenance reservation changed before launch.")
            if state["fresh"]:
                raise MaintenanceError("An Activity process still owns this launch gate.")
            if not key and state["sha"] not in (None, sha):
                raise MaintenanceError("An ordinary restart must use the previous release.")
            if verified is not None:
                try:
                    saved = json.loads(self.intent.read_bytes())
                except (OSError, ValueError):
                    raise MaintenanceError(
                        "No current reserved launch for the Activity task."
                    ) from None
                if (
                    saved["phase"] != "pending"
                    or saved["sha"] != sha
                    or saved["reservation"] != key
                    or saved["previous_epoch"] != state["epoch"]
                    or state["inflight"]
                ):
                    raise MaintenanceError("No current reserved launch for the Activity task.")
                approval = self.launch_approval(state, sha, verified)
                if any(saved.get(field) != value for field, value in approval.items()):
                    raise MaintenanceError("The verified backup approval changed before launch.")
                write_json(self.intent, saved | {"phase": "claimed"})
        return {
            "sha": sha,
            "reservation": key,
            "release": str(root),
            "runtime": str(self.host.runtime),
            "gate": str(self.host.gate.path),
            "launcher": str(launcher),
        }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--control", required=True, type=Path)
    parser.add_argument(
        "operation",
        choices=(
            "check",
            "status",
            "select-beta",
            "cancel",
            "select-main",
            "stage",
            "transition-preflight",
            "apply-verified-main",
            "apply-queued-once",
            "watch-queue",
            "confirm-empty",
            "task-state",
            "task-stop-proof",
            "task-prepare",
            "task-cancel",
            "task-claim",
        ),
    )
    parser.add_argument("--sha")
    parser.add_argument("--manifest-sha256")
    args = parser.parse_args()
    if args.operation == "transition-preflight":
        if not args.sha or not args.manifest_sha256:
            parser.error("transition-preflight requires --sha and --manifest-sha256.")
    elif args.operation == "select-beta":
        if not args.sha or args.manifest_sha256:
            parser.error("select-beta requires only --sha.")
    elif args.sha or args.manifest_sha256:
        parser.error("--sha and --manifest-sha256 are only for transition-preflight.")
    config = json.loads((args.control / "host.json").read_bytes())
    if args.operation == "transition-preflight":
        print(
            json.dumps(
                transition_preflight(
                    args.control, Path(config["releases"]), args.sha, args.manifest_sha256
                )
            )
        )
        return
    if args.operation == "check":
        try:
            sha, _, _ = release_evidence(config["repository"])
            print(json.dumps({"main_sha": sha, "state": "eligible-dry-run"}))
        except EvidencePending as error:
            print(json.dumps({"main_sha": error.sha, "state": "waiting-for-exact-release-ci"}))
        return
    host = Host(args.control, config)
    if args.operation in ("status", "select-beta", "cancel", "select-main"):
        if args.operation != "status":
            host.select(
                {"select-beta": "beta", "cancel": "paused", "select-main": "main"}[args.operation],
                args.sha,
            )
        print(json.dumps(host.update_status()))
    elif args.operation == "confirm-empty":
        host.gate.confirm_empty()
    elif args.operation == "task-state":
        print(json.dumps(host.gate.status()))
    elif args.operation == "task-stop-proof":
        pid = os.getenv("HARPY_ACTIVITY_EXPECT_PID", "")
        if not re.fullmatch(r"[1-9][0-9]*", pid):
            raise MaintenanceError("The stop requires a verified Activity PID.")
        print(json.dumps(TaskLaunch(host).authorize_stop(int(pid))))
    elif args.operation == "task-claim":
        print(json.dumps(TaskLaunch(host).claim()))
    elif args.operation in ("task-prepare", "task-cancel"):
        print(
            json.dumps(
                TaskLaunch(host).prepare(
                    os.getenv("HARPY_ACTIVITY_BUILD_SHA"),
                    os.getenv("HARPY_ACTIVITY_RESERVATION"),
                    cancel=args.operation == "task-cancel",
                )
            )
        )
    elif args.operation == "watch-queue":
        host.watch_queue()
    elif args.operation == "apply-queued-once":
        print(json.dumps(host.queue_once()))
    else:
        print(json.dumps(host.queue_stage(enqueue=args.operation == "apply-verified-main")))


if __name__ == "__main__":
    main()
