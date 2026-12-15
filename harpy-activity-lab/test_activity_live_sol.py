"""Exercise live Sol wiring with synthetic data and the native worker."""

import json
from dataclasses import replace
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from activity_live_sol import CAMPAIGN, ENV, MODEL, LiveSolPilots, PilotObservation
from activity_pilot_worker import Menu
from campaign_registry import CampaignBinding
from player_setup import PlayerSetup
from test_activity_pilot_worker import await_effect, enrolled, finished
from test_ledger import ADMIN, OTHER, PLAYER
from test_ledger import ledger as ledger

from girlframe.ai.model_transport import ModelBudgetExhausted, ModelInvalidResponse
from girlframe.ai.observation import ObservationPolicy
from girlframe.services.onboarding import WorkflowError


def settings(path, campaign, pilot, post, *, limit=5):
    return LiveSolPilots.from_environment(
        {
            ENV + "CAMPAIGN": campaign,
            ENV + "PILOTS": pilot,
            ENV + "PROJECT": "proj_offline_fixture",
            ENV + "API_KEY": "offline-fixture",
            ENV + "DAILY_ATTEMPTS": str(limit),
        },
        path,
        post=post,
    )


def reply(*, model=MODEL, service_tier="default"):
    return json.dumps(
        {
            "status": "completed",
            "model": model,
            "service_tier": service_tier,
            "output": [
                {
                    "type": "message",
                    "role": "assistant",
                    "content": [
                        {
                            "type": "output_text",
                            "text": json.dumps({"choice": "SAY", "text": "I will keep watch."}),
                        }
                    ],
                }
            ],
        }
    ).encode()


def test_standard_model_boundary_is_private_and_budget_survives_restart(tmp_path):
    campaign = str(uuid4())
    requests = []

    def fake_post(req, timeout):
        packet = json.loads(req.data)
        assert req.full_url == "https://api.openai.com/v1/responses"
        assert req.get_header("Openai-project") == "proj_offline_fixture"
        assert timeout == 20 and packet["store"] is False
        assert packet["service_tier"] == "default" and packet["model"] == MODEL
        assert campaign not in str(packet) and "local-id" not in str(packet)
        requests.append(json.loads(packet["input"][1]["content"])["packet"])
        return reply(service_tier="priority") if len(requests) == 1 else reply()

    menu = Menu(
        scope_key="local-id", stage="cue", heard="Our watch starts.", choices=("WAIT", "SAY")
    )
    chooser = settings(tmp_path, campaign, "all", fake_post, limit=2)
    with pytest.raises(ModelInvalidResponse):
        chooser.select(menu)
    answer = chooser.select(menu)
    assert answer.choice == "SAY" and answer.scope_key == menu.scope_key
    assert (
        requests == [{"stage": "cue", "heard": "Our watch starts.", "choices": ["WAIT", "SAY"]}] * 2
    )
    cold = settings(tmp_path, campaign, "all", fake_post, limit=2)
    with pytest.raises(ModelBudgetExhausted):
        cold.select(menu)
    assert len(requests) == 2
    assert LiveSolPilots.from_environment({"OPENAI_API_KEY": "offline-legacy"}, tmp_path) is None


def test_scoped_pilot_comms_uses_native_worker_and_survives_restart(tmp_path, ledger):
    from contextlib import nullcontext

    from activity_pilot_worker import start_pilot_worker

    native = enrolled(ledger, observe=False)
    calls = []

    def fake_post(req, _timeout):
        calls.append(json.loads(req.data))
        return reply()

    live = settings(tmp_path, native.store.campaign_id, native.actor.entity, fake_post)
    native_setup = PlayerSetup(native.store, ADMIN, PLAYER, OTHER, bound_roster=True)
    native_setup.enable_activity_records()
    native_setup.enable_scene_plays(native.dice, extra_channels=(900,))
    runtime = SimpleNamespace(
        setup=native_setup, managed=True, pilot_comms=None, retired=None, resetting=False
    )
    binding = CampaignBinding(UUID(native.store.campaign_id).hex, "1", "2", "3", "4", CAMPAIGN, "5")
    live.attach(runtime, replace(binding, name="Other campaign"), 900)
    assert live(runtime) == ()
    live.attach(runtime, binding, 900)
    comms = runtime.pilot_comms
    observer = comms.observer
    assert isinstance(observer, PilotObservation)
    reviewer = replace(ADMIN, activity_review=True)

    observer.configure_activity(reviewer, "pilot-live-on", 0, True)
    observer.configure_scene(
        reviewer, "pilot-live-scene", native.scene, 0, ObservationPolicy(mode="shadow")
    )
    for who in (ADMIN, PLAYER):
        observer.set_consent(who, f"live-opt-in-{who.user_id}", native.scene, 1, consent=True)
    with native.store.engine.connect() as c:
        rev = native.game.scene(c, 900)["revision"]
    with pytest.raises(WorkflowError, match="current participant consent"):
        comms.post(OTHER, "not-consented", "relay", "Do not send this.", rev)
    observer.set_consent(OTHER, "live-opt-in-last", native.scene, 1, consent=True)
    shape = {"entries": [{"id": 1, "created": 0, "body": "Previous ordinary line."}]}
    once = comms.post(OTHER, "live-transmission", "relay", "Our watch starts.", rev)
    again = comms.post(OTHER, "live-transmission", "relay", "Our watch starts.", rev)
    assert once == again
    native.idle()

    def run_until(assertion):
        stop, thread = start_pilot_worker(lambda: (runtime,), live, lambda: nullcontext(True))
        try:
            await_effect(assertion)
        finally:
            stop.set()
            thread.join(timeout=5)

    run_until(lambda: len(finished(native, "SAY")) == 1)
    expected = ["Previous ordinary line.", "Our watch starts.", "I will keep watch."]
    assert [e["body"] for e in comms.transcript(OTHER, "relay", shape)["entries"]] == expected
    assert [e["body"] for e in comms.transcript(PLAYER, "relay", shape)["entries"]] == expected[:-1]
    assert len(calls) == 1

    cold = native.reopened()
    try:
        setup = PlayerSetup(cold.store, ADMIN, PLAYER, OTHER, bound_roster=True)
        setup.enable_activity_records()
        setup.enable_scene_plays(cold.dice, extra_channels=(900,))
        runtime.setup = setup
        live.attach(runtime, binding, 900)
        assert [
            e["body"] for e in runtime.pilot_comms.transcript(OTHER, "relay", shape)["entries"]
        ] == expected
        observer = runtime.pilot_comms.observer
        assert observer._activity_event() != cold.context.observations._activity_event()
        observer.configure_activity(reviewer, "pilot-live-off", 1, False)
        assert live(runtime) == ()
        assert len(calls) == 1
    finally:
        cold.store.engine.dispose()


def test_normal_room_http_accepts_explicit_pilot_comms(tmp_path, ledger, monkeypatch):
    from http import HTTPStatus
    from http.cookiejar import CookieJar
    from queue import Queue
    from threading import Thread
    from urllib.error import HTTPError
    from urllib.request import HTTPCookieProcessor, Request, build_opener

    import mission_lab

    from girlframe.services.m3_missions import MissionService

    native = enrolled(ledger, observe=False)
    calls = []

    def fake_post(request, _timeout):
        calls.append(request)
        return reply()

    live = settings(tmp_path, native.store.campaign_id, "all", fake_post)
    binding = CampaignBinding(UUID(native.store.campaign_id).hex, "1", "2", "3", "4", CAMPAIGN, "5")
    observer = PilotObservation(native.store, facilitator_id=None)
    observer.game = native.game
    reviewer = replace(ADMIN, activity_review=True)
    observer.configure_activity(reviewer, "pilot-http-enable", 0, True)
    observer.configure_scene(
        reviewer, "pilot-http-prepare", native.scene, 0, ObservationPolicy(mode="shadow")
    )
    for who in (ADMIN, PLAYER):
        observer.set_consent(
            who, f"pilot-http-consent-{who.user_id}", native.scene, 1, consent=True
        )

    build_runtime = mission_lab.ActivityCampaign
    http_server = mission_lab.ActivityHTTPServer
    servers = []
    started = Queue()

    def attach_fixture(*args, **kwargs):
        runtime = build_runtime(*args, **kwargs)
        runtime.managed = True
        live.attach(runtime, binding, 900)
        return runtime

    def listen(*args, **kwargs):
        server = http_server(*args, **kwargs)
        servers.append(server)
        return server

    def run():
        try:
            mission_lab.serve(
                MissionService(native.store),
                0,
                False,
                scene_dice=native.dice,
                pilot_worker_enabled=True,
                pilot_worker_resolver=live,
                live_sol_pilots=live,
            )
        except Exception as error:
            started.put(error)

    monkeypatch.setattr(mission_lab, "OTHER", OTHER)
    monkeypatch.setattr(mission_lab, "ActivityCampaign", attach_fixture)
    monkeypatch.setattr(mission_lab, "ActivityHTTPServer", listen)
    monkeypatch.setattr(
        mission_lab, "print", lambda text, **_kw: started.put(json.loads(text)), raising=False
    )
    server_thread = Thread(target=run, daemon=True)
    server_thread.start()
    try:
        boot = started.get(timeout=15)
        if isinstance(boot, Exception):
            raise boot
        browser = build_opener(HTTPCookieProcessor(CookieJar()))
        with browser.open(boot["pilots"]["Other pilot"], timeout=5):
            pass

        def activity(path, data=None, *, key=None):
            headers = {"Origin": boot["origin"]}
            if data is not None:
                headers |= {
                    "Content-Type": "application/json",
                    "Idempotency-Key": key or str(uuid4()),
                }
            request = Request(
                boot["origin"] + path,
                data=json.dumps(data).encode() if data is not None else None,
                headers=headers,
            )
            with browser.open(request, timeout=5) as response:
                return json.load(response)

        current = activity("/api/rooms/relay/transcript")
        assert current["pilot_settings"]["configured"] and "pilot_comms" not in current
        with pytest.raises(HTTPError) as exc:
            activity(
                "/api/player-setup/room-post",
                {"target": "relay", "pilot_comms": True, "scene_revision": 1, "text": "Blocked."},
            )
        assert exc.value.code == HTTPStatus.CONFLICT
        activity(
            "/api/player-setup/pilot-comms-settings",
            {"target": "relay", "action": "consent", "revision": 1},
        )
        revision = activity("/api/rooms/relay/transcript")["pilot_comms"]
        payload = {
            "target": "relay",
            "pilot_comms": True,
            "scene_revision": revision,
            "text": "Comms check.",
        }
        post = activity("/api/player-setup/room-post", payload, key="pilot-http-native")
        assert post == activity("/api/player-setup/room-post", payload, key="pilot-http-native")
        native.idle()
        await_effect(lambda: len(finished(native, "SAY")) == 1)
        lines = activity("/api/rooms/relay/transcript")["entries"]
        assert [entry["body"] for entry in lines].count("Comms check.") == 1
        assert [entry["body"] for entry in lines].count("I will keep watch.") == 1
        assert len(calls) == 1
    finally:
        if servers and server_thread.is_alive():
            servers[0].shutdown()
        server_thread.join(timeout=10)
