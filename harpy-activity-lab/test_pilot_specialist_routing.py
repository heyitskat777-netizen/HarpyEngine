"""Exercise approved Pilot specialist routes with synthetic signed-in Activity sessions."""

import json
from dataclasses import replace
from uuid import UUID, uuid4

import mission_lab  # noqa: F401
import pytest
from activity_live_sol import CAMPAIGN, ENV, LiveSolPilots
from campaign_registry import CampaignBinding
from m3_policy_scenario import configure_m3_fixture
from test_activity_live_sol import reply
from test_activity_pilot_continuations import authorize_fixture, native_state, pass_human_tags
from test_activity_pilot_worker import await_effect, enrolled, finished
from test_background_pilots import SETUP, activity_server
from test_enforcer_requisitions import approved
from test_ledger import ADMIN, OTHER
from test_ledger import ledger as ledger_fixture

from girlframe.engine import m3_oldgen as oldgen
from girlframe.engine.m2 import ChoiceAnswer
from girlframe.engine.m3_actor_bonds import current_ref
from girlframe.engine.m3_actor_state import ActorRef
from girlframe.engine.m3_enforcer_requisitions import SNOOP
from girlframe.services.m3_enforcer_snoop import preview
from girlframe.services.onboarding import WorkflowError

ledger = ledger_fixture


def setup_provider(native, provider):
    campaign = native.store.campaign_id
    live = LiveSolPilots.from_environment(
        {
            ENV + "CAMPAIGN": campaign,
            ENV + "PILOTS": native.actor.entity,
            ENV + "PROJECT": "proj_synthetic_specialists",
            ENV + "API_KEY": "synthetic-specialists",
            ENV + "BACKGROUND": "1",
        },
        post=provider,
    )
    return live, CampaignBinding(UUID(campaign).hex, "1", "2", "3", "4", CAMPAIGN, "5")


def packet(request):
    return json.loads(json.loads(request.data)["input"][1]["content"])["packet"]


def test_activity_oldgen_advice_targets_the_original_speaker(ledger, tmp_path, monkeypatch):
    native = enrolled(ledger, observe=False, girl="OLDGEN")
    configure_m3_fixture(native.store)
    approved(native.store, native.game, tmp_path, monkeypatch, extra=(oldgen.ADVICE,))
    native.dice.faces = (4, 5)
    opening = "Where can I shelter during the watch?"
    called = []

    def provider(request, _timeout):
        current = packet(request)
        called.append(current)
        if current["stage"] == "cue":
            assert current["heard"] == opening and "ADVISE" in current["choices"]
            return reply(decision={"choice": "ADVISE", "text": "I advise shelter by the relay."})
        if current["stage"] == "tag":
            return reply(decision={"choice": "PASS"})
        assert current["play"] == oldgen.PLAY
        return reply(
            decision={
                "choice": "ANSWER",
                "values": {"text": "The relay is where you hold the line."},
            }
        )

    live, binding = setup_provider(native, provider)
    with activity_server(monkeypatch, native, live, binding) as (request, settle, _, runtime):
        authorize_fixture(
            native, runtime.pilot_background, request, SETUP + "pilot-background-settings"
        )
        post = {"target": "relay", "text": opening}
        first = request(SETUP + "room-post", post, key="advice-cue")
        native.idle()
        await_effect(lambda: len(finished(native, "ADVISE")) == 1)
        (record,) = finished(native, "ADVISE")
        pass_human_tags(native)
        await_effect(lambda: any(x["kind"] == "oldgen_listen" for x in native.game.choices(OTHER)))
        player = runtime.setup.view(OTHER, scene_id="relay")["active_scene"]["options"][oldgen.PLAY]
        (choice,) = player["choices"]
        assert choice["kind"] == "oldgen_listen"
        ai = runtime.setup.activity_scene_actor(int(native.actor.entity))
        with pytest.raises(WorkflowError):
            native.game.respond(
                ai,
                "cannot-answer-for-listener",
                choice["id"],
                choice["revision"],
                ChoiceAnswer(text="Wrong listener."),
            )
        body = {
            "room": "relay",
            "id": choice["id"],
            "revision": choice["revision"],
            "role": "pilot",
            "answer": {"text": "I listen and take shelter."},
        }
        result = request(SETUP + "scene-choice", body, key="advice-listener")
        assert request(SETUP + "scene-choice", body, key="advice-listener") == result
        assert request(SETUP + "room-post", post, key="advice-cue") == first
        settle()
        assert [entry["stage"] for entry in called if entry["stage"] != "tag"] == ["cue", "owned"]
        assert native.dice.calls == 1
        saved = native_state(native.reopened())
        (advice,) = oldgen.records(saved, oldgen.Advice)
        assert advice.id == record["action"]
        assert advice.actor == native.actor and advice.target == current_ref(saved, OTHER.user_id)


def test_snoop_ai_only_selects_questions_on_its_owned_paid_play(ledger, tmp_path, monkeypatch):
    native = enrolled(ledger, observe=False, frame="THE ENFORCER")
    registry = configure_m3_fixture(native.store)
    registry_path = tmp_path / "canonical-denial.json"
    registry_path.write_text(registry.model_dump_json())
    monkeypatch.setenv("GIRLFRAME_RULES_REGISTRY", str(registry_path))
    config = native.store.policy.m3_approval
    native.store.policy = native.store.policy.model_copy(
        update={
            "m3_approval": config.model_copy(update={"subsystems": config.subsystems | {"plays"}})
        }
    )
    ai = replace(OTHER, user_id=int(native.actor.entity), ai_pilot=True)
    assert "independent_review=pending" in preview(native.game, ai, 900)["reason"]
    requisitions = approved(native.store, native.game, tmp_path, monkeypatch)
    assert "paid Requisition" in preview(native.game, ai, 900)["reason"]
    with native.store.transaction() as c:
        state = native_state(native)
        state.sheets[native.actor.entity].permissions = 3
        native.game.event(c, ADMIN.user_id, "snoop-credit", "synthetic.permissions", state)
    available = requisitions.acquisition_view(ai, "ability_unlock")
    requisitions.buy_rule(
        ai,
        "snoop-acquisition",
        ActorRef.model_validate(available["actor"]),
        available["source_sha256"],
        "ability_unlock",
        SNOOP,
        "A synthetic paid Requisition.",
    )
    native.dice.faces = (1, 2)
    called = []

    def provider(request, _timeout):
        current = packet(request)
        called.append(current)
        assert current["play"] == "snoop" and current["stage"] == "owned"
        return reply(decision={"choice": "ANSWER", "values": {"options": ["embarrassing"]}})

    live, binding = setup_provider(native, provider)
    with activity_server(monkeypatch, native, live, binding, bound_roster=True) as (
        request,
        settle,
        _,
        runtime,
    ):
        authorize_fixture(
            native, runtime.pilot_background, request, SETUP + "pilot-background-settings"
        )
        target = current_ref(native_state(native), OTHER.user_id)
        source = {
            "room": "relay",
            "play": "snoop",
            "context": "I inspect the locker that the Pilot left open by the relay.",
            "confirmed": True,
            "heat": 0,
            "target": target.token,
            "character_revision": native.game.sheet(ai)["revision"],
        }
        with pytest.raises(WorkflowError):
            runtime.setup.perform(ai, "forged-snoop", "scene-start", source | {"target": "fake"})
        start = runtime.setup.perform(ai, "reviewed-snoop", "scene-start", source.copy())
        assert runtime.setup.perform(ai, "reviewed-snoop", "scene-start", source.copy()) == start
        pass_human_tags(native)
        pending = next(x for x in native.game.choices(ai) if x["kind"] == "tag_window")
        native.game.respond(
            ai, str(uuid4()), pending["id"], pending["revision"], ChoiceAnswer(options=("pass",))
        )
        for index in range(2):
            await_effect(
                lambda: any(x["kind"] == "snoop_answer" for x in native.game.choices(OTHER))
            )
            choice = next(
                card
                for card in runtime.setup.view(OTHER, scene_id="relay")["scene_beneath_work"]
                if card["action"] == "snoop_decision"
            )
            with pytest.raises(WorkflowError):
                native.game.respond(
                    ai,
                    "forged-property-finding",
                    choice["id"],
                    choice["revision"],
                    ChoiceAnswer(text="Invented property."),
                )
            body = {key: choice[key] for key in ("root", "id", "revision", "action")} | {
                "answer": {"operation": "snoop_answer", "values": {"account": f"Finding {index}."}}
            }
            route, key = SETUP + "scene-beneath-work", f"snoop-answer-{index}"
            result = request(route, body, key=key)
            assert request(route, body, key=key) == result
        settle()
        assert len(called) == 1 and native.dice.calls == 1
        assert native.game.inspect(ai, start["action_id"])["state"] == "complete"
