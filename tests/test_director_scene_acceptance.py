"""Synthetic independent Pilot turns at the same opening, through Activity's scene routes."""

import pytest
from test_activity_shadow_readiness import configure, consent, opt, publish_opening
from test_activity_shadow_readiness import fixture as fixture
from test_director_activity_scene import activity_adapter
from test_ledger import ADMIN, OTHER, PLAYER
from test_ledger import ledger as ledger
from test_m2_game import state

from girlframe.engine.campaign_opening import CampaignSeats, Opening, PlannedAIPilot
from girlframe.engine.m3_actor_bonds import current_ref
from girlframe.engine.pilot_portrayal import PILOT_PORTRAYALS
from girlframe.services.campaign_difficulty import EVENT
from girlframe.services.onboarding import WorkflowError


class WatchDrafts:
    """Script the choices only. The engine must supply separate, scoped reasons to act."""

    def __init__(self):
        self.roles = []

    def generate(self, instructions, packet, response):
        role = packet["role"]
        self.roles.append(role)
        if role["initiative"]["agenda"]["plan"]["stake"] == PILOT_PORTRAYALS[0].goal:
            return response(
                kind="SCENE_OFFER",
                text="North rail checked. Can you relieve me at the bell?",
                rationale="Private handover concern.",
            )
        return response(kind="WAIT", text="", rationale="Private reason to wait.")


@pytest.fixture
def watch(fixture):
    app, scene, game, *_ = fixture
    opt(app, scene)
    configure(app, scene)
    canon = state(game)
    owners = (PLAYER, OTHER)
    actors = [current_ref(canon, owner.user_id) for owner in owners]
    seats = []
    for index, actor in enumerate(actors):
        sheet = canon.sheets[actor.entity]
        seats.append(
            PlannedAIPilot(
                callsign=f"Night watch {index + 1}",
                portrayal=PILOT_PORTRAYALS[index].model_copy(
                    update={"girl_playbook": sheet.girl, "frame_playbook": sheet.frame}
                ),
            )
        )
    plan = Opening(
        scene="night-watch",
        channel=901,
        handler=ADMIN.user_id,
        handler_control="player",
        audience=(ADMIN.user_id, PLAYER.user_id, OTHER.user_id),
        plan="watch-plan",
        goals="Cover the late shift.",
        difficulty="normal",
        introduction="Check the rails.",
        first_mission_day=4,
        seats=CampaignSeats(player_count=2, ai_pilots=tuple(seats)),
    )
    with game.store.transaction() as c:
        game.store._audit(c, ADMIN.user_id, "approved-watch", EVENT, plan.model_dump(mode="json"))
    publish_opening(app, scene, ADMIN, intro="The relief bell is due. Both posts are staffed.")
    for owner, actor, seat in zip(owners, actors, seats, strict=True):
        draft = app.write(
            owner,
            "bind-" + actor.token,
            scene,
            "pilot-dossier-propose",
            {
                "actor": actor.model_dump(mode="json"),
                "origin": {"plan": plan.plan, "callsign": seat.callsign},
            },
        )
        app.write(owner, "confirm-" + actor.token, scene, "dossier-confirm", {"id": draft["id"]})
    app.models = WatchDrafts()
    options = app.read(ADMIN, scene, "scene-initiative")["options"]
    assert len(options) == 2
    assert all(option["source"]["kind"] == "opening" for option in options)
    return (
        app,
        scene,
        game,
        [
            next(x["id"] for x in options if x["actor"] == actor.model_dump(mode="json"))
            for actor in actors
        ],
    )


def prepare(app, scene, option, key):
    request = app.write(ADMIN, key + "-open", scene, "scene-initiative-open", {"option": option})
    draft = app.write(
        ADMIN, key + "-generate", scene, "reaction-generate", {"request": request["id"]}
    )
    assert not draft["effects_applied"]
    return request["id"], draft["id"]


def approve(app, scene, owner, draft):
    return app.write(
        owner,
        "approve-" + draft,
        scene,
        "npc-review",
        {"proposal": draft, "decision": "approve", "reason": "My choice.", "recipients": []},
    )


def test_independent_watch_offers_have_distinct_private_goals_and_no_automatic_effects(watch):
    app, scene, game, options = watch
    before = state(game)
    drafts = [prepare(app, scene, option, f"watch-{i}") for i, option in enumerate(options)]
    game.store.engine.dispose()
    restored = activity_adapter.local_fixture_director(game, activity_shadow=True)
    restored.models = app.models
    for i, owner in enumerate((PLAYER, OTHER)):
        assert prepare(restored, scene, options[i], f"retry-{i}") == drafts[i]
        role = app.models.roles[i]
        traits = PILOT_PORTRAYALS[i]
        assert role["dossier"]["profile"]["voice"] == traits.voice
        assert role["initiative"]["agenda"]["plan"]["stake"] == traits.goal
        assert PILOT_PORTRAYALS[1 - i].goal not in str(role)
        draft = drafts[i][1]
        review = restored.read(owner, scene, "npc-owner-review", draft)
        assert "rationale" not in review["proposal"]
        assert review["proposal"]["kind"] == ("SCENE_OFFER" if i == 0 else "WAIT")
        with pytest.raises(WorkflowError, match="REACTION_NOT_OWNED"):
            restored.read((OTHER, PLAYER)[i], scene, "npc-owner-review", draft)
        receipt = approve(restored, scene, owner, draft)
        assert receipt["next_step"] == (
            "native_service_or_scene_invitation" if i == 0 else "silent"
        )
        assert not receipt["text"] and not receipt["effects_applied"]
    assert len(app.models.roles) == 2
    assert restored.timeline(OTHER, scene)["entries"] == []
    assert state(game) == before and game.dice.calls == 0


def test_scene_stop_invalidates_open_and_already_drafted_initiative_after_resume(watch):
    app, scene, game, (first, second) = watch
    request, draft = prepare(app, scene, first, "before")
    pending = app.write(ADMIN, "pending", scene, "scene-initiative-open", {"option": second})
    assert app.write(OTHER, "stop", scene, "scene-safety", {"pause": True})["paused"]
    with pytest.raises(WorkflowError, match="SAFETY_PAUSED"):
        app.read(ADMIN, scene, "scene-initiative")
    assert not app.write(OTHER, "resume", scene, "scene-safety", {"pause": False})["paused"]
    game.store.engine.dispose()
    restored = activity_adapter.local_fixture_director(game, activity_shadow=True)
    restored.models = app.models
    preview = restored.read(PLAYER, scene, "npc-owner-review", draft)
    assert preview.get("status") == "stale_reopen_source" and "proposal" not in preview
    with pytest.raises(WorkflowError, match="STALE_REACTION"):
        approve(restored, scene, PLAYER, draft)
    with pytest.raises(WorkflowError, match="STALE_REACTION"):
        restored.write(ADMIN, "late", scene, "reaction-generate", {"request": pending["id"]})
    assert len(app.models.roles) == 1
    fresh, current = prepare(restored, scene, first, "after")
    assert fresh != request and current != draft
    consent(restored, scene, OTHER, value=False)
    with pytest.raises(WorkflowError, match="OBSERVATION_DISABLED"):
        approve(restored, scene, PLAYER, current)
    assert game.dice.calls == 0
