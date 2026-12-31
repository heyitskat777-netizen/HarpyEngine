"""Offline tests of the publisher and operator verifier, never a provider test."""

import json
import os
import queue
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
from time import monotonic, sleep, time
from types import SimpleNamespace
from urllib.parse import urlsplit
from uuid import UUID

import activity_held_ai_readiness as readiness
import pytest
from activity_ai_trial import ActivityAIHost
from activity_maintenance import Gate, MaintenanceError
from campaign_registry import CampaignRegistry

SHA = "a" * 40
SEAL = "b" * 64
APP = "111111111111111111"
OWNER = "100000000000000003"
TARGET = "2d273f58-0281-41de-b691-cdb04dfb760a"
OTHER = "d0f26a73-357e-4f64-b3e9-71eac6a9d67a"
HOLD_BODY = {"error": "The Activity is unavailable for maintenance. Reopen later."}


def _sealed(tmp_path):
    """Real Activity gate with the reviewed host controller's sealed row shape."""
    now = [time() - 3]
    gate = Gate(tmp_path / "guard.sqlite3", clock=lambda: now[0])
    stopped_pid = os.getpid() + 1
    original = gate.start(SHA, stopped_pid, None)
    gate.heartbeat(original)
    gate.confirm_empty()
    now[0] += 2
    gate.heartbeat(original)
    # The stock gate deliberately no-ops on the same SHA. The separate
    # operator controller owns that hold in production. The synthetic seal
    # below models its exact same-build record on the native admission fence.
    assert gate.reserve(SHA, 1, current=SHA) is None
    hold = gate.reserve("c" * 40, 1, current=SHA)
    assert hold is not None
    with gate.transaction() as db:
        db.execute("""CREATE TABLE operator_cutover (
            token TEXT PRIMARY KEY, previous TEXT, target TEXT, phase TEXT, backup_digest TEXT
        )""")
        db.execute(
            "INSERT INTO operator_cutover VALUES (?,?,?,?,?)",
            (hold.key, SHA, SHA, "sealed", SEAL),
        )
    gate.record_stopped(hold.key, stopped_pid)
    return gate, hold, now


def _arm(gate, hold, campaign=TARGET, *, configured=True, replaces=None):
    return readiness.arm(
        gate,
        token=hold.key,
        sha=SHA,
        seal=SEAL,
        application=APP,
        campaign=campaign,
        configured=configured,
        replaces=replaces,
    )


def _start(gate, hold, pid):
    epoch = gate.start(SHA, pid, hold.key)
    gate.heartbeat(epoch)
    return epoch


def _provider(tmp_path, *campaigns):
    return ActivityAIHost.from_environment(
        tmp_path / "synthetic-usage.sqlite3",
        {
            "GIRLFRAME_ACTIVITY_AI_CAMPAIGNS": ",".join(campaigns),
            "OPENAI_API_KEY": "synthetic-offline-fixture",
        },
    )


def _report(gate, req, epoch, tmp_path, ai_host, *, parsed=True):
    readiness.report_startup(
        gate,
        token=req.token,
        epoch=epoch,
        runtime=tmp_path,
        catalog=CampaignRegistry(tmp_path / "activity-campaigns.sqlite3"),
        application=APP,
        guild=None,
        ai_host=ai_host,
        provider_parsed=parsed,
    )


def _verify(gate, req, epoch, pid):
    with gate.transaction() as db:
        readiness.verify_held_ai_readiness(db, req, epoch=epoch, pid=pid, now=gate.clock())


@pytest.fixture
def scoped(tmp_path, monkeypatch):
    monkeypatch.setattr(readiness, "_canonical_off", lambda *_: True)
    return _sealed(tmp_path)


@pytest.mark.parametrize(
    ("provider_scopes", "parsed"),
    [((), True), ((OTHER,), True), ((TARGET, OTHER), True), ((TARGET,), False)],
)
def test_verifier_denies_absent_wrong_multiple_or_invalid_provider(
    tmp_path,
    scoped,
    provider_scopes,
    parsed,
):
    gate, hold, _ = scoped
    req = _arm(gate, hold)
    epoch = _start(gate, hold, os.getpid())
    _report(gate, req, epoch, tmp_path, _provider(tmp_path, *provider_scopes), parsed=parsed)
    with pytest.raises(MaintenanceError, match="could not be verified"):
        _verify(gate, req, epoch, os.getpid())
    with pytest.raises(MaintenanceError, match="maintenance"), gate.work():
        pytest.fail("optional check admitted work")


def test_same_generation_recheck_only_and_never_unholds(tmp_path, scoped):
    gate, hold, now = scoped
    req = _arm(gate, hold)
    pid = os.getpid()
    epoch = _start(gate, hold, pid)
    _report(gate, req, epoch, tmp_path, _provider(tmp_path, TARGET))
    _verify(gate, req, epoch, pid)
    # An interrupted controller reopens the DB, not a previous offline report.
    independent = Gate(gate.path, clock=lambda: now[0])
    _verify(independent, req, epoch, pid)
    with pytest.raises(MaintenanceError):
        _verify(independent, req, epoch, pid + 1)
    with pytest.raises(MaintenanceError):
        _verify(independent, req, "b" * 32, pid)
    assert independent.status()["reservation"] == hold.key


@pytest.mark.parametrize("failure", ["missing", "partial", "invalid", "stale", "unsealed"])
def test_missing_partial_invalid_stale_or_unsealed_receipt(tmp_path, scoped, failure):
    gate, hold, now = scoped
    req = _arm(gate, hold)
    pid = os.getpid()
    epoch = _start(gate, hold, pid)
    if failure != "missing":
        _report(gate, req, epoch, tmp_path, _provider(tmp_path, TARGET))
        sql = {
            "partial": "UPDATE operator_ai_readiness SET assistance_off=NULL",
            "invalid": "UPDATE operator_ai_readiness SET scope_matches=2",
            "stale": "UPDATE operator_ai_readiness SET sampled=sampled-301",
            "unsealed": "UPDATE operator_cutover SET phase='held'",
        }[failure]
        with gate.transaction() as db:
            db.execute(sql)
    now[0] += 1
    gate.heartbeat(epoch)
    with pytest.raises(MaintenanceError, match="could not be verified"):
        _verify(gate, req, epoch, pid)
    assert gate.status()["reservation"] == hold.key


def test_failed_rollback_cannot_reuse_candidate_proof(tmp_path, scoped, monkeypatch):
    gate, hold, _ = scoped
    req = _arm(gate, hold)
    candidate_pid = os.getpid()
    epoch = _start(gate, hold, candidate_pid)
    host = _provider(tmp_path, TARGET)
    _report(gate, req, epoch, tmp_path, host)
    _verify(gate, req, epoch, candidate_pid)
    with pytest.raises(MaintenanceError):
        _arm(gate, hold, configured=False, replaces=req)  # Still running.
    gate.stop(epoch)
    rollback = _arm(gate, hold, configured=False, replaces=req)
    assert rollback.nonce != req.nonce
    prior_pid = candidate_pid + 2
    prior_epoch = _start(gate, hold, prior_pid)
    monkeypatch.setattr(readiness, "os", SimpleNamespace(getpid=lambda: prior_pid))
    # A failed restore still has the candidate configuration.
    _report(gate, rollback, prior_epoch, tmp_path, host)
    for request in (req, rollback):
        with pytest.raises(MaintenanceError):
            _verify(gate, request, prior_epoch, prior_pid)
    with pytest.raises(MaintenanceError, match="maintenance"), gate.work():
        pytest.fail("failed rollback admitted work")
    gate.stop(prior_epoch)
    recovery = _arm(gate, hold, configured=False, replaces=rollback)
    recovered_pid = prior_pid + 1
    recovered_epoch = _start(gate, hold, recovered_pid)
    monkeypatch.setattr(readiness, "os", SimpleNamespace(getpid=lambda: recovered_pid))
    _report(gate, recovery, recovered_epoch, tmp_path, _provider(tmp_path))
    _verify(gate, recovery, recovered_epoch, recovered_pid)
    assert gate.status()["reservation"] == hold.key


def test_ordinary_hold_does_not_create_an_ai_receipt(tmp_path, scoped):
    gate, hold, _ = scoped
    epoch = _start(gate, hold, os.getpid())
    readiness.report_startup(
        gate,
        token=hold.key,
        epoch=epoch,
        runtime=tmp_path,
        catalog=CampaignRegistry(tmp_path / "unused.sqlite3"),
        application=APP,
        guild=None,
        ai_host=None,
        provider_parsed=False,
    )
    with gate.transaction() as db:
        assert not db.execute(
            "SELECT 1 FROM sqlite_schema WHERE name='operator_ai_readiness'"
        ).fetchone()


_CHILD = """
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
import os
import sys
if sys.platform == "win32":
    # Python's Windows version lookup can run "ver" on first use. Cache it
    # before the audit hook so every application import stays sandboxed.
    import platform
    platform.system()
root = Path(sys.argv[1])
sys.path[:0] = [str(root / "harpy-activity-lab"), str(root / "src"), str(root / "tests")]
def audit(event, args):
    if event in ("socket.connect", "socket.bind") and (
        not isinstance(args[1], tuple) or args[1][0] not in (None, "localhost", "127.0.0.1")
    ):
        raise AssertionError("Non-loopback traffic is forbidden in this fixture.")
    if event in ("socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr") and (
        args[0] not in (None, "localhost", "127.0.0.1")
    ):
        raise AssertionError("Non-loopback lookup is forbidden in this fixture.")
    if event in ("socket.sendto", "subprocess.Popen", "os.system"):
        raise AssertionError("No subprocess or datagram may escape the fixture.")
sys.addaudithook(audit)
import campaign_bot
import mission_lab as app
from activity_maintenance import Gate
from campaign_registry import CampaignRegistry
from discord_session import DiscordSessions
from discord_test_host import CONFIG, offline_discord_request
campaign_bot.serve_commands = lambda *args, **kwargs: nullcontext()
app.HERE = Path(sys.argv[2])
app.serve(
    None, 0, True, DiscordSessions(replace(CONFIG, multi_server=True, allow_dm=True),
                                  offline_discord_request),
    bound_roster=True, campaign_roles_only=True, inbox_dms=False,
    campaign_registry=CampaignRegistry(app.RUNTIME / "activity-campaigns.sqlite3"),
    campaign_bot_token="synthetic-no-transport", participant_lookup=lambda *_: None,
    pilot_slots={},
    maintenance=Gate(Path(os.environ["HARPY_ACTIVITY_GATE"])),
)
"""


def _get(port, path):
    with closing(HTTPConnection("127.0.0.1", port, timeout=5)) as conn:
        conn.request("GET", path, headers={"Cache-Control": "no-store"})
        response = conn.getresponse()
        assert response.getheader("Set-Cookie") is None
        return response.status, json.load(response)


def test_actual_held_app_reads_canonical_scope_and_keeps_http_closed(tmp_path, monkeypatch):
    import mission_lab
    from discord_test_host import CONFIG

    from girlframe.services.director_observation import DirectorObservationService
    from girlframe.services.read_only_bot import GuildViewer

    assert APP == CONFIG.client_id
    tmp_path = tmp_path.resolve()
    monkeypatch.setattr(mission_lab, "RUNTIME", tmp_path)
    catalog = CampaignRegistry(tmp_path / "activity-campaigns.sqlite3")
    bindings = []
    for ix, name in enumerate(("Focused fixture", "Excluded fixture"), 1):
        guild, role = str(100000000000000020 + ix), str(100000000000000030 + ix)
        bindings.append(
            catalog.register(
                application_id=APP,
                guild_id=guild,
                owner_id=OWNER,
                actor_id=OWNER,
                role_id=role,
                role_guild_id=guild,
                handler_id=OWNER,
                interaction_id=guild,
                name=name,
                facilitator_id=OWNER,
                provision=mission_lab.provision_managed_campaign,
            )
        )
    assert len(catalog.bindings(APP)) == 2
    # Make the excluded campaign's canonical policy different. Nobody can
    # send a provider request here, and that campaign is never nominated.
    excluded = mission_lab.open_managed_campaign(bindings[1], initialize=False).store
    try:
        policy = DirectorObservationService(
            excluded,
            activity_shadow=True,
            reviewed_activity_trial=True,
            facilitator_id=int(OWNER),
        )
        viewer = GuildViewer(int(OWNER), excluded.policy.guild_id, True, True, activity_review=True)
        assert policy.configure_activity(viewer, "synthetic-excluded-policy", 0, True)["enabled"]
    finally:
        excluded.engine.dispose()
    project = Path(__file__).resolve().parent.parent
    # The release SDK is a generated asset. These blocked HTTP probes use no
    # browser, so provide a fixture asset without editing the checkout.
    assets = tmp_path / "release-assets"
    assets.mkdir()
    for name in ("index.html", *mission_lab.UI_FILES):
        dest = assets / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(project / "harpy-activity-lab" / name, dest)
    (assets / "release-sdk.js").write_text("/* unused synthetic SDK */", encoding="utf-8")
    synthetic = {
        key: os.environ[key] for key in ("SYSTEMROOT", "PATH", "TMP", "TEMP") if key in os.environ
    }
    gate, hold, _ = _sealed(tmp_path)
    # Have the held app and verifier share the real clock for this process check.
    gate = Gate(gate.path)
    campaign = str(UUID(bindings[0].id))
    req = _arm(gate, hold, campaign)
    env = synthetic | {
        "HARPY_ACTIVITY_ENGINE_ROOT": str(project),
        "HARPY_ACTIVITY_RUNTIME_ROOT": str(tmp_path),
        "HARPY_ACTIVITY_BUILD_SHA": SHA,
        "HARPY_ACTIVITY_GATE": str(gate.path),
        "HARPY_ACTIVITY_RESERVATION": hold.key,
        "GIRLFRAME_ACTIVITY_AI_CAMPAIGN": campaign,
        "OPENAI_PROJECT_ID": "proj_synthetic",
        "GIRLFRAME_ACTIVITY_AI_ROLES_" + UUID(campaign).hex.upper(): json.dumps(
            {
                "version": 1,
                "campaign": campaign,
                "roles": ["bonds"],
                "project": "proj_synthetic",
                "model": "synthetic-pilot",
                "revision": 1,
                "policy_revision": 1,
            }
        ),
        "OPENAI_API_KEY": "synthetic-offline-fixture",
    }
    with (tmp_path / "fixture-stderr.log").open("wb") as stderr:
        proc = subprocess.Popen(
            [sys.executable, "-I", "-B", "-c", _CHILD, str(project), str(assets)],
            env=env,
            cwd=tmp_path,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=stderr,
        )
        lines = queue.Queue()
        listener = Thread(target=lambda: lines.put(proc.stdout.readline(8193)), daemon=True)
        listener.start()
        try:
            startup = lines.get(timeout=25)
            assert startup, "the synthetic Activity exited before listener readiness"
            ready = json.loads(startup)
            origin = urlsplit(ready["origin"])
            assert origin.scheme == "http" and origin.hostname == "127.0.0.1"
            assert set(ready) == {"origin", "pilots", "discord_activity_origin"}
            deadline = monotonic() + 10
            while monotonic() < deadline:
                try:
                    current = gate.status()
                    _verify(gate, req, current["epoch"], current["pid"])
                    break
                except MaintenanceError:
                    sleep(0.1)
            else:
                pytest.fail("the held app did not publish its native scoped receipt")
            assert current["epoch"] != hold.epoch and current["pid"] != hold.pid
            assert current["reservation"] == hold.key
            assert _get(origin.port, "/api/activity/config") == (503, HOLD_BODY)
            assert _get(origin.port, "/api/activity/ai-setup") == (503, HOLD_BODY)
            with gate.transaction() as db:
                proof = db.execute(
                    "SELECT configured, scope_matches, assistance_off FROM operator_ai_readiness"
                ).fetchone()
                assert tuple(proof) == (1, 1, 1)
            with closing(sqlite3.connect(tmp_path / "activity-ai-usage.sqlite3")) as db:
                assert db.execute("SELECT COUNT(*) FROM ai_daily_attempts").fetchone() == (0,)
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=12)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
            listener.join(timeout=3)
            proc.stdout.close()
        assert proc.returncode == 0
