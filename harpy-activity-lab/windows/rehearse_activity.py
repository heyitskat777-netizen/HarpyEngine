"""Exercise the actual Activity and Task Scheduler in a disposable Windows VM."""

import json
import os
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4

from activity_maintenance import HEADER, MaintenanceError
from activity_release import MANIFEST, digest, runtime_path
from activity_updater import Host, alive, db_digest, wait_for, write_json
from test_activity_updater import BASE, NEXT, allowed, register_synthetic_campaign

WINDOWS = Path(__file__).resolve().parent
ROOT = WINDOWS.parents[1]
FAILED = "3" * 40
ORIGIN = "http://127.0.0.1:8799"
DISCORD_ORIGIN = "https://100000000000000001.discordsays.com"
POWERSHELL_FLAGS = (
    "-NoProfile",
    "-NonInteractive",
    "-WindowStyle",
    "Hidden",
    "-ExecutionPolicy",
    "RemoteSigned",
    "-File",
)

LAUNCHER = r"""
$ErrorActionPreference = 'Stop'
$settings = Import-Clixml -LiteralPath (Join-Path $PSScriptRoot 'fixture-credentials.clixml')
if ($settings.UserName -ne [Security.Principal.WindowsIdentity]::GetCurrent().Name -or
    $settings.GetNetworkCredential().Password -cne 'synthetic-rehearsal-only') {
    throw 'The scheduled Windows account did not read its own protected fixture.'
}
$config = Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot 'host.json') | ConvertFrom-Json
$env:GIRLFRAME_ACTIVITY_DISCORD_CLIENT_ID = '100000000000000001'
$env:GIRLFRAME_ACTIVITY_DISCORD_GUILD_ID = '100000000000000002'
$env:GIRLFRAME_ACTIVITY_DISCORD_CLIENT_SECRET = $settings.GetNetworkCredential().Password
Remove-Item Env:OPENAI_API_KEY -ErrorAction SilentlyContinue
Remove-Item Env:GIRLFRAME_ACTIVITY_SETUP_BOT_TOKEN -ErrorAction SilentlyContinue
$env:HARPY_ACTIVITY_LOOPBACK_ONLY = '1'
$env:PYTHONPATH = Join-Path $PSScriptRoot 'offline'
$service = Join-Path $env:HARPY_ACTIVITY_RELEASE_ROOT 'harpy-activity-lab\mission_lab.py'
$stdout = Join-Path $PSScriptRoot 'fixture-stdout.txt'
$stderr = Join-Path $PSScriptRoot 'fixture-stderr.txt'
$arguments = @('-B', $service, '--discord', '--bound-roster', '--no-inbox-dms', '--port', '8799')
& $config.python @arguments 1>> $stdout 2>> $stderr
exit $LASTEXITCODE
"""


def stage_rehearsal_releases(releases):
    """Freeze two usable synthetic build identities and a rollback target."""
    names = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).decode().split("\0")
    first = releases / BASE
    files = {}
    for name in filter(runtime_path, names):
        path = first / name
        body = (ROOT / name).read_bytes()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
        files[name] = digest(body)
    for sha in (BASE, NEXT, FAILED):
        target = releases / sha
        if sha != BASE:
            shutil.copytree(first, target)
        write_json(target / MANIFEST, {"format": 1, "sha": sha, "files": files})


def configure(root):
    control, runtime, releases = (root / name for name in ("control", "runtime", "releases"))
    for folder in (control, runtime, releases):
        folder.mkdir()
    stage_rehearsal_releases(releases)
    write_json(runtime / "fixture-settings.json", {"keep": True})
    write_json(control / "active.json", {"sha": BASE})
    for script in ("WindowsActivityTask.ps1", "rehearsal-task.ps1"):
        shutil.copyfile(WINDOWS / script, control / script)
    for script in ("activity_updater.py", "activity_release.py", "activity_maintenance.py"):
        shutil.copyfile(WINDOWS.parent / script, control / script)
    offline = control / "offline"
    offline.mkdir()
    shutil.copyfile(WINDOWS / "offline-network.py", offline / "sitecustomize.py")
    launcher = control / "fixture-launcher.ps1"
    launcher.write_text(LAUNCHER, encoding="utf-8")
    powershell = Path(os.environ["windir"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    commands = [str(powershell), *POWERSHELL_FLAGS]
    bridge = [*commands, str(control / "WindowsActivityTask.ps1"), "-Mode"]
    test_task = [*commands, str(control / "rehearsal-task.ps1"), "-Control", str(control)]
    config = {
        "activity_port": 8799,
        "app_root": str(control),
        "python": sys.executable,
        "private_launcher": str(launcher),
        "private_launcher_sha256": db_digest(launcher),
        "releases": str(releases),
        "runtime": str(runtime),
        "start": [*bridge, "Start"],
        "stop": [*bridge, "Stop"],
    }
    write_json(control / "host.json", config)
    return Host(control, config), test_task, bridge


def command(argv):
    return subprocess.check_output(argv, timeout=65, stdin=subprocess.DEVNULL).strip()


def request(path="/api/activity/config", view=None, data=None):
    headers = {"Origin": DISCORD_ORIGIN, "Content-Type": "application/json"}
    if view:
        headers[HEADER] = view
    body = json.dumps(data).encode() if data is not None else None
    target = Request(ORIGIN + path, data=body, headers=headers)
    try:
        with build_opener(ProxyHandler({})).open(target, timeout=5) as response:
            return response.status, json.load(response)
    except HTTPError as error:
        with error:
            return error.code, json.load(error)


def assert_ready(host, inspect, sha):
    def healthy_state():
        state = host.gate.status()
        return state if state["fresh"] else None

    state = wait_for(healthy_state, timeout=35)
    bridge = json.loads(command([*inspect, "Inspect"]))
    assert bridge == {
        "task_state": "Running",
        "action_matches": True,
        "listener_pid": state["pid"],
    }
    assert state["sha"] == sha and state["reservation"] is None and alive(state["pid"])
    assert host.gate.campaign_storage(state["epoch"]).root == host.runtime
    status, config = request()
    assert status == 200 and config["instance_presence"]
    return state


def denied(operation, reason):
    try:
        operation()
    except MaintenanceError as error:
        if reason not in str(error):
            raise
    else:
        raise AssertionError("This update should have been denied.")


def wait_for_idle(host):
    # The HTTP response can arrive before the server leaves its in-flight guard.
    def idle():
        state = host.gate.status()
        return state["fresh"] and not state["active"] and not state["inflight"]

    wait_for(idle, timeout=10)


def verify_views(host):
    active, hidden = (str(uuid4()) for _ in range(2))
    for view in (active, hidden):
        assert request(view=view)[0] == 200
    assert host.gate.status()["active"] == 2
    denied(lambda: host.apply(NEXT, quiet_seconds=1), "not yet quiet")
    presence = "/api/activity/presence"
    assert request(presence, active, {"action": "leave"})[0] == 200
    assert host.gate.status()["active"] == 1
    denied(lambda: host.apply(NEXT, quiet_seconds=1), "not yet quiet")
    with host.gate.transaction() as database:
        # Simulate a disconnected tab without waiting for its heartbeat deadline.
        database.execute("UPDATE views SET heard=? WHERE id=?", (time() - 31, hidden))
    assert host.gate.status()["unknown"] == 1
    denied(lambda: host.apply(NEXT, quiet_seconds=1), "not yet quiet")
    assert request(presence, hidden, {"action": "heartbeat"})[0] == 200
    assert request(presence, hidden, {"action": "leave"})[0] == 200
    wait_for_idle(host)
    host.gate.confirm_empty()

    def reserve():
        try:
            return host.gate.reserve(NEXT, 1, current=BASE)
        except MaintenanceError as error:
            if "not yet quiet" not in str(error):
                raise
            return None

    claim = wait_for(reserve, timeout=6)
    assert request(view=str(uuid4()))[0] == 503
    assert request("/api/activity/safety", str(uuid4()), {"revision": 0, "pause": True})[0] == 503
    host.gate.defer_before_stop(claim)
    print("Two views, verified departure, disconnect, and a late join/write: passed.", flush=True)


def verify_updates(host, inspect, old):
    broken = host.runtime / "incomplete.sqlite3"
    broken.write_bytes(b"intentionally incomplete synthetic SQLite store")
    denied(lambda: allowed(host, NEXT), "backup or restore verification failed")
    assert assert_ready(host, inspect, BASE)["pid"] == old["pid"]
    assert json.loads(host.pointer.read_bytes()) == {"sha": BASE}
    broken.unlink()
    print("Incomplete backup preserved the original PID and pointer.", flush=True)

    assert allowed(host, NEXT) == "applied"
    current = assert_ready(host, inspect, NEXT)
    assert current["epoch"] != old["epoch"] and not alive(old["pid"])
    receipts = [
        json.loads(path.read_bytes()) for path in host.control.glob("attempt-*/status.json")
    ]
    (successful,) = (receipt for receipt in receipts if receipt["phase"] == "applied")
    assert successful["previous"] == BASE and successful["candidate"] == NEXT
    assert successful["backup"].startswith("backup-") and successful["manifest_sha256"]
    print("Verified backup, restored stores, exact candidate PID and health: passed.", flush=True)

    mission = host.gate.campaign_storage(current["epoch"]).database
    with closing(sqlite3.connect(mission)) as database, database:
        database.execute("CREATE TABLE rehearsal_only (value TEXT)")
        database.execute("INSERT INTO rehearsal_only VALUES ('before migration')")
    migrate = """
import sqlite3, sys
with sqlite3.connect(sys.argv[1]) as database:
    database.execute("UPDATE rehearsal_only SET value='failed change'")
sys.exit(1)
"""
    host.config["migrate"] = [sys.executable, "-B", "-c", migrate, str(mission)]
    denied(lambda: allowed(host, FAILED), "previous build and data were restored")
    rolled_back = assert_ready(host, inspect, NEXT)
    assert rolled_back["epoch"] != current["epoch"] and not alive(current["pid"])
    with closing(sqlite3.connect(mission)) as database:
        assert database.execute("SELECT value FROM rehearsal_only").fetchone() == (
            "before migration",
        )
    assert json.loads(host.pointer.read_bytes()) == {"sha": NEXT}
    print("Failed migration restored the previous build and synthetic campaign data.", flush=True)


def main():
    if (
        sys.platform != "win32"
        or os.getenv("GITHUB_ACTIONS") != "true"
        or os.getenv("RUNNER_OS") != "Windows"
    ):
        raise SystemExit("Run only on the disposable GitHub-hosted Windows VM.")
    runner_temp = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    with TemporaryDirectory(prefix="harpy-rehearsal-", dir=runner_temp) as folder:
        host, task, inspect = configure(Path(folder))
        register_synthetic_campaign(host, provision=True)
        command([*task, "-Operation", "Register"])
        try:
            command([*task, "-Operation", "Start"])
            first = assert_ready(host, inspect, BASE)
            print("Actual interactive Windows task read its protected test account.", flush=True)
            wait_for_idle(host)
            outcome = json.loads(command([*task, "-Operation", "ProbeStop"]))
            assert outcome["listener_stopped"] and outcome["previous_pid"] == first["pid"]
            assert not alive(first["pid"])
            print(json.dumps(outcome), flush=True)
            host.gate.stop(first["epoch"])
            command([*task, "-Operation", "Start"])
            old = assert_ready(host, inspect, BASE)
            assert old["epoch"] != first["epoch"]
            wait_for_idle(host)
            host.gate.confirm_empty()
            denied(lambda: host.apply(NEXT, quiet_seconds=1), "disabled")
            (host.control / "enable-auto-apply").touch()
            verify_views(host)
            verify_updates(host, inspect, old)
        except Exception:
            log = host.control / "fixture-stderr.txt"
            if log.is_file() and log.stat().st_size:
                print("\n".join(log.read_text(encoding="utf-16").splitlines()[-12:]), flush=True)
            raise
        finally:
            command([*task, "-Operation", "Cleanup"])


if __name__ == "__main__":
    main()
