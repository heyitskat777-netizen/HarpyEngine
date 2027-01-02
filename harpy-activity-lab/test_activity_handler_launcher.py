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
from activity_scene_work import HANDLER_ESCALATION_CONSENT
from campaign_registry import CampaignBinding, CampaignRegistry
from ordinary_handler_reply import (
    CONSENT_FIELD,
    HandlerChoice,
    HighFlirtBriefPrompt,
    OrdinaryReplyPrompt,
    SharedBriefDecision,
)
from PIL import __file__ as pillow_file
from test_activity_live_sol import reply
from test_activity_scene_work import WORK, resolve, select_campaign
from test_campaign_role_access import CONFIG, request, role_activity
from test_facilitator_handler_sheet import SETUP
from test_handler_escalation_handoff import prepare_grant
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
    supplied = json.loads(data["input"][1]["content"])
    packet = supplied["packet"]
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
    result = {"choice": "REPLY" if "REPLY" in packet.get("choices", ()) else "SAY", "line": line}
    if decision.startswith("expectation"):
        assert supplied["contract"]["additionalProperties"] is False
        assert supplied["contract"]["required"] == ["choice"]
        assert set(supplied["contract"]["properties"]) == {"choice"}
        result = {"choice": "EXPECTATION"}
        if decision == "expectation-invalid":
            result["detail"] = "Replace the original tally."
    if decision.startswith("support"):
        assert supplied["contract"]["additionalProperties"] is False
        assert supplied["contract"]["required"] == ["choice"]
        assert supplied["contract"]["properties"]["choice"]["enum"] == ["SUPPORT", "WAIT"]
        assert set(supplied["contract"]["properties"]) == {"choice"}
        result = {"choice": "SUPPORT"}
        if decision == "support-invalid":
            result["location"] = "A substituted private location"
    if decision.startswith(("mess", "off-duty")):
        choice, forbidden = (
            ("TAG", "tag") if decision.startswith("mess") else ("LINK_OFF_DUTY", "period")
        )
        assert supplied["contract"]["additionalProperties"] is False
        assert supplied["contract"]["required"] == ["choice"]
        assert set(supplied["contract"]["properties"]) == {"choice"}
        assert supplied["contract"]["properties"]["choice"]["enum"] == [choice, "WAIT"]
        result = {"choice": choice}
        if decision.endswith("-invalid"):
            result[forbidden] = "Substitute the original approved text or target."
    if decision.startswith("punish"):
        assert set(supplied["contract"]["properties"]) == {"choice"}
        assert supplied["contract"]["additionalProperties"] is False
        assert supplied["contract"]["required"] == ["choice"]
        assert supplied["contract"]["properties"]["choice"]["enum"] == packet["choices"]
        punishing_option = {
            "punish-wait": "WAIT",
            "punish-quality-time": "QUALITY_TIME",
        }.get(decision, "REDUCED_SOCIALIZATION")
        result = {"choice": punishing_option}
        if decision == "punish-invalid":
            result["executor"] = "An unauthorized substitution"
    if decision == "brief":
        assert packet["choices"] == ["BRIEF", "WAIT"]
        assert set(supplied["contract"]["properties"]) == {"choice"}
        result = {"choice": "BRIEF"}
    if decision.startswith("observation"):
        assert set(packet) == {"count", "effects", "choices"}
        assert set(supplied["contract"]["properties"]) == {"choice"}
        assert supplied["contract"]["properties"]["choice"]["enum"] == packet["choices"]
        assert supplied["contract"]["additionalProperties"] is False
        assert packet["choices"][-1] == "WAIT"
        observation_choice = {
            "observation-mid": "assigned_observer",
            "observation-wait": "WAIT",
            "observation-duplicate": "hospital_stay+hospital_stay",
        }.get(decision, packet["choices"][0])
        result = {"choice": observation_choice}
    if decision.startswith("discovery"):
        assert set(supplied["contract"]["properties"]) == {"choice"}
        assert supplied["contract"]["properties"]["choice"]["enum"] == ["DISCOVER", "WAIT"]
        assert supplied["contract"]["additionalProperties"] is False
        result = {"choice": "WAIT" if decision == "discovery-wait" else "DISCOVER"}
        if decision == "discovery-invalid":
            result["target"] = "a fabricated other person"
    if decision in ("order", "sensors"):
        action = "ISSUE_ORDER" if decision == "order" else "ANSWER_SENSORS"
        expected = {"choices", "instruction"} if decision == "order" else {
            "choices", "answers", "consequence"
        }
        assert set(packet) == expected
        assert packet["choices"] == [action, "WAIT"]
        assert set(supplied["contract"]["properties"]) == {"choice"}
        assert supplied["contract"]["properties"]["choice"]["enum"] == packet["choices"]
        assert supplied["contract"]["additionalProperties"] is False
        result = {"choice": action}
    if decision == "wait":
        result = {"choice": "WAIT", "line": ""}
    if decision == "invalid":
        result["choice"] = "BRIEF"
    if decision == "escalate":
        result = {
            "choice": "ESCALATE", "account": "The return inspection is urgent.",
            "detail": "The next crew will check the hatch first.",
            "stakes": "The unchecked hatch holds up their work.",
        }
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


@pytest.mark.parametrize("cue", ["question", "report"])
def test_normal_launcher_preserves_private_request_and_signed_readback(
    tmp_path, monkeypatch, verified_release, cue
):
    runtime, query, other_campaign, question, manual = prepare(tmp_path)
    config = registered_config(runtime, query, monkeypatch)
    message = QUESTION if cue == "question" else "The inspection crew is waiting at the hatch."
    request_data = question | {"cue": cue, "text": message, CONSENT_FIELD: True}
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
            "enabled": True,
            "revision": 0,
        }
        request(host, POLICY + query, status=HTTPStatus.UNAUTHORIZED)
        request(host, POLICY + other_query, lead, status=HTTPStatus.NOT_FOUND)
        request(host, POLICY + query, pilot, {"enabled": False, "revision": 0}, HTTPStatus.CONFLICT)
        request(host, POLICY + query, lead, {"enabled": False, "revision": 0})
        request(host, ASK + query, pilot, request_data, HTTPStatus.CONFLICT)
        enable_handler(host, query)
        if cue == "report":
            request(
                host,
                ASK + query,
                pilot,
                request_data | {HANDLER_ESCALATION_CONSENT: True},
                HTTPStatus.BAD_REQUEST,
            )
            request(
                host,
                ASK + query,
                pilot,
                request_data | {"source": question["source"] + 1},
                HTTPStatus.CONFLICT,
            )
        item = request(host, ASK + query, pilot, request_data, key="launch-private")["work"]
        set_clock(runtime, 1619)
        assert not calls(runtime)
        set_clock(runtime, 1620)
        rows = wait_for(lambda: ledger(runtime), lambda rows: rows[0][1] == "committed")
        assert rows[0][:2] == (item, "committed")
        receive = request(host, path + query, pilot)["entries"]
        assert [(row["id"], row["body"]) for row in receive] == [(rows[0][2], ANSWER)]
        setup = request(host, SETUP + query, pilot)
        assert not setup.get("handler_notices")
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
            cue: message,
        }
    ]


def test_normal_launcher_files_the_signed_report_escalation(
    tmp_path, monkeypatch, verified_release
):
    runtime, query, _, question, _ = prepare(tmp_path)
    config = registered_config(runtime, query, monkeypatch)
    report = "The hatch is still unchecked and the next crew has arrived."
    data = question | {"cue": "report", "text": report, HANDLER_ESCALATION_CONSENT: True}
    with launch(verified_release, runtime, config, decision="escalate") as host:
        lead = enable_handler(host, query)
        pilot = login(host, "invited")
        grant = prepare_grant(host, lead, query, question["room"], CONFIG.invited_user_id)
        saved = request(host, ASK + query, pilot, data, key="launch-escalate")
        set_clock(runtime, 1620)
        notices = wait_for(lambda: request(host, SETUP + query, pilot)["handler_notices"], bool)
        assert [(notice["id"], notice["play"], notice["state"]) for notice in notices] == [
            (grant, "escalate", "complete")
        ]
        assert notices[0]["detail"] == "The next crew will check the hatch first."
        assert request(host, ASK + query, pilot, data, key="launch-escalate") == saved
        assert not request(host, SETUP + query, lead).get("handler_notices")
    assert calls(runtime) == [
        {
            "choices": ["ESCALATE", "WAIT"],
            "voice": "",
            "foundation_priority": "",
            "transmission": TEXT,
            "report": report,
        }
    ]


@pytest.mark.parametrize("shared", [False, True])
def test_reconnecting_an_approved_handler_keeps_permission_without_sending_old_work(
    tmp_path, monkeypatch, verified_release, shared
):
    if shared:
        runtime, query, room, _, _, now = prepare_opening(tmp_path)
    else:
        runtime, query, _, question, _ = prepare(tmp_path)
        room, now = question["room"], 1500
    config = registered_config(runtime, query, monkeypatch)
    with launch(verified_release, runtime, config) as host:
        lead = login(host, "handler")
        request(host, POLICY + query, lead, {"revision": 0, "enabled": True})
        pilot = login(host, "invited")
        if shared:
            route = POLICY + "/" + room + query
            consent(host, route, lead)
            consent(host, route, pilot)
            assert status(runtime, query, room) == ("pending", now + 120, None)
        else:
            item = request(host, ASK + query, pilot, question | {CONSENT_FIELD: True})["work"]
            assert ledger(runtime) == ((item, "pending", None),)
        assert not calls(runtime)
    with launch(verified_release, runtime, config | {"responses": False}) as host:
        request(host, POLICY + query, login(host, "handler"), status=HTTPStatus.NOT_FOUND)
        assert not calls(runtime)
    with launch(verified_release, runtime, config) as host:
        policy = request(host, POLICY + query, login(host, "handler"))
        assert policy["enabled"] and policy["revision"] == 1
        set_clock(runtime, now + 120)
        if shared:
            wait_for(lambda: status(runtime, query, room), lambda row: row[0] == "blocked")
            assert status(runtime, query, room)[2] is None
        else:
            wait_for(lambda: ledger(runtime), lambda rows: rows[0][1] == "blocked")
            assert ledger(runtime) == ((item, "blocked", None),)
        assert not calls(runtime)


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
        {"responses": "false"},
        {"responses": None},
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


@pytest.mark.parametrize("preference", [{}, {"responses": True}, {"responses": False}])
def test_enrolled_handler_reply_preference_requires_an_exact_connection(
    tmp_path, synthetic_binding, preference
):
    binding, registry = synthetic_binding
    release = tmp_path / "immutable"
    release.mkdir()
    path = tmp_path / "handler.json"
    path.write_text(json.dumps(config_for(binding, "synthetic") | preference), encoding="utf-8")
    options = dict(
        release=release,
        registry=registry,
        discord=replace(CONFIG, multi_server=False),
        pilot_key=PILOT_KEY,
    )
    with pytest.raises(ValueError):
        load_handler_activity(path, key="", **options)
    for _ in range(2):
        enrollment = load_handler_activity(path, key=KEY, **options)
        assert (enrollment is not None) == preference.get("responses", True)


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
    long_line = "I hear the watch. " * 380 + "Take care."

    def post(req, _timeout):
        sizes.append(len(req.data))
        payload = json.loads(req.data)
        assert payload["max_output_tokens"] == 2000
        packet = json.loads(payload["input"][1]["content"])["packet"]
        assert packet == {
            "choices": ["SAY", "WAIT"],
            "transmission": transmission,
            "question": question,
            "voice": notes,
            "foundation_priority": notes,
        }
        return reply(
            decision={"choice": "WAIT", "line": ""}
            if len(sizes) == 1
            else {"choice": "SAY", "line": long_line}
        )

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
    assert enrollment.choose(prompt) == HandlerChoice("SAY", long_line)


@pytest.mark.parametrize(
    "answer", [{"choice": "BRIEF"}, {"choice": "WAIT"}, {"choice": "BRIEF", "recipient": "change"}]
)
def test_launcher_high_flirt_only_receives_the_exact_reminder(
    tmp_path, monkeypatch, synthetic_binding, answer
):
    binding, registry = synthetic_binding
    path = tmp_path / "handler.json"
    path.write_text(json.dumps(config_for(binding, "synthetic-incarnation")), encoding="utf-8")
    prompt = HighFlirtBriefPrompt("Channel check. An earlier shared transmission included me.")
    attempts = []

    def post(req, _timeout):
        body = json.loads(req.data)
        attempts.append(json.loads(body["input"][1]["content"])["packet"])
        return reply(decision=answer)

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
    response = enrollment.choose(prompt)
    assert attempts == [{"choices": ["BRIEF", "WAIT"], "briefing": prompt.wording}]
    assert response == (None if "recipient" in answer else SharedBriefDecision(**answer))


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


@pytest.mark.parametrize("choice", ["expectation", "expectation-invalid"])
def test_normal_launcher_cannot_rewrite_a_signed_expectation(
    tmp_path, monkeypatch, verified_release, choice
):
    from test_deferred_handler_expectation import EFFECT, prepare_expectation
    from test_managed_handler_native_dispatch import change_control

    runtime, query, _, question, _ = prepare(tmp_path)
    config = registered_config(runtime, query, monkeypatch)
    with launch(verified_release, runtime, config, decision=choice) as host:
        lead = enable_handler(host, query)
        pilot = login(host, "invited")
        grant, path, draft = prepare_expectation(host, query, question["room"], lead)
        approved = request(host, path, lead, draft)
        change_control(host, lead, query, CONFIG.client_id)
        request(host, path, pilot, {"action": "release", "approval": approved["approval"]})
        assert calls(runtime) == []
        set_clock(runtime, 1620)
        expected = "filed" if choice == "expectation" else "unavailable"
        receipt = wait_for(
            lambda: request(host, path, pilot), lambda body: body["status"] == expected
        )
        notices = request(host, SETUP + query, pilot)["handler_notices"]
        if choice == "expectation":
            assert receipt["receipt"]["id"] == grant["id"] and len(notices) == 1
            assert {field: notices[0][field] for field in EFFECT} == EFFECT
        else:
            assert notices == []
    assert calls(runtime) == [{"choices": ["EXPECTATION", "WAIT"], "expectation": EFFECT}]


@pytest.mark.parametrize("decision", ["support", "support-invalid"])
def test_normal_launcher_can_choose_but_cannot_rewrite_signed_support(
    tmp_path, monkeypatch, verified_release, decision
):
    from test_deferred_handler_support import (
        DOSSIER,
        approve_support_fixture,
        native_receipts,
        native_state,
        prepare_support,
    )
    from test_managed_handler_native_dispatch import change_control

    runtime, query, _, question, _ = prepare(tmp_path)
    approve_support_fixture(runtime, query)
    config = registered_config(runtime, query, monkeypatch)
    with launch(verified_release, runtime, config, decision=decision) as host:
        lead = enable_handler(host, query)
        pilot = login(host, "invited")
        grant, path, draft = prepare_support(host, query, question["room"], lead, runtime)
        approved = request(host, path, lead, draft)
        change_control(host, lead, query, CONFIG.client_id)
        request(host, path, pilot, {"action": "release", "approval": approved["approval"]})
        assert calls(runtime) == []
        before = native_state(runtime, query)["world"]
        set_clock(runtime, 1620)
        expected = "filed" if decision == "support" else "unavailable"
        receipt = wait_for(
            lambda: request(host, path, pilot), lambda body: body["status"] == expected
        )
        after = native_state(runtime, query)["world"]
        if decision == "support":
            assert (
                receipt["receipt"]["id"] == grant
                and len(native_receipts(runtime, query, grant)) == 1
            )
            assert [
                staff["name"] for staff in after["npcs"] if staff["id"] == "support-" + grant
            ] == [DOSSIER["name"]]
        else:
            assert after == before and native_receipts(runtime, query, grant) == []
    assert calls(runtime) == [{"choices": ["SUPPORT", "WAIT"], "support": DOSSIER}]


@pytest.mark.parametrize("decision", ["mess", "mess-invalid", "off-duty", "off-duty-invalid"])
def test_normal_launcher_uses_only_the_approved_tag_or_period_link(
    tmp_path, monkeypatch, verified_release, decision
):
    from test_deferred_handler_tag_off_duty import (
        MESS,
        OFF_DUTY,
        approve_rules,
        period_snapshot,
        prepare_period,
        receipts,
        start_play,
    )
    from test_managed_handler_native_dispatch import change_control

    play = "mess" if decision.startswith("mess") else "off_duty"
    authored, choice = (MESS, "TAG") if play == "mess" else (OFF_DUTY, "LINK_OFF_DUTY")
    runtime, query, _, question, _ = prepare(tmp_path)
    approve_rules(runtime, query, play)
    config = registered_config(runtime, query, monkeypatch)
    with launch(verified_release, runtime, config, decision=decision) as host:
        lead = enable_handler(host, query)
        pilot = login(host, "invited")
        change_control(host, lead, query, CONFIG.handler_user_id)
        period = prepare_period(host, query, lead, pilot) if play == "off_duty" else None
        before = period_snapshot(runtime, query)
        grant, path, draft, _ = start_play(host, query, question["room"], lead, play)
        draft |= authored | ({"period": period} if period else {})
        approved = request(host, path, lead, draft)
        change_control(host, lead, query, CONFIG.client_id)
        request(host, path, pilot, {"action": "release", "approval": approved["approval"]})
        assert not calls(runtime)
        set_clock(runtime, 1620)
        valid = not decision.endswith("-invalid")
        expected = "filed" if valid else "unavailable"
        result = wait_for(
            lambda: request(host, path, pilot), lambda body: body["status"] == expected
        )
        if valid:
            state = "complete" if play == "mess" else "awaiting_effect"
            assert (result["receipt"]["id"], result["receipt"]["state"]) == (grant, state)
        assert len(receipts(runtime, query, play, grant)) == int(valid)
        assert period_snapshot(runtime, query) == before
    assert calls(runtime) == [{"choices": [choice, "WAIT"], play: authored}]


@pytest.mark.parametrize(
    "decision", ["punish", "punish-quality-time", "punish-wait", "punish-invalid"]
)
def test_installed_launcher_proposes_punish_without_filing_an_effect(
    tmp_path, monkeypatch, verified_release, decision
):
    from test_deferred_handler_tag_off_duty import approve_rules, native_state, receipts
    from test_managed_punish_rulings import (
        ACCOUNT,
        BOND_TERMS,
        DEBRIEF_ACCOUNT,
        MINOR_WAIT_ACCOUNT,
        TAG,
        begin,
        debrief_draft,
        prepare_independent_executor,
        release,
    )

    independent = decision == "punish-quality-time"
    if independent:
        runtime, query, room = prepare_independent_executor(tmp_path)
        account, choice, terms = DEBRIEF_ACCOUNT, "QUALITY_TIME", TAG
    else:
        runtime, query, _, question, _ = prepare(tmp_path)
        room = question["room"]
        account = MINOR_WAIT_ACCOUNT if decision == "punish-wait" else ACCOUNT
        choice, terms = "REDUCED_SOCIALIZATION", BOND_TERMS
    approve_rules(runtime, query, "punish")
    config = registered_config(runtime, query, monkeypatch)
    with launch(verified_release, runtime, config, decision=decision) as host:
        lead = enable_handler(host, query)
        pilot = login(host, "invited")
        if independent:
            grant, path, draft = debrief_draft(host, runtime, query, room, lead, pilot)
        else:
            grant, path, draft = begin(host, runtime, query, room, lead, account=account)
        approved = request(host, path, lead, draft)
        before = native_state(runtime, query)
        release(host, query, path, lead, pilot, approved)
        assert not calls(runtime)
        set_clock(runtime, 1620)
        expected = {
            "punish": "ready",
            "punish-quality-time": "facilitator_review",
            "punish-wait": "waiting",
            "punish-invalid": "unavailable",
        }
        result = wait_for(
            lambda: request(host, path, pilot), lambda row: row["status"] == expected[decision]
        )
        if independent:
            executor = login(host, "other")
            request(host, path, executor, status=HTTPStatus.FORBIDDEN)
        if decision == "punish-wait":
            assert "proposal" not in result
        assert native_state(runtime, query) == before
        assert not receipts(runtime, query, "punish", grant)
    assert calls(runtime) == [
        {
            "account": account,
            "choices": [choice, "WAIT"],
            "options": [{"choice": choice, "severity": "minor", "terms": terms}],
        }
    ]


@pytest.mark.parametrize("decision", ["discovery", "discovery-wait", "discovery-invalid"])
def test_installed_launcher_selects_only_the_original_discovery(
    tmp_path, monkeypatch, verified_release, decision
):
    from test_handler_discovery import (
        ORDER,
        ROUTE,
        control,
        debts,
        prepare,
        prepare_refusal,
        scoped_review,
    )

    runtime, query, _, room = prepare(tmp_path)
    scoped_review(runtime, query)
    with role_activity(tmp_path, rolls=[(4, 5)], **OPTIONS) as host:
        lead, pilot = (login(host, name) for name in ("handler", "invited"))
        _, child, native = prepare_refusal(host, runtime, query, room, lead, pilot)
        control(host, query, lead, CONFIG.client_id)
    config = registered_config(runtime, query, monkeypatch)
    with launch(verified_release, runtime, config, decision=decision) as host:
        enable_handler(host, query)
        pilot = login(host, "invited")
        path = ROUTE + native["id"] + query
        preview = request(host, path, pilot)
        request(host, path, pilot, {"action": "disclose", "scope": preview["scope"]})
        assert not calls(runtime) and not debts(runtime, query, child)
        set_clock(runtime, 1620)
        expected = {
            "discovery": "filed",
            "discovery-wait": "waiting",
            "discovery-invalid": "unavailable",
        }
        wait_for(
            lambda: request(host, path, pilot), lambda row: row["status"] == expected[decision]
        )
        assert len(debts(runtime, query, child)) == int(decision == "discovery")
    assert calls(runtime) == [
        {"choices": ["DISCOVER", "WAIT"], "order": ORDER, "disclosure": "I disobeyed this order."},
    ]


@pytest.mark.parametrize(
    "decision", ["observation", "observation-duplicate", "observation-mid", "observation-wait"]
)
def test_installed_launcher_offers_only_complete_native_observation_ballots(
    tmp_path, monkeypatch, verified_release, decision
):
    from test_handler_observation import (
        HOSPITAL,
        MEDICAL,
        OBSERVER,
        ROUTE,
        managed_receipts,
        manual_pilot_choice,
        period_observation,
        release,
        seed_observation,
    )

    mid = decision in {"observation-mid", "observation-wait"}
    observer = decision == "observation-mid"
    runtime, query, _, period = seed_observation(
        tmp_path,
        monkeypatch,
        faces=(4, 5) if mid else (5, 6),
        observer=observer,
        signed_roll=mid,
    )
    config = registered_config(runtime, query, monkeypatch)
    with launch(verified_release, runtime, config, decision=decision) as host:
        enable_handler(host, query)
        pilot = login(host, "invited")
        path = ROUTE + period + query
        if observer:
            manual_pilot_choice(host, query, pilot)  # The original Pilot owns this choice.
        assert not calls(runtime)
        scope = request(host, path, pilot)["scope"]
        signed = release(host, path, pilot)
        set_clock(runtime, 1620)
        expected = {
            "observation": "filed",
            "observation-duplicate": "unavailable",
            "observation-mid": "filed",
            "observation-wait": "waiting",
        }[decision]
        wait_for(lambda: request(host, path, pilot), lambda row: row["status"] == expected)
        assert (
            request(
                host,
                path,
                pilot,
                {"action": "release", "scope": scope},
                key="pilot-authorizes-observation",
            )
            == signed
        )
        observation = period_observation(runtime, query, period)
        if expected == "filed":
            assert observation["handler_choices"] == ([OBSERVER] if mid else [MEDICAL, HOSPITAL])
            assert all(not row["resolved"] for row in observation["outcomes"])
        else:
            assert observation["handler_choices"] is None
        assert observation["actor_choices"] == ([MEDICAL] if observer else None)
        assert len(managed_receipts(runtime, query, period)) == int(expected == "filed")
    available = [OBSERVER, HOSPITAL] if observer else [MEDICAL, HOSPITAL]
    labels = {
        OBSERVER: "Assign a Junior Handler or Guard",
        MEDICAL: "Scientists and Doctors examine you",
        HOSPITAL: "An extended hospital stay",
    }
    assert calls(runtime) == [
        {
            "count": 1 if mid else 2,
            "effects": [{"key": key, "label": labels[key]} for key in available],
            "choices": [*(available if mid else [f"{MEDICAL}+{HOSPITAL}"]), "WAIT"],
        },
    ]


def candidate_browser(host, runtime, query, phase, values):
    fixture = runtime / "candidate-browser-fixture.json"
    fixture.write_text(
        json.dumps(
            host
            | {
                "runtime": str(runtime),
                "campaign": query.removeprefix("?campaign="),
                "guild": CONFIG.guild_id,
                "application": CONFIG.client_id,
                "users": {
                    "handler": CONFIG.handler_user_id,
                    "invited": CONFIG.invited_user_id,
                    "other": CONFIG.other_user_id,
                },
            }
            | values
        ),
        encoding="utf-8",
    )
    executable = Path(__file__).with_name("verify-handler-activity.cjs")
    result = subprocess.run(
        ["node", str(executable), str(fixture), phase],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=100,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(
    os.getenv("HARPY_ACTIVITY_HANDLER_BROWSER") != "1",
    reason="Run signed Chromium explicitly.",
)
@pytest.mark.parametrize("play", ["order", "sensors"])
def test_basic_browser_approves_releases_and_files_from_installed_launcher(
    tmp_path, monkeypatch, verified_release, play
):
    from test_basic_handler_actions import (
        ORDER,
        authorize_basic_fixture,
        native_filing,
        start_sensors,
    )
    from test_handler_discovery import prepare as prepare_basic
    from test_managed_handler_native_dispatch import change_control

    runtime, query, _, room = prepare_basic(tmp_path)
    authorize_basic_fixture(runtime, query)
    if play == "order":
        fields = {"Exact addressed Order": ORDER}
        consequence = ""
    else:
        with role_activity(tmp_path, ordinary_handler="sensors", rolls=[(5, 6)], **OPTIONS) as host:
            lead = enable_handler(host, query)
            pilot = login(host, "invited")
            change_control(host, lead, query, CONFIG.handler_user_id)
            start_sensors(
                host,
                query,
                room,
                lead,
                pilot,
                {
                    "options": ["foundation_destination", "enemy_activity"],
                    "fields": {"q1": "Is the inspection gate lit?"},
                },
            )
            change_control(host, lead, query, CONFIG.client_id)
        fields = {
            "Where does the Foundation want us to go?": "Stay near the signal house.",
            "What do the satellites say the enemy is doing?": "No change in the western sector.",
            "Is the inspection gate lit?": "I cannot confirm every lamp.",
        }
        consequence = "incomplete_information"
    config = registered_config(runtime, query, monkeypatch)
    with launch(verified_release, runtime, config, decision=play) as host:
        lead = enable_handler(host, query)
        change_control(host, lead, query, CONFIG.handler_user_id)
        candidate_browser(
            host,
            runtime,
            query,
            "basic",
            {
                "play": play,
                "room": room,
                "fields": fields,
                "preview": next(iter(fields.values())),
                "consequence": consequence,
                "time": 1500,
            },
        )
        journal = json.loads((runtime / "candidate-browser-receipt.json").read_bytes())
        grant = journal["grant"]
        [(actor, kind, _)] = native_filing(runtime, query, play, grant)
        assert actor == CONFIG.client_id
        assert kind == ("m3.ranked_order_issued" if play == "order" else "m2.choice_resolved")
        [packet] = calls(runtime)
        if play == "order":
            assert packet == {"choices": ["ISSUE_ORDER", "WAIT"], "instruction": ORDER}
        else:
            assert packet == {
                "choices": ["ANSWER_SENSORS", "WAIT"],
                "consequence": consequence,
                "answers": [[question, answer] for question, answer in fields.items()],
            }


@pytest.mark.skipif(
    os.getenv("HARPY_ACTIVITY_HANDLER_BROWSER") != "1",
    reason="Run signed Chromium explicitly.",
)
@pytest.mark.parametrize("play", ["expectation", "support", "mess", "off_duty"])
def test_candidate_browser_authors_and_releases_existing_handler_grants(
    tmp_path, monkeypatch, verified_release, play
):
    from test_deferred_handler_expectation import EFFECT
    from test_deferred_handler_support import STAFF, approve_support_fixture, open_support_world
    from test_deferred_handler_tag_off_duty import MESS, OFF_DUTY, approve_rules, receipts
    from test_managed_handler_native_dispatch import change_control

    fields = {
        "expectation": {
            "Fictional account": EFFECT["account"],
            "Exact expectation": EFFECT["detail"],
            "Exact stakes": EFFECT["stakes"],
        },
        "support": {
            "Fictional account": STAFF["account"],
            "Employee name": STAFF["name"],
            "Employee description": STAFF["description"],
        },
        "mess": {"Fictional account": MESS["account"], "Exact Tag": MESS["tag"]},
        "off_duty": {"Fictional account": OFF_DUTY["account"]},
    }[play]
    runtime, query, _, question, _ = prepare(tmp_path)
    if play == "support":
        approve_support_fixture(runtime, query)
    elif play in ("mess", "off_duty"):
        approve_rules(runtime, query, play)
    if play == "support":
        with role_activity(tmp_path, **OPTIONS) as host:
            lead = login(host, "handler")
            open_support_world(host, query, lead)
            change_control(host, lead, query, CONFIG.client_id)
    config = registered_config(runtime, query, monkeypatch)
    with launch(verified_release, runtime, config, decision=play.replace("_", "-")) as host:
        lead = enable_handler(host, query)
        change_control(host, lead, query, CONFIG.handler_user_id)
        candidate_browser(
            host,
            runtime,
            query,
            "deferred",
            {
                "play": play,
                "room": question["room"],
                "fields": fields,
                "time": 1500,
            },
        )
        journal = json.loads((runtime / "candidate-browser-receipt.json").read_bytes())
        grant, receipt = journal["grant"], journal["receipt"]
        assert receipt["state"] == ("awaiting_effect" if play == "off_duty" else "complete")
        [(actor, _)] = receipts(runtime, query, play, grant)
        assert actor == CONFIG.client_id and len(calls(runtime)) == 1
    with launch(verified_release, runtime, config, decision=play.replace("_", "-")) as host:
        assert len(receipts(runtime, query, play, grant)) == 1
        assert len(calls(runtime)) == 1
        path = "/api/activity/handler-" + play.replace("_", "-") + "/" + grant + query
        assert request(host, path, login(host, "invited")) == {
            "status": "filed",
            "receipt": receipt,
        }


@pytest.mark.skipif(
    os.getenv("HARPY_ACTIVITY_HANDLER_BROWSER") != "1",
    reason="Run signed Chromium explicitly.",
)
def test_candidate_browser_and_installed_launcher_file_the_original_shared_brief(
    tmp_path, monkeypatch, verified_release
):
    from test_managed_shared_brief import file_target_grant, native_events

    runtime, query, room, _, _, now = prepare_opening(tmp_path)
    config = registered_config(runtime, query, monkeypatch)
    with launch(verified_release, runtime, config, decision="brief") as host:
        lead = enable_handler(host, query)
        grant = file_target_grant(
            host, lead, query, room, {CONFIG.invited_user_id, CONFIG.handler_user_id}
        )
        candidate_browser(
            host,
            runtime,
            query,
            "native-brief",
            {
                "briefRoom": {"title": "Survey register", "id": room},
                "opening": OPENING,
                "time": now,
            },
        )
        [receipt] = native_events(runtime, query, grant)
        assert calls(runtime) == [{"choices": ["BRIEF", "WAIT"], "opening": OPENING}]
    with launch(verified_release, runtime, config, decision="brief") as host:
        pilot = login(host, "invited")
        assert request(host, POLICY + "/" + room + query, pilot)["line"]["line"] == OPENING
        assert native_events(runtime, query, grant) == [receipt]


def test_installed_campaign_reply_is_one_fresh_shared_line(tmp_path, monkeypatch, verified_release):
    runtime, query, room, _, other, now = prepare_opening(tmp_path)
    config = registered_config(runtime, query, monkeypatch)
    line = "Handler, is this transmission clear?"
    post = {"target": room, "text": line}
    replies = SETUP + "/campaign-replies" + query
    transcript = f"/api/rooms/{room}/transcript" + query
    with launch(verified_release, runtime, config) as host:
        lead = login(host, "handler")
        pilot = login(host, "invited")
        outsider = login(host, "other")
        policy = request(host, SETUP + query, lead)["campaign_replies"]
        assert not policy["enabled"]
        request(host, replies, lead, {"enabled": True, "revision": policy["revision"]})
        new = request(host, transcript, pilot)["campaign_replies"]
        assert new["handler_here"] and not new["manage"]
        pref = SETUP + "/handler-scene-preference" + query
        block = {"target": room, "participate": False, "revision": new["handler_stop_revision"]}
        request(host, pref, outsider, block, HTTPStatus.CONFLICT)
        request(host, pref, pilot, block)
        request(host, SETUP + "/room-post" + query, pilot, post)
        assert not request(host, transcript, pilot)["campaign_replies"].get("handler_here")
        request(host, pref, pilot, block, HTTPStatus.CONFLICT)
        request(host, pref, pilot, block | {"revision": 1, "participate": True})
        assert request(host, transcript, pilot)["campaign_replies"]["handler_here"]
        for _ in range(2):
            request(host, SETUP + "/room-post" + query, pilot, post, key="fresh-post")
        assert not calls(runtime)
        set_clock(runtime, now + 120)
        visible = wait_for(
            lambda: request(host, transcript, pilot),
            lambda record: any(e["body"] == ANSWER for e in record["entries"]),
        )
        assert [e["body"] for e in visible["entries"]].count(ANSWER) == 1
        (packet,) = calls(runtime)
        assert set(packet) == {
            "choices",
            "transmission",
            "voice",
            "foundation_priority",
            "listeners",
            "source_listener",
        }
        assert packet["transmission"] == line and packet["choices"] == ["SAY", "WAIT", "REPLY"]
        pilot_name = request(host, SETUP + query, pilot)["callsign"]
        lead_pilot_name = request(host, SETUP + query + "&perspective=pilot", lead)["callsign"]
        assert packet["source_listener"] == pilot_name
        assert set(packet["listeners"]) == {pilot_name, lead_pilot_name}
        assert not visible["campaign_replies"]["questions"]
        assert OPENING not in json.dumps(packet) and QUESTION not in json.dumps(packet)
        request(host, transcript, outsider, status=HTTPStatus.FORBIDDEN)
        request(host, POLICY + "?campaign=" + other, pilot, status=HTTPStatus.NOT_FOUND)
    with launch(verified_release, runtime, config) as host:
        pilot = login(host, "invited")
        request(host, SETUP + "/room-post" + query, pilot, post, key="fresh-post")
        entries = request(host, transcript, pilot)["entries"]
        assert [e["body"] for e in entries].count(ANSWER) == 1
        assert len(calls(runtime)) == 1
