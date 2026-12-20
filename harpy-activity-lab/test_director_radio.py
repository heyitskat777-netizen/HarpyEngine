"""A controller may delegate one harmless comms check in a synthetic scene."""

import pytest
from test_activity_shadow_readiness import consent, opt, review, submission
from test_alternate_initiative import activity, director_http, native_case
from test_director_observation import Clock
from test_ledger import ADMIN, OTHER, PLAYER
from test_ledger import ledger as ledger
from test_m2_game import state

from girlframe.engine.m3_actor_bonds import current_ref
from girlframe.services.director_context import DirectorContextService
from girlframe.services.director_npc_delivery import NpcDeliveryService
from girlframe.services.director_observation import DirectorObservationService
from girlframe.services.director_radio import NpcRadioCheck
from girlframe.services.onboarding import WorkflowError
from girlframe.services.scene_safety import SceneSafety

CHECK = "Local contact, radio check?"


@pytest.fixture
def radio(ledger):
    game, _, _, owner, npc, speaker, _ = native_case(ledger, "npc")
    ledger.clock = Clock()
    app = activity(game, None)
    with ledger.engine.connect() as c:
        scene = game.scene(c, 900)["id"]
    opt(app, scene)
    app.write(ADMIN, "configure", scene, "configure", {"revision": 0, "policy": {"mode": "shadow"}})
    for viewer in (ADMIN, PLAYER, OTHER):
        consent(app, scene, viewer)
    control = app.write(
        owner,
        "control",
        scene,
        "scene-alternate-control",
        dict(actor=npc.model_dump(mode="json"), enabled=True, revision=None),
    )
    pilot = current_ref(state(game), speaker.user_id)
    return game, app, scene, npc, pilot, control["revision"]


def test_one_radio_check_reopens_with_only_the_original_listener(radio, ledger):
    game, app, scene, npc, pilot, _ = radio
    service = NpcRadioCheck(app.session.context)
    with pytest.raises(WorkflowError, match="RADIO_SCOPE"):
        service.allow_once(OTHER, "wrong-owner", scene, npc, pilot)
    before = state(game)
    grant = service.allow_once(ADMIN, "grant", scene, npc, pilot)
    assert grant["call"] == CHECK
    assert service.allow_once(ADMIN, "grant", scene, npc, pilot) == grant
    _, source = submission(app, scene, PLAYER, "check", CHECK)
    ledger.clock.now += 119
    assert review(app, scene) is None
    assert "I hear you." not in str(app.timeline(PLAYER, scene))
    ledger.clock.now += 1
    assert review(app, scene)["reason"] == "quiet"

    ledger.engine.dispose()
    reopened = activity(game, None)
    assert review(reopened, scene) is None
    assert submission(reopened, scene, PLAYER, "check", CHECK)[1] == source
    assert "I hear you." not in str(reopened.timeline(OTHER, scene))
    for viewer in (ADMIN, PLAYER):
        (line,) = [
            item for item in reopened.timeline(viewer, scene)["entries"] if item["kind"] == "npc"
        ]
        assert line["text"] == "I hear you." and line["actor"] == grant["npc"]
        assert line["id"] == "npc-delivery:radio:" + source["source_id"]
    hearing = reopened.read(ADMIN, scene, "npc-hearing", line["id"])
    assert hearing["recipients"] == [grant["pilot"]]
    context = reopened.session.context
    (claim,) = [
        ref
        for ref in context.build(PLAYER, scene, actor=pilot).references
        if ref.id == hearing["reference"]
    ]
    assert claim.classification == "reported_claim" and claim.reported_by == npc
    bystander = current_ref(state(game), OTHER.user_id)
    assert claim.id not in {
        ref.id for ref in context.build(OTHER, scene, actor=bystander).references
    }
    with pytest.raises(WorkflowError):
        reopened.read(OTHER, scene, "npc-hearing", line["id"])
    submission(reopened, scene, PLAYER, "again", CHECK)
    ledger.clock.now += 120
    assert review(reopened, scene)
    assert str(reopened.timeline(PLAYER, scene)).count("I hear you.") == 1
    assert state(game) == before and game.dice.calls == 0
    consent(reopened, scene, PLAYER, value=False)
    consent(reopened, scene, PLAYER, value=True, key="new-consent")
    assert "I hear you." not in str(reopened.timeline(PLAYER, scene))


@pytest.mark.parametrize(
    "change",
    [
        "no-grant",
        "scene-stop",
        "campaign-stop",
        "human-review",
        "consent",
        "revoke",
        "cast",
        "private",
        "different-speaker",
        "punishment",
        "edit",
        "newer",
    ],
)
def test_radio_check_fails_closed(radio, ledger, change):
    game, app, scene, npc, pilot, revision = radio
    service = NpcRadioCheck(app.session.context)
    if change != "no-grant":
        service.allow_once(ADMIN, "grant", scene, npc, pilot)
    _, source = submission(
        app,
        scene,
        OTHER if change == "different-speaker" else PLAYER,
        "check",
        "Local contact, punish my relief." if change == "punishment" else CHECK,
        channel="private" if change == "private" else "comms",
    )
    ledger.clock.now += 120
    if change == "scene-stop":
        safety = SceneSafety(ledger)
        safety.change(PLAYER, "stop", 900, scene, pause=True)
        with pytest.raises(WorkflowError, match="SAFETY_PAUSED"):
            review(app, scene)
        safety.change(PLAYER, "resume", 900, scene, pause=False)
    elif change == "campaign-stop":
        for pause in (True, False):
            ledger.safety(PLAYER, f"pause-{pause}", ledger.status(PLAYER)["revision"], pause=pause)
    elif change == "human-review":
        app.write(
            ADMIN,
            "own-this-turn",
            scene,
            "reaction-open",
            {"actor": npc.model_dump(mode="json"), "source_id": source["source_id"]},
        )
    elif change == "consent":
        consent(app, scene, PLAYER, value=False)
        with pytest.raises(WorkflowError, match="OBSERVATION_DISABLED"):
            review(app, scene)
        consent(app, scene, PLAYER, value=True, key="fresh")
    elif change == "revoke":
        for enabled in (False, True):
            revision = app.write(
                ADMIN,
                f"control-{enabled}",
                scene,
                "scene-alternate-control",
                dict(actor=npc.model_dump(mode="json"), enabled=enabled, revision=revision),
            )["revision"]
    elif change == "cast":
        from test_cast_service import change as change_cast

        from girlframe.services.m3_actors import ActorService
        from girlframe.services.m3_cast import CastService
        from girlframe.services.m3_missions import MissionService

        change_cast(CastService(ActorService(MissionService(ledger))), ADMIN, "withdraw", npc)
    elif change == "edit":
        submission(
            app,
            scene,
            PLAYER,
            "edit",
            CHECK,
            source_id=source["source_id"],
            expected_source_revision=1,
        )
    elif change == "newer":
        submission(app, scene, PLAYER, "update", "Hold your reply.")
    before = state(game)
    ledger.clock.now += 120
    review(app, scene)
    for viewer in (ADMIN, PLAYER, OTHER):
        assert "I hear you." not in str(app.timeline(viewer, scene))
    assert state(game) == before and game.dice.calls == 0


def test_director_delivers_the_check_through_activity_http(ledger, radio, monkeypatch):
    game, app, scene, npc, actor, _ = radio
    grant = NpcRadioCheck(app.session.context).allow_once(ADMIN, "radio-grant", scene, npc, actor)
    with director_http(ledger, monkeypatch, game, app, scene) as (request, gm, pilot):
        body = {
            "expected_scene_revision": request(pilot, "status")["scene_revision"],
            "speaker": "pilot",
            "text": CHECK,
            "fictional_channel": "comms",
        }
        source = request(pilot, "input", body)["input"]
        ledger.clock.now += 119
        assert request(gm, "activity-review-run", {})["batch"] is None
        ledger.clock.now += 1
        assert request(gm, "activity-review-run", {})["batch"]["reason"] == "quiet"
        assert request(gm, "activity-review-run", {})["batch"] is None
        (line,) = [
            entry for entry in request(pilot, "timeline")["entries"] if entry["kind"] == "npc"
        ]
        assert line["text"] == "I hear you."
        assert line["id"] == "npc-delivery:radio:" + source["source_id"]
        assert request(gm, "npc-hearing/" + line["id"])["recipients"] == [grant["pilot"]]


def test_delivery_and_review_recover_together_after_an_interrupted_write(
    radio, ledger, monkeypatch
):
    game, app, scene, npc, pilot, _ = radio
    NpcRadioCheck(app.session.context).allow_once(ADMIN, "grant", scene, npc, pilot)
    submission(app, scene, PLAYER, "first-call", CHECK)
    ledger.clock.now += 120
    save = NpcDeliveryService._save_delivery

    def interrupt(*args, **kwargs):
        save(*args, **kwargs)
        raise RuntimeError("interrupted before commit")

    with monkeypatch.context() as m:
        m.setattr(NpcDeliveryService, "_save_delivery", interrupt)
        with pytest.raises(RuntimeError, match="interrupted before commit"):
            review(app, scene)

    ledger.engine.dispose()
    reopened = activity(game, None)
    assert "I hear you." not in str(reopened.timeline(PLAYER, scene))
    assert review(reopened, scene) is None
    ledger.clock.now += 121
    assert review(reopened, scene)["reason"] == "quiet"
    assert str(reopened.timeline(PLAYER, scene)).count("I hear you.") == 1
    assert "I hear you." not in str(reopened.timeline(OTHER, scene))
    assert review(reopened, scene) is None

    context = reopened.session.context
    snapshot = context.archive_review(ADMIN, scene)
    (claim,) = snapshot["references"]
    args = ("retire-radio", scene, snapshot["revision"], (claim["id"],), "Check finished.")
    with pytest.raises(WorkflowError):
        context.archive(OTHER, *args)
    assert context.archive(ADMIN, *args)["retired"] == 1
    assert "I hear you." not in str(reopened.timeline(PLAYER, scene))
    assert review(reopened, scene) is None


def test_trial_cannot_grant_synthetic_radio_authority(radio, ledger):
    _, _, scene, npc, pilot, _ = radio
    observer = DirectorObservationService(
        ledger, activity_shadow=True, reviewed_activity_trial=True
    )
    trial = NpcRadioCheck(DirectorContextService(observer))
    with pytest.raises(WorkflowError, match="SYNTHETIC_ONLY"):
        trial.allow_once(ADMIN, "trial-grant", scene, npc, pilot)
