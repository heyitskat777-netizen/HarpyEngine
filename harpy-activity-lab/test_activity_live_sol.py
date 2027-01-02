"""Exercise live Sol wiring with synthetic data and the native worker."""

import asyncio
import json
from dataclasses import replace
from email.message import Message
from types import SimpleNamespace
from urllib.error import HTTPError
from uuid import UUID, uuid4

import pytest
from activity_live_sol import CAMPAIGN, ENV, MODEL, LiveSolPilots, PilotObservation
from activity_pilot_forms import only_tag_pass
from activity_pilot_worker import Menu, PilotRunner, WorkerStop
from campaign_registry import CampaignBinding
from player_setup import PlayerSetup
from scene_plays import GameWorker
from test_activity_pilot_worker import await_effect, enrolled, finished, seed_sensor_heat
from test_ledger import ADMIN, OTHER, PLAYER
from test_ledger import ledger as ledger

from girlframe.ai import model_transport
from girlframe.ai.model_transport import ModelInvalidResponse, ModelTimeout, ModelUnavailable
from girlframe.ai.observation import ObservationPolicy
from girlframe.engine.ai_pilot_intake import ai_pilot_id
from girlframe.engine.m2 import SENSOR_QUESTION_TEXT, ChoiceAnswer
from girlframe.services.ai_pilot_intake import AIPilotIntake
from girlframe.services.confirmed_ai_pilots import native_ai_portrayals
from girlframe.services.director_npc_delivery import NpcDeliveryService
from girlframe.services.m2_state import load_state
from girlframe.services.onboarding import WorkflowError
from girlframe.services.session_zero import SessionZeroService


def settings(campaign, pilot, post):
    return LiveSolPilots.from_environment(
        {
            ENV + "CAMPAIGN": campaign,
            ENV + "PILOTS": pilot,
            ENV + "PROJECT": "proj_offline_fixture",
            ENV + "API_KEY": "offline-fixture",
        },
        post=post,
    )


def reply(*, model=MODEL, service_tier="default", decision=None):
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
                            "text": json.dumps(
                                decision or {"choice": "SAY", "text": "I will keep watch."}
                            ),
                        }
                    ],
                }
            ],
        }
    ).encode()


def test_standard_model_boundary_is_private_and_project_limited():
    campaign = str(uuid4())
    requests = []

    def fake_post(req, timeout):
        packet = json.loads(req.data)
        assert req.full_url == "https://api.openai.com/v1/responses"
        assert req.get_header("Openai-project") == "proj_offline_fixture"
        assert timeout == 20 and packet["store"] is False
        assert packet["max_output_tokens"] == 2000
        assert packet["service_tier"] == "default" and packet["model"] == MODEL
        assert campaign not in str(packet) and "local-id" not in str(packet)
        requests.append(json.loads(packet["input"][1]["content"])["packet"])
        return (
            reply(service_tier="priority")
            if len(requests) == 1
            else reply(decision={"choice": "SAY", "text": long_line})
        )

    long_line = "I kept watch. " * 480 + "Your turn."
    menu = Menu(
        scope_key="local-id", stage="cue", heard="Our watch starts.", choices=("WAIT", "SAY")
    )
    pilot = str(ai_pilot_id(campaign, "Synthetic Pilot"))
    chooser = settings(campaign, pilot, fake_post)
    with pytest.raises(ModelInvalidResponse):
        chooser.select(menu)
    answer = chooser.select(menu)
    assert answer.choice == "SAY" and answer.scope_key == menu.scope_key
    assert answer.text == long_line
    assert (
        requests == [{"stage": "cue", "heard": "Our watch starts.", "choices": ["WAIT", "SAY"]}] * 2
    )
    cold = settings(campaign, pilot, fake_post)
    assert cold.select(menu.model_copy(update={"scope_key": "third-choice"})).choice == "SAY"
    assert len(requests) == 3
    assert cold.client.status()["attempt_limit"] == "project"
    assert LiveSolPilots.from_environment({"OPENAI_API_KEY": "offline-legacy"}) is None
    with pytest.raises(ValueError, match="legacy cap"):
        LiveSolPilots.from_environment({ENV + "CAMPAIGN": campaign, ENV + "DAILY_ATTEMPTS": "1"})


def test_project_throttle_honors_retry_after_without_retrying_the_request(monkeypatch):
    campaign = str(uuid4())
    pilot = str(ai_pilot_id(campaign, "Synthetic Pilot"))
    clock = [100.0]
    monkeypatch.setattr(model_transport, "monotonic", lambda: clock[0])
    requests = []

    def fake_post(req, _timeout):
        requests.append(json.loads(req.data)["input"][1]["content"])
        if len(requests) == 1:
            headers = Message()
            headers["Retry-After"] = "7"
            raise HTTPError(req.full_url, 429, "Synthetic rate limit", headers, None)
        return reply()

    live = settings(campaign, pilot, fake_post)
    first = Menu(scope_key="one", stage="cue", heard="First", choices=("WAIT", "SAY"))
    later = Menu(scope_key="two", stage="cue", heard="Second", choices=("WAIT", "SAY"))
    with pytest.raises(ModelUnavailable) as error:
        live.select(first)
    assert error.value.status == "rate_limit" and not live.client.ready()
    clock[0] += 6
    with pytest.raises(ModelUnavailable, match="requested a delay"):
        live.select(later)
    assert len(requests) == 1
    clock[0] += 1
    assert live.client.ready()
    assert live.select(later).choice == "SAY"
    assert len(requests) == 2 and "Second" in requests[1]


def test_fixed_roster_excludes_a_later_native_enrollment(tmp_path, ledger):
    native = enrolled(ledger, observe=False, extra_callsigns=("COBALT", "FLINT"))
    campaign = native.store.campaign_id
    intake = AIPilotIntake(SessionZeroService(native.store))
    second = ai_pilot_id(campaign, "COBALT")
    third = ai_pilot_id(campaign, "FLINT")
    intake.register(ADMIN, "synthetic-roster-second", second)

    def unused_provider(*_args):
        pytest.fail("Roster selection must not contact the provider.")

    selected = {native.actor.entity, str(second)}
    live = settings(campaign, ",".join(sorted(selected)), unused_provider)
    setup = PlayerSetup(native.store, ADMIN, PLAYER, OTHER, bound_roster=True)
    runtime = SimpleNamespace(setup=setup, managed=True, pilot_comms=None)
    binding = CampaignBinding(UUID(campaign).hex, "1", "2", "3", "4", CAMPAIGN, "5")
    live.attach(runtime, binding, 900)
    intake.register(ADMIN, "synthetic-roster-third", third)
    with native.store.engine.connect() as c:
        assert {a.entity for a in native_ai_portrayals(c, native.store)} == selected | {str(third)}
        assert {a.entity for a in runtime.pilot_comms.roster(c)} == selected

    for invalid in ("all", "", f"{second},{second}", "1", ",".join(map(str, range(16)))):
        with pytest.raises(ValueError):
            settings(campaign, invalid, unused_provider)


@pytest.mark.parametrize("stop_action", ("off", "withdraw"))
def test_scoped_pilot_comms_uses_native_worker_and_survives_restart(tmp_path, ledger, stop_action):
    from contextlib import nullcontext

    from activity_pilot_worker import start_pilot_worker

    native = enrolled(ledger, observe=False)
    calls = []

    line = (
        "Yes. Can you check the berth from your side?"
        if stop_action == "off"
        else "The watch is quiet. " * 330 + "Over."
    )

    def fake_post(req, _timeout):
        packet = json.loads(req.data)
        calls.append(packet)
        assert 'recipient to "speaker"' in packet["input"][0]["content"]
        assert native.actor.token not in str(packet) and once.source_id not in str(packet)
        decision = {"choice": "SAY", "text": line}
        if stop_action == "off":
            decision["recipient"] = "speaker"
        return reply(decision=decision)

    live = settings(native.store.campaign_id, native.actor.entity, fake_post)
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
    expected = ["Previous ordinary line.", "Our watch starts.", line]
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
        for seat in live(runtime):
            PilotRunner(setup, seat, lambda: True, WorkerStop()).tick()
        assert len(calls) == 1 and len(finished(cold, "SAY")) == 1
        observer = runtime.pilot_comms.observer
        assert observer._activity_event() != cold.context.observations._activity_event()
        if stop_action == "off":
            runtime.pilot_comms.configure(
                reviewer, "pilot-live-off", {"target": "relay", "action": "off", "revision": 1}
            )
        else:
            runtime.pilot_comms.configure(
                OTHER,
                "pilot-live-withdraw",
                {"target": "relay", "action": "withdraw", "revision": 1},
            )
        assert live(runtime) == ()
        with pytest.raises(WorkflowError, match="current participant consent"):
            runtime.pilot_comms.post(OTHER, "after-stop", "relay", "Blocked.", rev)
        assert not runtime.pilot_comms.transcript(OTHER, "relay", shape)["pilot_settings"]["ready"]
        for who in (OTHER, PLAYER):
            assert (
                runtime.pilot_comms.transcript(who, "relay", shape)["entries"] == shape["entries"]
            )
        (committed,) = finished(cold, "SAY")
        with cold.store.engine.connect() as c:
            delivery = NpcDeliveryService(runtime.pilot_comms.context)._record(
                c, cold.scene, committed["delivery"]
            )
            assert delivery and delivery["text"] == line
            if stop_action == "off":
                source = observer._latest_source(c, once.source_id)
                assert committed["reply_to"] == {
                    "turn": committed["turn"],
                    "speaker_id": source.actor.token,
                    "listener_id": cold.actor.token,
                }
            else:
                assert "reply_to" not in committed
        assert len(calls) == 1
    finally:
        cold.store.engine.dispose()


@pytest.mark.parametrize(("choice", "heat"), [("SAY", 7), ("SENSORS", 0), ("SENSORS", 7)])
def test_normal_room_http_accepts_explicit_pilot_comms(tmp_path, ledger, monkeypatch, choice, heat):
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
    if heat:
        seed_sensor_heat(native, heat)
    sensor_questions = list(SENSOR_QUESTION_TEXT)[: 3 if heat else 1]
    answer = "At the dry dock."
    follow_up = "The dock is moving out of range."
    packets = []
    if choice == "SENSORS":
        native.dice.faces = (2, 3)

    def fake_post(request, _timeout):
        provider_input = json.loads(request.data)["input"]
        instructions = provider_input[0]["content"]
        menu = json.loads(provider_input[1]["content"])["packet"]
        calls.append(menu["stage"])
        packets.append(menu)
        if choice == "SENSORS":
            assert json.loads(request.data)["max_output_tokens"] == (
                2000 if "SAY" in menu["choices"] else 320
            )
            if menu["stage"] == "cue":
                assert {"SENSORS", "KEEP"} <= set(menu["choices"])
                assert menu["heard"] == ("Comms check." if len(calls) == 1 else follow_up)
                assert menu["portrayal"]["callsign"] == "TALLY"
                assert "KEEP starts Keep Your Head" in instructions
                assert "question_text" not in menu
                assert "tag_effects" not in menu
                assert menu["sensors_preview"]["topics"] == list(SENSOR_QUESTION_TEXT.values())
                assert menu["heat_options"] == [heat]
                assert "Omit heat only if zero is listed" in instructions
                assert "Choose questions only at ASK" in instructions
                declarations = next(
                    line for line in instructions.split(". ") if "fictional trigger" in line
                )
                assert "KEEP" in declarations and "SENSORS" not in declarations
                return reply(decision={"choice": "SENSORS"} | ({"heat": heat} if heat else {}))
            assert menu["stage"] == "questions" and menu["count"] == len(sensor_questions)
            assert "heat_options" not in menu
            assert "sensors_preview" not in menu
            assert set(sensor_questions) <= set(menu["questions"])
            assert menu["question_text"] == {k: SENSOR_QUESTION_TEXT[k] for k in menu["questions"]}
            return reply(decision={"choice": "ASK", "questions": sensor_questions})
        return reply()

    live = settings(native.store.campaign_id, native.actor.entity, fake_post)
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
        with exc.value as response:
            assert response.code == HTTPStatus.CONFLICT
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
        if choice == "SENSORS":

            def scan(number, cue):
                await_effect(lambda: len(finished(native, "SENSORS")) == number)
                started = max(finished(native, "SENSORS"), key=lambda item: item["frontier"])
                action = started["action"]
                with native.store.engine.connect() as c:
                    declaration = native.game.action(c, action)["data"]
                assert declaration["play"] == "check_sensors"
                assert declaration["prepared"]["trigger_reason"] == cue
                assert declaration["prepared"]["heat"] == heat

                def active_tags():
                    with native.store.engine.connect() as c:
                        cards = native.game.pending(c, action)
                    return len(cards) == 3 and all(card["kind"] == "tag_window" for card in cards)

                await_effect(active_tags)
                for human in (ADMIN, PLAYER, OTHER):
                    (tag,) = [
                        card
                        for card in native.game.choices(human)
                        if card["kind"] == "tag_window" and card["action_id"] == action
                    ]
                    native.game.respond(
                        human,
                        f"pilot-http-{number}-pass-{human.user_id}",
                        tag["id"],
                        tag["revision"],
                        ChoiceAnswer(options=("pass",)),
                    )
                await_effect(
                    lambda: any(
                        card["action_id"] == action and card["kind"] == "handler_sensors"
                        for card in native.game.choices(ADMIN)
                    )
                )
                (pending,) = [
                    card for card in native.game.choices(ADMIN) if card["action_id"] == action
                ]
                assert pending["kind"] == "handler_sensors"
                with native.store.engine.connect() as c:
                    current = native.game.action(c, action)
                assert current["data"]["result"]["questions"] == sensor_questions
                assert calls == ["cue", "questions"] * number
                assert native.dice.calls == number and len(finished(native, "SENSORS")) == number
                return pending

            first = scan(1, payload["text"])
            answers = {f"a{i + 1}": answer for i in range(len(sensor_questions))}
            native.game.respond(
                ADMIN,
                "pilot-http-answer",
                first["id"],
                first["revision"],
                ChoiceAnswer(fields=answers),
            )

            def released():
                with native.store.engine.connect() as c:
                    lock = native.game.lock(c, 900)
                    return not lock or lock["state"] == "released"

            await_effect(released)
            if heat:
                cold = native.reopened()
                try:
                    with cold.store.engine.connect() as c:
                        done = cold.game.action(c, first["action_id"])
                        assert done["data"]["result"]["answers"] == answers
                        assert not cold.game.pending(c, first["action_id"])
                        assert (
                            load_state(c, cold.store.campaign_id).sheets[cold.actor.entity].heat
                            == 0
                        )
                    assert calls == ["cue", "questions"] and native.dice.calls == 1
                finally:
                    cold.store.engine.dispose()
                return
            revision = activity("/api/rooms/relay/transcript")["pilot_comms"]
            activity(
                "/api/player-setup/room-post",
                payload | {"scene_revision": revision, "text": follow_up},
                key="pilot-http-moved",
            )
            native.idle()
            scan(2, follow_up)
            topic = SENSOR_QUESTION_TEXT[sensor_questions[0]]
            assert packets[2]["situation"]["last_scan_1"] == topic
            assert answer not in str(packets[:3])
            assert packets[3]["situation"]["last_scan_1"] == f"{topic} — {answer}"
            assert packets[3]["heard"] == follow_up
            assert packets[3]["questions"] == packets[1]["questions"]
            return
        await_effect(lambda: len(finished(native, "SAY")) == 1)
        lines = activity("/api/rooms/relay/transcript")["entries"]
        assert [entry["body"] for entry in lines].count("Comms check.") == 1
        assert [entry["body"] for entry in lines].count("I will keep watch.") == 1
        assert len(calls) == 1
        revision = activity("/api/rooms/relay/transcript")["pilot_comms"]
        second = payload | {"scene_revision": revision, "text": "Second synthetic comms check."}
        post = activity("/api/player-setup/room-post", second, key="pilot-http-second")
        assert post == activity("/api/player-setup/room-post", second, key="pilot-http-second")
        native.idle()
        await_effect(lambda: len(finished(native, "SAY")) == 2)
        lines = activity("/api/rooms/relay/transcript")["entries"]
        assert [entry["body"] for entry in lines].count(second["text"]) == 1
        assert [entry["body"] for entry in lines].count("I will keep watch.") == 2
        assert len(calls) == 2
        with native.store.engine.connect() as c:
            assert load_state(c, native.store.campaign_id).sheets[native.actor.entity].heat == heat
    finally:
        if servers and server_thread.is_alive():
            servers[0].shutdown()
        server_thread.join(timeout=10)


@pytest.mark.parametrize(
    ("play", "expected"),
    (
        ("KEEP", "handler_keep"),
        ("ENGAGE", None),
        ("FLIRT", "target_flirt"),
        ("RECEIVE", None),
        ("REFUSE", "handler_disobey"),
        ("STALE_KEEP", None),
        ("ILLEGAL_ENGAGE", None),
        ("TIMEOUT_KEEP", "actor_keep"),
        ("LOW_FLIRT", "target_flirt"),
    ),
)
def test_basic_sol_play_commits_once_with_native_owner_choices(tmp_path, ledger, play, expected):
    scene = enrolled(ledger, observe=False)
    if play == "LOW_FLIRT":
        scene.dice.faces = (2, 3)
    packets = []

    def fake_post(req, _timeout):
        packet = json.loads(json.loads(req.data)["input"][1]["content"])["packet"]
        packets.append(packet)
        if packet["stage"] == "cue":
            chosen = play.split("_")[-1]
            assert chosen in packet["choices"]
            if play == "STALE_KEEP":
                with scene.store.engine.connect() as c:
                    current_rev = scene.game.scene(c, 900)["revision"]
                comms.post(
                    PLAYER, "new-human-floor", "relay", "Please let me speak first.", current_rev
                )
            decision = {"choice": chosen, "text": "I act in response to your reported cue."}
        elif packet["stage"] == "tag":
            assert "sensors_preview" not in packet
            assert set(packet["tag_effects"]) == set(packet["choices"]) == {"WAIT", "PASS"}
            assert "open" in packet["tag_effects"]["WAIT"]
            assert "without proposing" in packet["tag_effects"]["PASS"]
            decision = {"choice": "PASS"}
        else:
            assert packet["stage"] == "owned"
            if play == "TIMEOUT_KEEP":
                raise TimeoutError("Synthetic uncertain provider result")
            if packet["play"] == "receive_orders":
                assert packet["heard"] == "Hold position."
                values = {"options": ["disobey" if play == "REFUSE" else "obedient"]}
            elif play == "REFUSE":
                assert packet["heard"] == ""
                values = (
                    {"options": ["tag_heat"], "number": ["1"], "text": "I take the risk."}
                    if any(field["key"] == "options" for field in packet["fields"])
                    else {"text": "I refuse to hold position."}
                )
            elif play == "KEEP":
                values = {"options": ["tough", "vicious"], "denied": ["in_control"]}
            elif play in ("ENGAGE", "ILLEGAL_ENGAGE"):
                assert [field["key"] for field in packet["fields"]] == [
                    "options",
                    "first_asset",
                    "second_asset",
                ]
                values = {
                    "options": ["pin", "cover"],
                    "first_asset": ["asset_999" if play == "ILLEGAL_ENGAGE" else "asset_1"],
                    "second_asset": ["asset_1"],
                }
            else:
                values = {"options": ["name"]}
            decision = {"choice": "ANSWER", "values": values}
        return reply(decision=decision)

    live = settings(scene.store.campaign_id, scene.actor.entity, fake_post)
    binding = CampaignBinding(UUID(scene.store.campaign_id).hex, "1", "2", "3", "4", CAMPAIGN, "5")

    def runtime_for(context):
        setup = PlayerSetup(context.store, ADMIN, PLAYER, OTHER, bound_roster=True)
        setup.enable_activity_records()
        setup.enable_scene_plays(context.dice, extra_channels=(900,))
        runtime = SimpleNamespace(setup=setup, managed=True, pilot_comms=None)
        live.attach(runtime, binding, 900)
        return runtime

    def tick(runtime):
        (source,) = live(runtime)
        PilotRunner(runtime.setup, source, lambda: True, WorkerStop()).tick()

    runtime = runtime_for(scene)
    comms = runtime.pilot_comms
    reviewer = replace(ADMIN, activity_review=True)
    comms.observer.configure_activity(reviewer, "basic-on", 0, True)
    comms.observer.configure_scene(
        reviewer, "basic-prepare", scene.scene, 0, ObservationPolicy(mode="shadow")
    )
    for human in (ADMIN, PLAYER, OTHER):
        comms.observer.set_consent(
            human, f"basic-consent-{human.user_id}", scene.scene, 1, consent=True
        )
    ordered = play in ("RECEIVE", "REFUSE")
    author = OTHER
    cue = "We have a chance to take the next step."
    if ordered:
        author = next(
            human
            for human in (PLAYER, OTHER)
            if any(
                token == scene.actor.entity
                for token, _ in runtime.setup.game.direct_order_targets(human, 900)["targets"]
            )
        )
        cue = "Hold position."
    with scene.store.engine.connect() as c:
        revision = scene.game.scene(c, 900)["revision"]
    comms.post(author, "basic-scene-cue", "relay", cue, revision)
    if ordered:
        runtime.setup.game.issue_order(author, "file-order", 900, int(scene.actor.entity), cue)
        adapter = runtime.setup.scene_plays
        asyncio.run(GameWorker(adapter.game).tick(adapter.gateway))
    tick(runtime)
    assert not packets, "Do not preempt the humans' Soft Turn"
    scene.idle()
    if play == "STALE_KEEP":
        with pytest.raises(WorkflowError, match="PILOT_STALE"):
            tick(runtime)
        assert len(packets) == 1 and not finished(scene, "KEEP") and scene.dice.calls == 0
        return
    tick(runtime)
    decision = "RECEIVE" if ordered else play.split("_")[-1]
    (record,) = finished(scene, decision)
    action_id = record["action"]

    cold = scene.reopened()
    if play in ("TIMEOUT_KEEP", "LOW_FLIRT"):
        live = settings(scene.store.campaign_id, scene.actor.entity, fake_post)
    cold_runtime = runtime_for(cold)
    try:
        adapter = cold_runtime.setup.scene_plays
        asyncio.run(GameWorker(adapter.game).tick(adapter.gateway))
        if play == "RECEIVE":
            for _ in range(3):
                tick(cold_runtime)
            with cold.store.engine.connect() as c:
                order = cold.game.action(c, action_id)
            assert (
                order["state"] == "complete" and order["data"]["result"]["response"] == "obedient"
            )
            assert cold.dice.calls == 0 and len(packets) == 1
            return
        if play == "REFUSE":
            tick(cold_runtime)
            (runner_binding,) = live(cold_runtime)
            runner = PilotRunner(cold_runtime.setup, runner_binding, lambda: True, WorkerStop())
            with cold.store.engine.connect() as c:
                action_id = runner.q.find(c, action_id + ":pilot-refusal")["action"]
        tick(cold_runtime)  # one native roll, after restart
        tick(cold_runtime)  # No effectful AI Tag is available; the engine can advance.
        with cold.store.engine.connect() as c:
            tags = cold.game.pending(c, action_id)
        assert {tag["actor_id"] for tag in tags if tag["kind"] == "tag_window"} == {
            str(human.user_id) for human in (ADMIN, PLAYER, OTHER)
        }
        for human in (ADMIN, PLAYER, OTHER):
            for card in cold.game.choices(human):
                if card["action_id"] == action_id and card["kind"] == "tag_window":
                    cold.game.respond(
                        human,
                        f"basic-pass-{human.user_id}",
                        card["id"],
                        card["revision"],
                        ChoiceAnswer(options=("pass",)),
                    )
        if play == "TIMEOUT_KEEP":
            with pytest.raises(ModelTimeout):
                tick(cold_runtime)
            live = settings(scene.store.campaign_id, scene.actor.entity, fake_post)
            unwritten = runtime_for(cold)
            tick(unwritten)
            with cold.store.engine.connect() as c:
                (card,) = cold.game.pending(c, action_id)
            assert (card["kind"], card["actor_id"]) == (expected, scene.actor.entity)
            assert cold.dice.calls == 1 and [p["stage"] for p in packets] == ["cue", "owned"]
            return
        if play == "ILLEGAL_ENGAGE":
            with pytest.raises(WorkflowError, match="confirm listed original options"):
                tick(cold_runtime)
            tick(cold_runtime)
            with cold.store.engine.connect() as c:
                current = cold.game.action(c, action_id)
            assert not current["data"]["result"].get("maneuvers")
            assert cold.dice.calls == 1
            assert [p["stage"] for p in packets] == ["cue", "owned"]
            return
        tick(cold_runtime)
        tick(cold_runtime)
        with cold.store.engine.connect() as c:
            action = cold.game.action(c, action_id)
            pending = cold.game.pending(c, action_id)
        assert cold.dice.calls == 1 and len(finished(cold, decision)) == 1, (
            action["state"],
            [choice["kind"] for choice in pending],
            [packet["stage"] for packet in packets],
            action["data"].get("play"),
        )
        assert [p["stage"] for p in packets] == (
            ["owned", "owned", "owned"]
            if play == "REFUSE"
            else ["cue"]
            if play == "LOW_FLIRT"
            else ["cue", "owned"]
        )
        if expected:
            (card,) = pending
            assert (card["kind"], card["actor_id"]) == (
                expected,
                str((OTHER if play in ("FLIRT", "LOW_FLIRT") else ADMIN).user_id),
            )
            assert action["state"] != "complete"
            if play == "LOW_FLIRT":
                assert action["data"]["result"]["tier"] == "low"
            if play in ("REFUSE", "FLIRT", "LOW_FLIRT"):
                human = ADMIN if play == "REFUSE" else OTHER
                response = (
                    ChoiceAnswer(flag=False)
                    if play == "REFUSE"
                    else ChoiceAnswer(text="Use my usual name.")
                )
                cold.game.respond(
                    human, "complete-native-handoff", card["id"], card["revision"], response
                )
                with cold.store.engine.connect() as c:
                    assert cold.game.action(c, action_id)["state"] == "complete"
        else:
            assert not pending and action["state"] == "complete"
            if play == "ENGAGE":
                assert set(action["data"]["result"]["maneuvers"]) == {"pin", "cover"}
        assert action_id not in str(packets) and scene.actor.entity not in str(packets)
    finally:
        cold.store.engine.dispose()


@pytest.mark.parametrize(
    "override",
    (
        {"tags": [{"id": "tag", "label": "Synthetic Tag"}]},
        {"gender_man_tags": [{"id": "partner", "label": "Synthetic partner Tag"}]},
        {"consume_starvation": True},
        {"learned_hound_available": True},
        {"consume_starvation": None},
    ),
)
def test_tag_pass_does_not_discard_any_native_alternative(override):
    viewer = replace(PLAYER)
    decision = {
        "kind": "tag_window",
        "actor": viewer.user_id,
        "own": {
            "owner": viewer.user_id,
            "girl": "MOCKINGBIRD",
            "identities": [],
            "assets": [],
        },
        "result": {},
        "tags": [],
        "gender_man_tags": [],
        "consume_starvation": False,
    }
    game = SimpleNamespace(decision=lambda *_: decision)
    assert only_tag_pass(game, viewer, {"id": "synthetic-card"})
    decision.update(override)
    assert not only_tag_pass(game, viewer, {"id": "synthetic-card"})
