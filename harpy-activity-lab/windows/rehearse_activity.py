"""Exercise the actual Activity and Task Scheduler in a disposable Windows VM."""

import io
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
from zipfile import ZipFile

from activity_maintenance import DISCORD_HEADER, HEADER, MaintenanceError
from activity_release import MANIFEST, SDK, digest, runtime_path
from activity_updater import Host, alive, db_digest, queue_lock, wait_for, write_json
from test_activity_updater import BASE, NEXT, allowed, evidence, register_synthetic_campaign

WINDOWS = Path(__file__).resolve().parent
ROOT = WINDOWS.parents[1]
FAILED = "3" * 40
ORIGIN = "http://127.0.0.1:8799"
DISCORD_ORIGIN = "https://100000000000000001.discordsays.com"
HOME, OTHER = "100000000000000002", "100000000000000012"
PLATFORM = "synthetic-shared-instance"
SDK_FIXTURE = b"""
export class DiscordSDK {
    guildId = null;
    instanceId = 'synthetic-shared-instance';
    ready = async () => {};
    commands = {
        authorize: async () => ({code:'synthetic-activity'}),
        authenticate: async () => ({user:{id:'100000000000000003'}}),
    };
}
"""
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
$env:GIRLFRAME_ACTIVITY_SETUP_BOT_TOKEN = 'synthetic-bot-fixture'
$env:HARPY_REHEARSAL_DISCORD = '1'
$env:HARPY_ACTIVITY_LOOPBACK_ONLY = '1'
$env:PYTHONPATH = Join-Path $PSScriptRoot 'offline'
$service = Join-Path $env:HARPY_ACTIVITY_RELEASE_ROOT 'harpy-activity-lab\mission_lab.py'
$stdout = Join-Path $PSScriptRoot 'fixture-stdout.txt'
$stderr = Join-Path $PSScriptRoot 'fixture-stderr.txt'
$arguments = @('-B', $service, '--discord', '--bound-roster', '--multi-server',
    '--allow-dm', '--no-inbox-dms', '--port', '8799')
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
    (first / SDK).write_bytes(SDK_FIXTURE)
    files[SDK] = digest(SDK_FIXTURE)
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
    for script in ("WindowsActivityTask.ps1", "rehearsal-task.ps1", "Stage-HarpyEngine.ps1"):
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
        "repository": "owner/repo",
        "quiet_seconds": 2,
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
    write_json(control / "fixture-discord.json", {PLATFORM: False})
    fake_ci(control, releases / NEXT)
    return Host(control, config), test_task, bridge


def fake_ci(control, release):
    package = io.BytesIO()
    with ZipFile(package, "w") as file:
        for path in release.rglob("*"):
            if path.is_file():
                file.write(path, path.relative_to(release).as_posix())
    wrapped = control / "fixture-artifact.zip"
    with ZipFile(wrapped, "x") as artifact:
        artifact.writestr(f"harpy-activity-{NEXT}.zip", package.getvalue())
    run, jobs = evidence()
    prefix = "repos/owner/repo"
    write_json(
        control / "fixture-ci.json",
        {
            prefix + "/git/ref/heads/main": {"object": {"sha": NEXT}},
            prefix
            + (
                "/actions/workflows/activity-release.yml/runs"
                f"?branch=main&event=push&head_sha={NEXT}"
            ): {
                "workflow_runs": [run],
            },
            prefix + "/actions/runs/15/attempts/2/jobs?per_page=100": {"jobs": jobs},
            prefix + "/actions/runs/15/artifacts?per_page=100": {
                "artifacts": [
                    {
                        "name": f"harpy-activity-{NEXT}-attempt-2",
                        "id": 20,
                        "expired": False,
                        "digest": "sha256:" + db_digest(wrapped),
                    }
                ]
            },
        },
    )


def staging(host, *args):
    script = str(host.control / "Stage-HarpyEngine.ps1")
    powershell = host.config["start"][0]
    env = os.environ | {
        "PYTHONPATH": str(host.control / "offline"),
        "HARPY_ACTIVITY_LOOPBACK_ONLY": "1",
    }
    return subprocess.check_output(
        [powershell, *POWERSHELL_FLAGS, script, *args],
        timeout=65,
        env=env,
        stdin=subprocess.DEVNULL,
    )


def queue_status(host, state, reason=None):
    def current():
        path = host.control / "queue-status.json"
        if path.is_file():
            result = json.loads(path.read_bytes())
            if result["state"] == state and (reason is None or result.get("reason") == reason):
                return result
        return None

    return wait_for(current, timeout=55)


def wait_for_watcher_exit(host):
    def stopped():
        with queue_lock(host.control / "watch.lock") as locked:
            return locked

    wait_for(stopped, timeout=12)


def command(argv):
    return subprocess.check_output(argv, timeout=65, stdin=subprocess.DEVNULL).strip()


def request(path="/api/activity/config", view=None, data=None, *, session=None):
    headers = {"Origin": DISCORD_ORIGIN, "Content-Type": "application/json"}
    if view:
        headers[HEADER] = view
        headers[DISCORD_HEADER] = PLATFORM
    if session:
        headers["Authorization"] = "Bearer " + session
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


def sign_in(view, guild=None):
    assert request(view=view)[0] == 200
    status, nonce = request("/api/discord/challenge", view, {})
    assert status == 200
    status, response = request(
        "/api/discord/session",
        view,
        {
            "nonce": nonce["nonce"],
            "code": "synthetic-activity",
            "guild_id": guild,
        },
    )
    assert status == 200, response
    return response["session"]


def verify_views(host, task, inspect, old, campaigns):
    present = "/api/activity/presence"
    one, two = (str(uuid4()) for _ in range(2))
    dm = sign_in(one)
    ordinary = sign_in(two, OTHER)
    for view, token, expected in ((one, dm, set(campaigns)), (two, ordinary, {campaigns[1]})):
        status, picker = request("/api/campaigns", view, session=token)
        assert status == 200 and {item["id"] for item in picker["campaigns"]} == expected
    assert host.gate.status()["active"] == 2
    assert json.loads(staging(host))["state"] == "staged-not-applied"
    assert not (host.control / "queued-release.json").exists()
    denied(lambda: host.apply(NEXT, quiet_seconds=1), "disabled")
    (host.control / "enable-auto-apply").touch()
    assert json.loads(staging(host, "-ApplyVerifiedMain"))["state"] == "staged-queued"
    queue_status(host, "queued-waiting", "activity-occupied")
    assert request(present, one, {"action": "leave"})[0] == 401
    assert request(present, one, {"action": "leave"}, session=dm)[0] == 200
    assert host.gate.status()["active"] == 1
    with host.gate.transaction() as database:
        database.execute("UPDATE views SET heard=? WHERE id=?", (time() - 31, two))
    queue_status(host, "queued-waiting", "presence-unknown")
    assert host.gate.status()["discord_unknown"] == 0  # One empty instance is not host emptiness.
    assert request(present, two, {"action": "heartbeat"}, session=ordinary)[0] == 200
    queue_status(host, "queued-waiting", "activity-occupied")

    # Restart only disposable processes. The queue and lost/active view survive both.
    (host.control / "enable-auto-apply").unlink()
    wait_for_watcher_exit(host)
    assert json.loads((host.control / "queued-release.json").read_bytes())["sha"] == NEXT
    outcome = json.loads(command([*task, "-Operation", "ProbeStop"]))
    assert outcome["listener_stopped"] and outcome["previous_pid"] == old["pid"]
    host.gate.stop(old["epoch"])
    command([*task, "-Operation", "Start"])
    old = assert_ready(host, inspect, BASE)
    assert not host.gate.status()["baseline"]
    assert request(present, two, {"action": "heartbeat"}, session=ordinary)[0] == 401
    ordinary = sign_in(two, OTHER)
    assert request(present, two, {"action": "leave"}, session=ordinary)[0] == 200
    wait_for_idle(host)
    host.gate.confirm_empty()  # Explicit out-of-band confirmation on the disposable host.

    def reserve():
        try:
            return host.gate.reserve(NEXT, 1, current=BASE)
        except MaintenanceError:
            return None

    claim = wait_for(reserve, timeout=10)
    assert request(view=str(uuid4()))[0] == 503
    assert request("/api/activity/safety", str(uuid4()), {"revision": 0, "pause": True})[0] == 503
    host.gate.defer_before_stop(claim)
    print("Two servers, same-account views, reconnect, queue recovery and join/write race passed.")
    return old


def verify_updates(host, inspect, old):
    broken = host.runtime / "incomplete.sqlite3"
    (host.control / "enable-auto-apply").touch()
    broken.write_bytes(b"intentionally incomplete synthetic SQLite store")
    denied(lambda: allowed(host, NEXT), "backup or restore verification failed")
    assert assert_ready(host, inspect, BASE)["pid"] == old["pid"]
    assert json.loads(host.pointer.read_bytes()) == {"sha": BASE}
    broken.unlink()
    print("Incomplete backup preserved the original PID and pointer.", flush=True)

    # Resume consumes the already verified queue, without contacting GitHub at all.
    (host.control / "fixture-ci.json").rename(host.control / "fixture-ci-disabled.json")
    staging(host, "-ResumeQueue")
    queue_status(host, "applied")
    current = assert_ready(host, inspect, NEXT)
    assert current["epoch"] != old["epoch"] and not alive(old["pid"])
    receipts = [
        json.loads(path.read_bytes()) for path in host.control.glob("attempt-*/status.json")
    ]
    (successful,) = (receipt for receipt in receipts if receipt["phase"] == "applied")
    assert successful["previous"] == BASE and successful["candidate"] == NEXT
    assert successful["backup"].startswith("backup-") and successful["manifest_sha256"]
    assert json.loads((host.control / "queued-release.json").read_bytes()) == {}
    assert allowed(host, NEXT) == "already-running"
    print("Queued update applied once, with verified restore and exact candidate PID.", flush=True)
    (host.control / "enable-auto-apply").unlink()
    wait_for_watcher_exit(host)
    (host.control / "enable-auto-apply").touch()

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
    write_json(host.control / "host.json", host.config)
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
        campaigns = (
            register_synthetic_campaign(host, provision=True),
            register_synthetic_campaign(host, provision=True, other=True),
        )
        command([*task, "-Operation", "Register"])
        try:
            command([*task, "-Operation", "Start"])
            first = assert_ready(host, inspect, BASE)
            print("Actual interactive Windows task read its protected test account.", flush=True)
            wait_for_idle(host)
            host.gate.confirm_empty()
            print(command(["node", str(WINDOWS / "verify-presence.cjs")]).decode(), flush=True)
            closed = host.gate.status()
            assert closed["active"] + closed["unknown"] == 2
            with host.gate.transaction() as database:
                database.execute("UPDATE views SET heard=? WHERE retired=0", (time() - 31,))
            assert host.gate.waiting_reason(host.gate.status(), 1) == "presence-unknown"
            host.gate.confirm_empty()  # The disposable browser contexts have both closed.
            old = verify_views(host, task, inspect, first, campaigns)
            verify_updates(host, inspect, old)
        except Exception:
            log = host.control / "fixture-stderr.txt"
            if log.is_file() and log.stat().st_size:
                print("\n".join(log.read_text(encoding="utf-16").splitlines()[-12:]), flush=True)
            raise
        finally:
            (host.control / "enable-auto-apply").unlink(missing_ok=True)
            wait_for_watcher_exit(host)
            command([*task, "-Operation", "Cleanup"])


if __name__ == "__main__":
    main()
