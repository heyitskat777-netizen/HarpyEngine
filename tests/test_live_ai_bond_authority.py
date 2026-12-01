"""Confirmed dossier provenance, private evidence and native Bond effects."""

from uuid import uuid4

import pytest
from test_activity_shadow_readiness import configure, opt
from test_activity_shadow_readiness import fixture as fixture
from test_director_observation import send
from test_ledger import ADMIN, OTHER, PLAYER
from test_ledger import ledger as ledger
from test_m2_game import state

from girlframe.engine.campaign_opening import CampaignSeats, Opening, PlannedAIPilot
from girlframe.engine.m2 import pair_key
from girlframe.engine.m3_actor_bonds import current_ref, depth, set_depth
from girlframe.engine.pilot_portrayal import PILOT_PORTRAYALS
from girlframe.services.campaign_difficulty import EVENT
from girlframe.services.live_bonds import AIBondReply, LiveBondService
from girlframe.services.m2_choices import ChoiceEngine
from girlframe.services.m2_state import load_state
from girlframe.services.onboarding import WorkflowError


def test_confirmed_dossier_bond_uses_shared_knowledge_and_survives_only_its_characters(fixture):
    activity, scene, game, *_ = fixture
    game.store.managed_activity = True
    opt(activity, scene)
    configure(activity, scene)
    context = activity.session.context
    initial = state(game)
    first = current_ref(initial, OTHER.user_id)
    target = current_ref(initial, PLAYER.user_id)
    portrayal = PILOT_PORTRAYALS[0].model_copy(
        update={"girl_playbook": "MOCKINGBIRD", "frame_playbook": "JANUS"}
    )
    plan = Opening(
        scene="approved-introduction",
        channel=901,
        handler=ADMIN.user_id,
        facilitator=ADMIN.user_id,
        audience=(ADMIN.user_id, PLAYER.user_id, OTHER.user_id),
        plan="confirmed-pilot-plan",
        goals="Keep the relief pump staffed.",
        difficulty="normal",
        introduction="Check in.",
        first_mission_day=4,
        seats=CampaignSeats(
            player_count=2, ai_pilots=(PlannedAIPilot(callsign="WATCH", portrayal=portrayal),)
        ),
    )
    with game.store.transaction() as c:
        game.store._audit(c, ADMIN.user_id, "approved-plan", EVENT, plan.model_dump(mode="json"))
    for index, (text, recipients) in enumerate(
        (("I covered the relief pump.", (first, target)), ("PRIVATE CANARY", (first,)))
    ):
        _, said = send(
            context.observations,
            scene,
            f"statement-{index}",
            text=text,
            viewer=OTHER,
            fictional_channel="comms" if index == 0 else "private",
        )
        context.record(
            ADMIN, f"reference-{index}", scene, said.source_id, index, known_by=recipients
        )
    pilot_dossier = activity.write(
        PLAYER,
        "file-dossier",
        scene,
        "pilot-dossier-propose",
        {
            "actor": target.model_dump(mode="json"),
            "version": 0,
            "origin": {"plan": plan.plan, "callsign": "WATCH"},
        },
    )
    bonds = LiveBondService(game)

    def read_options():
        with game.store.engine.connect() as c:
            return bonds.view(c, OTHER, state(game))["options"]

    assert not next(row for row in read_options() if row["token"] == target.token).get("ai_pilot")
    activity.write(PLAYER, "confirm-dossier", scene, "dossier-confirm", {"id": pilot_dossier["id"]})
    assert next(row for row in read_options() if row["token"] == target.token)["ai_pilot"]
    packets = []

    def reply(packet):
        packets.append(packet)
        return AIBondReply(stance="accept", text="We can take the next watch together.")

    def propose_and_recommend(key):
        snapshot = state(game)
        reference = bonds.propose(OTHER, key, first.token, target.token, snapshot.revision, 2)["id"]
        assert (
            bonds.recommend(OTHER, key, reference, reply, context=context)["ai_status"] == "ready"
        )
        assert state(game) == snapshot
        return reference

    stale = propose_and_recommend("first-change")
    assert packets[0]["shared_accounts"] == (
        {"classification": "reported_claim", "text": "Reported claim: I covered the relief pump."},
    )
    # Even a change back to the original depth is a new Bond revision.
    for value in (0, 1):
        with game.store.transaction() as c:
            event = str(uuid4())
            changed = set_depth(load_state(c, game.store.campaign_id), first, target, value, event)
            game.event(
                c,
                ADMIN.user_id,
                f"play-change:{value}",
                "fixture.bond_effect",
                changed,
                event_id=event,
            )
    with pytest.raises(WorkflowError, match="STALE_BOND"):
        bonds.decide(PLAYER, "stale-countersign", stale, "accept")

    approved = propose_and_recommend("second-change")
    bonds.decide(PLAYER, "actual-controller", approved, "accept")
    committed = state(game)
    assert depth(committed, first, target) == 2
    assert pair_key(PLAYER.user_id, OTHER.user_id) not in committed.bonds
    with game.store.engine.connect() as c:
        assert ChoiceEngine(game).flirt_intense(c, committed, OTHER.user_id, PLAYER.user_id)

    replacement = target.model_copy(update={"incarnation": str(uuid4())})
    committed.sheets[replacement.entity].character_id = replacement.incarnation
    assert depth(committed, first, replacement) == 0
