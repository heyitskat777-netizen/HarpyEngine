"""Exercise the installed Activity entry point with synthetic Discord and model IO."""

import json
import os
import shutil
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import replace
from http import HTTPStatus
from pathlib import Path
from threading import Timer
from time import time
from uuid import UUID

import activity_handler_launcher
import mission_lab
import pytest
from activity_handler_launcher import CONFIG_ENV, KEY_ENV, load_handler_activity
from activity_release import FILES, MANIFEST, ROOTS, SDK, digest, runtime_path
from campaign_registry import CampaignBinding, CampaignRegistry
from ordinary_handler_reply import CONSENT_FIELD, HandlerChoice, OrdinaryReplyPrompt
from PIL import __file__ as pillow_file
from test_activity_live_sol import reply
from test_activity_scene_work import WORK, resolve, select_campaign
from test_campaign_role_access import CONFIG, request, role_activity
from test_facilitator_handler_sheet import SETUP
from test_handler_pilot_view import login
from test_managed_handler_scene import LINE, OPENING, consent, status
from test_managed_handler_scene import prepare as prepare_opening
from test_ordinary_handler_reply import (
    ANSWER,
    ASK,
    OPTIONS,
    POLICY,
    QUESTION,
    TEXT,
    enable_handler,
    ledger,
    prepare,
    set_clock,
    wait_for,
)

from girlframe.ai.model_transport import OpenAIResponses
from girlframe.engine.ai_pilot_intake import ai_pilot_id
from girlframe.engine.m3_handler_consequences import active_handler
from girlframe.services.m2_state import load_state

BUILD = "7" * 40
PROJECT = "proj_synthetic_handler_launcher"
KEY = "synthetic-handler-key"
PILOT_KEY = "synthetic-pilot-key"

_CHILD = """
import json, os, runpy, sys
from pathlib import Path
from threading import Event
from time import monotonic

release, decision = Path(sys.argv[1]), sys.argv[2]
runtime = Path(os.environ["HARPY_ACTIVITY_RUNTIME_ROOT"])
sys.path[:0] = [str(release / folder) for folder in
                ("harpy-activity-lab", "src", "tools", "tests", "tests/rules")]
sys.path.append(sys.argv[3])
runpy.run_path(str(release / "tools/offline_activity/sitecustomize.py"))
from discord_session import DiscordSessions
from discord_test_host import managed_discord_request
from girlframe.ai.model_transport import OpenAIResponses
from girlframe.services.onboarding import OnboardingStore

clock = lambda: float((runtime / "ordinary-clock").read_text(encoding="utf-8"))
store_init = OnboardingStore.__init__
def store(self, engine, policy, clock=clock, *, managed_activity=False):
    store_init(self, engine, policy, clock, managed_activity=managed_activity)
OnboardingStore.__init__ = store

sessions_init = DiscordSessions.__init__
DiscordSessions.__init__ = lambda self, config: sessions_init(
    self, config, managed_discord_request
)

def post(req, timeout):
    assert req.full_url == "https://api.openai.com/v1/responses" and timeout == 20
    assert req.get_header("Authorization") == "Bearer synthetic-handler-key"
    assert req.get_header("Openai-project") == "proj_synthetic_handler_launcher"
    data = json.loads(req.data)
    assert data["model"] == "gpt-6.2-sol" and data["service_tier"] == "default"
    assert data["store"] is False
    assert "HARPY_ACTIVITY_HANDLER_SOL_API_KEY" not in os.environ
    assert "HARPY_ACTIVITY_LIVE_SOL_API_KEY" not in os.environ
    packet = json.loads(data["input"][1]["content"])["packet"]
    with (runtime / "launcher-model-calls").open("a", encoding="utf-8") as log:
        print(json.dumps(packet), file=log)
    if decision == "hold":
        limit = monotonic() + 15
        signal = runtime / "launcher-model-release"
        while not signal.exists() and monotonic() < limit:
            Event().wait(0.025)
        assert signal.exists()
    line = (
        "Foundation can take an unchecked tally. Keep your signature pending."
        if "opening" in packet else
        "Foundation gets the open hatch on record. Leave your sign-off pending."
    )
    result = {"choice": "SAY", "line": line}
    if decision == "wait":
        result = {"choice": "WAIT", "line": ""}
    if decision == "invalid":
        result["choice"] = "BRIEF"
    return json.dumps({
        "status": "completed", "model": data["model"], "service_tier": data["service_tier"],
        "output": [{"type": "message", "role": "assistant", "content": [
            {"type": "output_text", "text": json.dumps(result)},
        ]}],
    }).encode()

provider_init = OpenAIResponses.__init__
OpenAIResponses.__init__ = lambda self, **kwargs: provider_init(self, post=post, **kwargs)
entry = release / "harpy-activity-lab" / "mission_lab.py"
sys.argv = [str(entry), "--discord", "--bound-roster", "--allow-dm", "--port", "0",
            "--stop-on-input-close", "--pilot-worker"]
runpy.run_path(str(entry), run_name="__main__")
"""


@pytest.fixture(scope="module")
def verified_release(tmp_path_factory):
    source = Path(__file__).resolve().parents[1]
    release = tmp_path_factory.mktemp("verified-activity")
    files = {}

    def copy(name):
        destination = release / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / name, destination)
        files[name] = digest(destination.read_bytes())

    for name in FILES:
        copy(name)
    for directory in ROOTS:
        for root, folders, items in os.walk(source / directory):
            # Keep the same file scope as the release archive and skip installed tools.
            folder = Path(root)
            folders[:] = [
                name
                for name in folders
                if runtime_path((folder / name).relative_to(source).as_posix())
            ]
            for item in items:
                name = (folder / item).relative_to(source).as_posix()
                if name != SDK and runtime_path(name):
                    copy(name)
    (release / SDK).write_bytes(
        (mission_lab.RUNTIME / "discord-sdk" / "embedded-app.js").read_bytes()
    )
    files[SDK] = digest((release / SDK).read_bytes())
    (release / MANIFEST).write_text(
        json.dumps({"format": 1, "sha": BUILD, "files": files}), encoding="utf-8"
    )
    return release


def config_for(binding, incarnation):
    return {
        "format": "handler-activity-v1",
        "campaign_id": str(UUID(binding.id)),
        "application_id": int(binding.application_id),
        "guild_id": int(binding.guild_id),
        "role_id": int(binding.role_id),
        "channel_id": int(binding.channel_id),
        "handler_id": int(binding.handler_id),
        "handler_incarnation": incarnation,
        "facilitator_id": int(CONFIG.handler_user_id),
        "project": PROJECT,
        "credential_ref": KEY_ENV,
    }


def registered_config(runtime, query, monkeypatch):
    path = runtime / "activity-campaigns.sqlite3"
    shutil.copyfile(
        runtime / "playtest-campaigns/discord-offline-single-role/managed-fixture.sqlite3", path
    )
    exact = UUID(query.removeprefix("?campaign="))
    binding = next(
        x
        for x in CampaignRegistry(path).bindings(CONFIG.client_id, CONFIG.guild_id)
        if UUID(x.id) == exact
    )
    with monkeypatch.context() as context:
        context.setattr(mission_lab, "RUNTIME", runtime)
        service = mission_lab.open_managed_campaign(binding, initialize=False)
        with service.store.engine.connect() as db:
            actor = active_handler(load_state(db, service.store.campaign_id))
        service.store.engine.dispose()
    assert actor and actor.incarnation
    return config_for(binding, actor.incarnation)


@contextmanager
def launch(release, runtime, config=None, *, decision="say", guard=True, key=KEY):
    inherited = {
        name: os.environ[name]
        for name in ("SYSTEMROOT", "PATH", "TMP", "TEMP")
        if name in os.environ
    }
    # The Pilot launcher remains on the normal branch with a separate synthetic enrollment.
    pilot_campaign = "0766a8d8-cb8a-53b1-a659-7c2327895c4f"
    env = inherited | {
        "HARPY_ACTIVITY_RUNTIME_ROOT": str(runtime),
        "HARPY_ACTIVITY_ENGINE_ROOT": str(release),
        "HARPY_ACTIVITY_LOOPBACK_ONLY": "1",
        "HARPY_ACTIVITY_BUILD_SHA": BUILD,
        "GIRLFRAME_ACTIVITY_DISCORD_CLIENT_ID": CONFIG.client_id,
        "GIRLFRAME_ACTIVITY_DISCORD_CLIENT_SECRET": CONFIG.client_secret,
        "GIRLFRAME_ACTIVITY_DISCORD_GUILD_ID": CONFIG.guild_id,
        "HARPY_ACTIVITY_LIVE_SOL_CAMPAIGN": pilot_campaign,
        "HARPY_ACTIVITY_LIVE_SOL_PILOTS": str(ai_pilot_id(pilot_campaign, "Synthetic Pilot")),
        "HARPY_ACTIVITY_LIVE_SOL_PROJECT": "proj_synthetic_pilot_launcher",
        "HARPY_ACTIVITY_LIVE_SOL_API_KEY": PILOT_KEY,
        KEY_ENV: key,
    }
    if guard:
        env["HARPY_ACTIVITY_GATE"] = str(runtime / "fixture-gate.sqlite3")
    if config is not None:
        path = runtime / "private-test-handler.json"
        path.write_text(json.dumps(config), encoding="utf-8")
        env[CONFIG_ENV] = str(path)
    proc = subprocess.Popen(
        [
            sys.executable,
            "-I",
            "-B",
            "-X",
            "utf8",
            "-c",
            _CHILD,
            str(release),
            decision,
            str(Path(pillow_file).resolve().parents[1]),
        ],
        cwd=runtime,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    timeout = Timer(25, proc.kill)
    timeout.start()
    try:
        first_line = proc.stdout.readline()
        timeout.cancel()
        if not first_line:
            _, error = proc.communicate(timeout=5)
            pytest.fail(error.decode("utf-8", errors="replace"))
        host = json.loads(first_line)
        assert host["origin"].startswith("http://127.0.0.1:")
        yield host
    finally:
        timeout.cancel()
        try:
            _, error = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            pytest.fail("The disposable launcher did not shut down.")
        messages = error.decode("utf-8", errors="replace")
        (runtime / "launcher-stderr").write_text(messages, encoding="utf-8")
        assert proc.returncode == 0, messages
        assert PILOT_KEY not in messages and KEY not in messages
        if guard:
            assert "Pilot worker remains off" not in messages


def calls(runtime):
    path = runtime / "launcher-model-calls"
    return (
        list(map(json.loads, path.read_text(encoding="utf-8").splitlines()))
        if path.exists()
        else []
    )


def expected_portrayal():
    # Both existing setup fixtures activate this stock synthetic profile.
    presets = json.loads(Path(__file__).with_name("handler-profiles.json").read_bytes())
    notes = next(row["notes"] for row in presets if row["name"] == "Mara")
    return {"voice": notes["voice"], "foundation_priority": notes["priority"]}


def test_normal_launcher_preserves_private_request_and_signed_readback(
    tmp_path, monkeypatch, verified_release
):
    runtime, query, other_campaign, question, manual = prepare(tmp_path)
    config = registered_config(runtime, query, monkeypatch)
    request_data = question | {CONSENT_FIELD: True}
    other_query = "?campaign=" + other_campaign
    path = f"/api/communications/handler-{CONFIG.client_id}"
    with launch(verified_release, runtime) as host:
        pilot = login(host, "invited")
        request(host, POLICY + query, pilot, status=HTTPStatus.NOT_FOUND)
        assert (
            request(host, ASK + query, pilot, question, key="ordinary-human-question")["work"]
            == manual
        )
    with launch(verified_release, runtime, config) as host:
        lead, pilot, other = (login(host, code) for code in ("handler", "invited", "other"))
        assert request(host, POLICY + query, lead) == {
            "facilitator": True,
            "enabled": False,
            "revision": 0,
        }
        request(host, POLICY + query, status=HTTPStatus.UNAUTHORIZED)
        request(host, POLICY + other_query, lead, status=HTTPStatus.NOT_FOUND)
        request(host, ASK + query, pilot, request_data, HTTPStatus.CONFLICT)
        request(host, POLICY + query, pilot, {"enabled": True, "revision": 0}, HTTPStatus.CONFLICT)
        enable_handler(host, query)
        item = request(host, ASK + query, pilot, request_data, key="launch-private")["work"]
        set_clock(runtime, 1619)
        assert not calls(runtime)
        set_clock(runtime, 1620)
        rows = wait_for(lambda: ledger(runtime), lambda rows: rows[0][1] == "committed")
        assert rows[0][:2] == (item, "committed")
        receive = request(host, path + query, pilot)["entries"]
        assert [(row["id"], row["body"]) for row in receive] == [(rows[0][2], ANSWER)]
        setup = request(host, SETUP + query, pilot)
        assert any(
            contact["id"] == f"handler-{CONFIG.client_id}" for contact in setup["communications"]
        )
        request(host, SETUP + query, other)
        assert request(host, path + query, other)["entries"] == []
        request(host, path + other_query, pilot, status=HTTPStatus.FORBIDDEN)
        transcript = f"/api/rooms/{question['room']}/transcript" + query
        assert [line["body"] for line in request(host, transcript, pilot)["entries"]] == [TEXT]
    with launch(verified_release, runtime, config) as host:
        pilot = login(host, "invited")
        assert request(host, ASK + query, pilot, request_data, key="launch-private")["work"] == item
        assert request(host, path + query, pilot)["entries"] == receive
        assert ledger(runtime) == rows
    assert calls(runtime) == [
        {
            "choices": ["SAY", "WAIT"],
            **expected_portrayal(),
            "transmission": TEXT,
            "question": QUESTION,
        }
    ]


def test_normal_launcher_shared_opening_consent_and_project_change(
    tmp_path, monkeypatch, verified_release
):
    runtime, query, room, source, other_campaign, now = prepare_opening(tmp_path)
    config = registered_config(runtime, query, monkeypatch)
    route = POLICY + "/" + room
    with launch(verified_release, runtime, config) as host:
        lead = enable_handler(host, query)
        pilot = login(host, "invited")
        assert request(host, route + query, pilot)["opening"] == source
        consent(host, route + query, lead)
        assert status(runtime, query, room) is None and not calls(runtime)
        consent(host, route + query, pilot)
        set_clock(runtime, now + 120)
        line = wait_for(lambda: request(host, route + query, pilot), lambda body: body["line"])[
            "line"
        ]
        assert line["line"] == LINE
        assert request(host, route + query, lead)["line"] == line
        request(host, route + query, login(host, "other"), status=HTTPStatus.FORBIDDEN)
        request(host, route + "?campaign=" + other_campaign, pilot, status=HTTPStatus.NOT_FOUND)
        transcript = request(host, f"/api/rooms/{room}/transcript" + query, pilot)
        assert [entry["body"] for entry in transcript["entries"]] == [OPENING]
    with launch(verified_release, runtime, config) as host:
        pilot = login(host, "invited")
        assert request(host, route + query, pilot)["line"] == line
        consent(host, route + query, pilot, value=False)
        assert request(host, route + query, pilot)["line"] is None
    with launch(
        verified_release, runtime, config | {"project": "proj_synthetic_replacement"}
    ) as host:
        lead = login(host, "handler")
        assert request(host, POLICY + query, lead) == {
            "facilitator": True,
            "enabled": False,
            "revision": 1,
        }
    assert calls(runtime) == [
        {
            "choices": ["SAY", "WAIT"],
            **expected_portrayal(),
            "opening": OPENING,
        }
    ]


@pytest.mark.parametrize(
    "decision,expected", [("wait", "waiting"), ("invalid", "claimed"), ("hold", "blocked")]
)
def test_normal_launcher_wait_bad_model_and_inflight_stop(
    tmp_path, monkeypatch, verified_release, decision, expected
):
    runtime, query, _, question, _ = prepare(tmp_path)
    config = registered_config(runtime, query, monkeypatch)
    private = f"/api/communications/handler-{CONFIG.client_id}" + query
    with launch(verified_release, runtime, config, decision=decision) as host:
        enable_handler(host, query)
        pilot = login(host, "invited")
        item = request(host, ASK + query, pilot, question | {CONSENT_FIELD: True})["work"]
        set_clock(runtime, 1620)
        wait_for(lambda: calls(runtime), lambda seen: len(seen) == 1)
        if decision == "hold":
            path = "/api/activity/safety" + query
            for pause in (True, False):
                revision = request(host, path, pilot)["revision"]
                request(host, path, pilot, {"pause": pause, "revision": revision})
            (runtime / "launcher-model-release").touch()
        wait_for(lambda: ledger(runtime), lambda rows: rows == ((item, expected, None),))
        assert request(host, private, pilot)["entries"] == []
    if decision == "invalid":
        assert "unconfirmed reply" in (runtime / "launcher-stderr").read_text(encoding="utf-8")
    with launch(verified_release, runtime, config) as host:
        assert request(host, private, login(host, "invited"))["entries"] == []
        assert ledger(runtime) == ((item, expected, None),)
        assert len(calls(runtime)) == 1


def test_normal_launcher_refuses_unverified_launch_wrong_incarnation_and_pilot_key(
    tmp_path, monkeypatch, verified_release
):
    runtime, query, _, question, manual = prepare(tmp_path)
    config = registered_config(runtime, query, monkeypatch)
    for options in ({"guard": False}, {"key": PILOT_KEY}):
        with launch(verified_release, runtime, config, **options) as host:
            pilot = login(host, "invited")
            request(host, POLICY + query, pilot, status=HTTPStatus.NOT_FOUND)
            request(host, ASK + query, pilot, question | {CONSENT_FIELD: True}, HTTPStatus.CONFLICT)
            assert (
                request(host, ASK + query, pilot, question, key="ordinary-human-question")["work"]
                == manual
            )
    assert "Handler enrollment is unavailable" in (runtime / "launcher-stderr").read_text(
        encoding="utf-8"
    )
    with launch(
        verified_release, runtime, config | {"handler_incarnation": "previous-fixture-handler"}
    ) as host:
        lead = login(host, "handler")
        assert not request(host, POLICY + query, lead)["enabled"]
        request(host, POLICY + query, lead, {"revision": 0, "enabled": True}, HTTPStatus.CONFLICT)
    assert not calls(runtime)


@pytest.fixture
def synthetic_binding():
    binding = CampaignBinding(
        "5661cdb862d85132acde23010de0fcea",
        CONFIG.client_id,
        CONFIG.guild_id,
        "999999999999999991",
        CONFIG.client_id,
        "Synthetic registered campaign",
        "888888888888888891",
        CONFIG.handler_user_id,
    )

    class SyntheticRegistry:
        def bindings(self, application, guild):
            assert application == CONFIG.client_id and guild == CONFIG.guild_id
            return [binding]

    return binding, SyntheticRegistry()


@pytest.mark.parametrize(
    "override",
    [
        {"campaign_id": "70b6fb61-d421-40b8-abbe-4d459fe62921"},
        {"application_id": 111111111111111112},
        {"guild_id": 222222222222222223},
        {"role_id": 999999999999999996},
        {"channel_id": 888888888888888897},
        {"handler_id": int(CONFIG.handler_user_id)},
        {"facilitator_id": int(CONFIG.other_user_id)},
        {"credential_ref": "HARPY_ACTIVITY_LIVE_SOL_API_KEY"},
        {"project": "malformed"},
        {"api_key": "do-not-use-inline-secrets"},
    ],
)
def test_config_requires_exact_binding_and_dedicated_secret(tmp_path, synthetic_binding, override):
    binding, registry = synthetic_binding
    release = tmp_path / "immutable"
    release.mkdir()
    path = tmp_path / "handler.json"
    path.write_text(
        json.dumps(config_for(binding, "synthetic-incarnation") | override), encoding="utf-8"
    )
    with pytest.raises(ValueError):
        load_handler_activity(
            path,
            release=release,
            registry=registry,
            discord=replace(CONFIG, multi_server=False),
            key=KEY,
            pilot_key=PILOT_KEY,
        )


def test_config_does_not_read_an_enrollment_from_the_release_or_accept_duplicate_fields(tmp_path):
    release = tmp_path / "immutable"
    release.mkdir()
    options = {
        "release": release,
        "registry": CampaignRegistry(tmp_path / "unsupplied-catalog.sqlite3"),
        "discord": CONFIG,
        "key": KEY,
        "pilot_key": PILOT_KEY,
    }
    path = release / "handler.json"
    path.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="outside the installed release"):
        load_handler_activity(path, **options)
    path = tmp_path / "handler.json"
    path.write_text('{"project":"proj_first","project":"proj_second"}', encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate fields"):
        load_handler_activity(path, **options)


def test_chooser_accepts_native_character_limits_with_escaped_unicode(
    tmp_path, monkeypatch, synthetic_binding
):
    binding, registry = synthetic_binding
    path = tmp_path / "handler.json"
    path.write_text(json.dumps(config_for(binding, "synthetic-incarnation")), encoding="utf-8")
    transmission = "\U0001f7e2" * 1200
    question = "\U0001f7e1" * 1200
    notes = "\U0001f7e3" * 400
    sizes = []

    def post(req, _timeout):
        sizes.append(len(req.data))
        payload = json.loads(req.data)
        packet = json.loads(payload["input"][1]["content"])["packet"]
        assert packet == {
            "choices": ["SAY", "WAIT"],
            "transmission": transmission,
            "question": question,
            "voice": notes,
            "foundation_priority": notes,
        }
        return reply(decision={"choice": "WAIT", "line": ""})

    monkeypatch.setattr(
        activity_handler_launcher,
        "OpenAIResponses",
        lambda **options: OpenAIResponses(post=post, **options),
    )
    enrollment = load_handler_activity(
        path,
        release=tmp_path / "release",
        registry=registry,
        discord=CONFIG,
        key=KEY,
        pilot_key=PILOT_KEY,
    )
    prompt = OrdinaryReplyPrompt(
        enrollment.actor, "synthetic-receipt", transmission, question, notes, notes
    )
    assert enrollment.choose(prompt) == HandlerChoice("WAIT")
    [size] = sizes
    assert 8192 < size <= 49_152


@pytest.mark.skipif(
    os.getenv("HARPY_ACTIVITY_HANDLER_BROWSER") != "1",
    reason="Run the isolated browser smoke with HARPY_ACTIVITY_HANDLER_BROWSER=1.",
)
def test_browser_handler_controls_use_the_signed_installed_activity(
    tmp_path, monkeypatch, verified_release
):
    runtime = tmp_path / "role-runtime"
    rooms = {}
    with role_activity(tmp_path, **OPTIONS) as host:
        lead, pilot, query = select_campaign(host)
        campaigns = request(host, "/api/campaigns", lead)["campaigns"]
        campaign = query.removeprefix("?campaign=")
        neighbor = next(row["id"] for row in campaigns if row["id"] != campaign)
        for key, title in (("private", "Private calibration"), ("stop", "Private pause")):
            created = request(
                host,
                SETUP + "/room-create" + query,
                pilot,
                {"name": title, "location": "Hangar Deck", "include_handler": True},
            )
            source = request(
                host,
                SETUP + "/room-post" + query,
                pilot,
                {"target": created["room"], "text": TEXT},
            )
            rooms[key] = {"title": title, "id": created["room"], "transmission": source["entry"]}
        for key, title in (("shared", "Shared survey"), ("revoke", "Shared withdrawal")):
            made = request(
                host,
                SETUP + "/room-create" + query,
                pilot,
                {
                    "name": title,
                    "location": "Hangar Deck",
                    "include_handler": True,
                    "recipients": [CONFIG.handler_user_id],
                    "brief": {"texts": {"gm": OPENING}, "request_ai": False, "notes": ""},
                },
            )
            filed = request(
                host, WORK + "/resolve" + query, lead, resolve(made["work"], 0, {"gm": OPENING})
            )
            [invitation] = request(host, SETUP + query, lead)["scene_invites"]
            request(
                host,
                SETUP + "/scene-invite-decision" + query,
                lead,
                {"id": invitation["id"], "decision": "accept"},
            )
            for actor in (lead, pilot):
                request(host, SETUP + "/enter-scene" + query, actor, {"room": filed["room"]})
            rooms[key] = {"title": title, "id": filed["room"]}

    config = registered_config(runtime, query, monkeypatch)
    now = int(time())
    set_clock(runtime, now)
    executable = Path(__file__).with_name("verify-handler-activity.cjs")
    fixture = {
        "runtime": str(runtime),
        "campaign": campaign,
        "otherCampaign": neighbor,
        "guild": CONFIG.guild_id,
        "application": CONFIG.client_id,
        "users": {
            "invited": CONFIG.invited_user_id,
            "handler": CONFIG.handler_user_id,
            "other": CONFIG.other_user_id,
        },
        "rooms": rooms,
        "question": QUESTION,
        "transmission": TEXT,
        "privateLine": ANSWER,
        "sharedLine": LINE,
        "time": now,
    }
    path = runtime / "browser-fixture.json"

    def browser(host, phase):
        path.write_text(json.dumps(host | fixture), encoding="utf-8")
        result = subprocess.run(
            ["node", str(executable), str(path), phase],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=100,
        )
        assert result.returncode == 0, result.stdout + result.stderr

    with launch(verified_release, runtime, config) as host:
        browser(host, "play")
        wait_for(
            lambda: [row[1] for row in ledger(runtime)],
            lambda seen: sorted(seen) == ["blocked", "committed"],
        )
        assert status(runtime, query, rooms["shared"]["id"])[0] == "committed"
        assert status(runtime, query, rooms["revoke"]["id"])[0] == "blocked"
    with launch(verified_release, runtime, config) as host:
        browser(host, "rejoin")
    assert len(calls(runtime)) == 2
