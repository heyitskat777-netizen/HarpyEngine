"""Offline updater tests. The recovery cases run the installed Activity executable."""

import errno
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from http.cookiejar import CookieJar
from pathlib import Path
from threading import Event
from time import time
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener
from uuid import uuid4
from zipfile import ZipFile

import activity_participants as discord_presence
import activity_updater as updater
import pytest
from activity_maintenance import HEADER, Gate, MaintenanceError, WaitingForActivity
from activity_release import MANIFEST, REQUIRED, SDK, digest, runtime_path
from activity_updater import (
    WORKFLOW,
    Host,
    LaunchNotStarted,
    TaskLaunch,
    stage_main,
    transition_preflight,
    verified_run,
    wait_for,
    write_json,
)

BASE, NEXT = "1" * 40, "2" * 40
ROOT = Path(__file__).resolve().parent.parent


def test_transition_preflight_is_advisory_and_binds_both_installs(tmp_path):
    control, releases = tmp_path / "control", tmp_path / "releases"
    control.mkdir()
    for sha in (BASE, NEXT):
        root = releases / sha
        for name in REQUIRED:
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(name.encode())
        write_json(
            root / MANIFEST,
            {"format": 1, "sha": sha, "files": {name: digest(name.encode()) for name in REQUIRED}},
        )
    write_json(control / "active.json", {"sha": BASE})
    manifest = releases / NEXT / MANIFEST
    expected = digest(manifest.read_bytes())

    def preflight():
        return transition_preflight(control, releases, NEXT, expected)

    assert preflight()["state"] == "serving-release-unverified"
    assert not (control / "maintenance.sqlite3").exists()

    gate = Gate(control / "maintenance.sqlite3")
    epoch = gate.start(BASE, os.getpid(), None)
    gate.heartbeat(epoch)
    before = gate.status()
    status = preflight()
    assert status == preflight()
    assert status["state"] == "waiting-for-authorization"
    assert status["serving"] == status["rollback"] == BASE
    assert status["candidate"] == NEXT and status["candidate_manifest"] == expected
    assert status["rollback_manifest"] == digest((releases / BASE / MANIFEST).read_bytes())
    assert before == gate.status()
    assert sorted(path.name for path in control.iterdir()) == ["active.json", "maintenance.sqlite3"]

    original = manifest.read_bytes()
    manifest.write_bytes(original + b"\n")
    assert preflight()["state"] == "candidate-unverified"
    manifest.write_bytes(original)
    write_json(control / "active.json", {"sha": NEXT})
    assert preflight()["state"] == "serving-release-unverified"


def evidence():
    run = {
        "path": WORKFLOW,
        "event": "push",
        "head_branch": "main",
        "head_sha": NEXT,
        "head_repository": {"full_name": "owner/repo"},
        "status": "completed",
        "conclusion": "success",
        "id": 15,
        "run_number": 5,
        "run_attempt": 2,
    }
    jobs = [
        {
            "name": name,
            "status": "completed",
            "conclusion": "success",
            "steps": [{"name": step, "conclusion": "success"} for step in steps],
        }
        for name, steps in updater.REQUIRED.items()
    ]
    return run, jobs


@pytest.mark.parametrize(
    "change", ("focused-only", "failed", "wrong-sha", "wrong-workflow", "skip")
)
def test_focused_failed_and_wrong_sha_evidence_are_not_deployable(change):
    run, jobs = evidence()
    if change == "focused-only":
        jobs.pop(1)
    if change == "failed":
        run["conclusion"] = "failure"
    if change == "wrong-sha":
        run["head_sha"] = BASE
    if change == "wrong-workflow":
        run["path"] = ".github/workflows/ci.yml"
    if change == "skip":
        jobs[1]["steps"][0]["conclusion"] = "skipped"
    with pytest.raises(MaintenanceError):
        verified_run(run, jobs, repository="owner/repo", sha=NEXT)


def test_stage_downloads_only_the_run_owned_sha_and_validates_hash(tmp_path):
    rows = {name: name.encode() for name in REQUIRED}
    wrapped = io.BytesIO()
    package = io.BytesIO()
    with ZipFile(package, "w") as file:
        for name, content in rows.items():
            file.writestr(name, content)
        file.writestr(
            MANIFEST,
            json.dumps(
                dict(
                    format=1,
                    sha=NEXT,
                    files={name: digest(value) for name, value in rows.items()},
                )
            ),
        )
    with ZipFile(wrapped, "w") as artifact:
        artifact.writestr(f"harpy-activity-{NEXT}.zip", package.getvalue())
    raw = wrapped.getvalue()
    run, jobs = evidence()
    artifact = {
        "name": f"harpy-activity-{NEXT}-attempt-2",
        "id": 20,
        "expired": False,
        "digest": "sha256:" + digest(raw),
    }

    def api(path):
        if path.endswith("/git/ref/heads/main"):
            value = {"object": {"sha": NEXT}}
        elif "/runs?" in path:
            value = {"workflow_runs": [run]}
        elif path.endswith("/attempts/2/jobs?per_page=100"):
            value = {"jobs": jobs}
        elif path.endswith("/runs/15/artifacts?per_page=100"):
            value = {"artifacts": [artifact]}
        elif path.endswith("/artifacts/20/zip"):
            return raw
        else:
            raise AssertionError(path)
        return json.dumps(value).encode()

    assert stage_main("owner/repo", tmp_path, api=api) == (NEXT, tmp_path / NEXT)
    artifact["name"] = f"harpy-activity-{NEXT}-attempt-1"
    with pytest.raises(MaintenanceError, match="run attempt"):
        stage_main("owner/repo", tmp_path, api=api)
    artifact["name"] = f"harpy-activity-{NEXT}-attempt-2"
    artifact["digest"] = "sha256:" + "0" * 64
    with pytest.raises(MaintenanceError, match="checksum"):
        stage_main("owner/repo", tmp_path, api=api)


def test_reservation_rechecks_clock_and_cannot_overtake_an_admitted_operation(tmp_path):
    clock = [100.0]
    gate = Gate(tmp_path / "gate.sqlite3", clock=lambda: clock[0])
    epoch = gate.start(BASE, 123, None)
    gate.heartbeat(epoch)
    gate.confirm_empty()
    clock[0] += 2
    with gate.work():
        with pytest.raises(MaintenanceError, match="not yet quiet"):
            gate.reserve(NEXT, 1, current=BASE)
    with pytest.raises(MaintenanceError, match="Pointer and running build disagree"):
        gate.reserve(NEXT, 1, current=NEXT)
    assert gate.status()["reservation"] is None
    reserved = gate.reserve(NEXT, 1, current=BASE)
    with pytest.raises(MaintenanceError, match="in maintenance"):
        gate.enter(str(uuid4()))
    clock[0] += 26
    with pytest.raises(MaintenanceError, match="runtime-unknown"):
        gate.recheck(reserved.key, sha=BASE)
    gate.defer_before_stop(reserved)
    assert gate.status()["reservation"] is None
    gate.heartbeat(epoch)
    with pytest.raises(MaintenanceError, match="not yet quiet"):
        gate.reserve(NEXT, 1, current=BASE)


def test_discord_lookup_can_veto_but_not_prove_host_empty(tmp_path):
    clock = [100.0]
    gate = Gate(tmp_path / "gate.sqlite3", clock=lambda: clock[0])
    epoch = gate.start(BASE, 1, None)
    gate.heartbeat(epoch)
    view = str(uuid4())
    gate.enter(view, "test-owner", instance="synthetic-instance")
    assert gate.discord_instances() == ()
    gate.observe_discord(epoch, "synthetic-instance", False)
    clock[0] += 26
    assert gate.discord_instances() == ("synthetic-instance",)
    gate.heartbeat(epoch)
    gate.observe_discord(epoch, "synthetic-instance", False)
    assert gate.status()["unknown"] == 1 and gate.status()["discord_unknown"] == 0
    with pytest.raises(MaintenanceError, match="empty-baseline-unconfirmed"):
        gate.reserve(NEXT, 1, current=BASE)
    with pytest.raises(MaintenanceError, match="Cannot verify"):
        gate.refresh_view(view, "another-owner", depart=True)
    gate.refresh_view(view, "test-owner", depart=True)
    gate.confirm_empty()
    gate.enter(str(uuid4()), "test-owner", instance="synthetic-instance")
    with gate.transaction() as db:
        (current,) = db.execute("SELECT id FROM views WHERE retired=0").fetchone()
    gate.refresh_view(current, "test-owner", depart=True)
    for observation, reason in ((True, "activity-occupied"), (None, "presence-unknown")):
        gate.observe_discord(epoch, "synthetic-instance", observation)
        with pytest.raises(MaintenanceError, match=reason):
            gate.reserve(NEXT, 1, current=BASE)
    gate.observe_discord(epoch, "synthetic-instance", False)
    clock[0] += 2
    claim = gate.reserve(NEXT, 1, current=BASE)
    clock[0] += 1
    gate.observe_discord(epoch, "synthetic-instance", True)
    gate.observe_discord(epoch, "synthetic-instance", False)
    with pytest.raises(MaintenanceError, match="quiet-window"):
        gate.recheck(claim.key, sha=BASE)
    gate.defer_before_stop(claim)


def test_discord_presence_honors_backoff_without_treating_an_unknown_view_as_empty(
    tmp_path, monkeypatch
):
    clock = [100.0]
    monkeypatch.setattr(discord_presence, "monotonic", lambda: clock[0])
    gate = Gate(tmp_path / "gate.sqlite3", clock=lambda: clock[0])
    epoch = gate.start(BASE, 1, None)
    view = str(uuid4())
    gate.enter(view, "test-owner", instance="synthetic-instance")
    gate.refresh_view(view, "test-owner", depart=True)
    stopped, pending = Event(), {}
    calls = []

    def unavailable(instance):
        calls.append(instance)
        return None

    assert discord_presence.check_instances(gate, epoch, unavailable, pending, stopped) == 5
    clock[0] += 5
    discord_presence.check_instances(gate, epoch, unavailable, pending, stopped)
    assert calls == ["synthetic-instance"]
    assert gate.status()["discord_unknown"] == 1

    def response():
        return SimpleNamespace(
            status=429,
            getheader=lambda _: "45",
            read=lambda _: b'{"retry_after":"invalid"}',
        )

    monkeypatch.setattr(
        discord_presence,
        "HTTPSConnection",
        lambda *_, **__: SimpleNamespace(
            getresponse=response, request=lambda *_, **__: None, close=lambda: None
        ),
    )
    clock[0] += 30
    delay = discord_presence.check_instances(
        gate,
        epoch,
        lambda instance: discord_presence.discord_occupied(
            "123456789012345678", "synthetic-token", instance
        ),
        pending,
        stopped,
    )
    assert delay == 45 and gate.status()["discord_unknown"] == 1


def test_queue_waits_across_updater_restart_without_refetching_main(install, monkeypatch):
    host, meta, _ = install
    manifest = host.releases / NEXT / MANIFEST

    def only_stage_once(*_):
        return NEXT, manifest.parent

    host.config["repository"] = "owner/repo"
    host.config["quiet_seconds"] = 1
    monkeypatch.setattr(updater, "stage_main", only_stage_once)
    assert host.queue_stage(enqueue=False)["state"] == "staged-not-applied"
    assert host.queue_stage(enqueue=True)["state"] == "staged-queued"

    def no_fetch(*_):
        pytest.fail("The local queue contacted release CI while waiting.")

    monkeypatch.setattr(updater, "stage_main", no_fetch)
    view = str(uuid4())
    client = build_opener(HTTPCookieProcessor(CookieJar()))
    with client.open(meta["pilots"]["Invited pilot"], timeout=5):
        pass
    assert request(meta, view, client=client)[0] == 200
    assert host.queue_once()["reason"] == "activity-occupied"
    reopened = Host(host.control, host.config)
    assert reopened.queue_once()["reason"] == "activity-occupied"
    with host.gate.transaction() as db:
        db.execute("UPDATE views SET heard=? WHERE id=?", (time() - 30, view))
    assert reopened.queue_once()["reason"] == "presence-unknown"
    presence = "/api/activity/presence"
    assert request(meta, view, presence, {"action": "leave"}, client=client)[0] == 200
    assert wait_for(lambda: host.queue_once()["state"] == "applied", timeout=35)
    assert reopened.queue_once()["state"] == "applied"
    assert len(list(host.control.glob("attempt-*/status.json"))) == 1


def test_windows_task_claim_checks_pointer_launcher_hash_and_single_use_intent(tmp_path):
    releases, control, runtime = (tmp_path / name for name in ("releases", "control", "runtime"))
    for folder in (releases, control, runtime):
        folder.mkdir()
    launcher = tmp_path / "private-launcher.ps1"
    launcher.write_bytes(b"# Private launcher fixture, never invoked")
    host = Host(
        control,
        {
            "releases": str(releases),
            "runtime": str(runtime),
            "private_launcher": str(launcher),
            "private_launcher_sha256": updater.db_digest(launcher),
        },
    )
    for sha in (BASE, NEXT):
        root = releases / sha
        for name in REQUIRED:
            file = root / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(name.encode())
        write_json(
            root / MANIFEST,
            {
                "format": 1,
                "sha": sha,
                "files": {name: digest(name.encode()) for name in REQUIRED},
            },
        )
    write_json(host.pointer, {"sha": BASE})
    bridge = TaskLaunch(host)
    assert bridge.claim()["sha"] == BASE
    clock = [1.0]
    host.gate.clock = lambda: clock[0]
    epoch = host.gate.start(BASE, 123, None)
    host.gate.stop(epoch)
    write_json(host.pointer, {"sha": NEXT})
    with pytest.raises(MaintenanceError, match="ordinary restart"):
        bridge.claim()
    with pytest.raises(MaintenanceError, match="ordinary restart"):
        host.gate.start(NEXT, 123, None)
    write_json(host.pointer, {"sha": BASE})
    assert bridge.claim()["sha"] == BASE
    host.gate.heartbeat(epoch)
    host.gate.confirm_empty()
    clock[0] += 2
    claim = host.gate.reserve(NEXT, 1, current=BASE)
    with pytest.raises(MaintenanceError, match="verified backup"):
        bridge.authorize_stop(123)
    with pytest.raises(MaintenanceError, match="active pointer"):
        bridge.prepare(NEXT, claim.key)
    write_json(host.pointer, {"sha": NEXT})
    with pytest.raises(MaintenanceError, match="verified backup"):
        bridge.prepare(NEXT, claim.key)
    write_json(host.pointer, {"sha": BASE})
    with closing(sqlite3.connect(runtime / "missions.sqlite3")) as db:
        db.execute("CREATE TABLE synthetic (id INTEGER PRIMARY KEY)")
    directory = control / ("attempt-" + claim.key)
    directory.mkdir()
    checkpoint = directory / "backup-20261129T010000000000Z"
    checksum = updater.backup(runtime, checkpoint, previous=BASE, candidate=NEXT)
    attempt = {
        "previous": BASE,
        "candidate": NEXT,
        "epoch": epoch,
        "pid": 123,
        "backup": checkpoint.name,
        "manifest_sha256": checksum,
    }
    status = directory / "status.json"
    write_json(status, attempt | {"phase": "stopping"})
    with pytest.raises(MaintenanceError, match="disabled before stop"):
        bridge.authorize_stop(123)
    (control / "enable-auto-apply").touch()
    assert bridge.authorize_stop(123)["pid"] == 123
    with pytest.raises(MaintenanceError, match="does not match the service"):
        bridge.authorize_stop(999)
    host.gate.record_stopped(claim.key, 123)
    write_json(host.pointer, {"sha": NEXT})
    with pytest.raises(MaintenanceError, match="does not match the verified update"):
        bridge.prepare(NEXT, claim.key)
    write_json(status, attempt | {"phase": "switching"})
    copied = checkpoint / "stores" / "missions.sqlite3"
    original = copied.read_bytes()
    copied.write_bytes(b"invalid isolated fixture")
    with pytest.raises(MaintenanceError, match="verified backup"):
        bridge.prepare(NEXT, claim.key)
    copied.write_bytes(original)
    assert bridge.prepare(NEXT, claim.key)["previous_epoch"] == epoch
    copied.unlink()
    with pytest.raises(MaintenanceError, match="verified backup"):
        bridge.claim()
    copied.write_bytes(original)
    write_json(status, attempt | {"phase": "manual-recovery"})
    with pytest.raises(MaintenanceError, match="does not match the verified update"):
        bridge.claim()
    write_json(status, attempt | {"phase": "switching"})
    expected = bridge.claim()
    assert expected["reservation"] == claim.key and expected["launcher"] == str(launcher)
    assert expected["sha"] == NEXT
    with pytest.raises(MaintenanceError, match="No current reserved launch"):
        bridge.claim()
    bridge.prepare(NEXT, claim.key)
    bridge.prepare(NEXT, claim.key, cancel=True)
    with pytest.raises(MaintenanceError, match="No current reserved launch"):
        bridge.claim()
    launcher.write_bytes(b"# Unreviewed changes")
    with pytest.raises(MaintenanceError, match="no longer matches"):
        bridge.claim()


def test_rollback_copies_across_volumes_and_cleans_candidate_only_sidecars(tmp_path, monkeypatch):
    runtime = tmp_path / "runtime"
    control = tmp_path / "control"
    runtime.mkdir()
    control.mkdir()
    checkpoint = control / "backup"
    quarantine = control / "failed"
    mission = runtime / "missions.sqlite3"
    with closing(sqlite3.connect(mission)) as database, database:
        database.execute("CREATE TABLE decisions (choice TEXT)")
        database.execute("INSERT INTO decisions VALUES ('keep')")
    manifest_sha = updater.backup(runtime, checkpoint, previous=BASE, candidate=NEXT)
    with closing(sqlite3.connect(mission)) as database, database:
        database.execute("UPDATE decisions SET choice='failed migration'")
    orphan = runtime / "new-candidate.db-wal"
    orphan.write_bytes(b"preserve failed candidate sidecar")
    failed_checksum = updater.db_digest(mission)
    original_replace = Path.replace

    def cross_drive(self, target):
        if self.is_relative_to(runtime) and Path(target).is_relative_to(control):
            raise OSError(errno.EXDEV, "Synthetic different Windows volumes")
        return original_replace(self, target)

    monkeypatch.setattr(Path, "replace", cross_drive)
    updater.restore(runtime, checkpoint, quarantine, manifest_sha=manifest_sha)
    assert updater.db_digest(quarantine / mission.name) == failed_checksum
    assert (quarantine / orphan.name).read_bytes() == b"preserve failed candidate sidecar"
    assert not orphan.exists()
    with closing(sqlite3.connect(mission)) as database:
        assert database.execute("SELECT choice FROM decisions").fetchone() == ("keep",)


def test_failed_quarantine_preserves_live_files_for_retry(tmp_path, monkeypatch):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    checkpoint = tmp_path / "backup"
    quarantine = tmp_path / "failed"
    paths = [runtime / name for name in ("accounts.sqlite3", "missions.sqlite3")]
    for file in paths:
        with closing(sqlite3.connect(file)) as database, database:
            database.execute("CREATE TABLE facts (choice TEXT)")
    manifest_sha = updater.backup(runtime, checkpoint, previous=BASE, candidate=NEXT)
    for file in paths:
        with closing(sqlite3.connect(file)) as database, database:
            database.execute("INSERT INTO facts VALUES ('current candidate bytes')")
    checksums = [updater.db_digest(file) for file in paths]
    real_copy = updater.copy_verified

    def fail_late(source, target, checksum):
        if target == quarantine / "missions.sqlite3":
            raise OSError("Synthetic full quarantine volume")
        return real_copy(source, target, checksum)

    monkeypatch.setattr(updater, "copy_verified", fail_late)
    with pytest.raises(OSError, match="full quarantine"):
        updater.restore(runtime, checkpoint, quarantine, manifest_sha=manifest_sha)
    assert [updater.db_digest(file) for file in paths] == checksums
    assert updater.db_digest(quarantine / "accounts.sqlite3") == checksums[0]


def test_backup_restores_committed_wal_and_opaque_store_to_separate_directory(tmp_path):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    database = runtime / "missions.sqlite3"
    settings = runtime / "presentation.json"
    settings.write_bytes(b'{"synthetic":true}')
    checkpoint = tmp_path / "backup"
    trial = tmp_path / "restored"
    trial.mkdir()
    with closing(sqlite3.connect(database)) as writer:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("CREATE TABLE updates (value TEXT)")
        writer.execute("INSERT INTO updates VALUES ('committed in WAL')")
        writer.commit()
        assert database.with_name(database.name + "-wal").stat().st_size > 0
        writer.execute("INSERT INTO updates VALUES ('uncommitted')")

        manifest_sha = updater.backup(runtime, checkpoint, previous=BASE, candidate=NEXT)
        manifest = updater.restore(
            trial, checkpoint, tmp_path / "unused", manifest_sha=manifest_sha
        )
        assert manifest["source_release"] == BASE and manifest["target_release"] == NEXT
        assert set(manifest["stores"]) == {database.name, settings.name}
        assert (trial / settings.name).read_bytes() == settings.read_bytes()
        with closing(sqlite3.connect(trial / database.name)) as copied:
            assert copied.execute("SELECT value FROM updates").fetchall() == [("committed in WAL",)]


@pytest.fixture
def install(tmp_path, monkeypatch):
    releases, control, runtime = (tmp_path / name for name in ("releases", "private", "runtime"))
    for path in (releases, control, runtime):
        path.mkdir()
    # Two immutable synthetic identities using the current source. CI tests the actual Git package.
    names = (
        subprocess.check_output(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
            cwd=ROOT,
        )
        .decode()
        .split("\0")
    )
    rows = {}
    old = releases / BASE
    old.mkdir()
    for name in names:
        if runtime_path(name):
            target = old / name
            target.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(ROOT / name, target)
            rows[name] = digest(target.read_bytes())
    (old / SDK).write_bytes(b"// Unused synthetic SDK for non-Discord entry point.\n")
    rows[SDK] = digest((old / SDK).read_bytes())
    write_json(old / MANIFEST, {"format": 1, "sha": BASE, "files": rows})
    next_release = releases / NEXT
    shutil.copytree(old, next_release)
    write_json(next_release / MANIFEST, {"format": 1, "sha": NEXT, "files": rows})
    write_json(control / "active.json", {"sha": BASE})
    write_json(runtime / "local-settings.json", {"keep": True})
    processes = {}
    new_release_failure = []
    log_handle = (tmp_path / "activity-errors.txt").open("w")
    fixture_launcher = control / "fixture-launcher.ps1"
    fixture_launcher.write_text(
        "# The synthetic test stands in for Task Scheduler.", encoding="utf-8"
    )

    class RehearsalHost(Host):
        def start(self, sha, key):
            prior_epoch = self.gate.status()["epoch"]
            bridge = TaskLaunch(self)
            if key:
                bridge.prepare(sha, key)
            plan = bridge.claim()
            assert (plan["sha"], plan["reservation"]) == (sha, key)
            command = [
                sys.executable,
                "-B",
                str(releases / sha / "harpy-activity-lab/mission_lab.py"),
                "--campaign",
                "updater-rehearsal",
                "--port",
                "0",
                "--stop-on-input-close",
            ]
            if sha == NEXT and new_release_failure == ["not-started"]:
                bridge.prepare(sha, key, cancel=True)
                raise LaunchNotStarted("Synthetic task left no candidate process.")
            if sha == NEXT and new_release_failure:
                # Force a genuine startup failure before the process can signal readiness.
                command += ["--bound-roster"]
            proc = subprocess.Popen(
                command,
                cwd=control,
                env=self.env(sha, key),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=log_handle,
            )
            processes[proc.pid] = proc

            def launched_pid():
                state = self.gate.status()
                if state["epoch"] != prior_epoch and state["sha"] == sha:
                    return state["pid"]
                if proc.poll() is not None:
                    raise LaunchNotStarted("The synthetic Activity exited before opening the gate.")
                return None

            # A Windows venv launcher can be the parent of the real Activity.
            # Only the process that opened the gate reports the service PID.
            # A hosted Windows runner can spend longer verifying the copied tree
            # and initializing its synthetic SQLite store under scanner load.
            pid = wait_for(launched_pid, timeout=45 if sys.platform == "win32" else 18)
            processes[pid] = proc
            return pid

        def stop(self, pid):
            TaskLaunch(self).authorize_stop(pid)
            proc = processes[pid]
            proc.stdin.close()
            proc.wait(timeout=15)
            assert proc.returncode == 0
            assert not updater.alive(pid)

        def launched(self, pid):
            line = processes[pid].stdout.readline()
            return json.loads(line)

    def running(pid):
        return processes[pid].poll() is None

    if sys.platform != "win32":
        monkeypatch.setattr(updater, "alive", running)
    host = RehearsalHost(
        control,
        {
            "runtime": str(runtime),
            "releases": str(releases),
            "private_launcher": str(fixture_launcher),
            "private_launcher_sha256": updater.db_digest(fixture_launcher),
        },
    )
    monkeypatch.setenv("PYTHONSAFEPATH", "1")
    try:
        pid = host.start(BASE, None)
        wait_for(lambda: host.gate.status()["fresh"], timeout=18)
        host.gate.confirm_empty()
        (control / "enable-auto-apply").touch()
        yield host, host.launched(pid), new_release_failure
    finally:
        for proc in set(processes.values()):
            if proc.poll() is None and not proc.stdin.closed:
                proc.stdin.close()
            if proc.poll() is None:
                proc.wait(timeout=15)
            if not proc.stdin.closed:
                proc.stdin.close()
            proc.stdout.close()
        log_handle.close()


def stage_synthetic_target(host):
    from activity_player_posts import POLICY, arm

    host = type(host)(
        host.control,
        host.config
        | {
            "update_target": "disposable",
            "quiet_policy": POLICY,
            "repository": "owner/repo",
        },
    )
    # The loopback fixture has no signed Discord audience. Supply only the
    # process-bound journal and elapsed test time, never a real credential.
    arm(host.gate, host.gate.status()["epoch"])
    with host.gate.transaction() as db:
        db.execute("UPDATE host SET quiet=quiet-121")
        db.execute("UPDATE player_post_clock SET last=0")
    host.gate.post_clock = lambda: 120
    root = host.releases / NEXT
    package, wrapper = io.BytesIO(), io.BytesIO()
    with ZipFile(package, "w") as archive:
        for name in [MANIFEST, *json.loads((root / MANIFEST).read_bytes())["files"]]:
            archive.write(root / name, name)
    with ZipFile(wrapper, "w") as archive:
        archive.writestr(f"harpy-activity-{NEXT}.zip", package.getvalue())
    raw = wrapper.getvalue()
    run, _ = evidence()
    required = updater.FOCUSED_REQUIRED | {
        "release-target": {"Require main release target", "Minor release selected"}
    }
    jobs = [
        {
            "name": name,
            "status": "completed",
            "conclusion": "success",
            "steps": [{"name": step, "conclusion": "success"} for step in steps],
        }
        for name, steps in required.items()
    ]
    responses = {
        "git/ref/heads/main": {"object": {"sha": NEXT}},
        f"actions/workflows/activity-release.yml/runs?branch=main&head_sha={NEXT}": {
            "workflow_runs": [run]
        },
        "actions/runs/15/attempts/2/jobs?per_page=100": {"jobs": jobs},
        "actions/runs/15/artifacts?per_page=100": {
            "artifacts": [
                {
                    "name": f"harpy-activity-{NEXT}-attempt-2",
                    "id": 20,
                    "expired": False,
                    "digest": "sha256:" + digest(raw),
                }
            ]
        },
    }

    def api(path):
        key = path.removeprefix("repos/owner/repo/")
        return raw if key == "actions/artifacts/20/zip" else json.dumps(responses[key]).encode()

    assert host.queue_stage(enqueue=True, api=api)["state"] == "staged-queued"
    return host, api


def synthetic_decision(plan):
    return (
        plan["target"],
        plan["channel"],
        plan["rollback"],
        plan["candidate"],
        plan["receipt"]["artifact"],
    ) == ("disposable", "main", BASE, NEXT, 20)


def test_target_quiet_main_once(install, monkeypatch):
    host, api = stage_synthetic_target(install[0])
    monkeypatch.setattr(host, "authorized", synthetic_decision)
    host.gate.post_clock = lambda: 119
    assert host.update_status()["diagnostic"] == "recent-player-post"
    host.gate.post_clock = lambda: 120
    with host.gate.transaction() as db:
        db.execute("INSERT INTO player_post_pending VALUES ('attempt','ambiguous')")
    assert host.update_status()["diagnostic"] == "player-post-outcome-unverified"
    with host.gate.transaction() as db:
        db.execute("DELETE FROM player_post_pending")
    checks = []

    def main():
        checks.append(NEXT)
        return NEXT

    assert host.queue_once(current_main=main, api=api)["state"] == "applied"
    assert checks == [NEXT, NEXT]
    assert host.update_status()["running"] == NEXT
    assert host.queue_once()["state"] == "applied"
    assert len(list(host.control.glob("attempt-*"))) == 1


def test_target_block_and_scoped_selection(install, monkeypatch):
    host, api = stage_synthetic_target(install[0])
    status = host.update_status()
    assert status["target"] == "disposable" and status["channel"] == "main"
    assert status["running"] == BASE and status["staged"] == NEXT
    assert status["blocker"] == "waiting-for-authorization" and status["action"]
    assert (
        status["repository_diagnostic"] == "repository-launcher-contract-incomplete"
        and status["diagnostic"] == "independent-transition-authorization-unverified"
        and "independent issuer" in status["action"]
    )
    assert status["missing_from"] == ["serving", "candidate"]
    assert host.queue_once() == host.queue_once()

    # Keep the deterministic coverage clock independent of the fixture
    # server's real heartbeat thread. Test both readers on the same gap.
    from activity_player_posts import arm, snapshot

    now = 0
    gate = Gate(host.control / "coverage.sqlite3", clock=lambda: now)
    gate.require_posts = True
    gate.post_clock = lambda: now
    epoch = gate.start(BASE, os.getpid(), None)
    arm(gate, epoch)
    gate.heartbeat(epoch)
    gate.confirm_empty()
    for now in (20, 40, 60, 86, 106, 120, 140, 160, 180, 200, 205, 206):
        gate.heartbeat(epoch)
        if now in (120, 205, 206):
            with gate.transaction() as db:
                problem, _ = snapshot(gate, db, gate._status(db))
            assert problem == ("recent-player-post" if now < 206 else None)
            assert gate.preview_quiet(120) == ("quiet-window" if now < 206 else None)
    assert gate.status()["reservation"] is None
    with pytest.raises(MaintenanceError, match="not allowed"):
        host.select("beta", NEXT)
    host.config["beta_manifests"] = {NEXT: updater.db_digest(host.releases / NEXT / MANIFEST)}
    host.select("beta", NEXT)
    assert host.queue_once()["state"] == "beta-selected"
    assert (
        Host(host.control, host.config | {"update_target": "other"}).update_status()["state"]
        == "control-unverified"
    )
    host.select("paused")
    assert host.queue_stage(enqueue=True)["state"] == "paused"
    host.select("main")
    assert host.queue_once()["state"] == "no-queued-release"
    assert host.gate.status()["sha"] == BASE and not list(host.control.glob("attempt-*"))

    # Same commit and passing checks, but the run-owned artifact changed
    # while backup was being verified. Never stop the original process.
    assert host.queue_stage(enqueue=True, api=api)["state"] == "staged-queued"
    monkeypatch.setattr(host, "authorized", synthetic_decision)
    before = host.gate.status()

    def replaced(path):
        response = api(path)
        if "/artifacts?" in path:
            assert attempt_status(host)[1]["phase"] == "stopping"
            data = json.loads(response)
            data["artifacts"][0]["id"] += 1
            return json.dumps(data).encode()
        return response

    result = host.queue_once(current_main=lambda: NEXT, api=replaced)
    assert result["state"] == "restage-required" and result["reason"] == "release-evidence-changed"
    after = host.gate.status()
    assert after["reservation"] is None and after["fresh"]
    assert (after["sha"], after["pid"], after["epoch"]) == (BASE, before["pid"], before["epoch"])
    assert attempt_status(host)[1]["phase"] == "deferred"
    assert not json.loads((host.control / "queued-release.json").read_bytes())


def request(meta, instance=None, path="/api/activity/config", body=None, *, client=None):
    origin = meta["origin"]
    headers = {"Origin": origin, "Content-Type": "application/json", "Idempotency-Key": uuid4().hex}
    if instance is not None:
        headers[HEADER] = instance
    command = Request(
        origin + path,
        headers=headers,
        data=json.dumps(body).encode() if body is not None else None,
    )
    try:
        with (client or build_opener()).open(command, timeout=5) as response:
            return response.status, json.load(response)
    except HTTPError as error:
        with error:
            return error.code, json.load(error)


def allowed(host, sha):
    def wait_apply():
        try:
            return host.apply(sha, quiet_seconds=1)
        except WaitingForActivity as error:
            if error.reason not in ("quiet-window", "work-in-flight"):
                raise

    return wait_for(wait_apply, timeout=6)


def register_synthetic_campaign(host, *, provision, other=False):
    activity = host.releases / BASE / "harpy-activity-lab"
    script = """
import sys
from campaign_registry import CampaignRegistry
from mission_lab import RUNTIME, provision_managed_campaign

registry = CampaignRegistry(RUNTIME / "activity-campaigns.sqlite3")
offset = 10 if sys.argv[2] == "other" else 0
guild = str(100000000000000002 + offset)
binding = registry.register(
    application_id="100000000000000001", guild_id=guild,
    owner_id="100000000000000003", actor_id="100000000000000003",
    role_id=str(100000000000000004 + offset), role_guild_id=guild,
    handler_id="100000000000000001", interaction_id=str(100000000000000005 + offset),
    name=f"Synthetic backup campaign {offset}",
    provision=provision_managed_campaign if sys.argv[1] == "provision" else None,
)
print(binding.id)
"""
    result = subprocess.run(
        [
            sys.executable,
            "-B",
            "-c",
            script,
            "provision" if provision else "registry-only",
            "other" if other else "home",
        ],
        cwd=activity,
        env=host.env(BASE, None) | {"PYTHONPATH": str(activity)},
        capture_output=True,
        check=True,
        timeout=30,
    )
    return result.stdout.decode().strip()


def attempt_status(host):
    (status_path,) = host.control.glob("attempt-*/status.json")
    return status_path.parent, json.loads(status_path.read_bytes())


def test_verified_backup_opens_registry_and_campaigns_before_update(install):
    host, _, _ = install
    identity = register_synthetic_campaign(host, provision=True)
    assert allowed(host, NEXT) == "applied"
    directory, status = attempt_status(host)
    assert status["phase"] == "applied"
    checkpoint = directory / status["backup"]
    assert checkpoint.name.startswith("backup-")
    assert updater.db_digest(checkpoint / "backup.json") == status["manifest_sha256"]
    manifest = json.loads((checkpoint / "backup.json").read_bytes())
    assert {"activity-campaigns.sqlite3", "local-settings.json"} <= manifest["stores"].keys()
    assert f"playtest-campaigns/activity-{identity}/missions.sqlite3" in manifest["stores"]
    assert host.gate.status()["sha"] == NEXT


@pytest.mark.parametrize("failure", ("copy-error", "incomplete", "missing-campaign"))
def test_no_stop_or_switch_when_backup_cannot_be_verified(install, monkeypatch, failure):
    host, meta, _ = install
    before = host.gate.status()
    write_backup = updater.backup
    if failure == "missing-campaign":
        register_synthetic_campaign(host, provision=False)
    else:

        def bad_backup(runtime, destination, **settings):
            if failure == "copy-error":
                raise OSError("Synthetic disk write failure")
            write_backup(runtime, destination, **settings)
            manifest = destination / "backup.json"
            record = json.loads(manifest.read_bytes())
            del record["stores"]["local-settings.json"]
            (destination / "stores" / "local-settings.json").unlink()
            write_json(manifest, record)
            return updater.db_digest(manifest)

        monkeypatch.setattr(updater, "backup", bad_backup)

    original_files = updater.source_checksums(host.runtime)
    with pytest.raises(MaintenanceError, match="backup.*(shutdown|inventory)"):
        allowed(host, NEXT)
    current = host.gate.status()
    assert (current["pid"], current["epoch"], current["sha"], current["reservation"]) == (
        before["pid"],
        before["epoch"],
        BASE,
        None,
    )
    assert json.loads(host.pointer.read_bytes()) == {"sha": BASE}
    assert updater.source_checksums(host.runtime) == original_files
    assert attempt_status(host)[1]["phase"] == "backup-failed"
    assert request(meta, str(uuid4()))[0] == 200


def test_two_views_unknown_legacy_and_racing_writes_at_actual_entry_point(install):
    host, meta, _ = install
    first, hidden = str(uuid4()), str(uuid4())
    client = build_opener(HTTPCookieProcessor(CookieJar()))
    with client.open(meta["pilots"]["Invited pilot"], timeout=5):
        pass
    for browser in (first, hidden):
        assert request(meta, browser)[0] == 200
        assert request(meta, browser, "/api/activity/safety", client=client)[0] == 200
    assert host.gate.status()["active"] == 2
    with pytest.raises(MaintenanceError, match="not yet quiet"):
        host.apply(NEXT, quiet_seconds=1)
    presence = "/api/activity/presence"
    assert request(meta, first, presence, {"action": "leave"})[0] == 401
    assert request(meta, first, presence, {"action": "leave"}, client=client)[0] == 200
    assert host.gate.status()["active"] == 1
    assert request(meta, first, "/api/activity/safety", client=client)[0] == 503

    # No appearance/visibility signal clears a minimized or disconnected view.
    with host.gate.transaction() as db:
        db.execute("UPDATE views SET heard=? WHERE id=?", (time() - 30, hidden))
    assert host.gate.status()["unknown"] == 1
    with pytest.raises(MaintenanceError, match="not yet quiet"):
        host.apply(NEXT, quiet_seconds=1)
    assert request(meta, hidden, presence, {"action": "heartbeat"})[0] == 401
    assert host.gate.status()["unknown"] == 1
    assert request(meta, hidden, presence, {"action": "heartbeat"}, client=client)[0] == 200
    assert request(meta, hidden, presence, {"action": "leave"}, client=client)[0] == 200
    # An authenticated client without the protocol is not silently ignored.
    assert request(meta, path="/api/activity/safety", client=client)[0] == 200
    assert host.gate.status()["unknown"] == 1
    with pytest.raises(MaintenanceError, match="not yet quiet"):
        host.apply(NEXT, quiet_seconds=1)
    host.gate.confirm_empty()  # Operator attests out of band in this disposable test.

    def take():
        try:
            return host.gate.reserve(NEXT, 1, current=BASE)
        except MaintenanceError:
            return None

    key = wait_for(take, timeout=6).key
    assert request(meta, str(uuid4()))[0] == 503  # Late launch.
    assert (
        request(
            meta,
            str(uuid4()),
            "/api/activity/safety",
            {"revision": 0, "pause": True},
            client=client,
        )[0]
        == 503
    )  # Late gameplay write.
    old = host.gate.recheck(key, sha=BASE)
    host.gate.reopen(key, sha=BASE, epoch=old["epoch"])
    assert allowed(host, NEXT) == "applied"
    ready = host.gate.status()
    assert ready["sha"] == NEXT and ready["epoch"] != old["epoch"]
    assert request(host.launched(ready["pid"]), str(uuid4()))[0] == 200
    assert host.apply(NEXT, quiet_seconds=1) == "already-running"


@pytest.mark.parametrize("reason", ("stale", "disabled", "adapter-refused", "late-discord"))
def test_pre_stop_deferral_keeps_the_running_activity_available(install, monkeypatch, reason):
    host, meta, _ = install
    before = host.gate.status()
    check = host.gate.recheck

    def expire(key, *, sha, epoch=None):
        if reason == "stale":
            with host.gate.transaction() as db:
                db.execute("UPDATE host SET ready=?", (time() - 30,))
        else:
            (host.control / "enable-auto-apply").unlink(missing_ok=True)
        return check(key, sha=sha, epoch=epoch)

    if reason == "late-discord":
        document = str(uuid4())
        host.gate.enter(document, "synthetic-owner", instance="late-discord-fixture")
        host.gate.observe_discord(before["epoch"], "late-discord-fixture", False)
        host.gate.refresh_view(document, "synthetic-owner", depart=True)

        def refused(_pid):
            host.gate.observe_discord(before["epoch"], "late-discord-fixture", True)
            raise updater.StopNotAttempted("The synthetic bridge did not stop the service.")

        monkeypatch.setattr(host, "stop", refused)
    elif reason == "adapter-refused":
        host.config["stop"] = [
            sys.executable,
            "-B",
            "-c",
            "import json; print(json.dumps({'stopped':False}, separators=(',',':')))",
        ]
        monkeypatch.setattr(host, "stop", lambda pid: Host.stop(host, pid))
    else:
        monkeypatch.setattr(host.gate, "recheck", expire)
    with pytest.raises(
        MaintenanceError,
        match={
            "adapter-refused": "refused the update",
            "stale": "runtime-unknown",
            "late-discord": "activity-occupied",
        }.get(reason, reason),
    ):
        allowed(host, NEXT)
    after = host.gate.status()
    assert after["reservation"] is None and after["pid"] == before["pid"]
    assert attempt_status(host)[1]["phase"] == "deferred"
    assert json.loads(host.pointer.read_bytes()) == {"sha": BASE}
    assert request(meta, str(uuid4()))[0] == 200


@pytest.mark.parametrize("failure", ("migration", "startup", "not-started", "health"))
def test_failed_upgrade_reopens_prior_release_with_saved_campaign_state(
    install, monkeypatch, failure
):
    host, _, fail_start = install
    mission_db = next(host.runtime.rglob("missions.sqlite3"))
    with closing(sqlite3.connect(mission_db)) as db, db:
        db.execute("CREATE TABLE updater_fixture (value TEXT)")
        db.execute("INSERT INTO updater_fixture VALUES ('original synthetic decision')")
    program = """
import sqlite3, sys
from pathlib import Path
with sqlite3.connect(sys.argv[1]) as db:
    db.execute("UPDATE updater_fixture SET value='partial new migration'")
settings = Path(sys.argv[3])
settings.write_text('{"keep": false}', encoding="utf-8")
settings.with_name("candidate-only.json").write_text("{}", encoding="utf-8")
sys.exit(int(sys.argv[2]))
"""
    host.config["migrate"] = [
        sys.executable,
        "-c",
        program,
        str(mission_db),
        "1" if failure == "migration" else "0",
        str(host.runtime / "local-settings.json"),
    ]
    if failure in ("startup", "not-started"):
        fail_start.append(failure)
    elif failure == "health":
        real_ready = host.ready

        def reject_candidate(sha, key, pid, *, prior_epoch):
            epoch = real_ready(sha, key, pid, prior_epoch=prior_epoch)
            if sha == NEXT:
                raise MaintenanceError("Synthetic readiness check refused the running candidate.")
            return epoch

        monkeypatch.setattr(host, "ready", reject_candidate)
    if failure == "startup":
        host, api = stage_synthetic_target(host)
        monkeypatch.setattr(host, "authorized", synthetic_decision)
        assert (
            host.queue_once(current_main=lambda: NEXT, api=api)["state"]
            == "apply-failed-review-required"
        )
        assert host.update_status()["blocker"] == "apply-failed-review-required"
        (failure_record,) = host.control.glob("failed-release-*.json")
        original = failure_record.read_bytes()

        def pending(path):
            return b'{"workflow_runs":[]}' if "/runs?" in path else api(path)

        assert (
            host.queue_stage(enqueue=True, api=pending)["state"] == "waiting-for-exact-release-ci"
        )
        host.select("paused")
        host.select("main")
        reopened = Host(host.control, host.config)
        assert (
            reopened.queue_stage(enqueue=True, api=api)["state"] == "apply-failed-review-required"
        )
        assert reopened.update_status()["blocker"] == "apply-failed-review-required"
        assert reopened.queue_once()["state"] == "no-queued-release"
        assert failure_record.read_bytes() == original
    else:
        with pytest.raises(MaintenanceError, match="previous build and data were restored"):
            allowed(host, NEXT)
    restored = host.gate.status()
    assert restored["sha"] == BASE and restored["reservation"] is None
    assert json.loads(host.pointer.read_bytes()) == {"sha": BASE}
    with closing(sqlite3.connect(mission_db)) as db:
        assert db.execute("SELECT value FROM updater_fixture").fetchone() == (
            "original synthetic decision",
        )
    assert json.loads((host.runtime / "local-settings.json").read_bytes()) == {"keep": True}
    assert not (host.runtime / "candidate-only.json").exists()
    attempt, status = attempt_status(host)
    assert status["phase"] == "rolled-back"
    assert (attempt / status["backup"] / "backup.json").is_file()
    assert (attempt / "failed-stores" / "candidate-only.json").is_file()
    assert request(host.launched(restored["pid"]), str(uuid4()))[0] == 200


def test_failed_rollback_keeps_admission_closed_and_retains_evidence(install, monkeypatch):
    host, _, _ = install
    host.config["migrate"] = [sys.executable, "-B", "-c", "raise SystemExit(1)"]
    restore = updater.restore

    def unavailable(runtime, *args, **kwargs):
        if runtime == host.runtime:
            raise OSError("Synthetic failure to write the restored stores")
        return restore(runtime, *args, **kwargs)

    monkeypatch.setattr(updater, "restore", unavailable)
    with pytest.raises(MaintenanceError, match="Rollback could not be verified"):
        allowed(host, NEXT)
    with pytest.raises(MaintenanceError, match="in maintenance"):
        host.gate.begin_work()
    directory, status = attempt_status(host)
    assert status["phase"] == "manual-recovery"
    assert (directory / status["backup"] / "backup.json").is_file()
    with pytest.raises(MaintenanceError, match="maintenance-in-progress"):
        host.apply(NEXT, quiet_seconds=1)


@pytest.mark.parametrize("major", (False, True))
def test_explicit_release_scope_must_have_matching_exact_checks(major):
    run, _ = evidence()
    run["event"] = "workflow_dispatch" if major else "push"
    marker = "Major release selected" if major else "Minor release selected"
    required = (updater.REQUIRED if major else updater.FOCUSED_REQUIRED) | {
        "release-target": {"Require main release target", marker}
    }
    jobs = [
        {
            "name": name,
            "status": "completed",
            "conclusion": "success",
            "steps": [{"name": step, "conclusion": "success"} for step in steps],
        }
        for name, steps in required.items()
    ]
    verified_run(run, jobs, repository="owner/repo", sha=NEXT)
    jobs[-1]["steps"].append(
        {
            "name": "Minor release selected" if major else "Major release selected",
            "conclusion": "success",
        }
    )
    with pytest.raises(MaintenanceError, match="conflicting"):
        verified_run(run, jobs, repository="owner/repo", sha=NEXT)
    jobs[-1]["steps"].pop()
    jobs[0]["steps"].pop()
    with pytest.raises(MaintenanceError, match="Missing"):
        verified_run(run, jobs, repository="owner/repo", sha=NEXT)


def test_watcher_vetoes_unknown_presence_and_stale_main_before_apply(tmp_path, monkeypatch):
    releases, control, runtime = (tmp_path / name for name in ("releases", "control", "runtime"))
    for directory in (releases, control, runtime):
        directory.mkdir()
    install = releases / NEXT
    install.mkdir()
    manifest = install / MANIFEST
    manifest.write_text("verified-by-stage", encoding="utf8")
    host = Host(control, {"releases": str(releases), "runtime": str(runtime), "quiet_seconds": 1})
    (control / "enable-auto-apply").touch()
    ticket = control / "queued-release.json"
    write_json(ticket, {"sha": NEXT, "manifest": updater.db_digest(manifest)})
    state = {"reservation": None, "sha": BASE, "fresh": True}
    reason = ["presence-unknown"]
    network = []

    def current_main():
        network.append(True)
        return "3" * 40

    monkeypatch.setattr(host.gate, "status", lambda: state)
    monkeypatch.setattr(host.gate, "waiting_reason", lambda *_: reason[0])
    monkeypatch.setattr(host, "apply", lambda *_a, **_k: pytest.fail("Unexpected service stop"))
    assert host.queue_once(current_main=current_main)["reason"] == "presence-unknown"
    assert not network
    reason[0] = None
    assert host.queue_once(current_main=current_main)["reason"] == "main-advanced"
    assert len(network) == 1
    assert json.loads(ticket.read_bytes()) == {}


def test_queue_uses_verified_downloader_and_respects_disarm(tmp_path, monkeypatch):
    releases, control, runtime = (tmp_path / name for name in ("releases", "control", "runtime"))
    for directory in (releases, control, runtime):
        directory.mkdir()
    install = releases / NEXT
    install.mkdir()
    (install / MANIFEST).write_text("verified-by-stage", encoding="utf8")
    host = Host(
        control, {"repository": "owner/repo", "releases": str(releases), "runtime": str(runtime)}
    )
    transport = object()

    def stage(repository, target, *, api):
        assert (repository, target, api) == ("owner/repo", releases, transport)
        return NEXT, install

    monkeypatch.setattr(updater, "stage_main", stage)
    assert host.queue_stage(enqueue=True, api=transport)["state"] == "staged-not-applied"
    assert host.queue_once()["state"] == "apply-disabled"
    (control / "enable-auto-apply").touch()
    assert host.queue_stage(enqueue=True, api=transport)["state"] == "staged-queued"
    assert json.loads((control / "queued-release.json").read_bytes())["sha"] == NEXT
