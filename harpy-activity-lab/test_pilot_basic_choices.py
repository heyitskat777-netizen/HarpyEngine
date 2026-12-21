"""Synthetic Discord sign-in, typed Pilot choices, original native receipts and replay."""

import json
from threading import Event
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest
import sqlalchemy as sa
from activity_pilot_forms import flirt_prompt, owned_form, project, response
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
from test_ordinary_scene_acceptance import CONSENT, POST, SAFETY, answer_twice

from girlframe.engine.m2 import ChoiceAnswer
from girlframe.services.activity_pilot_queue import T
from girlframe.services.onboarding import WorkflowError

# These are fictional prompts. A live chooser may decline each of them.
ROOM = {
    "BENEATH": (
        "I tore down your evacuation roster in front of the Cadre. I claim command "
        "of the convoy and order you to stand down. The drivers are watching us."
    ),
    "DIVE": (
        "Your Frame is reaching for you through the open Void link. The old scar on her "
        "port side mirrors your own. Beneath my hand the cockpit wall is beating in time with you."
    ),
    "ENGAGE": "The hostile Frame is in the open between our ambulance and the service gate.",
}
DECLARATION = {
    "BENEATH": "I challenge your claim to command in front of the waiting drivers.",
    "DIVE": "I sink into the open Void link and press my scar against hers.",
    "ENGAGE": "I engage the hostile Frame to clear our ambulance a path.",
}


def original(native, action):
    with native.store.engine.connect() as c:
        return native.game.action(c, action)


def attempts(native):
    with native.store.engine.connect() as c:
        return c.scalar(
            sa.select(sa.func.count())
            .select_from(T)
            .where(
                T.c.campaign_id == native.store.campaign_id,
                T.c.scene_id == native.scene,
                sa.func.json_extract(T.c.body_json, "$.record_type")
                == "activity_pilot_choice_attempt",
            )
        )


def packet(request):
    data = json.loads(request.data)
    assert data["store"] is False
    return json.loads(data["input"][1]["content"])["packet"]


@pytest.mark.parametrize(
    ("play", "faces"),
    [("BENEATH", (4, 4)), ("DIVE", (4, 4)), ("ENGAGE", (4, 4)), ("ENGAGE", (2, 3))],
)
def test_signed_pilot_effect_and_cold_receipt(ledger, monkeypatch, tmp_path, play, faces):
    calls = []

    def provider(request, _timeout):
        p = packet(request)
        calls.append(p)
        if p["stage"] == "cue":
            assert p["heard"] == ROOM[play] and play in p["choices"]
            if play != "ENGAGE":
                assert "ENGAGE" not in p["choices"]
            return reply(decision={"choice": play, "text": DECLARATION[play]})
        assert p["stage"] == "owned"
        fields = {field["key"]: field for field in p["fields"]}
        if play in ("BENEATH", "DIVE"):
            assert p["heard"] == ROOM[play]
        if play == "BENEATH":
            assert "status = Lower her Status" in fields["options"]["label"]
            values = {
                "options": ["tag", "status"],
                "fields.tag": "Broke formation",
                "text": "I show the torn roster and call the drivers back into line.",
            }
        elif play == "DIVE":
            if "fields.asset" in fields:
                values = {
                    "fields.asset": ["asset_1"],
                    "text": "Matching scars trace every pulse in the link.",
                }
            else:
                assert "void_and_unmark_all =" in fields["options"]["label"]
                values = {
                    "options": ["void_and_unmark_all"],
                    "text": "My heartbeat catches hers through the cockpit wall.",
                }
        elif faces == (2, 3):
            values = {
                "options": ["protect"],
                "fields.protect": ["asset_1"],
                "denied": ["asset_1"],
            }
        else:
            assert set(fields) == {"options", "first_asset", "second_asset"}
            values = {
                "options": ["protect", "pin"],
                "first_asset": ["asset_2"],
                "second_asset": ["asset_1"],
            }
        return reply(decision={"choice": "ANSWER", "values": values})

    native, live, binding = pilot_fixture(
        ledger, monkeypatch, provider, ordinary_rules=play == "ENGAGE"
    )
    policy = ledger.policy
    if play != "ENGAGE":
        ledger.policy = policy.model_copy(
            update={
                "m3_approval": policy.m3_approval.model_copy(
                    update={"subsystems": policy.m3_approval.subsystems | {"strain"}}
                ),
                "owner_m3_rulings": policy.owner_m3_rulings.model_copy(
                    update={"beneath_private_choices": "affected_owner"}
                ),
            }
        )
    native.dice.faces = faces
    role = "invited" if play == "BENEATH" else "other"
    body = {"target": "relay", "text": ROOM[play]}
    before = native_state(native)
    actor = native.actor.entity
    with activity_server(
        monkeypatch, native, live, binding, bound_roster=True, signed_runtime=tmp_path
    ) as (request, settle, _, runtime):
        if play == "ENGAGE":
            authorize_fixture(native, runtime.pilot_comms, request, SETUP + "pilot-comms-settings")
            body.update(pilot_comms=True, scene_revision=request(TRANSCRIPT)["pilot_comms"])
        else:
            authorize_fixture(native, runtime.pilot_background, request, CONSENT)
        sent = request(POST, body, key="shared-trigger", role=role)
        native.idle()
        await_effect(lambda: bool(finished(native, play)))
        (record,) = finished(native, play)
        action = record["action"]
        pass_human_tags(native)
        await_effect(lambda: original(native, action)["state"] == "complete")
        saved = original(native, action)
        assert request(POST, body, key="shared-trigger", role=role) == sent
        settle()
        assert saved == original(native, action)
    cold = native.reopened()
    try:
        assert saved == original(cold, action)
        assert len(finished(cold, play)) == cold.dice.calls == 1
        assert [p["stage"] for p in calls] == ["cue", "owned"] + ["owned"] * (play == "DIVE")
        after = native_state(cold)
        result = saved["data"]["result"]
        assert result["tier"] == ("low" if faces == (2, 3) else "mid")
        if play == "BENEATH":
            target = str(PLAYER.user_id)
            assert after.order.index(PLAYER.user_id) == before.order.index(PLAYER.user_id) + 1
            assert sum(x.label == "Broke formation" for x in after.sheets[target].tags) == 1
        elif play == "DIVE":
            assert result["dive_steps"] == [
                {"option": "void_and_unmark_all", "choice_owner": int(actor)}
            ]
            assert sum(x.void for x in after.sheets[actor].assets) == 1 + sum(
                x.void for x in before.sheets[actor].assets
            )
        else:
            assets = [x.id for x in before.sheets[actor].assets if not x.damaged]
            if faces == (2, 3):
                assert result["maneuvers"] == {"protect": assets[0]}
                assert result["damaged"] == [assets[0]]
            else:
                assert result["maneuvers"] == {"protect": assets[1], "pin": assets[0]}
                assert result["damaged"] == []
            assert [x.id for x in after.sheets[actor].assets if x.damaged] == result["damaged"]
    finally:
        cold.store.engine.dispose()


def active_choice(runtime, viewer, kind):
    room = runtime.setup.view(viewer, scene_id="relay")["active_scene"]
    return next(c for c in room["options"]["flirt"]["choices"] if c["kind"] == kind)


def test_original_pilot_receives_exact_private_return_question(ledger, monkeypatch, tmp_path):
    calls = []
    name = "Call me Shelf."
    private = "I want the old letter to stay private."

    def provider(request, _timeout):
        p = packet(request)
        calls.append(p)
        if p["stage"] == "cue":
            return reply(decision={"choice": "FLIRT", "text": "I flirt over the chart table."})
        if p["fields"][0]["key"] == "options":
            return reply(decision={"choice": "ANSWER", "values": {"options": ["hide"]}})
        assert p["heard"] == FLIRT_QUESTION_TEXT["name"]
        assert private not in str(p) and "intimacy" not in str(p)
        assert [field["key"] for field in p["fields"]] == ["text"]
        return reply(decision={"choice": "ANSWER", "values": {"text": name}})

    native, live, binding = pilot_fixture(ledger, monkeypatch, provider)
    native.dice.faces = (4, 4)
    with activity_server(monkeypatch, native, live, binding, signed_runtime=tmp_path) as (
        request,
        settle,
        _,
        runtime,
    ):
        authorize_fixture(native, runtime.pilot_background, request, CONSENT)
        request(POST, {"target": "relay", "text": "I flirt with you over the old charts."})
        native.idle()
        await_effect(lambda: bool(finished(native, "FLIRT")))
        action = finished(native, "FLIRT")[0]["action"]
        pass_human_tags(native)
        await_effect(lambda: any(c["kind"] == "target_flirt" for c in native.game.choices(OTHER)))
        card = active_choice(runtime, OTHER, "target_flirt")
        assert card["prompt"] == FLIRT_QUESTION_TEXT["hide"]
        with pytest.raises(HTTPError) as denied:
            request(
                SETUP + "scene-choice",
                {
                    "room": "relay",
                    "id": card["id"],
                    "revision": card["revision"],
                    "role": card["role"],
                    "answer": {"text": "Intruder"},
                },
                role="invited",
            )
        assert denied.value.code in (400, 403, 409)
        answer_twice(request, card, "private-return", text=private, options=["name"])
        await_effect(lambda: original(native, action)["state"] == "complete")
        native.idle()
        settle()
        third = str(native.game.inspect(PLAYER, action)) + str(request(TRANSCRIPT, role="invited"))
        assert all(text not in third for text in (name, private, FLIRT_QUESTION_TEXT["name"]))
        assert "return_question" not in third
    cold = native.reopened()
    try:
        result = original(cold, action)["data"]["result"]
        assert result["question"] == "hide" and result["return_question"] == "name"
        assert result["target_answer"] == private and result["actor_answer"] == name
        obligations = [o for o in native_state(cold).obligations if o.action == action]
        assert len(obligations) == 2
        assert {o.details["wanted"] for o in obligations} == {private, name}
        assert [p["stage"] for p in calls] == ["cue", "owned", "owned"]
        assert cold.dice.calls == 1
        assert attempts(cold) == 2
    finally:
        cold.store.engine.dispose()


def test_mid_engage_validates_complete_pairs_before_submission():
    decision = {
        "kind": "actor_engage",
        "result": {"tier": "mid"},
        "own": {
            "identities": [],
            "assets": [
                {"id": "first", "name": "Visor", "damaged": False},
                {"id": "unavailable", "name": "Radio", "damaged": True},
                {"id": "last", "name": "Rope", "damaged": False},
            ],
        },
    }
    game = SimpleNamespace(decision=lambda viewer, key: decision)
    form = owned_form(game, OTHER, {"kind": "actor_engage", "id": "current"}, "engage")
    assert all(
        field[2] == field[3] == 1 and field[-1] == ("asset_1", "asset_2")
        for field in project(form)[1:]
    )
    valid = {"options": ("pin", "cover"), "first_asset": ("asset_2",), "second_asset": ("asset_1",)}
    assert response(form, valid) == ChoiceAnswer(
        options=("pin", "cover"), fields={"pin": "last", "cover": "first"}
    )
    assert response(form, valid | {"second_asset": ("asset_2",)}).fields == {
        "pin": "last",
        "cover": "last",
    }
    for invalid in (
        {"options": ("pin", "cover")},
        valid | {"options": ("pin", "pin")},
        valid | {"first_asset": ()},
        valid | {"second_asset": ("unavailable",)},
        valid | {"first_asset": ("asset_3",)},
        valid | {"denied": ("asset_2",)},
        valid | {"fields.advance": ("asset_1",)},
    ):
        with pytest.raises(WorkflowError):
            response(form, invalid)
    decision["own"]["assets"] = decision["own"]["assets"][1:2]
    assert not owned_form(game, OTHER, {"kind": "actor_engage", "id": "current"}, "engage")


@pytest.mark.parametrize("mode", ["low", "wait", "withdraw", "pause", "intimacy"])
def test_only_original_target_and_once_after_reopen(ledger, monkeypatch, tmp_path, mode):
    calls, entered, release = [], Event(), Event()

    def provider(request, _timeout):
        p = packet(request)
        calls.append(p)
        entered.set()
        if mode in ("withdraw", "pause"):
            assert release.wait(12)
        if mode == "wait":
            return reply(decision={"choice": "WAIT"})
        return reply(
            decision={
                "choice": "ANSWER",
                "values": {"text": "I need room to work.", "options": ["be"]},
            }
        )

    native, live, binding = pilot_fixture(ledger, monkeypatch, provider, extras=("COBALT",))
    native.dice.faces = (2, 3) if mode == "low" else (4, 4)
    role = int(native.actor.entity)
    with activity_server(monkeypatch, native, live, binding, signed_runtime=tmp_path) as (
        request,
        settle,
        _,
        runtime,
    ):
        authorize_fixture(native, runtime.pilot_background, request, CONSENT)
        ai = runtime.setup.activity_scene_actor(role)
        body = {
            "room": "relay",
            "play": "flirt",
            "character_revision": native.game.sheet(OTHER)["revision"],
            "target": native.actor.entity,
            "context": "Private declaration beside the clock.",
            "confirmed": True,
        }
        start = request(SETUP + "scene-start", body, key="original-question")
        action = start["action_id"]
        pass_human_tags(native)
        assert len(live.pilots) == 2
        for pilot in live.pilots:
            viewer = runtime.setup.activity_scene_actor(pilot)
            card = next(c for c in native.game.choices(viewer) if c["kind"] == "tag_window")
            native.game.respond(
                viewer,
                "pass-" + str(pilot),
                card["id"],
                card["revision"],
                ChoiceAnswer(options=("pass",)),
            )
        if mode != "low":
            card = active_choice(runtime, OTHER, "actor_flirt")
            answer_twice(
                request,
                card,
                "ask-original",
                options=["intimacy" if mode == "intimacy" else "name"],
            )
        if mode != "intimacy":
            assert entered.wait(8)
            try:
                if mode == "withdraw":
                    request(CONSENT, {"target": "relay", "action": "withdraw", "revision": 1})
                if mode == "pause":
                    request(SAFETY, {"pause": True, "revision": request(SAFETY)["revision"]})
            finally:
                release.set()
            settle()
            if mode == "withdraw":
                request(CONSENT, {"target": "relay", "action": "consent", "revision": 1})
            if mode == "pause":
                request(SAFETY, {"pause": False, "revision": request(SAFETY)["revision"]})
        settle()
        if mode == "low":
            card = active_choice(runtime, OTHER, "actor_flirt_answer")
            assert card["prompt"] == FLIRT_QUESTION_TEXT["be"]
            assert "I need room to work." not in str(request(TRANSCRIPT, role="invited"))
            answer_twice(request, card, "answer-return", text="Be the one who keeps the watch.")
        else:
            (pending,) = [c for c in native.game.choices(ai) if c["kind"] == "target_flirt"]
            assert pending["action_id"] == action
        assert request(SETUP + "scene-start", body, key="original-question") == start
        saved = original(native, action)

    cold = native.reopened()
    try:
        with activity_server(monkeypatch, cold, live, binding) as (_, settle, _, runtime):
            cold.idle()
            settle()
            assert len(live(runtime)) == 2
            assert original(cold, action) == saved and cold.dice.calls == 1
            result = saved["data"]["result"]
            if mode == "low":
                assert saved["state"] == "complete"
                assert result["target_answer"] == "I need room to work."
                assert result["actor_answer"] == "Be the one who keeps the watch."
                assert not any(o.action == action for o in native_state(cold).obligations)
            else:
                assert "target_answer" not in result and saved["state"] != "complete"
            assert attempts(cold) == len(calls) == int(mode != "intimacy")
            if calls:
                (p,) = calls
                assert p["heard"] == FLIRT_QUESTION_TEXT["rejection" if mode == "low" else "name"]
                assert "Private declaration" not in str(p) and "intimacy" not in str(p)
                assert [field["key"] for field in p["fields"]] == ["text", "options"]
    finally:
        cold.store.engine.dispose()


def test_prompt_requires_the_same_ordinary_pair_and_original_card():
    actor = SimpleNamespace(entity="42", incarnation="current")
    participants = [42, 3, 4]
    data = {
        "play": "flirt",
        "character_ids": {"3": "other", "42": "current", "4": "bystander"},
        "prepared": {"target": 42},
        "result": {"tier": "mid", "question": "hide"},
    }
    root = {"parent_id": None, "actor_id": "3", "data": data}
    assert flirt_prompt(root, "target_flirt", actor, participants) == FLIRT_QUESTION_TEXT["hide"]
    assert not flirt_prompt(root, "target_flirt", actor, [42, 4])
    assert not flirt_prompt(root | {"parent_id": "earlier"}, "target_flirt", actor, participants)
    for change in (
        {"prepared": {"target": 4}},
        {"prepared": {"target": 42, "kicked_puppy_basis": "variant"}},
        {"npc_flirt": {"actor": "variant"}},
        {"clone_flirt": {"actor": "variant"}},
        {"harpy_flirt": {"actor": "variant"}},
        {"character_ids": {"42": "archived", "3": "other"}},
        {"character_ids": {"42": "current"}},
        {"result": {"tier": "mid", "question": "unknown"}},
        {"result": {"tier": "mid", "question": "kicked_care"}},
        {"result": {"tier": "mid", "question": "hide", "question_text": "Unverified override"}},
        {"result": {"tier": "low", "question": "name"}},
    ):
        assert not flirt_prompt(root | {"data": data | change}, "target_flirt", actor, participants)
    for original_question, returned in (
        ("intimacy", "name"),
        ("hide", "intimacy"),
        ("hide", "other"),
    ):
        result = {"tier": "mid", "question": original_question, "return_question": returned}
        action = root | {
            "actor_id": "42",
            "data": data | {"prepared": {"target": 3}, "result": result},
        }
        assert not flirt_prompt(action, "actor_flirt_answer", actor, participants)
