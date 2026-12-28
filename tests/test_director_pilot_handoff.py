"""Exercise the Activity scene adapter and the narrower native Handler readback."""

import json

import pytest
from test_director_activity_scene import P2Scene, add_scene, input_command
from test_director_continuity import roles
from test_ledger import ADMIN, OTHER, PLAYER, count
from test_ledger import ledger as ledger
from test_m2_game import setup_game

from girlframe.ai.director import KnowledgeRelation
from girlframe.ai.knowledge import Acquisition, KnowledgeProposal
from girlframe.database import tables
from girlframe.services.onboarding import WorkflowError


def test_only_a_selected_source_bound_pilot_relay_survives_close(ledger, monkeypatch):
    game, *_ = setup_game(ledger)

    class NoModel:
        def decide(self, packet):
            pytest.fail("Filing a report must not ask the Handler to act.")

    def connect():
        return P2Scene.reviewed_activity(
            game, facilitator_id=OTHER.user_id, opening_channel=900, handler_batch=NoModel()
        )

    app = connect()
    observer = app.session.observer
    with ledger.engine.connect() as c:
        scene = game.scene(c, 900)["id"]
        reviewer = app._review_viewer(c, OTHER)
    app.write(OTHER, "opt", scene, "activity-policy-save", {"enabled": True, "revision": 0})
    app.write(OTHER, "notice", scene, "configure", {"revision": 0})
    for user in (ADMIN, PLAYER, OTHER):
        app.write(
            user, f"agree:{user.user_id}", scene, "consent", {"policy_revision": 1, "consent": True}
        )
    handler, pilot = roles(observer, scene)
    with observer.store.engine.connect() as c:
        peer = observer._authorize_input(c, OTHER, scene, "pilot")[2]
    target = add_scene(observer, 901, (ADMIN,))

    def post(key, line, channel):
        cmd = input_command(observer, PLAYER, scene, key, line, channel)
        result = app.write(PLAYER, key, scene, "input", cmd.model_dump(exclude_none=True))
        return result["input"]["source_id"]

    def approve(source, key, *updates):
        knowledge = app.session.knowledge
        request = knowledge.open(reviewer, key + ":open", scene, source)["id"]
        proposal = KnowledgeProposal(request_id=request, updates=updates)
        saved = knowledge.propose(reviewer, key + ":propose", scene, request, proposal)
        return knowledge.confirm(reviewer, key + ":confirm", scene, saved["id"])["references"]

    private = "Blue lights behind the PRIVATE_INSPECTION_HATCH."
    observation = post("sighting", private, "private")
    (prior,) = approve(
        observation, "seen", Acquisition(basis="perception", quote=private, recipients=(pilot,))
    )

    line = "Maybe the lamp is losing power again?"
    extra = "It looks dim from here."
    aside = "I can't tell why."
    guess = "Perhaps a storm did it."
    report = post("spoken", " ".join((line, aside, extra, guess)), "comms")

    def relay(quote, *recipients):
        return Acquisition(
            basis="paraphrase",
            quote=quote,
            prior_reference=prior,
            recipients=recipients,
            topic="status",
        )

    selected, wrong, duplicate, unrelated = approve(
        report,
        "reviewed",
        relay(line, handler),
        relay(aside, pilot, peer),
        relay(extra, handler),
        Acquisition(
            basis="testimony",
            quote=guess,
            recipients=(handler,),
            relations=(KnowledgeRelation(kind="competes_with", reference_id=prior),),
        ),
    )
    old = post("earlier", extra, "comms")
    (stale,) = approve(old, "earlier-review", relay(extra, handler))
    edit = input_command(observer, PLAYER, scene, "edit", "I can't see it now.")
    app.write(
        PLAYER,
        "edit",
        scene,
        "input",
        edit.model_dump(exclude_none=True) | {"source_id": old, "expected_source_revision": 1},
    )
    options = app.read(OTHER, scene, "closeout")
    assert {row["id"] for row in options["reports"]} == {selected, duplicate}
    assert all(row["text"] == "Private Pilot report" for row in options["reports"])
    assert all(value not in json.dumps(options) for value in (line, private, aside))
    with pytest.raises(WorkflowError):
        app.session.pilot_handoffs(PLAYER, scene)
    with pytest.raises(WorkflowError):
        app.session.pilot_handoffs(reviewer, scene)
    assert app.session.pilot_handoffs(ADMIN, target) == ()

    def close(key, *refs):
        payload = {"revision": options["revision"], "reports": list(refs)}
        return app.write(OTHER, key, scene, "close", payload)

    before = count(ledger, tables.director_context["shadow"])
    for ref in (wrong, unrelated):
        with pytest.raises(WorkflowError, match="SCENE_REPORT_SCOPE") as rejected:
            close("reject:" + ref, ref)
        assert all(value not in str(rejected.value) for value in (ref, aside, guess, private))
    with pytest.raises(WorkflowError, match="SCENE_REPORT_SOURCE"):
        close("corrected", stale)
    with pytest.raises(WorkflowError, match="DUPLICATE_PILOT_REPORT"):
        close("twice", selected, duplicate)

    def interrupt(*args, **kwargs):
        raise RuntimeError("synthetic close interruption")

    with monkeypatch.context() as patch:
        patch.setattr(app.session.game, "record_scene_close", interrupt)
        with pytest.raises(RuntimeError, match="synthetic close interruption"):
            close("interrupted", selected)
    assert count(ledger, tables.director_context["shadow"]) == before
    assert app.read(OTHER, scene, "closeout") == options
    assert app.session.pilot_handoffs(ADMIN, target) == ()
    receipt = close("file", selected)
    assert receipt["closed"] and close("file", selected) == receipt
    assert count(ledger, tables.director_context["shadow"]) == before + 1
    assert count(ledger, tables.m3["m3_missions"]) == 0

    ledger.engine.dispose()
    cold = connect()
    (cue,) = cold.read(ADMIN, target, "pilot-handoffs")["reports"]
    assert cue == {
        "reference": selected,
        "reporter": pilot.token,
        "classification": "reported_claim",
        "topic": "status",
    }
    memory = cold.read(ADMIN, target, "reports")["reports"]
    assert line in json.dumps(memory) and private not in json.dumps(memory)
    assert all(value not in json.dumps(memory) for value in (wrong, aside, prior, observation))
    with pytest.raises(WorkflowError):
        cold.session.pilot_handoffs(PLAYER, target)
    cold.write(PLAYER, "revoke", scene, "consent", {"policy_revision": 1, "consent": False})
    assert cold.session.pilot_handoffs(ADMIN, target) == ()
