"""Synthetic Activity-route tests for the native multi-step Pilot workflows."""

import json
from dataclasses import replace
from urllib.error import HTTPError
from uuid import UUID, uuid4

import mission_lab
import pytest
from activity_live_sol import CAMPAIGN, ENV, LiveSolPilots
from campaign_registry import CampaignBinding
from m3_policy_scenario import configure_m3_fixture
from rulebook_text import FLIRT_QUESTION_TEXT
from test_activity_live_sol import reply
from test_activity_pilot_worker import await_effect, enrolled, finished
from test_background_pilots import SETUP, activity_server
from test_ledger import ADMIN, OTHER, PLAYER
from test_ledger import ledger as ledger_fixture
from test_physical_operations import place
from test_world import initial

from girlframe.ai.observation import ObservationPolicy
from girlframe.engine.ai_pilot_intake import ai_pilot_id
from girlframe.engine.m2 import ChoiceAnswer
from girlframe.engine.m3_off_duty import Period
from girlframe.services.m2_state import load_state
from girlframe.services.m3_play_support import periods
from girlframe.services.scene_safety import SceneSafety

ledger = ledger_fixture


def pilot_fixture(ledger, monkeypatch, provider, *, ordinary_rules=False, extras=()):
    native = enrolled(ledger, observe=False, activate_extras=extras)
    monkeypatch.setenv(
        "GIRLFRAME_RULES_REGISTRY", str(mission_lab.ENGINE / "rules" / "registry.json")
    )
    if not ordinary_rules:
        configure_m3_fixture(native.store)
        consent = native.store.policy.m3_approval
        native.store.policy = native.store.policy.model_copy(
            update={
                "m3_approval": consent.model_copy(
                    update={"subsystems": consent.subsystems | {"plays", "playbooks", "world"}}
                ),
                "owner_table_outcomes": "gm_discretion",
            }
        )
    campaign = native.store.campaign_id
    binding = CampaignBinding(UUID(campaign).hex, "1", "2", "3", "4", CAMPAIGN, "5")
    live = LiveSolPilots.from_environment(
        {
            ENV + "CAMPAIGN": campaign,
            ENV + "PILOTS": ",".join(
                [
                    native.actor.entity,
                    *(str(ai_pilot_id(campaign, callsign)) for callsign in extras),
                ]
            ),
            ENV + "PROJECT": "proj_synthetic_activity",
            ENV + "API_KEY": "synthetic-rehearsal",
            ENV + "BACKGROUND": "1",
        },
        post=provider,
    )
    return native, live, binding


def authorize_fixture(native, comms, request, consent_path):
    observer = comms.observer
    lead = replace(ADMIN, activity_review=True)
    observer.configure_activity(lead, "enable-fixture", 0, True)
    observer.configure_scene(
        lead, "prepare-fixture", native.scene, 0, ObservationPolicy(mode="shadow")
    )
    for viewer in (ADMIN, PLAYER):
        observer.set_consent(
            viewer, f"fixture-consent:{viewer.user_id}", native.scene, 1, consent=True
        )
    request(consent_path, {"target": "relay", "action": "consent", "revision": 1})


def native_state(native):
    with native.store.engine.connect() as c:
        return load_state(c, native.store.campaign_id)


def pass_human_tags(native):
    await_effect(lambda: any(row["kind"] == "tag_window" for row in native.game.choices(OTHER)))
    for human in (ADMIN, PLAYER, OTHER):
        for card in native.game.choices(human):
            if card["kind"] == "tag_window":
                native.game.respond(
                    human,
                    str(uuid4()),
                    card["id"],
                    card["revision"],
                    ChoiceAnswer(options=("pass",)),
                )


def test_background_pilot_answers_only_the_original_flirt_followthrough(
    ledger, monkeypatch, tmp_path
):
    seen = []

    def provider(request, _timeout):
        envelope = json.loads(request.data)
        packet = json.loads(envelope["input"][1]["content"])["packet"]
        seen.append(packet)
        if packet["play"] == "flirt":
            assert packet["heard"] == FLIRT_QUESTION_TEXT["name"]
            assert {field["key"] for field in packet["fields"]} == {"text", "options"}
            return reply(decision={"choice": "ANSWER", "values": {"text": "Join me on the watch"}})
        assert packet["play"] == "flirt_followthrough"
        assert "Join me on the watch" in packet["heard"] and "I take the watch" in packet["heard"]
        return reply(
            decision={
                "choice": "ANSWER",
                "values": {"flag": ["yes"], "text": "We took the watch together."},
            }
        )

    native, live, binding = pilot_fixture(ledger, monkeypatch, provider)
    native.dice.faces = (4, 5)
    with activity_server(monkeypatch, native, live, binding, signed_runtime=tmp_path) as (
        request,
        settle,
        _,
        runtime,
    ):
        authorize_fixture(
            native, runtime.pilot_background, request, SETUP + "pilot-background-settings"
        )
        ai = runtime.setup.activity_scene_actor(int(native.actor.entity))

        def submit(viewer, kind, answer):
            card = next(row for row in native.game.choices(viewer) if row["kind"] == kind)
            native.game.respond(viewer, str(uuid4()), card["id"], card["revision"], answer)

        base = {
            "room": "relay",
            "character_revision": native.game.sheet(OTHER)["revision"],
            "confirmed": True,
        }
        flirt = request(
            SETUP + "scene-start",
            base | {"play": "flirt", "target": native.actor.entity, "context": "Ask about watch."},
        )["action_id"]
        pass_human_tags(native)
        submit(ai, "tag_window", ChoiceAnswer(options=("pass",)))
        submit(OTHER, "actor_flirt", ChoiceAnswer(options=("name",)))
        await_effect(
            lambda: not runtime.setup.view(OTHER, scene_id="relay")["active_scene"]["locked"]
        )
        (obligation,) = [
            item for item in native.game.own_obligations(OTHER) if item["action"] == flirt
        ]
        body = base | {
            "play": "flirt_followthrough",
            "target": obligation["id"],
            "context": "I take the watch.",
            "character_revision": native.game.sheet(OTHER)["revision"],
        }
        request_path = SETUP + "scene-start"
        result = request(request_path, body, key="original-followthrough")
        action = result["action_id"]
        await_effect(lambda: native.game.inspect(OTHER, action)["state"] == "complete")
        assert native.game.inspect(OTHER, action)["result"]["confirmed"] is True
        assert request(request_path, body, key="original-followthrough") == result
        settle()
        assert [packet["play"] for packet in seen] == ["flirt", "flirt_followthrough"]
        assert native.dice.calls == 1


@pytest.mark.parametrize("play", ("assault", "core"))
def test_battlefield_cue_waits_for_review_and_then_runs_one_saved_play(ledger, monkeypatch, play):
    seen = []

    def provider(request, timeout):
        packet = json.loads(json.loads(request.data)["input"][1]["content"])["packet"]
        seen.append(packet)
        if packet["stage"] == "cue":
            if packet["heard"] == "The drill is complete. You can end your turn.":
                assert "END_TURN" in packet["choices"]
                return reply(decision={"choice": "END_TURN"})
            assert packet["heard"] == "There is room to strike at the edge of the drill."
            label = "All-Out Assault" if play == "assault" else "Go for the Core"
            slot = next(
                option.split(". ", 1)[0] for option in packet["declarations"] if label in option
            )
            return reply(
                decision={
                    "choice": "ATTACK",
                    "text": "I seize the opening at the edge.",
                    "values": {"declaration": [slot]},
                }
            )
        pytest.fail("The AI Pilot cannot file the GM-owned table outcome.")

    native, live, binding = pilot_fixture(ledger, monkeypatch, provider)
    native.dice.faces = (4, 5) if play == "assault" else (1, 1)
    with native.store.transaction() as c:
        state = load_state(c, native.store.campaign_id)
        state.world = initial()
        state = place(place(state, int(native.actor.entity)), OTHER.user_id)
        native.game.event(c, ADMIN.user_id, "synthetic-tactical-map", "synthetic.state", state)

    battle = "/api/battlefield"
    with activity_server(monkeypatch, native, live, binding, battlefield=True) as (
        request,
        settle,
        _,
        runtime,
    ):
        authorize_fixture(native, runtime.pilot_comms, request, battle + "/pilot-settings")
        arena = runtime.battlefield
        if play == "core":
            from girlframe.engine.m3_actor_bonds import current_ref

            state = native_state(native)
            arena.combat.expose(
                OTHER,
                "actual-test-exposure",
                state.revision,
                current_ref(state, OTHER.user_id),
                "I expose the occupied Core for this drill.",
                willing=True,
            )
        arena.perform(
            ADMIN, "native-start-turns", "start-turns", {"revision": native_state(native).revision}
        )
        for human in (PLAYER, OTHER):
            view = arena.view(human)
            if view["encounter"]["yours"]:
                arena.perform(human, str(uuid4()), "end-turn", {"revision": view["revision"]})
        view = request(battle)
        assert view["encounter"]["active_id"] == native.actor.token
        assert view["pilot_comms"]["can_cue"]
        cue = {
            "turn": view["encounter"]["turn"],
            "revision": view["pilot_comms"]["scene_revision"],
            "text": "There is room to strike at the edge of the drill.",
        }
        report = request(battle + "/pilot-cue", cue, key="before-stop")
        native.idle(119)
        settle()
        assert not seen
        safety = SceneSafety(native.store)
        safety.change(OTHER, "tactical-stop", 900, native.scene, pause=True)
        native.idle()
        settle()
        safety.change(OTHER, "tactical-rejoin", 900, native.scene, pause=False)
        native.idle()
        settle()
        assert not seen
        assert request(battle + "/pilot-cue", cue, key="before-stop") == report

        view = request(battle)
        cue["revision"] = view["pilot_comms"]["scene_revision"]
        report = request(battle + "/pilot-cue", cue, key="tactical-current-cue")
        native.idle()
        await_effect(lambda: len(finished(native, "ATTACK")) == 1)
        assert native.dice.calls == 0
        review = arena.attack_reviews(ADMIN, {"id": native.scene}, arena.view(ADMIN))[0]
        review_data = {
            "id": review["id"],
            "revision": native_state(native).revision,
            "opening": True,
            "reach": True,
            "evidence": "The native judge confirms the opening.",
        }
        if play == "core":
            review_data["capability"] = True
        with pytest.raises(HTTPError) as error:
            request(battle + "/" + play + "-review", review_data)
        assert error.value.code == 409
        arena.perform(ADMIN, "native-judge-approval", play + "-review", review_data)
        pass_human_tags(native)
        owner, kind = (ADMIN, "battle_gm_table") if play == "assault" else (OTHER, "battle_counter")
        await_effect(lambda: any(row["kind"] == kind for row in native.game.choices(owner)))
        choice = next(row for row in native.game.choices(owner) if row["kind"] == kind)
        damaged_before = sum(
            asset.damaged for asset in native_state(native).sheets[str(OTHER.user_id)].assets
        )
        answer = {
            "role": "handler" if play == "assault" else "pilot",
            "id": choice["id"],
            "revision": choice["revision"],
            "answer": {"flag": False, "text": "The actual owner declines the offered outcome."},
        }
        if play == "assault":
            with pytest.raises(HTTPError) as error:
                request(battle + "/choice", answer)
            assert error.value.code == 409
            arena.perform(ADMIN, "native-gm-vote", "choice", answer)
        else:
            request(battle + "/choice", answer)
        attacker = runtime.setup.activity_scene_actor(int(native.actor.entity))
        await_effect(
            lambda: native.game.inspect(attacker, choice["action_id"])["state"] == "complete"
        )
        assert request(battle + "/pilot-cue", cue, key="tactical-current-cue") == report
        settle()
        assert len(seen) == 1 and native.dice.calls == 1
        assert sum(
            asset.damaged for asset in native_state(native).sheets[str(OTHER.user_id)].assets
        ) == damaged_before + int(play == "assault")

        if play == "assault":
            await_effect(lambda: not request(battle)["busy"])
            view = request(battle)
            close = {
                "turn": view["encounter"]["turn"],
                "revision": view["pilot_comms"]["scene_revision"],
                "text": "The drill is complete. You can end your turn.",
            }
            receipt = request(battle + "/pilot-cue", close, key="end-one-turn")
            native.idle()
            await_effect(lambda: len(finished(native, "END_TURN")) == 1)
            assert request(battle)["encounter"]["active_id"] != native.actor.token
            assert request(battle + "/pilot-cue", close, key="end-one-turn") == receipt
            assert native.dice.calls == 1


def test_off_duty_native_scene_and_recovery_only_once(ledger, monkeypatch):
    seen = []

    def provider(request, timeout):
        packet = json.loads(json.loads(request.data)["input"][1]["content"])["packet"]
        seen.append(packet)
        if packet["stage"] == "cue":
            assert "OFF_DUTY" in packet["choices"]
            return reply(decision={"choice": "OFF_DUTY", "text": "I spend time at base."})
        play = packet["play"]
        if play == "review_janus":
            return reply(
                decision={
                    "choice": "ANSWER",
                    "values": {
                        "decision": ["1"],
                        "account": "I made no offering during this period.",
                    },
                }
            )
        if play == "choose_scene":
            label = packet["fields"][0]["label"]
            assert "Decline the optional scene" in label
            slot = packet["fields"][0]["options"][-1]
            return reply(decision={"choice": "ANSWER", "values": {"scene": [slot]}})
        assert play == "recover"
        return reply(decision={"choice": "ANSWER", "values": {"recover": ["1"]}})

    native, live, binding = pilot_fixture(ledger, monkeypatch, provider)
    native.dice.faces = (3, 4)
    state = native_state(native)
    actor_id = int(native.actor.entity)
    period = Period(
        id=str(uuid4()),
        handler=state.handler,
        pilots=state.order,
        phase="active",
        character_ids={str(uid): state.sheets[str(uid)].character_id for uid in state.order},
    )
    with native.store.transaction() as c:
        event = native.game.event(
            c, ADMIN.user_id, "synthetic-period-prepared", "synthetic.state", state
        )
        periods(native.game)._save(c, period, event)

    with activity_server(monkeypatch, native, live, binding) as (request, settle, _, runtime):
        authorize_fixture(
            native, runtime.pilot_background, request, SETUP + "pilot-background-settings"
        )
        body = {"target": "relay", "text": "There is some time free at base."}
        sent = request(SETUP + "room-post", body, key="native-off-duty")
        native.idle()
        await_effect(lambda: len(finished(native, "OFF_DUTY")) == 1)
        pass_human_tags(native)

        def did_recover():
            with native.store.engine.connect() as c:
                progress = periods(native.game)._get(c, period.id).progress[str(actor_id)]
                return progress.recovered and progress.scene_declined

        await_effect(did_recover)
        assert request(SETUP + "room-post", body, key="native-off-duty") == sent
        settle()
        assert [packet.get("play") for packet in seen] == [
            None,
            "review_janus",
            "choose_scene",
            "recover",
        ]
        assert native.dice.calls == 1
