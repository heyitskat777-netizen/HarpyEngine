"""Run real Activity planning and signed room requests with synthetic responses."""

import json

import pytest
from test_activity_handler_launcher import (
    ANSWER,
    calls,
    launch,
    registered_config,
)
from test_activity_handler_launcher import verified_release as verified_release
from test_activity_shadow_readiness import submission
from test_campaign_role_access import request
from test_facilitator_handler_sheet import SETUP
from test_handler_pilot_view import login
from test_knowledge_contract_revision import commit
from test_ledger import ADMIN, PLAYER
from test_m5_director_planning import NPC, PLOVER, planning_source
from test_m5_director_planning import fixture as fixture
from test_m5_director_planning import ledger as ledger
from test_m5_director_planning import planning_scene as planning_scene
from test_m5_director_planning import rehearsal as rehearsal
from test_managed_handler_scene import prepare
from test_ordinary_handler_reply import set_clock, wait_for
from test_peak_direction_memory import hook

from girlframe.ai.director import KnowledgeRelation
from girlframe.ai.knowledge import Acquisition
from girlframe.ai.model_adapters import ModelDirectorPlanning
from girlframe.ai.model_transport import ModelInvalidResponse
from girlframe.ai.scene_recall import earlier_replies
from girlframe.services.director_knowledge import DirectorKnowledgeService


def test_private_closeout_preserves_the_dispute_and_forgets_retired_sources(planning_scene):
    app, origin, scene, _, _, _, probe, lark = planning_scene
    context = app.session.context
    knowledge = DirectorKnowledgeService(context)

    def learn(key, words, *links):
        _, line = submission(app, scene, PLAYER, key, words)
        observation = Acquisition(
            basis="testimony", quote=words, recipients=(lark, NPC), relations=links
        )
        return commit(knowledge, scene, line["source_id"], key, (observation,))["references"][0]

    report = learn("bench", "The radio has a broken fuse.")
    dispute = learn(
        "alternative",
        "It might be unplugged.",
        KnowledgeRelation(kind="competes_with", reference_id=report),
    )
    correction = learn(
        "revision", "I misread the dial.", KnowledgeRelation(kind="corrects", reference_id=report)
    )
    unused = learn("other", "The orchards need pruning.")
    packets = []

    class Local:
        def generate(self, rules, packet, contract, **kw):
            packets.append(packet)
            return contract(reasoning="Leave them time to check the equipment.")

    model = ModelDirectorPlanning(Local())
    app.planning.provider = model
    source = planning_source(app, origin, scene)
    first = app.write(ADMIN, "quiet-one", scene, "plan-generate", source)
    (packet,) = packets
    assert [r["id"] for r in packet["references"]] == [probe.evidence, report, dispute, correction]
    assert packet["references"][-1]["relations"] == [{"kind": "corrects", "reference_id": report}]
    assert all(r["classification"] == "reported_claim" for r in packet["references"])
    known = {r["actor"]["entity"]: r["known_refs"] for r in packet["actors"]}
    assert report in known[NPC.entity] and report not in known[PLOVER.entity]
    assert unused not in json.dumps(packet) and "orchards" not in json.dumps(packet)
    assert first["effects_applied"] is False
    assert unused in context.build(ADMIN, scene).model_dump_json()

    # Exercise the model boundary with the same snapshot and synthetic reviewed source cards.
    with context.store.engine.connect() as c:
        actual = next(s for s in app.planning._candidates(c, scene) if s.source == source["source"])
        snapshot = app.planning._snapshot(c, scene, actual)
    relevant = hook("npc-1", ("Tern", "Orr"))
    relevant = relevant.model_copy(
        update={"hook": relevant.hook.model_copy(update={"trigger": "When the radio goes quiet."})}
    )
    other = hook("story-2", ("Zinc",))
    expanded = snapshot.model_copy(update={"character_hooks": (other, relevant)})
    model.propose(expanded)
    assert [h["hook"]["source"] for h in packets[-1]["character_hooks"]] == ["npc-1"]

    class WrongCitation(Local):
        def generate(self, rules, packet, contract, **kw):
            decision = probe.propose(snapshot)
            move = decision.moves[0]
            return decision.model_copy(
                update={"moves": (move.model_copy(update={"evidence": (probe.evidence, unused)}),)}
            )

    with pytest.raises(ModelInvalidResponse):
        ModelDirectorPlanning(WrongCitation()).propose(expanded)
    context.archive(
        ADMIN,
        "retire-fuse",
        scene,
        context.archive_review(ADMIN, scene)["revision"],
        (report, dispute, correction),
        "Retire these accounts together.",
    )
    assert app.read(ADMIN, scene, "plan-review", first["id"])["status"] == "stale"
    second = app.write(ADMIN, "quiet-two", scene, "plan-generate", source)
    assert second["id"] != first["id"]
    assert [r["id"] for r in packets[-1]["references"]] == [probe.evidence]
    assert "broken fuse" not in json.dumps(packets[-1])


def test_installed_handler_respects_a_listener_withdrawing_memory(
    tmp_path, monkeypatch, verified_release
):
    runtime, query, room, _, _, now = prepare(tmp_path)
    config = registered_config(runtime, query, monkeypatch)
    with launch(verified_release, runtime, config) as host:
        lead, pilot = (login(host, code) for code in ("handler", "invited"))
        transcript = "/api/rooms/" + room + "/transcript" + query
        policy = request(host, SETUP + query, lead)["campaign_replies"]
        request(
            host,
            SETUP + "/campaign-replies" + query,
            lead,
            {"enabled": True, "revision": policy["revision"]},
        )

        def remember(user, enabled):
            state = request(host, transcript, user)["campaign_replies"]
            request(
                host,
                SETUP + "/handler-scene-preference" + query,
                user,
                {
                    "target": room,
                    "memory": enabled,
                    "revision": state["handler_memory_revision"],
                },
            )

        def ask(number, text):
            request(host, SETUP + "/room-post" + query, pilot, {"target": room, "text": text})
            set_clock(runtime, now + 120 * number)
            wait_for(
                lambda: request(host, transcript, pilot),
                lambda data: sum(e["body"] == ANSWER for e in data["entries"]) == number,
            )
            return calls(runtime)[-1]

        remember(lead, True)
        remember(pilot, True)
        assert "earlier_replies" not in ask(1, "Handler, can you check the hatch?")
        recalled = ask(2, "Handler, did you mention the hatch?")
        assert recalled["earlier_replies"] == [ANSWER]
        assert "memory_scope" not in recalled and "promise_keys" not in recalled
        remember(lead, False)
        assert "earlier_replies" not in ask(3, "Handler, which hatch?")
        assert len(calls(runtime)) == 3


def test_older_replies_are_whole_words_bounded_and_chronological():
    replies = ["Orr took the spare.", "The corridor is empty.", "Old spare.", "Orr left."]
    assert earlier_replies("ORR?", replies, latest="Go on.") == (
        "Orr took the spare.",
        "Orr left.",
        "Go on.",
    )
    assert not earlier_replies("Orr?", ["corridor", "Orr " + "雪" * 200])


def test_immediate_company_is_not_a_future_debt(tmp_path):
    import sqlite3
    from contextlib import closing
    from types import SimpleNamespace

    from handler_scene_turns import HandlerSceneTurns
    from ordinary_handler_reply import HandlerChoice

    db_path = tmp_path / "shared-room.sqlite"
    service = HandlerSceneTurns.__new__(HandlerSceneTurns)
    current = SimpleNamespace(
        automatic=True, promises=(), memory_scope="same-cast", source_listener="Opal"
    )
    with closing(sqlite3.connect(db_path)) as db:
        db.execute("CREATE TABLE handler_promises(reply, scope, status, revision, asked)")
        db.execute("CREATE TABLE handler_auto_terms(reply, start, length, word_start, word_length)")
        for i, line in enumerate(
            (
                "I'll sit with you a minute.",
                "I’ll stay here with you for a moment.",
                "I'll sit with you at the next break.",
            )
        ):
            service._capture_commitment(db, current, HandlerChoice("SAY", line, line), i)
        db.commit()
    with closing(sqlite3.connect(db_path)) as db:
        assert db.execute("SELECT reply, status FROM handler_promises").fetchall() == [(2, "open")]
        assert db.execute("SELECT reply FROM handler_auto_terms").fetchall() == [(2,)]


def test_room_choosers_fit_heard_history_without_private_keys_or_mechanical_changes():
    from activity_handler_launcher import _choose
    from activity_live_sol import choose
    from activity_pilot_worker import Menu
    from ordinary_handler_reply import SceneReplyPrompt
    from test_decision_context import REPORT, TERN, history

    from girlframe.ai.scene_recall import DecisionBudget

    calls = []

    class Local:
        def generate(self, instructions, packet, contract, **kwargs):
            from girlframe.ai.conversation import HANDLER_CONVERSATION, PILOT_CONVERSATION

            role = "pilot" if "stage" in packet else "handler"
            assert (PILOT_CONVERSATION in instructions) == (packet.get("stage") == "cue")
            assert (HANDLER_CONVERSATION in instructions) == (role == "handler")
            budget = DecisionBudget(role, instructions, contract.model_json_schema())
            calls.append((packet, budget.estimate(packet), kwargs))
            return contract(choice="WAIT", **({} if role == "pilot" else {"line": ""}))

    menu = Menu(
        scope_key="stay-local",
        stage="cue",
        heard=REPORT.text,
        choices=("WAIT", "SAY", "KEEP", "SENSORS"),
        witnessed=history(),
    )
    choose(Local(), menu)
    packet, size, kw = calls[-1]
    assert packet["choices"] == menu.choices and kw["output_ceiling"] == 2000
    assert size <= 5000
    assert packet["witnessed"][1]["relations"] == [{"corrects": 1}]
    assert len(packet["witnessed"]) > 8
    assert not any(
        k in json.dumps(packet) for k in ("stay-local", "source_id", "known_by", "lilacs")
    )
    choose(Local(), menu.model_copy(update={"stage": "tag", "choices": ("WAIT", "PASS")}))
    packet, _, kw = calls[-1]
    assert "witnessed" not in packet and kw["output_ceiling"] == 320

    lines = tuple(f"Relay {i}. " + "The lower deck is wet. " * 34 for i in range(12))
    for count, target in ((1, 3500), (2, 5000)):
        prompt = SceneReplyPrompt(
            actor=TERN,
            source="turn",
            opening=REPORT.text,
            voice="",
            foundation_priority="",
            listeners=("Rook",),
            source_listener="Rook",
            earlier_replies=(*lines, "I will wait."),
            promises=tuple(("open", f"Bring crate {i}.") for i in range(count)),
            automatic=True,
            memory_scope="stay-local",
        )
        _choose(Local(), prompt)
        packet, size, _ = calls[-1]
        assert size <= target and len(packet["promises"]) == count
        assert packet["earlier_replies"][-1] == "I will wait."
        assert len(packet["earlier_replies"]) > 3
        assert set(packet["earlier_replies"]) <= set(prompt.earlier_replies)
        assert "stay-local" not in json.dumps(packet)
    assert len(calls) == 4
