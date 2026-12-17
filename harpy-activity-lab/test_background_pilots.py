"""Ordinary browser posts, real native Pilot scheduling and a fake Sol responder."""

import json
from contextlib import contextmanager
from dataclasses import replace
from http.cookiejar import CookieJar
from queue import Queue
from threading import Event, Thread
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener
from uuid import UUID, uuid4

import mission_lab
import pytest
from activity_live_sol import CAMPAIGN, ENV, LiveSolPilots
from campaign_registry import CampaignBinding
from test_activity_live_sol import reply
from test_activity_pilot_worker import await_effect, enrolled, finished, stored
from test_ledger import ADMIN, OTHER, PLAYER
from test_ledger import ledger as ledger

from girlframe.ai.observation import ObservationPolicy
from girlframe.engine.ai_pilot_intake import ai_pilot_id
from girlframe.services.m2_state import load_state
from girlframe.services.m3_missions import MissionService
from girlframe.services.scene_safety import SceneSafety

SETUP = "/api/player-setup/"
TRANSCRIPT = "/api/rooms/relay/transcript"


@contextmanager
def activity_server(monkeypatch, native, live, binding, *, reverse=None):
    sessions = Queue()
    servers = []
    counters = []
    runtime_cls, server_cls = mission_lab.ActivityCampaign, mission_lab.ActivityHTTPServer
    runtimes = []

    def runtime(*args, **kwargs):
        current = runtime_cls(*args, **kwargs)
        current.managed = True
        live.attach(current, binding, 900)
        runtimes.append(current)
        return current

    def listener(*args, **kwargs):
        server = server_cls(*args, **kwargs)
        servers.append(server)
        return server

    def resolve(current):
        bindings = live(current)
        if reverse is not None and reverse.is_set():
            bindings = tuple(reversed(bindings))
        counters.append(tuple(binding.actor.entity for binding in bindings))
        return bindings

    def start():
        try:
            mission_lab.serve(
                MissionService(native.store),
                0,
                False,
                scene_dice=native.dice,
                pilot_worker_enabled=True,
                pilot_worker_resolver=resolve,
                live_sol_pilots=live,
            )
        except Exception as error:
            sessions.put(error)

    with monkeypatch.context() as m:
        m.setattr(mission_lab, "OTHER", OTHER)
        m.setattr(mission_lab, "ActivityCampaign", runtime)
        m.setattr(mission_lab, "ActivityHTTPServer", listener)
        m.setattr(
            mission_lab, "print", lambda value, **_: sessions.put(json.loads(value)), raising=False
        )
        thread = Thread(target=start, daemon=True)
        thread.start()
        try:
            boot = sessions.get(timeout=15)
            if isinstance(boot, Exception):
                raise boot
            browser = build_opener(HTTPCookieProcessor(CookieJar()))
            with browser.open(boot["pilots"]["Other pilot"], timeout=5):
                pass

            def request(path, data=None, *, key=None):
                headers = {"Origin": boot["origin"]}
                if data is not None:
                    headers |= {
                        "Content-Type": "application/json",
                        "Idempotency-Key": key or str(uuid4()),
                    }
                req = Request(
                    boot["origin"] + path,
                    headers=headers,
                    data=None if data is None else json.dumps(data).encode(),
                )
                with browser.open(req, timeout=5) as response:
                    return json.load(response)

            def settle():
                target = len(counters) + 2
                await_effect(lambda: len(counters) >= target)

            yield request, settle, counters, runtimes[0]
        finally:
            if thread.is_alive() and servers:
                servers[0].shutdown()
            thread.join(10)


def test_ordinary_dialogue_reserves_one_current_pilot_turn(ledger, monkeypatch):
    native = enrolled(ledger, observe=False, activate_extras=("COBALT",))
    campaign = native.store.campaign_id
    other_ai = str(ai_pilot_id(campaign, "COBALT"))
    actors = {native.actor.entity, other_ai}
    with native.store.engine.connect() as c:
        labels = {actor: sheet.callsign for actor, sheet in load_state(c, campaign).sheets.items()}
    calls = []
    delayed, release = Event(), Event()
    stopped_draft, release_stopped_draft = Event(), Event()

    def provider(request, timeout):
        envelope = json.loads(request.data)
        packet = json.loads(envelope["input"][1]["content"])["packet"]
        assert envelope["store"] is False
        calls.append(packet)
        cue = packet["heard"]
        if cue == "Old draft.":
            delayed.set()
            assert release.wait(5)
            return reply(decision={"choice": "SAY", "text": "Stale output must not be visible."})
        if cue == "Stop during the Pilot draft.":
            stopped_draft.set()
            assert release_stopped_draft.wait(5)
            return reply(decision={"choice": "SAY", "text": "Stopped output must not be visible."})
        if cue == "Report the weather.":
            raise TimeoutError("Synthetic ambiguous request")
        if packet["stage"] == "questions":
            return reply(
                decision={"choice": "ASK", "questions": packet["questions"][: packet["count"]]}
            )
        if cue == "Check the ridge.":
            return reply(decision={"choice": "SENSORS"})
        if cue == "Wait quietly.":
            return reply(decision={"choice": "WAIT"})
        return reply(decision={"choice": "SAY", "text": "I can cover the watch."})

    env = {
        ENV + "CAMPAIGN": campaign,
        ENV + "PILOTS": ",".join(sorted(actors)),
        ENV + "PROJECT": "proj_synthetic_background",
        ENV + "API_KEY": "synthetic-background",
    }
    assert not LiveSolPilots.from_environment(env, post=provider).background_enabled
    live = LiveSolPilots.from_environment(env | {ENV + "BACKGROUND": "1"}, post=provider)
    binding = CampaignBinding(UUID(campaign).hex, "1", "2", "3", "4", CAMPAIGN, "5")
    foreign = SimpleNamespace(
        setup=SimpleNamespace(store=native.store),
        managed=True,
        pilot_comms=None,
        pilot_background=None,
    )
    live.attach(foreign, replace(binding, id=uuid4().hex), 900)
    assert live(foreign) == () and foreign.pilot_background is None

    def post(request, text, key=None):
        return request(SETUP + "room-post", {"target": "relay", "text": text}, key=key)

    def settings(request, action, revision=1, room="relay"):
        return request(
            SETUP + "pilot-background-settings",
            {"target": room, "action": action, "revision": revision},
        )

    reverse = Event()
    reverse.set()
    with activity_server(monkeypatch, native, live, binding, reverse=reverse) as (
        request,
        settle,
        orders,
        runtime,
    ):
        post(request, "Ordinary dialogue before opt-in.")
        native.idle()
        settle()
        assert not calls
        background = runtime.pilot_background.observer
        reviewer = replace(ADMIN, activity_review=True)
        background.configure_activity(reviewer, "start-background", 0, True)
        background.configure_scene(
            reviewer, "prepare-background", native.scene, 0, ObservationPolicy(mode="shadow")
        )
        for viewer in (ADMIN, PLAYER):
            background.set_consent(
                viewer, f"background-consent-{viewer.user_id}", native.scene, 1, consent=True
            )
        post(request, "Consent is still missing.")
        native.idle()
        settle()
        assert not calls
        settings(request, "consent")
        settle()
        assert not calls, "Ordinary dialogue from before consent must never be replayed."
        intro = runtime.setup.records.file_introduction(
            OTHER, "synthetic-intro", "Deck", [OTHER.user_id], []
        )
        with pytest.raises(HTTPError) as error:
            settings(request, "consent", room=intro)
        assert error.value.code == 409

        intended = min(actors)
        other = max(actors)
        first = f"{labels[intended]}, can you take watch?"
        assert post(request, first, "same-ordinary-post") == post(
            request, first, "same-ordinary-post"
        )
        native.idle(119)
        settle()
        assert not calls and (other, intended) in orders
        native.idle(1)
        await_effect(lambda: len(finished(native, "SAY")) == 1)
        settle()
        first_claim = finished(native, "SAY")[0]
        assert first_claim["actor"]["entity"] == intended
        entries = request(TRANSCRIPT)["entries"]
        assert sum(e["body"] == first for e in entries) == 1
        assert sum(e["body"] == "I can cover the watch." for e in entries) == 1
        assert [packet["heard"] for packet in calls] == [first]

        post(request, f"{labels[str(PLAYER.user_id)]}, this is your decision.")
        native.idle()
        settle()
        assert len(calls) == 1

        post(request, "Wait quietly.")
        native.idle()
        await_effect(lambda: len(finished(native, "WAIT")) == 1)
        assert finished(native, "WAIT")[0]["actor"]["entity"] == other, stored(native)
        assert (
            len(
                [e for e in request(TRANSCRIPT)["entries"] if e["body"] == "I can cover the watch."]
            )
            == 1
        )

        post(request, "Old draft.")
        native.idle()
        assert delayed.wait(8)
        try:
            post(request, "The new human post has the floor.")
        finally:
            release.set()
        settle()
        assert len(finished(native, "SAY")) == 1
        native.idle()
        await_effect(lambda: len(finished(native, "SAY")) == 2)

        post(request, "Report the weather.", "ambiguous-background")
        native.idle()
        await_effect(lambda: any(packet["heard"] == "Report the weather." for packet in calls))
        settle()
        assert len(finished(native, "SAY")) == 2

    cold = native.reopened()
    try:
        with activity_server(monkeypatch, cold, live, binding) as (request, settle, _, runtime):
            post(request, "Report the weather.", "ambiguous-background")
            cold.idle()
            settle()
            assert sum(packet["heard"] == "Report the weather." for packet in calls) == 1
            assert len(finished(cold, "SAY")) == 2
            entries = request(TRANSCRIPT)["entries"]
            assert all(e["body"] != "Stale output must not be visible." for e in entries)
            assert sum(e["body"] == "I can cover the watch." for e in entries) == 2

            post(request, "This should stop before dispatch.")
            safety = SceneSafety(cold.store)
            safety.change(OTHER, "background-stop", 900, cold.scene, pause=True)
            cold.idle()
            settle()
            safety.change(OTHER, "background-resume", 900, cold.scene, pause=False)
            cold.idle()
            settle()
            assert all(packet["heard"] != "This should stop before dispatch." for packet in calls)

            post(request, "Stop during the Pilot draft.")
            cold.idle()
            assert stopped_draft.wait(8)
            try:
                safety.change(OTHER, "background-stop-in-flight", 900, cold.scene, pause=True)
            finally:
                release_stopped_draft.set()
            settle()
            safety.change(OTHER, "background-resume-after-flight", 900, cold.scene, pause=False)
            settle()
            assert len(finished(cold, "SAY")) == 2
            assert all(
                entry["body"] != "Stopped output must not be visible."
                for entry in request(TRANSCRIPT)["entries"]
            )

            post(request, "This opportunity has gone stale.")
            cold.idle(601)
            settle()
            assert all(packet["heard"] != "This opportunity has gone stale." for packet in calls)

            post(request, "This should not be sent after withdrawal.")
            settings(request, "withdraw")
            cold.idle()
            settle()
            assert all(
                packet["heard"] != "This should not be sent after withdrawal." for packet in calls
            )
            settings(request, "consent")
            post(request, "Check the ridge.", "background-native-play")
            cold.idle()
            await_effect(lambda: len(finished(cold, "SENSORS")) == 1)
            await_effect(lambda: cold.dice.calls == 1)
            settle()
            assert post(request, "Check the ridge.", "background-native-play")["entry"]
            cold.idle()
            settle()
            assert cold.dice.calls == 1
            assert len(finished(cold, "SENSORS")) == 1
            assert all(record["background"] for record in stored(cold))
    finally:
        cold.store.engine.dispose()
