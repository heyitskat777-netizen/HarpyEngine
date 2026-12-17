"""Private JANUS portrayal over real admission, activity and battery services."""

from types import SimpleNamespace

import pytest
import test_frame_control
from activity_player_posts import native_post_committed
from battlefield_frame_work import BattlefieldFrameWork
from p2_scene import P2Scene, local_fixture_director
from test_alternate_initiative import setup_initiative
from test_janus_battery import rolled
from test_ledger import ADMIN, OTHER, PLAYER
from test_ledger import ledger as ledger
from test_m2_game import answer, state

from girlframe.ai.director_dossiers import CharacterSetup
from girlframe.engine.m2 import ChoiceAnswer
from girlframe.services.janus_portrayal import PROFILES
from girlframe.services.m3_frame_control import FrameControlService
from girlframe.services.m3_janus_play import BatteryService
from girlframe.services.onboarding import WorkflowError


class CoreModel:
    def __init__(self):
        self.packets = []

    def generate(self, instructions, packet, response):
        assert "private mental reply" in instructions and "Do not move bodies" in instructions
        assert set(packet) == {"message", "profile", "sheet", "bond_to_linked_pilot"}
        self.packets.append(packet)
        return response(
            text={
                "bereaved": "Leave the hatch light on. She used to find us by it.",
                "evangelist": "What would you do first if nobody could give you an order?",
                "cadre-hunter": "You wait for the bell. Did they teach you that too?",
                "rift-runner": "I'll tell you where I stopped. The way there is still mine.",
            }[packet["sheet"]["profile"]]
        )


def enable_core(app, scene, actor):
    return app.write(
        OTHER,
        "entrust-voice",
        scene,
        "scene-alternate-control",
        {
            "actor": actor.model_dump(mode="json"),
            "enabled": True,
            "revision": None,
        },
    )


@pytest.mark.parametrize("profile", ["bereaved", "evangelist", "cadre-hunter", "rift-runner"])
def test_core_uses_saved_profile_after_original_tag_erasure(ledger, tmp_path, monkeypatch, profile):
    original = test_frame_control.facts()
    monkeypatch.setattr(
        test_frame_control,
        "facts",
        lambda: original.model_copy(
            update={
                "recovered_profile": profile,
                "account": "SEALED_RECOVERY_ACCOUNT",
            }
        ),
    )
    game, _, _, actor, _, _ = rolled(ledger, tmp_path, monkeypatch, faces=(1, 1))
    model = CoreModel()
    fixture = local_fixture_director(game, activity_shadow=True)
    app = P2Scene(fixture.session, models=model)
    link = state(game).battery_links[-1]
    scene = link.source_cast.id
    setup_initiative(game, scene, app)
    enable_core(app, scene, actor)
    owned = next(
        row for row in app.portrayal.view(OTHER)["sheets"] if row["actor"]["entity"] == actor.entity
    )
    before = owned["native_record"]
    assert before["profile"] == profile and before["containment"]["drugged"]
    assert PROFILES[profile].sedated in before["reaction_cues"]
    assert before["appearance"] == original.appearance and before["assets"]

    core = state(game).janus_cores[-1]
    answer(game, PLAYER, "janus_erase", options=(core.baseline_tags["drugged"],))
    answer(
        game,
        PLAYER,
        "janus_select",
        options=("question",),
        text="What are you listening for?",
        fields={"allow_core_ai": "yes"},
    )
    revision = state(game).revision
    assert app.core_replies is not None
    with pytest.raises(WorkflowError):
        app.core_replies.draft(ADMIN, link.id, revision)
    before_drafting = state(game).model_dump_json()
    reply = app.core_replies.draft(OTHER, link.id, revision)
    assert app.core_replies.draft(OTHER, link.id, revision) == reply
    assert state(game).model_dump_json() == before_drafting
    assert len(model.packets) == 1
    packet = model.packets[0]
    assert "SEALED_RECOVERY_ACCOUNT" not in str(packet)
    assert packet["profile"]["character_setup"]["drive"] == PROFILES[profile].direction.drive
    assert packet["sheet"]["profile"] == profile
    assert packet["sheet"]["containment"] == {
        "drugged": False,
        "muzzled": True,
        "restrained": True,
        "surgery": True,
    }
    assert PROFILES[profile].awake in packet["sheet"]["reaction_cues"]
    assert PROFILES[profile].sedated not in packet["sheet"]["reaction_cues"]
    assert not app.session.reactions.initiative.alternate_controls(OTHER, scene)[0]["plays"]
    answer(game, OTHER, "janus_answer", text=reply["text"])
    reopened = BatteryService(game).get(PLAYER, link.id)
    assert reopened["answer"] == reply["text"]
    assert game.dice.calls == 1


def test_existing_core_can_approve_a_profile_and_uses_only_the_latest_opted_in_line(
    ledger,
    tmp_path,
    monkeypatch,
):
    game, _, _, actor, contact, _ = rolled(ledger, tmp_path, monkeypatch)
    model = CoreModel()
    app = P2Scene(local_fixture_director(game, activity_shadow=True).session, models=model)
    link = state(game).battery_links[-1]
    setup_initiative(game, link.source_cast.id, app)
    proposal = app.portrayal.draft(
        OTHER,
        "file-recovery-type",
        actor,
        0,
        character_setup=CharacterSetup(
            recovered_profile="evangelist", drive="Keep the pilot curious."
        ),
    )
    app.portrayal.confirm(OTHER, "approve-recovery-type", actor, proposal["id"])
    answer(
        game,
        PLAYER,
        "janus_select",
        options=("cognition", "question"),
        text="PRIVATE_INITIAL_QUESTION",
    )
    assert app.core_replies is not None
    with pytest.raises(WorkflowError, match="Enable AI assistance"):
        app.core_replies.draft(OTHER, link.id, state(game).revision)
    enable_core(app, link.source_cast.id, actor)
    with pytest.raises(WorkflowError, match="allow an AI reply"):
        app.core_replies.draft(OTHER, link.id, state(game).revision)
    assert not model.packets
    choice = next(row for row in game.choices(OTHER) if row["kind"] == "janus_answer")
    setup = SimpleNamespace(store=game.store)
    game.respond(
        OTHER,
        "synthetic-first-private-answer",
        choice["id"],
        choice["revision"],
        ChoiceAnswer(text="At first, the hatch was quiet."),
    )
    assert native_post_committed(
        setup,
        "neural-choice",
        "synthetic-first-private-answer",
        OTHER.user_id,
        choice_id=choice["id"],
    )

    frame = BattlefieldFrameWork(game, 900)
    data = {
        "id": link.id,
        "revision": state(game).revision,
        "action": "janus_mind",
        "answer": {
            "operation": "send",
            "values": {
                "actor": link.caster.model_dump(mode="json"),
                "text": "What would you show me?",
                "allow_core_ai": True,
            },
        },
    }
    key = "shared-only-this-neural-line"
    assert not native_post_committed(setup, "neural-message", key, PLAYER.user_id)
    original = frame.perform(PLAYER, key, data)
    assert native_post_committed(setup, "neural-message", key, PLAYER.user_id)
    assert not native_post_committed(setup, "neural-message", key, OTHER.user_id)
    assert frame.perform(PLAYER, key, data) == original
    assert not any(row.get("private_link") for row in frame.view(ADMIN))
    card = next(row for row in frame.view(OTHER) if row.get("private_link"))
    assert card["private_link"]["core_ai_reply"]
    reply = app.core_replies.draft(OTHER, link.id, state(game).revision)
    packet = model.packets[0]
    assert packet["message"] == "What would you show me?"
    assert "PRIVATE_INITIAL_QUESTION" not in str(packet)
    assert packet["profile"]["character_setup"]["drive"] == "Keep the pilot curious."
    assert packet["sheet"]["containment"]["drugged"]
    assert PROFILES["evangelist"].sedated in packet["sheet"]["reaction_cues"]
    assert state(game).janus_cores[-1].source_facts.recovered_profile is None
    BatteryService(game).send(
        OTHER, "file-private-reply", link.id, state(game).revision, actor, reply["text"]
    )
    assert BatteryService(game).get(PLAYER, link.id)["messages"][-1]["text"] == reply["text"]
    stale = state(game).revision
    FrameControlService(game).unplug(
        PLAYER, "end-actual-contact", contact, stale, "Remove the neural jack."
    )
    with pytest.raises(WorkflowError, match="private link changed"):
        app.core_replies.draft(OTHER, link.id, stale)
    assert len(model.packets) == 1
