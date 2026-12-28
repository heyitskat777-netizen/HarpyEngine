"""One new, approved mission offer at most. Everything here is synthetic and offline."""

import json
from uuid import uuid4

import pytest
import test_ai_mission_briefing as drafts
from test_activity_shadow_readiness import configure, opt, submission
from test_director_activity_scene import activity_adapter
from test_director_continuity import roles
from test_director_observation import Clock
from test_knowledge_contract_revision import commit
from test_ledger import ADMIN, OTHER, PLAYER, count
from test_ledger import ledger as ledger
from test_m4_completion import book, launch
from test_p2_handler_archetype_missions import end_mission
from test_session_zero import FACILITATOR

from girlframe.ai.knowledge import Acquisition
from girlframe.database import tables
from girlframe.scenes.campaign_time import Position, ScenePlan
from girlframe.services.ai_mission_briefings import DraftMissionBriefingService
from girlframe.services.campaign_time import CampaignTimeService
from girlframe.services.director_continuation import ContinuationDecision
from girlframe.services.onboarding import WorkflowError


def prepare(ledger, monkeypatch):
    missions, game, session, _ = launch(ledger)
    for day in (1, 2, 3):
        session.advance_opening(ADMIN, f"day:{day}", session.view(ADMIN)["opening_anchor"])
    first = missions.offer(ADMIN, "first", "Check the north relay.", (PLAYER.user_id,))
    accepted = missions.respond(PLAYER, "first-accept", first["id"], 1, "accept")
    previous = missions.start(ADMIN, "first-start", first["id"], accepted["revision"])
    end_mission(game, previous)
    ledger.clock = Clock()
    app = activity_adapter.local_fixture_director(game, activity_shadow=True)

    origin = previous["scene"]
    for viewer in (ADMIN, PLAYER):
        game.join_scene(viewer, f"arrival:{viewer.user_id}", previous["channel"])
    opt(app, origin)
    configure(app, origin, (ADMIN, PLAYER))
    handler, pilot = roles(app.session.observer, origin)
    secret, line = "PRIVATE_OBSERVATION", "Could just be a loose connection."
    _, seen = submission(app, origin, PLAYER, "seen", secret, channel="private")
    prior = commit(
        app.session.knowledge,
        origin,
        seen["source_id"],
        "perceived",
        (Acquisition(basis="perception", quote=secret, recipients=(pilot,)),),
    )["references"][0]
    ledger.clock.now += 5
    _, spoken = submission(app, origin, PLAYER, "report", line)
    reference = commit(
        app.session.knowledge,
        origin,
        spoken["source_id"],
        "heard",
        (
            Acquisition(
                basis="paraphrase", prior_reference=prior, quote=line, recipients=(handler,)
            ),
        ),
    )["references"][0]
    closeout = app.read(ADMIN, origin, "closeout")
    app.write(
        ADMIN,
        "file-report",
        origin,
        "close",
        {"revision": closeout["revision"], "reports": [reference]},
    )
    game.bind_scene(ADMIN, "target-room", 903)
    position = Position(day=4, slot="morning")
    target = book(
        CampaignTimeService(ledger),
        "target-book",
        903,
        session.view(ADMIN)["opening_anchor"],
        ScenePlan(start=position, end=position, participants=(ADMIN.user_id, OTHER.user_id)),
    )
    for viewer in (ADMIN, OTHER):
        game.join_scene(viewer, f"follow-up:{viewer.user_id}", 903)
    configure(app, target, (ADMIN, OTHER))
    assert [cue.reference for cue in app.session.pilot_handoffs(ADMIN, target)] == [reference]

    drafts.enable(ledger)
    gateway = drafts.FakeGateway()
    briefing = DraftMissionBriefingService(ledger, gateway)

    def approve(key, objective):
        monkeypatch.setattr(drafts, "OBJECTIVE", objective)
        request = briefing.queue(ADMIN, str(uuid4()))
        result = briefing.run(ADMIN, request)
        return briefing.review(FACILITATOR, key, request, result["result_id"], approve=True)[
            "briefing_draft"
        ]

    original = approve("approval", "Test the backup relay.")
    replacement = approve("replacement", "Inspect the auxiliary batteries.")
    return app, briefing, origin, target, previous["id"], reference, original, replacement, gateway


@pytest.mark.parametrize("choice", ["adopt", "revise", "defer"])
def test_one_handler_decision_per_private_report(ledger, monkeypatch, choice):
    app, service, origin, scene, previous, reference, draft, replacement, gateway = prepare(
        ledger, monkeypatch
    )

    decision = ContinuationDecision(
        report=reference,
        previous=previous,
        briefing=draft,
        action=choice,
        replacement=replacement if choice == "revise" else None,
        pilots=() if choice == "defer" else (OTHER.user_id,),
    )

    app.mission_briefing = service

    def decide(viewer, value=decision):
        command = value.model_dump(mode="json") | {"pilots": list(map(str, value.pilots))}
        return app.write(viewer, "native-report-decision", scene, "mission-continuation", command)

    with pytest.raises(WorkflowError):
        decide(OTHER)
    ledger.clock.now += 119
    with pytest.raises(WorkflowError, match="REPORT_TIMING"):
        decide(ADMIN)
    ledger.clock.now += 2
    with monkeypatch.context() as patch:
        # The earlier observation has expired, even though the report is still fresh.
        patch.setattr(ledger.clock, "now", ledger.clock.now + 475)
        with pytest.raises(WorkflowError, match="REPORT_TIMING"):
            decide(ADMIN)
    with pytest.raises(WorkflowError, match="REPORT_UNAVAILABLE"):
        decide(ADMIN, decision.model_copy(update={"report": str(uuid4())}))
    assert count(ledger, tables.m3["m3_missions"]) == 1
    if choice == "revise":
        with pytest.raises(WorkflowError, match="REPORT_BRIEFING"):
            decide(
                ADMIN, decision.model_copy(update={"briefing": replacement, "replacement": draft})
            )
    before = count(ledger, tables.director_context["shadow"])
    if choice != "defer":
        with monkeypatch.context() as patch:

            def interrupt(*args):
                raise RuntimeError("interrupted mission write")

            patch.setattr(service.missions, "_save", interrupt)
            with pytest.raises(RuntimeError, match="interrupted mission write"):
                decide(ADMIN)
        assert count(ledger, tables.m3["m3_missions"]) == 1
        assert count(ledger, tables.director_context["shadow"]) == before
    receipt = decide(ADMIN)
    ledger.clock.now += 601
    ledger.engine.dispose()
    app = activity_adapter.local_fixture_director(app.session.game, activity_shadow=True)
    service = DraftMissionBriefingService(ledger, gateway)
    app.mission_briefing = service
    with pytest.raises(WorkflowError):
        decide(OTHER)
    assert decide(ADMIN) == receipt
    assert count(ledger, tables.director_context["shadow"]) == before + 1
    with pytest.raises(WorkflowError, match="REPORT_CONSUMED"):
        decide(
            ADMIN,
            decision.model_copy(
                update={
                    "action": "adopt" if choice == "defer" else "defer",
                    "replacement": None,
                    "pilots": (OTHER.user_id,) if choice == "defer" else (),
                }
            ),
        )
    if choice == "defer":
        assert receipt == {"phase": "deferred"}
        assert count(ledger, tables.m3["m3_missions"]) == 1
    else:
        assert receipt["phase"] == "offered"
        assert count(ledger, tables.m3["m3_missions"]) == 2
        offer = service.missions.get(OTHER, receipt["id"])
        mission = offer["mission"]
        assert not mission["participants"] and not mission["responses"]
        assert mission["objective"] == (
            "Test the backup relay." if choice == "adopt" else "Inspect the auxiliary batteries."
        )
        assert all(
            term not in json.dumps(offer)
            for term in ("PRIVATE_OBSERVATION", "loose connection", reference)
        )
    assert len(gateway.calls) == 2
    app.session.observer.set_consent(PLAYER, "withdraw", origin, 1, consent=False)
    with pytest.raises(WorkflowError, match="REPORT_UNAVAILABLE"):
        decide(ADMIN)
