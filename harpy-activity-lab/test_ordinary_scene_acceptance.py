"""Synthetic human room posts, consent changes and a Pilot's follow-up in Activity."""

import json
from threading import Event

import pytest
from rulebook_text import FLIRT_QUESTION_TEXT
from test_activity_live_sol import reply
from test_activity_pilot_continuations import (
    authorize_fixture,
    native_state,
    pass_human_tags,
    pilot_fixture,
)
from test_activity_pilot_worker import await_effect, finished
from test_background_pilots import SETUP, TRANSCRIPT, activity_server
from test_ledger import OTHER, PLAYER
from test_ledger import ledger as ledger

CONSENT = SETUP + "pilot-background-settings"
POST = SETUP + "room-post"
SAFETY = "/api/activity/safety"
WATCH = "The relief watch is short one person."
OFFER = "North rail checked. I can stay until the bell."
RELIEF = "I can relieve you now. You can ask me what to call me."
HANDOVER = "The relief bell is ringing. Ash here for the handover."


def player_view(monkeypatch, runtime, request):
    # The loopback harness mounts the worker as managed but has no Discord
    # owner registry. Read the player view with its local fixture identity.
    with monkeypatch.context() as local:
        local.setattr(runtime, "managed", False)
        return request("/api/player-setup?scene=relay")


def watch_bond(view, actor):
    pilot = next(sheet for sheet in view["cadre"] if sheet["id"] == actor.entity)
    return [
        link["depth"] for link in pilot["relationships"] if link["callsign"] == view["callsign"]
    ]


def answer_twice(request, card, key, **answer):
    payload = {field: card[field] for field in ("id", "revision", "role")}
    payload.update(room="relay", answer=answer)
    saved = request(SETUP + "scene-choice", payload, key=key)
    assert request(SETUP + "scene-choice", payload, key=key) == saved


@pytest.mark.parametrize("confirmed", (True, False))
def test_watch_handoff_leaves_followthrough_to_the_target(ledger, monkeypatch, confirmed):
    packets = []

    def provider(request, timeout):
        packet = json.loads(json.loads(request.data)["input"][1]["content"])["packet"]
        packets.append(packet)
        if packet["stage"] == "owned":
            return reply(decision={"choice": "ANSWER", "values": {"options": ["name"]}})
        if packet["heard"] == WATCH:
            return reply(decision={"choice": "SAY", "text": OFFER})
        if packet["heard"] == HANDOVER:
            return reply(decision={"choice": "FOLLOW_THROUGH", "text": "Ash, the rail is yours."})
        assert packet["heard"] == RELIEF
        return reply(decision={"choice": "FLIRT", "text": "What should I call you?", "heat": 0})

    native, live, binding = pilot_fixture(ledger, monkeypatch, provider)
    native.dice.faces = (4, 5)
    body = {"target": "relay", "text": RELIEF}
    with activity_server(monkeypatch, native, live, binding) as (request, settle, _, runtime):
        authorize_fixture(native, runtime.pilot_background, request, CONSENT)
        request(POST, {"target": "relay", "text": WATCH})
        native.idle(119)
        settle()
        assert not packets
        native.idle(1)
        await_effect(lambda: len(finished(native, "SAY")) == 1)
        native.idle()
        settle()
        assert len(packets) == 1 and packets[0]["voice"] == "Short factual reports."
        assert [entry["body"] for entry in request(TRANSCRIPT)["entries"]].count(OFFER) == 1
        sent = request(POST, body, key="watch-return")
        native.idle()
        await_effect(lambda: len(finished(native, "FLIRT")) == 1)
        pass_human_tags(native)
        await_effect(lambda: any(x["kind"] == "target_flirt" for x in native.game.choices(OTHER)))
        assert not any(x["kind"] == "target_flirt" for x in native.game.choices(PLAYER))
        action = finished(native, "FLIRT")[0]["action"]

    cold = native.reopened()
    try:
        with activity_server(monkeypatch, cold, live, binding) as (request, settle, _, runtime):
            assert request(POST, body, key="watch-return") == sent
            cold.idle()
            settle()
            room = player_view(monkeypatch, runtime, request)["active_scene"]
            (choice,) = room["options"]["flirt"]["choices"]
            assert choice["kind"] == "target_flirt" and choice["role"] == "pilot"
            assert choice["prompt"] == FLIRT_QUESTION_TEXT["name"]
            name = "Call me Ash on watch."
            answer_twice(request, choice, "watch-answer", text=name)
            settle()
            with cold.store.engine.connect() as c:
                record = cold.game.action(c, action)
            assert record["state"] == "complete"
            assert record["data"]["result"]["target_answer"] == name

            def obligation():
                (item,) = [
                    item
                    for item in native_state(cold).obligations
                    if item.kind == "flirt_followthrough" and item.action == action
                ]
                return item

            filed = obligation()
            assert filed.state == "pending" and filed.details["wanted"] == name
            assert filed.target == OTHER.user_id and str(filed.owner) == cold.actor.entity
            assert [packet["stage"] for packet in packets] == ["cue", "cue", "owned"]
            assert [packet["heard"] for packet in packets[:2]] == [WATCH, RELIEF]
            assert "FOLLOW_THROUGH" not in packets[1]["choices"]
            await_effect(lambda: cold.game.scene_info(OTHER, 900)["lock"]["state"] == "released")
            request(POST, {"target": "relay", "text": HANDOVER})
            cold.idle()
            await_effect(lambda: len(finished(cold, "FOLLOW_THROUGH")) == 1)
            await_effect(
                lambda: any(x["kind"] == "followthrough_confirm" for x in cold.game.choices(OTHER))
            )
            assert len(packets) == 4 and "FOLLOW_THROUGH" in packets[-1]["choices"]
            assert obligation() == filed
            before = player_view(monkeypatch, runtime, request)
            assert watch_bond(before, cold.actor) == []
            room = before["active_scene"]
            (decision,) = room["options"]["flirt_followthrough"]["choices"]
            assert decision["kind"] == "followthrough_confirm" and decision["role"] == "pilot"
            response = "That counts." if confirmed else "Wait for the actual handover."
            answer_twice(request, decision, "human-decision", flag=confirmed, text=response)
            settle()
            assert obligation().state == ("fulfilled" if confirmed else "pending")
            followup = finished(cold, "FOLLOW_THROUGH")[0]["action"]
            after = player_view(monkeypatch, runtime, request)
            receipt = after["active_scene"]["options"]["flirt_followthrough"]["current"]
            assert receipt["id"] == followup and receipt["state"] == "complete"
            assert watch_bond(after, cold.actor) == (["Personal"] if confirmed else [])
            assert response not in str(cold.game.inspect(PLAYER, followup))
            assert len(finished(cold, "FOLLOW_THROUGH")) == 1 and len(packets) == 4
            assert cold.dice.calls == 1 and len(finished(cold, "FLIRT")) == 1
            lines = [entry["body"] for entry in request(TRANSCRIPT)["entries"]]
            assert all(lines.count(line) == 1 for line in (WATCH, OFFER, RELIEF, HANDOVER))
    finally:
        cold.store.engine.dispose()


def test_resume_and_reconsent_do_not_revive_old_room_turns(ledger, monkeypatch):
    started, release = Event(), Event()
    heard = []

    def provider(request, timeout):
        packet = json.loads(json.loads(request.data)["input"][1]["content"])["packet"]
        heard.append(packet["heard"])
        if packet["heard"] == WATCH:
            started.set()
            assert release.wait(8)
            return reply(decision={"choice": "SAY", "text": "Withdrawn draft."})
        return reply(decision={"choice": "SAY", "text": OFFER})

    native, live, binding = pilot_fixture(ledger, monkeypatch, provider)
    with activity_server(monkeypatch, native, live, binding) as (request, settle, _, runtime):
        authorize_fixture(native, runtime.pilot_background, request, CONSENT)
        request(POST, {"target": "relay", "text": "The crew needs a volunteer."})
        for paused in (True, False):
            revision = request(SAFETY)["revision"]
            assert request(SAFETY, {"pause": paused, "revision": revision})["paused"] is paused
        native.idle()
        settle()
        assert heard == []
        request(POST, {"target": "relay", "text": WATCH})
        native.idle()
        assert started.wait(8)
        try:
            for action in ("withdraw", "consent"):
                request(CONSENT, {"target": "relay", "action": action, "revision": 1})
                ready = request(TRANSCRIPT)["pilot_background_settings"]["ready"]
                assert ready == (action == "consent")
        finally:
            release.set()
        native.idle()
        settle()
        assert heard == [WATCH] and not finished(native, "SAY")
        fresh = "Who can take the north rail?"
        request(POST, {"target": "relay", "text": fresh})
        native.idle()
        await_effect(lambda: len(finished(native, "SAY")) == 1)
        settle()
        lines = [entry["body"] for entry in request(TRANSCRIPT)["entries"]]
        assert "Withdrawn draft." not in lines and lines.count(OFFER) == 1
        assert heard == [WATCH, fresh]
