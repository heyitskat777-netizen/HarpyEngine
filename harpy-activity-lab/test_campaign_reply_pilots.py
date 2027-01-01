"""Exercise the native Pilot scheduler with synthetic Activity traffic and no paid calls."""

import json
from dataclasses import replace
from threading import Event
from urllib.error import HTTPError
from uuid import UUID

import pytest
from activity_live_sol import CAMPAIGN
from campaign_registry import CampaignBinding
from campaign_replies import CampaignReplies
from p2_scene import ReviewedActivityObservation
from test_activity_live_sol import reply, settings
from test_activity_pilot_worker import await_effect, enrolled, finished
from test_background_pilots import SETUP, TRANSCRIPT, activity_server
from test_ledger import ADMIN, OTHER, PLAYER
from test_ledger import ledger as ledger_fixture

from girlframe.ai.observation import ObservationPolicy
from girlframe.services.m2_state import load_state

ledger = ledger_fixture


def test_new_activity_lines_only_after_campaign_permission(ledger, monkeypatch):
    native = enrolled(ledger, observe=False, archetype="Drifter")
    calls = []
    packets = []
    entered, resume, connected = Event(), Event(), Event()
    connected.set()

    def choose(request, _timeout):
        payload = json.loads(request.data)
        assert payload["store"] is False
        packet = json.loads(payload["input"][1]["content"])["packet"]
        calls.append(packet["heard"])
        packets.append(packet)
        if packet["heard"] == "Check the signal.":
            entered.set()
            assert resume.wait(10)
            return reply(decision={"choice": "SAY", "text": "Superseded."})
        if packet["heard"] == "TALLY, is the route clear?":
            return reply(decision={"choice": "SAY", "text": "Which way are you going?"})
        if packet["heard"] == "You still think so?":
            return reply(decision={"choice": "SAY", "text": "Try the north stairs."})
        if packet["heard"] == "TALLY, how about the lights?":
            return reply(decision={"choice": "WAIT"})
        return reply(decision={"choice": "SAY", "text": "The lights are still on."})

    store = native.store
    live = settings(store.campaign_id, native.actor.entity, choose)
    binding = CampaignBinding(UUID(store.campaign_id).hex, "1", "2", "3", "4", CAMPAIGN, "5")
    with activity_server(monkeypatch, native, live, binding) as (request, settle, _, runtime):
        # This isolated HTTP fixture uses no campaign registry. Use the same post-binding
        # adapter as a launched campaign, with a replaceable offline readiness signal.
        runtime.scene_replies = switches = CampaignReplies(runtime, connected.is_set)
        observer = runtime.pilot_background.observer
        admin = replace(ADMIN, activity_review=True)

        def post(text):
            return request(SETUP + "room-post", {"text": text, "target": "relay"})

        def read():
            return request(TRANSCRIPT)

        def toggle(enabled, key):
            data = {"revision": switches.view(ADMIN)["revision"], "enabled": enabled}
            switches.configure(ADMIN, key, data)

        assert not read()["campaign_replies"]["enabled"]
        assert not read()["campaign_replies"]["manage"]
        with pytest.raises(HTTPError) as exc:
            request(SETUP + "campaign-replies", {"revision": 0, "enabled": True})
        with exc.value as response:
            assert response.code == 409
        post("Before approval.")
        native.idle()
        settle()
        assert not calls
        # The existing approved campaign switch is sufficient. No prepare or consent writes.
        reviewed = ReviewedActivityObservation(store, facilitator_id=None)
        reviewed.game = runtime.setup.game
        reviewed.configure_activity(admin, "enable-ai-at-setup", 0, True)
        assert read()["campaign_replies"]["enabled"]
        assert read()["pilot_background_settings"]["ready"]
        with store.engine.connect() as c:
            assert not observer.original_policy(c)["enabled"]
            assert not observer._state(c, native.scene).consents
            human = load_state(c, store.campaign_id).sheets[str(PLAYER.user_id)].callsign
        connected.clear()
        post("Without a provider.")
        assert not read()["pilot_background_settings"]["ready"]
        connected.set()
        post(human + ", only you can answer.")
        native.idle()
        settle()
        assert not calls
        post("Check the signal.")
        native.idle()
        assert entered.wait(12)
        try:
            toggle(False, "pause-one")
            post("This line is not a cue.")
            toggle(True, "resume-one")
        finally:
            resume.set()
        settle()
        assert calls == ["Check the signal."]
        assert not finished(native, "SAY")
        assert not any(entry["body"] == "Superseded." for entry in read()["entries"])
        post("Watch the eastern approach.")
        native.idle()
        await_effect(lambda: len(finished(native, "SAY")) == 1)
        assert calls == ["Check the signal.", "Watch the eastern approach."]
        assert sum(e["body"] == "The lights are still on." for e in read()["entries"]) == 1
        assert not read()["campaign_replies"]["questions"]
        question = post("TALLY, is the route clear?")
        (open_item,) = read()["campaign_replies"]["questions"]
        assert open_item["entry"] == question["entry"] and open_item["status"] == "pending"
        native.idle()
        await_effect(lambda: len(finished(native, "SAY")) == 2)
        (incoming,) = read()["campaign_replies"]["questions"]
        assert incoming["entry"] == question["entry"] and incoming["status"] == "incoming"
        assert incoming["text"] == "TALLY, you asked “Which way are you going?”"
        post("You still think so?")
        native.idle()
        await_effect(lambda: len(finished(native, "SAY")) == 3)
        packet = packets[-1]
        assert packet["choices"] == ["WAIT", "SAY"]
        assert packet["portrayal"]["callsign"] == "TALLY"
        assert "loose, understated" in packet["portrayal"]["writing_style"]
        assert packet["voice"] == "Short factual reports."
        assert packet["portrayal"]["speaker"] != "TALLY"
        assert packet["exchange"] == {
            "self": "TALLY",
            "heard_from": packet["portrayal"]["speaker"],
            "question_in_cue": True,
        }
        assert "Which way are you going?" in packet["portrayal"]["last_reply_to_speaker"]
        assert native.actor.entity not in str(packet) and store.campaign_id not in str(packet)
        post("TALLY, how about the lights?")
        native.idle()
        await_effect(lambda: len(finished(native, "WAIT")) == 1)
        remembered = packets[-1]["portrayal"]
        assert "lights are still on" in remembered["earlier_reply_to_speaker"]
        assert "north stairs" in remembered["last_reply_to_speaker"]
        assert "Which way" not in str(remembered)
        assert len(finished(native, "SAY")) == 3
        current = read()["pilot_background_settings"]
        request(
            SETUP + "pilot-background-settings",
            {"action": "withdraw", "revision": current["revision"], "target": "relay"},
        )
        toggle(False, "pause-two")
        toggle(True, "resume-two")
        assert not read()["pilot_background_settings"]["ready"]
        post("After withdrawal.")
        native.idle()
        settle()
        assert len(calls) == 5


def test_old_scene_withdrawal_and_role_stop_remain_effective(ledger, monkeypatch):
    native = enrolled(ledger, observe=False)
    store = native.store
    live = settings(
        store.campaign_id, native.actor.entity, lambda *_: pytest.fail("No provider call")
    )
    binding = CampaignBinding(UUID(store.campaign_id).hex, "1", "2", "3", "4", CAMPAIGN, "5")
    with activity_server(monkeypatch, native, live, binding) as (request, settle, _, runtime):
        observer = runtime.pilot_background.observer
        owner = replace(ADMIN, activity_review=True)
        observer.configure_activity(owner, "old-on", 0, True)
        observer.configure_scene(
            owner, "old-scene", native.scene, 0, ObservationPolicy(mode="shadow")
        )
        # The old client could withdraw before ever accepting. That recorded
        # decision survives an absent consent key and subsequent campaign changes.
        observer.set_consent(OTHER, "old-withdraw", native.scene, 1, consent=False)
        runtime.scene_replies = policy = CampaignReplies(runtime, lambda: True)

        def view():
            return request(TRANSCRIPT)["pilot_background_settings"]

        assert view()["configured"] and not view()["ready"] and not view()["consent"]
        observer.configure_activity(owner, "old-seat-off", 1, False)
        now = policy.view(ADMIN)
        policy.configure(ADMIN, "turn-on-campaign", {"enabled": True, "revision": now["revision"]})
        assert policy.view(ADMIN)["pilot_stop"] and not view()["running"]
        observer.configure_activity(owner, "undo-seat-off", 2, True)
        assert view()["configured"] and not view()["ready"]
        request(SETUP + "room-post", {"text": "After a previous withdrawal.", "target": "relay"})
        native.idle()
        settle()
        assert not finished(native, "SAY")
        request(
            SETUP + "pilot-background-settings",
            {"action": "consent", "revision": view()["revision"], "target": "relay"},
        )
        assert view()["ready"]
        settle()
        assert not finished(native, "SAY")
