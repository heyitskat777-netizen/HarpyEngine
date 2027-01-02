"""Inspect synthetic model requests, without contacting a provider."""

import json

import pytest

from girlframe.ai.activity_batch import (
    ActivityBatchPacket,
    ActivityPilotPacket,
    HeardReport,
    PilotSpeech,
)
from girlframe.ai.director import DirectorContext, KnowledgeReference, KnowledgeRelation
from girlframe.ai.director_dossiers import DossierPacket
from girlframe.ai.director_planning import DirectorPlanningPacket, PlanningSource
from girlframe.ai.model_adapters import (
    ModelActivityBatch,
    ModelActivityPilot,
    ModelDirectorPlanning,
)
from girlframe.ai.scene_recall import DecisionBudget
from girlframe.engine.m3_actor_state import ActorRef
from girlframe.scenes.opening import SceneOpening

TERN = ActorRef(kind="npc", entity="tern")
ROOK = ActorRef(kind="npc", entity="rook")
OPENING = SceneOpening(
    receipt="intro", location="Harbor", position=None, intro="The relay is failing.", details=()
)
REPORT = HeardReport(
    source_id="turn", revision=1, speaker=ROOK, text="Which relay battery should I return?"
)


def reference(i, text=None, **kwargs):
    return KnowledgeReference(
        id=f"r{i}",
        source_id=f"s{i}",
        source_revision=1,
        order=i,
        classification="reported_claim",
        text=text or f"Relay log {i}. " + "Salt has reached the upper floor. " * 5,
        **kwargs,
    )


def history():
    return (
        reference(0, "The relay battery stays with Rook."),
        reference(
            1,
            "No, I misread the label.",
            relations=(KnowledgeRelation(kind="corrects", reference_id="r0"),),
        ),
        reference(2, "The lilacs bloomed."),
        *(reference(i) for i in range(3, 44)),
    )


def pilot(refs, count):
    context = DirectorContext(
        campaign_id="demo",
        scene_id="dock",
        audience="actor",
        actor=TERN,
        revision="1",
        references=refs,
    )
    dossier = DossierPacket(
        actor=TERN,
        dossier_version=1,
        context=context,
        source_refs=tuple(r.id for r in refs),
        revision="1",
    )
    return ActivityPilotPacket(
        scene="dock",
        opening=OPENING,
        trigger="quiet",
        callsign="Tern",
        dossier=dossier,
        report=REPORT,
        native_plays=tuple({"id": str(i), "trigger": "Risk"} for i in range(count)),
    )


class Capture:
    def generate(self, instructions, packet, contract, **kwargs):
        self.packet = packet
        self.budget = DecisionBudget(
            "director" if kwargs else "pilot",
            instructions,
            kwargs.get("response_schema", contract.model_json_schema()),
        )
        self.size = self.budget.estimate(packet)
        if kwargs:
            return contract(reasoning="Wait until the label is checked.")
        return contract(decision={"kind": "WAIT", "reason": "pilots_have_the_floor"})


def selected(refs):
    ids = [r["id"] for r in refs]
    assert ids[:2] == ["r0", "r1"]
    assert "r2" not in ids
    return ids


@pytest.mark.parametrize("method", ["select_audience", "decide"])
@pytest.mark.parametrize(("count", "limit"), [(1, 4000), (2, 5000)])
def test_pilot_native_window_keeps_dispute_and_legal_choices(method, count, limit):
    capture = Capture()
    packet = pilot(history(), count)
    getattr(ModelActivityPilot(capture), method)(packet)
    data = capture.packet
    ids = selected(data["dossier"]["context"]["references"])
    assert ids == data["dossier"]["source_refs"]
    assert data["native_plays"] == list(packet.native_plays)
    if method == "decide" and count == 1:
        # The larger speech contract borrows room within the approved range.
        assert 4000 < capture.size <= 5000 and len(ids) > 8
    else:
        assert limit - 180 < capture.size <= limit
    assert len(packet.dossier.source_refs) == 44


def test_speech_rebuilt_from_audience_view_and_routine_stays_short():
    capture = Capture()
    provider = ModelActivityPilot(capture)
    provider.select_audience(pilot(history(), 2))
    assert len(capture.packet["dossier"]["source_refs"]) > 8
    speech = pilot((reference(5),), 0).model_copy(
        update={"speech": PilotSpeech(recipients=(ROOK,))}
    )
    provider.decide(speech)
    assert capture.packet["dossier"]["source_refs"] == ["r5"]
    assert "personal_focus" not in capture.packet
    assert "misread" not in json.dumps(capture.packet)
    provider.select_audience(pilot(history()[3:], 0))
    assert len(capture.packet["dossier"]["source_refs"]) == 8


@pytest.mark.parametrize(("dispute", "limit"), [(False, 3500), (True, 5000)])
def test_handler_one_budget_across_shared_and_private(dispute, limit):
    capture = Capture()
    refs = history() if dispute else history()[3:]
    private = reference(51, "Private debrief only.", topic="briefing")
    packet = ActivityBatchPacket(
        scene="dock",
        opening=OPENING,
        trigger="completed_play",
        has_completed_play=True,
        handler=ActorRef(kind="handler", entity="1"),
        persona=None,
        playbook_profile=None,
        character_notes=None,
        references=refs,
        private_memories=(private, reference(52)),
        reports=(REPORT,),
        response_need=None,
    )
    ModelActivityBatch(capture).decide(packet)
    assert limit - 180 < capture.size <= 5000
    assert len(capture.packet["references"]) > 8
    assert "Private debrief" not in json.dumps(capture.packet["references"])
    assert capture.packet["private_memories"][0]["id"] == "r51"
    if dispute:
        selected(capture.packet["references"])


@pytest.mark.parametrize(("kind", "limit"), [("outcome", 5000), ("closeout", 7000)])
def test_director_arc_uses_dynamic_schema_and_source_order(kind, limit):
    capture = Capture()
    packet = DirectorPlanningPacket(
        scene="dock",
        opening=OPENING,
        source=PlanningSource(kind=kind, scene="dock", source="close", label="Turn"),
        trigger_refs=("r0",),
        references=history(),
        actors=(),
        fronts=(),
        revision="1",
    )
    ModelDirectorPlanning(capture).propose(packet)
    assert len(selected(capture.packet["references"])) > 8
    assert capture.budget.schema["properties"]["moves"]["maxItems"] == 0
    assert limit - 180 < capture.size <= limit


def test_required_group_survives_over_target_and_optional_history_yields():
    capture = Capture()
    refs = (reference(0, "Relay battery " * 400, topic="scope"), *history()[1:])
    ModelActivityPilot(capture).decide(pilot(refs, 1))
    assert capture.size > 4000
    assert capture.packet["dossier"]["source_refs"] == ["r0", "r1", "r42", "r43"]


def test_rehearsal_limits_citations_to_projected_sources_without_rewriting_history():
    from girlframe.ai.activity_batch import ActivityPilotDecision
    from girlframe.ai.scene_recall import rehearsal_dossier

    dossier = pilot(history(), 0).dossier
    budget = DecisionBudget("pilot", "Choose one.", ActivityPilotDecision.model_json_schema())
    packet = {
        "scene_frame": "Cross the relay bridge.",
        "scene_details": [],
        "heard_here": [{"text": REPORT.text}],
        "native_plays": [{"cue": "The handrail is loose."}],
    }
    view = rehearsal_dossier(dossier, packet, budget)
    assert "r2" in dossier.source_refs and "r2" not in view.source_refs
    assert view.source_refs == tuple(r.id for r in view.context.references)
    assert view.source_refs[:2] == ("r0", "r1")
    assert budget.estimate(packet | {"dossier": view.model_dump(mode="json")}) <= 5000
