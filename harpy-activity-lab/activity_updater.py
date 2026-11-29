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
import subprocess
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from uuid import uuid4
from zipfile import ZipFile

from activity_maintenance import SHA, Gate, MaintenanceError
from activity_release import digest, stage, verify_install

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
DATABASE_SUFFIXES = {".db", ".sqlite", ".sqlite3"}
SIDECARS = ("-journal", "-wal", "-shm")


class EvidencePending(MaintenanceError):
    def __init__(self, sha):
        self.sha = sha
        super().__init__("The current main revision has no completed full release evidence.")


class LaunchNotStarted(MaintenanceError):
    """The host adapter proved the scheduler did not leave a candidate process."""


def verified_run(run, jobs, *, repository: str, sha: str) -> None:
    if (
        not SHA.fullmatch(sha)
        or run.get("path") != WORKFLOW
        or run.get("event") != "push"
        or run.get("head_branch") != "main"
        or run.get("head_sha") != sha
        or (run.get("head_repository") or {}).get("full_name") != repository
        or run.get("status") != "completed"
        or run.get("conclusion") != "success"
    ):
        raise MaintenanceError("There is no successful full release run for this main SHA.")
    for name, steps in REQUIRED.items():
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
            raise MaintenanceError(f"Missing full verification steps for {name}.")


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
        api(
            prefix + "/actions/workflows/activity-release.yml/runs"
            f"?branch=main&event=push&head_sha={sha}"
        )
    )["workflow_runs"]
    if not runs:
        raise EvidencePending(sha)
    # Never fall back to an earlier run/attempt if the latest attempt failed.
    run = max(runs, key=lambda row: (row["run_number"], row["run_attempt"]))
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


def stage_main(repository: str, releases: Path, *, api=gh) -> tuple[str, Path]:
    sha, _, artifact = release_evidence(repository, api=api)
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
        result = stage(bundle, releases, sha)
    # If main moved during download, leave this immutable artifact staged but do not apply it.
    if sha != json.loads(api(prefix + "/git/ref/heads/main"))["object"]["sha"]:
        raise MaintenanceError("Main moved while staging. Wait for its new verified package.")
    return sha, result


def write_json(path: Path, value) -> None:
    temporary = path.with_name(f".{path.name}-{uuid4().hex}.tmp")
    with temporary.open("x", encoding="utf-8") as file:
        json.dump(value, file, sort_keys=True)
        file.flush()
        os.fsync(file.fileno())
    temporary.replace(path)


def database_files(runtime: Path, *, restoring=False) -> dict[str, Path]:
    found = {}
    for path in runtime.rglob("*"):
        if path.is_symlink() or path.resolve() != path:
            raise MaintenanceError("Review linked paths before installing automatically.")
        if not path.is_file():
            continue
        suffix = next((ext for ext in SIDECARS if path.name.endswith(ext)), "")
        database = path.with_name(path.name.removesuffix(suffix)) if suffix else path
        if database.suffix.lower() in DATABASE_SUFFIXES:
            if not restoring and not database.is_file():
                raise MaintenanceError("An Activity database sidecar has no matching store.")
            found[database.relative_to(runtime).as_posix()] = database
    if not restoring and not any(Path(name).name == "missions.sqlite3" for name in found):
        raise MaintenanceError("No actual campaign database is bound to this runtime.")
    return found


def db_digest(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def check_db(path: Path) -> None:
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise MaintenanceError("An Activity database failed integrity verification.")


def copy_verified(source: Path, target: Path, checksum: str) -> None:
    """Copy durable evidence to another volume without sacrificing the source."""
    with source.open("rb") as reader, target.open("xb") as writer:
        shutil.copyfileobj(reader, writer)
        writer.flush()
        os.fsync(writer.fileno())
    if db_digest(target) != checksum:
        raise MaintenanceError("The copied database does not match its source.")


def backup(runtime: Path, destination: Path) -> None:
    rows = {}
    destination.mkdir()
    for name, source in database_files(runtime).items():
        target = destination / "db" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with (
            closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as reader,
            closing(sqlite3.connect(target)) as writer,
        ):
            reader.backup(writer)
        check_db(target)
        rows[name] = db_digest(target)
    write_json(destination / "backup.json", rows)


def restore(runtime: Path, source: Path, quarantine: Path) -> None:
    rows = json.loads((source / "backup.json").read_bytes())
    for name, checksum in rows.items():
        copy = source / "db" / name
        if copy.resolve() != copy or not copy.is_relative_to(source / "db"):
            raise MaintenanceError("Unexpected backup path.")
        if db_digest(copy) != checksum:
            raise MaintenanceError("Preserved backup does not match before restore.")
        check_db(copy)
    paths = database_files(runtime, restoring=True)
    names = sorted(set(paths) | set(rows))
    originals = []
    replacements = {}
    try:
        # Preserve all failed contents and prepare every checked replacement before
        # touching a database. Control and runtime can be on different volumes.
        for name in names:
            live = runtime / name
            held = quarantine / name
            for suffix in ("", *SIDECARS):
                old = live.with_name(live.name + suffix)
                if old.exists():
                    held.parent.mkdir(parents=True, exist_ok=True)
                    copy_verified(old, held.with_name(held.name + suffix), db_digest(old))
                    originals.append(old)
            if name in rows:
                live.parent.mkdir(parents=True, exist_ok=True)
                temp = live.with_name(f".{live.name}-{uuid4().hex}.restore")
                replacements[live] = temp
                copy_verified(source / "db" / name, temp, rows[name])
                check_db(temp)
        for old in originals:
            if old not in replacements:
                old.unlink()
        for live, temp in replacements.items():
            temp.replace(live)
            check_db(live)
    finally:
        for temp in replacements.values():
            temp.unlink(missing_ok=True)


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
        subprocess.run(
            self.config["stop"],
            cwd=self.control,
            env=os.environ | {"HARPY_ACTIVITY_EXPECT_PID": str(pid)},
            stdin=subprocess.DEVNULL,
            check=True,
            timeout=60,
        )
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
            return self.gate.recheck(key, sha=sha)

        return wait_for(ready)["epoch"]

    def apply(self, sha, *, quiet_seconds=180):
        if not (self.control / "enable-auto-apply").is_file():
            raise MaintenanceError("Automatic apply is disabled. Staging is still available.")
        if not SHA.fullmatch(sha):
            raise ValueError("Apply requires the exact verified main SHA.")
        verify_install(self.releases / sha, sha)
        current = json.loads(self.pointer.read_bytes())["sha"]
        if not SHA.fullmatch(current):
            raise ValueError("Recover the exact currently installed release pointer.")
        verify_install(self.releases / current, current)
        claim = self.gate.reserve(sha, quiet_seconds, current=current)
        if claim is None:
            return "already-running"
        key, previous_pid, previous_epoch = claim.key, claim.pid, claim.epoch
        record = self.control / ("attempt-" + key)
        checkpoint = record / "backup"
        status = {"previous": current, "candidate": sha, "pid": previous_pid}
        try:
            record.mkdir()
            write_json(record / "status.json", status | {"phase": "reserved"})
            self.gate.recheck(key, sha=current, epoch=previous_epoch)
            write_json(record / "status.json", status | {"phase": "stopping"})
            self.gate.recheck(key, sha=current, epoch=previous_epoch)
            if not (self.control / "enable-auto-apply").is_file():
                raise MaintenanceError("Automatic apply was disabled before stop.")
        except Exception:
            self.gate.defer_before_stop(claim)
            raise
        self.stop(previous_pid)
        self.gate.record_stopped(key, previous_pid)
        try:
            backup(self.runtime, checkpoint)
        except Exception:
            pid = self.start(current, key)
            epoch = self.ready(current, key, pid, prior_epoch=previous_epoch)
            self.gate.reopen(key, sha=current, epoch=epoch)
            write_json(record / "status.json", status | {"phase": "checkpoint-failed"})
            raise
        candidate_pid = None
        starting = False
        try:
            write_json(self.pointer, {"sha": sha})
            write_json(
                record / "status.json",
                {
                    "phase": "switching",
                    "previous": current,
                    "candidate": sha,
                },
            )
            # A separately verified migration wrapper may operate only on this quiesced runtime.
            if self.config.get("migrate"):
                subprocess.run(
                    self.config["migrate"],
                    cwd=self.control,
                    env=self.env(sha, key),
                    stdin=subprocess.DEVNULL,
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
                write_json(
                    record / "status.json",
                    {
                        "phase": "manual-recovery",
                        "previous": current,
                        "candidate": sha,
                    },
                )
                raise MaintenanceError(
                    "Cannot prove the candidate stopped. Maintenance is closed."
                ) from None
            if candidate_pid:
                if alive(candidate_pid):
                    self.stop(candidate_pid)
                self.gate.record_stopped(key, candidate_pid)
            restore(self.runtime, checkpoint, record / "failed-databases")
            write_json(self.pointer, {"sha": current})
            restored_pid = self.start(current, key)
            recovered = self.ready(current, key, restored_pid, prior_epoch=previous_epoch)
            self.gate.reopen(key, sha=current, epoch=recovered)
            write_json(record / "status.json", {"phase": "rolled-back", "sha": current})
            raise MaintenanceError(
                "Candidate failed. The previous build and data were restored."
            ) from None
        write_json(record / "status.json", {"phase": "applied", "sha": sha})
        return "applied"


class TaskLaunch:
    """Hand a reserved launch to an existing Windows task with no inherited environment."""

    def __init__(self, host: Host):
        self.host = host
        self.intent = host.control / "task-launch.json"

    def prepare(self, sha, reservation, *, cancel=False):
        if not SHA.fullmatch(sha or "") or not re.fullmatch(r"[a-f0-9]{32}", reservation or ""):
            raise MaintenanceError("The scheduled launch requires the active reservation.")
        if json.loads(self.host.pointer.read_bytes())["sha"] != sha:
            raise MaintenanceError("The scheduled launch does not match the active pointer.")
        with self.host.gate.transaction() as db:
            state = self.host.gate._status(db)
            if state["reservation"] != reservation or (
                not cancel and (state["fresh"] or state["inflight"])
            ):
                raise MaintenanceError("The scheduled launch cannot use this reservation.")
            record = {"sha": sha, "reservation": reservation, "previous_epoch": state["epoch"]}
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
        with self.host.gate.transaction() as db:
            state = self.host.gate._status(db)
            if json.loads(self.host.pointer.read_bytes())["sha"] != sha:
                raise MaintenanceError("The active pointer changed during launcher verification.")
            key = state["reservation"]
            if state["fresh"]:
                raise MaintenanceError("An Activity process still owns this launch gate.")
            if key:
                saved = json.loads(self.intent.read_bytes())
                if (
                    saved["phase"] != "pending"
                    or saved["sha"] != sha
                    or saved["reservation"] != key
                    or saved["previous_epoch"] != state["epoch"]
                    or state["inflight"]
                ):
                    raise MaintenanceError("No current reserved launch for the Activity task.")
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
            "stage",
            "apply-verified-main",
            "confirm-empty",
            "task-state",
            "task-prepare",
            "task-cancel",
            "task-claim",
        ),
    )
    args = parser.parse_args()
    config = json.loads((args.control / "host.json").read_bytes())
    if args.operation == "check":
        try:
            sha, _, _ = release_evidence(config["repository"])
            print(json.dumps({"main_sha": sha, "state": "eligible-dry-run"}))
        except EvidencePending as error:
            print(json.dumps({"main_sha": error.sha, "state": "waiting-for-exact-full-ci"}))
        return
    host = Host(args.control, config)
    if args.operation == "confirm-empty":
        host.gate.confirm_empty()
    elif args.operation == "task-state":
        print(json.dumps(host.gate.status()))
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
    else:
        try:
            sha, _ = stage_main(config["repository"], host.releases)
            result = {"main_sha": sha, "state": "staged-not-applied"}
            if args.operation == "apply-verified-main":
                result["state"] = host.apply(sha, quiet_seconds=config.get("quiet_seconds", 180))
        except EvidencePending as error:
            result = {"main_sha": error.sha, "state": "waiting-for-exact-full-ci"}
        print(json.dumps(result))


if __name__ == "__main__":
    main()
