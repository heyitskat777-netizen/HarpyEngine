"""No provider. Exercise native ownership and the operator's read-only comparison."""

from pathlib import Path

import pytest
from test_activity_shadow_readiness import submission
from test_ledger import ADMIN, OTHER, PLAYER
from test_m2_game import start, state
from test_m5_activity_pilots import NPC, PLOVER
from test_m5_director_planning import (
    GM_REASON,
    planning_source,
)
from test_m5_director_planning import (
    fixture as fixture,
)
from test_m5_director_planning import (
    ledger as ledger,
)
from test_m5_director_planning import (
    planning_scene as planning_scene,
)
from test_m5_director_planning import (
    rehearsal as rehearsal,
)

from girlframe.ai.director import KnowledgeReference
from girlframe.ai.director_planning import (
    DirectorPlanningDecision,
    DirectorPlanningPacket,
    PlanningSource,
    TransitionReview,
)
from girlframe.ai.director_reactions import ReactionProposal
from girlframe.ai.mission_direction import ArcRevision, NextJob
from girlframe.services.director_session import DirectorSessionService
from girlframe.services.onboarding import WorkflowError


def compare(
    review,
    *,
    objective="Bring workers to muster",
    completion="All workers accounted for",
    kind="approved_outcome",
    trigger="lost",
    quiet=False,
):
    packet = DirectorPlanningPacket(
        scene="review",
        revision="one",
        trigger_refs=(trigger,),
        source=PlanningSource(kind="closeout", scene="dock", source="close", label="Report"),
        actors=(),
        fronts=(),
        references=(
            KnowledgeReference(
                id="lost",
                source_id="ruling",
                order=1,
                source_revision=1,
                classification=kind,
                text="The freight window closed without a transfer.",
            ),
        ),
    )
    decision = arc_plan("dock", "lost", objective, completion, quiet)
    return review.compare(packet, decision, objective="Move freight", completion="Freight moved")


def arc_plan(front, evidence, objective, completion, quiet=False):
    return DirectorPlanningDecision(
        reasoning="Private editorial advice.",
        arc_revision=ArcRevision(
            front=front,
            evidence=(evidence,),
            changed="Rotation over",
            preserve="Clearance",
            drop="Old shift",
            off_duty_question="Rest?",
            quiet_intensity=2,
            if_declined="Stand down",
            next_job=None
            if quiet
            else NextJob(
                structure="Rescue",
                intensity=7,
                foundation_priority="Protect the crew",
                opposition="Swinging load",
                hard_choice="Commit the one crew",
                reward="Safety",
                only_if="The freight opening is lost",
                objective=objective,
                way_out="Withdraw",
                completion=completion,
            ),
        ),
    )


def test_follow_up_requires_one_direct_listener_and_current_speech():
    from girlframe.ai.addressee import question_targets

    people = [("Lark", "l"), ("Anwen", "h"), ("Moss", "m")]
    assert question_targets("Anwen, I'll check. Lark, hold here. Can you see it?", people) == ("l",)
    assert question_targets("Lark, hold here. Can you see it, Moss?", people) == ("m",)
    for line in (
        "Lark, hold here.\n\nCan you see it?",
        "Lark, hold here. The gate closed. Can you see it?",
        "Lark, hold here. Is the berth clear?",
        "I told Lark to wait. Can you see it?",
        "Moss asked: “Lark, hold here. Can you see it?”",
        "“Lark, hold here. Can you see it?” Moss asked.",
        "Lark, I heard her ask. “Can you see it?”",
    ):
        assert question_targets(line, people) == ()
    assert question_targets("Lark, Moss, hold here. Can you see it?", people) is None
    assert question_targets("Lark and Moss, hold here. Can you see it?", people) is None
    assert question_targets("Anwen, hold here. Can you see it?", people + [("Anwen", "x")]) is None


def test_review_compares_the_completion_and_price_with_confirmed_changes():
    change = TransitionReview(change="objective", costs=("lost",), condition="lost")
    assert compare(change) == "handler_review"
    assert compare(change, completion=" FREIGHT   MOVED.") == "continue"
    assert compare(TransitionReview(), objective="Check the same route again") == "continue"
    assert compare(change, quiet=True) == "defer"
    assert compare(TransitionReview(change="declined")) == "defer"
    assert compare(TransitionReview(change="price", condition="lost")) == "defer"
    assert compare(TransitionReview(change="objective", costs=("lost",))) == "defer"
    assert compare(change.model_copy(update={"change": "price"}), objective="Move freight") == (
        "handler_review"
    )
    for invalid in ({"kind": "reported_claim"}, {"kind": "committed_play"}, {"trigger": "old"}):
        with pytest.raises(ValueError, match="confirmed trigger"):
            compare(change, **invalid)


def approved(app, origin, scene):
    source = planning_source(app, origin, scene)
    result = app.rehearsal_step(ADMIN, scene, replies=tuple, key="plan", development=source)
    assert result["disposition"] == "plan_review", result
    plan = result["plan"]
    app.write(ADMIN, "approve", scene, "plan-review", {"proposal": plan, "decision": "approve"})
    return plan


def test_operator_idle_and_interrupted_closeout_do_not_spend_another_call(planning_scene):
    app, origin, scene, _, _, _, provider, _ = planning_scene
    source = planning_source(app, origin, scene)
    app.rehearsal_step(ADMIN, scene, replies=tuple)
    assert not provider.calls
    queue = iter([("owed",), (), ("late",)])

    def step():
        return app.rehearsal_step(
            ADMIN, scene, replies=lambda: next(queue, ()), key="cut", development=source
        )

    assert step()["disposition"] == "reply"
    assert not provider.calls
    assert step() == {"disposition": "reply", "options": [], "effects_applied": False}
    assert len(provider.calls) == 1
    app.session.store.engine.dispose()
    saved = step()
    assert saved["disposition"] == "plan_review" and saved == step()
    assert len(provider.calls) == 1 and GM_REASON not in str(saved)


def test_scoped_front_can_initiate_without_speech_and_wait_once(planning_scene):
    app, origin, scene, game, _, _, provider, _ = planning_scene
    session = app.session
    plan = approved(app, origin, scene)
    initial = state(game)
    with pytest.raises(WorkflowError):
        session.rehearsal_turn(PLAYER, scene, owed_replies=(), plan=plan)
    for owed in (("a", "b"), ("b",)):
        hold = session.rehearsal_turn(ADMIN, scene, owed_replies=owed, plan=plan)
        assert hold == {"options": [], "effects_applied": False, "disposition": "reply"}
    result = session.rehearsal_turn(ADMIN, scene, owed_replies=(), plan=plan)
    assert result["disposition"] == "opportunity", result
    assert {x["actor"]["entity"] for x in result["options"]} == {NPC.entity, PLOVER.entity}
    option = result["options"][0]["id"]
    reactions = session.reactions
    assert result["transition"] == "defer"
    assert (
        session.rehearsal_turn(
            ADMIN, scene, owed_replies=(), review=TransitionReview(change="declined")
        )["disposition"]
        == "defer"
    )
    with pytest.raises(WorkflowError, match="REHEARSAL_BUSY"):
        reactions.open_initiative(ADMIN, "held", scene, option, rehearsal=True, owed_replies=("a",))
    request = reactions.open_initiative(
        ADMIN, "unsolicited", scene, option, rehearsal=True, owed_replies=()
    )
    assert request == reactions.open_initiative(
        ADMIN, "unsolicited", scene, option, rehearsal=True, owed_replies=()
    )
    resume = session.rehearsal_turn(ADMIN, scene, owed_replies=())
    assert resume["disposition"] == "resume" and resume["request"] == request["id"]
    packet = reactions.packet(ADMIN, scene, request["id"])
    assert packet["tracked_move"] == packet["role"]["initiative"]["agenda"]["id"]
    assert GM_REASON not in str(packet)
    assert packet["role"]["initiative"]["agenda"]["evidence"] == [provider.evidence]
    assert packet["role"]["initiative"]["personal_focus"]["references"] == []
    proposal = reactions.propose(
        ADMIN,
        "quiet",
        scene,
        request["id"],
        ReactionProposal(
            request_id=request["id"], kind="WAIT", rationale="Leave space for the other pilot."
        ),
    )
    assert session.rehearsal_turn(ADMIN, scene, owed_replies=())["disposition"] == "owner_review"
    reactions.review(OTHER, "approve-wait", scene, proposal["id"], "approve", "Room to think.")
    assert option not in {entry["id"] for entry in reactions.initiative_options(ADMIN, scene)}
    game.store.engine.dispose()
    reopened = DirectorSessionService(session.context)
    again = reopened.rehearsal_turn(ADMIN, scene, owed_replies=(), plan=plan)
    assert len(again["options"]) == 1
    assert again["options"][0]["id"] != option
    with pytest.raises(WorkflowError, match="INITIATIVE_STALE"):
        reopened.reactions.open_initiative(
            ADMIN, "duplicate", scene, option, rehearsal=True, owed_replies=()
        )
    assert state(game) == initial
    assert len(provider.calls) == 1
    from test_activity_shadow_readiness import consent

    consent(app, origin, PLAYER, value=False)
    stale = reopened.rehearsal_turn(ADMIN, scene, owed_replies=(), plan=plan)
    assert stale["status"] == "stale" and not stale["options"] and "terms" not in stale


def test_pending_native_roll_outranks_unsolicited_work(fixture):
    app, scene, game, *_ = fixture
    from test_activity_shadow_readiness import configure, opt

    opt(app, scene)
    configure(app, scene)
    start(game, context="Hold the relay until relief.")
    assert app.session.rehearsal_turn(ADMIN, scene, owed_replies=())["disposition"] == "native"


def test_new_message_preempts_the_rehearsal_offer(planning_scene):
    app, origin, scene, *_ = planning_scene
    plan = approved(app, origin, scene)
    turn = app.session.rehearsal_turn(ADMIN, scene, plan=plan, owed_replies=())
    option = turn["options"][0]["id"]
    submission(app, scene, PLAYER, "owed", "Tern, will you take this watch?")
    assert app.session.rehearsal_turn(ADMIN, scene, owed_replies=())["disposition"] == "batch"
    with pytest.raises(WorkflowError, match="REHEARSAL_BUSY"):
        app.session.reactions.open_initiative(
            ADMIN, "preempted", scene, option, rehearsal=True, owed_replies=()
        )


def test_reviewed_loss_crosses_downtime_before_independent_second_dispatch(
    ledger, tmp_path, monkeypatch
):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "tools"))
    from run_m5_model_campaign import Campaign
    from test_m5_handler_planning import make_handler_plan

    from girlframe.ai.worldbuilding import DevelopmentAction, WorldbuildingProposal
    from girlframe.engine.m3_world_development import DevelopmentDraft, Subject

    loss = "The freight window closed without a transfer."

    def disclose(relay, source, witnesses):
        world = relay.session.worldbuilding
        scene = relay.scene
        request = world.open(ADMIN, "world-open", scene, source)
        saved = world.propose(
            ADMIN,
            "world-propose",
            scene,
            request["id"],
            WorldbuildingProposal(
                request_id=request["id"],
                action=DevelopmentAction(
                    development=DevelopmentDraft(
                        key="loading-bay",
                        kind="detail",
                        subject=Subject(kind="faction", id="stores"),
                        title="Loading bay",
                        text=loss,
                    )
                ),
                cited_evidence=("source", "native"),
                private_reasoning="GM local detail.",
            ),
        )
        world.review(ADMIN, "world-review", scene, saved["id"], "approve", "Local detail.")
        committed = world.confirm(ADMIN, "world-confirm", scene, saved["id"])
        return world.disclose(ADMIN, "world-disclose", scene, committed["id"], loss, witnesses)[
            "reference_ids"
        ][0]

    relay, origin, evidence = make_handler_plan(
        ledger, disclose=disclose, campaign=Campaign(ledger, tmp_path, True)
    )

    class Planner:
        def propose(self, packet):
            assert evidence in packet.trigger_refs
            return arc_plan(
                packet.fronts[0].front.id,
                evidence,
                "Bring workers to muster",
                "Account for each worker",
            )

    relay.app.planning.provider = Planner()
    scene = relay.scene
    plan = approved(relay.app, origin, scene)
    before = state(relay.game)
    review = TransitionReview(change="objective", costs=(evidence,), condition=evidence)
    first = relay.app.planning.transition(ADMIN, scene, plan, TransitionReview())
    assert first["disposition"] == "continue", first
    assert first["terms"]["completion"] == relay.brief.completion
    assert first["candidate"] is None
    turn = relay.app.rehearsal_step(ADMIN, scene, replies=tuple, plan=plan, review=review)
    assert turn["transition"] == "handler_review", turn
    assert loss in turn["evidence"][evidence]
    assert turn["candidate"]["completion"] == "Account for each worker"
    assert not turn["effects_applied"] and before == state(relay.game)
    with pytest.raises(WorkflowError, match="TRANSITION_EVIDENCE"):
        relay.app.planning.transition(
            ADMIN, scene, plan, review.model_copy(update={"condition": "unrelated"})
        )

    assert "campaign" not in turn
    assert relay.strain.dice.calls == 3
    assert relay.session.campaign_work(ADMIN, scene)["period"] is None
    ledger.engine.dispose()
    assert relay.app.rehearsal_step(ADMIN, scene, replies=tuple, plan=plan, review=review) == turn
    assert (
        relay.app.rehearsal_step(
            ADMIN, scene, replies=tuple, plan=plan, review=TransitionReview(change="declined")
        )["disposition"]
        == "defer"
    )
    assert len(relay.missions.list(ADMIN)) == 1
    second_mission(relay, turn["candidate"], plan)


def second_mission(relay, candidate, plan):
    """A fixture Handler separately adopts the advice. One Pilot declines."""
    from run_m5_briefing_rehearsal import MissionBrief
    from test_activity_shadow_readiness import configure

    app, scene, missions = relay.app, relay.scene, relay.missions
    offer = relay.reviewed_offer(
        MissionBrief(
            fact="",
            objective=candidate["objective"],
            scope="Use the open apron only.",
            completion=candidate["completion"],
        )
    )
    identity = offer["id"]

    def position():
        return app.rehearsal_step(ADMIN, scene, replies=tuple)["campaign"]

    assert position() == "invitations"
    first = missions.respond(OTHER, "decline-second", identity, offer["revision"], "decline")
    last = missions.respond(PLAYER, "accept-second", identity, first["revision"], "accept")
    with pytest.raises(WorkflowError, match="BRIEFING_SCENE"):
        missions.start(ADMIN, "wrong-room", identity, last["revision"], briefing_scene=scene)
    relay.game.leave_scene(OTHER, "declined", relay.scene_channel)

    with pytest.raises(WorkflowError, match="OBSERVATION_DISABLED"):
        position()
    configure(app, scene, actors=(ADMIN, PLAYER), revision=1)
    mission = relay.start_followup(identity, "dispatch-second")
    assert position() == "field"
    assert (
        app.rehearsal_step(ADMIN, scene, replies=tuple, plan=plan)["disposition"] == "campaign_work"
    )
    assert (
        missions.get(PLAYER, identity)["mission"]["briefing_terms"]["completion"]
        == candidate["completion"]
    )
    assert candidate["completion"] in [
        ref.text
        for ref in relay.context.build(ADMIN, scene).references
        if ref.topic == "completion"
    ]
    relay.end(
        mission,
        "second",
        success=False,
        debrief="The worker behind the barrier remained unaccounted for.",
    )
    assert missions.get(PLAYER, identity)["mission"]["success"] is False
    assert position() == "begin_off_duty"
    relay.store.engine.dispose()
    assert candidate["completion"] in [
        ref.text
        for ref in relay.context.build(ADMIN, scene).references
        if ref.topic == "completion"
    ]


@pytest.mark.parametrize("kept", [True, False])
def test_rebel_contact_remains_a_free_private_choice(rehearsal, kept):
    from test_activity_shadow_readiness import review
    from test_m5_activity_pilots import attach

    from girlframe.engine.m3_actor_bonds import set_depth

    app, scene, game, clock, *_ = rehearsal
    attach(app, scene)
    session = app.session
    with game.store.engine.connect() as c:
        handler = session.observer._authorize_input(c, ADMIN, scene, "handler")[2]
        pilot = session.observer._authorize_input(c, PLAYER, scene, "pilot")[2]
    # An existing Personal Bond, never created by the conversation.
    with game.store.transaction() as c:
        baseline = set_depth(state(game), NPC, pilot, 1, "starting-tie")
        game.event(c, ADMIN.user_id, "starting-tie", "synthetic.baseline", baseline)

    def source(key, text, audience, n):
        _, line = submission(app, scene, PLAYER, key, text)
        return session.context.record(
            ADMIN, "record-" + key, scene, line["source_id"], n, known_by=audience
        )["id"]

    earlier = source(
        "earlier",
        "I kept the courier off the public list."
        if kept
        else "I added the courier to the public list.",
        (pilot, NPC),
        0,
    )
    audit = source(
        "audit", "The Foundation wants a source for the count.", (pilot, handler, NPC), 1
    )
    promise = source("promise", "I can file the count without naming anyone.", (pilot, NPC), 2)
    clock.now += 120
    review(app, scene)

    def memory(owner, actor, key, ref, **data):
        role = actor.model_dump(mode="json")
        version = app.read(owner, scene, "portrayal-preview", actor.token)["dossier_version"]
        draft = app.write(
            owner,
            key,
            scene,
            "portrayal-memory",
            {
                "actor": role,
                "version": version,
                "memory": data | ({"knowledge_refs": [ref]} if ref else {}),
            },
        )
        app.write(
            owner, "confirm-" + key, scene, "portrayal-confirm", {"actor": role, "id": draft["id"]}
        )

    memory(
        OTHER,
        NPC,
        "trust",
        earlier,
        kind="relationships",
        subject=pilot.model_dump(mode="json"),
        text="She kept my confidence." if kept else "She broke my confidence.",
    )
    memory(
        OTHER,
        NPC,
        "redaction",
        None,
        kind="decision_evidence",
        text="Offer to redact.",
        decision=dict(
            kind="commitment",
            key="redact",
            status="offered",
            reference=promise,
            subject=pilot.model_dump(mode="json"),
        ),
    )
    for owner, actor, key, ref, stake, step in (
        (OTHER, NPC, "protect", earlier, "Keep the Rebel contact safe.", "Ask about redaction."),
        (OTHER, NPC, "evacuate", audit, "Retain access to transport.", "Verify the numbers."),
        (ADMIN, handler, "expose", audit, "Avoid a Foundation sanction.", "Seek a named source."),
    ):
        memory(
            owner,
            actor,
            key,
            ref,
            kind="pressures",
            text=stake,
            pressure=dict(stake=stake, next_step=step),
        )

    before = state(game)
    game.store.engine.dispose()
    turn = app.rehearsal_step(ADMIN, scene, replies=tuple)
    assert turn["disposition"] == "opportunity", turn

    def packet(actor):
        option = next(x for x in turn["options"] if x["actor"] == actor.model_dump(mode="json"))
        with game.store.engine.connect() as c:
            return session.reactions.initiative.packet(c, scene, option["id"], rehearsal=True)[
                "role"
            ]

    own, boss = packet(NPC), packet(handler)
    assert "Keep the Rebel contact safe" in str(own) and "sanction" not in str(own)
    assert "sanction" in str(boss) and "Rebel contact" not in str(boss) and earlier not in str(boss)
    assert own["initiative"]["bond_depths"] == {"0": 1}
    (index,) = own["initiative"]["personal_focus"]["decision_evidence"]
    decision = own["dossier"]["state"]["decision_evidence"][index]
    assert decision["reference"] == promise and decision["status"] == "offered"
    assert promise not in str(boss)
    assert own["initiative"]["competing_priorities"][0]["evidence"] == [audit]
    assert own["available_actions"] == boss["available_actions"] == ["WAIT", "SCENE_OFFER"]
    assert state(game) == before

    # Two scripted controllers exercise the same legal menu. This is a transport
    # check only, never an independent relationship score or a published line.
    reactions = session.reactions
    option = next(x for x in turn["options"] if x["actor"] == NPC.model_dump(mode="json"))
    opened = reactions.open_initiative(
        ADMIN, "private-choice", scene, option["id"], rehearsal=True, owed_replies=()
    )
    role = reactions.packet(ADMIN, scene, opened["id"])["role"]
    (index,) = role["initiative"]["personal_focus"]["relationships"]
    trust = role["dossier"]["state"]["relationships"][index]["text"]
    offer = trust == "She kept my confidence."
    proposal = reactions.propose(
        ADMIN,
        "reply",
        scene,
        opened["id"],
        ReactionProposal(
            request_id=opened["id"],
            kind="SCENE_OFFER" if offer else "WAIT",
            text="Will you help me file a redacted count?" if offer else "",
            rationale=trust,
            cited_references=(earlier, audit),
        ),
    )
    with pytest.raises(WorkflowError):
        reactions.review(ADMIN, "force", scene, proposal["id"], "approve", "Order.")
    receipt = reactions.review(OTHER, "own", scene, proposal["id"], "approve", "My decision.")
    assert receipt["next_step"] == ("native_service_or_scene_invitation" if kept else "silent")
    assert not receipt["effects_applied"] and not receipt["text"]
    game.store.engine.dispose()
    assert (
        reactions.review(OTHER, "own", scene, proposal["id"], "approve", "My decision.") == receipt
    )
    assert state(game) == before


@pytest.mark.parametrize("reserved", [False, True])
def test_invitation_preempts_a_previously_available_initiative(planning_scene, reserved):
    from girlframe.scenes.campaign_time import Anchor, Position, ScenePlan
    from girlframe.services.campaign_time import CampaignTimeService
    from girlframe.services.m3_missions import MissionService

    app, origin, scene, game, *_ = planning_scene
    calendar = CampaignTimeService(game.store)
    position = Position(day=4, slot="morning")
    calendar.initialize(ADMIN, "begin-shift", Anchor(chapter="Shift", position=position))
    with game.store.engine.connect() as c:
        revision = game.scene(c, 902, check_slot=False)["revision"]
    calendar.schedule(
        ADMIN,
        "book-shift",
        902,
        scene,
        revision,
        calendar.projection(ADMIN)["anchor_receipt"],
        ScenePlan(start=position, end=position, participants=(1, 2, 3), location="Bay"),
    )
    plan = approved(app, origin, scene)
    turn = app.rehearsal_step(ADMIN, scene, replies=tuple, plan=plan)
    option = turn["options"][0]["id"]
    reactions = app.session.reactions

    def reserve():
        return reactions.open_initiative(
            ADMIN, "late", scene, option, rehearsal=True, owed_replies=()
        )

    request = reserve() if reserved else None
    MissionService(game.store).offer(ADMIN, "dispatch", "Take a count.", (PLAYER.user_id,))
    assert app.rehearsal_step(ADMIN, scene, replies=tuple)["campaign"] == "invitations"
    with pytest.raises(WorkflowError, match="REHEARSAL_BUSY"):
        if request:
            reactions.propose(
                ADMIN,
                "after-invitation",
                scene,
                request["id"],
                ReactionProposal(
                    request_id=request["id"], kind="WAIT", rationale="Let them decide."
                ),
            )
        else:
            reserve()


def test_four_native_pilots_keep_their_own_cards_through_downtime(ledger, tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parent / "rules"))
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "tools"))
    from run_m5_model_campaign import Campaign, MissionBrief
    from test_activity_shadow_readiness import configure
    from test_session_mix_distinct_roster import activate_roster

    from girlframe.ai.director_dossiers import DossierProfile
    from girlframe.ai.pilot_initiative import pilot_lenses
    from girlframe.engine.pilot_portrayal import PilotPortrayal
    from girlframe.services.read_only_bot import GuildViewer

    names = {5: "SABLE", 6: "FINCH", 9: "QUARTZ", 4: "CLOVER"}
    owners = tuple(GuildViewer(uid, 200, True, False) for uid in names)
    game = activate_roster(ledger, owners, ["MOCKINGBIRD"] * 4, ["JANUS"] * 4, callsigns=names)
    grants = {s.owner: s.character_id for s in state(game).sheets.values()}
    relay = Campaign(
        ledger,
        tmp_path,
        True,
        game=game,
        owners=owners,
        opening_brief=MissionBrief(completion="Report the case on the outside shelf."),
        grant=lambda viewer, character: grants.get(viewer.user_id) == character,
    )
    assert {relay.reviewer.user_id, relay.outside.user_id}.isdisjoint(names)
    relay.configure_world()
    zero, approved = relay.setup()
    mission = relay.dispatch(zero, approved)
    relay.phase, relay.beat = "field", 0
    assert set(relay.missions.get(ADMIN, mission["id"])["mission"]["participants"]) == set(names)
    actors = relay.actors()
    assert set(actors) == {*names.values(), "Anwen"}
    cards = {
        name: DossierProfile(
            presence="recurring",
            voice=f"PRIVATE_{name}_VOICE",
            behavior="Check the room.",
            pilot_portrayal=PilotPortrayal(
                archetype="Watchkeeper",
                voice=f"PRIVATE_{name}_VOICE",
                voice_mode="sheet-v1",
            ),
        )
        for name in names.values()
    }
    original_sheets = state(game).sheets
    relay.save_dossiers(cards)
    assert state(game).sheets == original_sheets
    styles = {
        name: pilot_lenses(card.pilot_portrayal).writing_style for name, card in cards.items()
    }
    assert len(set(styles.values())) == 4
    for name, viewer in relay.pilots.items():
        packet = relay.session.dossiers.role_packet(viewer, relay.scene, actors[name])
        assert packet.profile == cards[name]
        assert all(
            card.voice not in packet.model_dump_json()
            for peer, card in cards.items()
            if peer != name
        )
    with pytest.raises(WorkflowError, match="DOSSIER_NOT_OWNED"):
        relay.session.dossiers.role_packet(owners[1], relay.scene, actors["SABLE"])
    relay.end(mission, "field", success=True, debrief="Fixture crew delivered the case.")
    relay.close_for_carry(None)
    relay.bind(902, "barracks")

    def turn():
        return relay.app.rehearsal_step(ADMIN, relay.scene, replies=tuple)

    assert turn()["campaign"] == "begin_off_duty"
    cycle, period = relay.prepare_period()
    assert turn()["campaign"] == "off_duty"
    relay.finish_period(cycle, period)
    relay.phase = "off-duty"
    relay.close_for_carry(None)
    relay.bind(903, "next")
    relay.store.engine.dispose()
    assert relay.actors() == actors
    for name, viewer in relay.pilots.items():
        own = relay.session.dossiers.role_packet(viewer, relay.scene, actors[name])
        assert own.profile == cards[name]
        assert pilot_lenses(own.profile.pilot_portrayal).writing_style == styles[name]
    brief = MissionBrief(
        fact="",
        objective="Check the tide gauge.",
        scope="Stay ashore.",
        completion="Report the reading.",
    )
    saved = grants.pop(9)
    with pytest.raises(WorkflowError, match="REHEARSAL_GRANT"):
        relay.reviewed_offer(brief)
    grants[9] = saved
    offer = relay.reviewed_offer(brief)
    assert turn()["campaign"] == "invitations"
    for viewer in owners:
        current = relay.missions.get(viewer, offer["id"])["mission"]
        relay.missions.respond(
            viewer,
            f"reply:{viewer.user_id}",
            offer["id"],
            current["revision"],
            "decline" if viewer.user_id == 9 else "accept",
        )
    with pytest.raises(WorkflowError, match="BRIEFING_SCENE"):
        relay.start_followup(offer["id"], "wrong-crew")
    game.leave_scene(relay.pilots["QUARTZ"], "declined", relay.scene_channel)
    with pytest.raises(WorkflowError, match="OBSERVATION_DISABLED"):
        relay.start_followup(offer["id"], "no-consent")
    configure(
        relay.app, relay.scene, actors=(ADMIN, *(v for v in owners if v.user_id != 9)), revision=1
    )
    followup = relay.start_followup(offer["id"], "accepted")
    assert set(relay.actors()) == set(actors) - {"QUARTZ"}
    assert set(relay.missions.get(ADMIN, followup["id"])["mission"]["participants"]) == {4, 5, 6}
    with pytest.raises(WorkflowError, match="STALE_ROSTER"):
        relay.pilot_turn("QUARTZ", "The crew arrives.")


@pytest.mark.parametrize("outcome", ["refused", "recaptured", "free"])
def test_sprite_rescue_requires_a_native_release(ledger, tmp_path, monkeypatch, outcome):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parent / "rules"))
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "tools"))
    import sqlalchemy as sa
    from run_m5_model_campaign import Campaign, Choice, EffectService, MissionBrief, gorgon

    from girlframe.database import tables as t
    from girlframe.services.m3_world import RELEASE, WorldService
    from girlframe.services.scene_safety import SceneSafety

    relay = Campaign(ledger, tmp_path, True)
    relay.configure_world()
    first = relay.dispatch(*relay.setup())
    relay.phase, relay.beat = "field", 0
    relay.end(first, "field", success=True, debrief="Case delivered.")
    relay.close_for_carry(None)
    relay.bind(902, "barracks")
    choice = Choice(
        rule_id="strain.void.low.5.1",
        victim="actual-npc",
        gorgon=gorgon("sprite", "drift", (0, 0)),
        account="A Sprite takes a guard.",
    )
    cycle, period = relay.prepare_period(void_effect=(5, 1, choice))
    game, missions = relay.game, relay.missions
    work = relay.sprite_effect["id"]
    capture = EffectService(relay.strain).get(ADMIN, work)["capture_event"]
    assert capture == relay.sprite_effect["capture_event"]
    relay.finish_period(cycle, period)
    relay.phase = "off-duty"
    relay.close_for_carry(None)
    relay.bind(903, "next")
    brief = MissionBrief(
        fact="",
        objective="Free the guard.",
        scope="Stay ashore.",
        completion="Verify the guard is free.",
    )
    identity = relay.reviewed_offer(brief, rescue_capture=capture)["id"]
    for viewer in relay.pilots.values():
        invited = missions.get(viewer, identity)["mission"]
        assert capture not in str(invited)
        missions.respond(
            viewer, f"join-rescue:{viewer.user_id}", identity, invited["revision"], "accept"
        )
    active = relay.start_followup(identity, "dispatch-rescue")
    before = state(game)
    guard = next(x for x in before.world.npcs if x.id == choice.victim)
    assert guard.captive_of == "drift" and guard.custody_event is None
    with pytest.raises(WorkflowError, match="verified release"):
        missions.end(ADMIN, "prose", identity, active["revision"], True, debrief="Guard freed.")
    if outcome == "refused":
        relay.end(active, "withdraw", success=False, debrief="The guard refused extraction.")
        assert state(game).world.npcs == before.world.npcs
        return

    with ledger.engine.connect() as c:
        room = game.scene(c, relay.scene_channel)
    review = dict(
        mission_id=identity,
        mission_revision=active["revision"],
        channel=relay.scene_channel,
        scene=relay.scene,
        scene_revision=room["revision"],
        capture_event=capture,
        victim=guard.id,
        captor="drift",
        account="Reviewed voluntary release.",
    )
    world = WorldService(missions)

    def confirm(actor=ADMIN, key="release", **changes):
        return world.release_sprite_captive(actor, key, before.revision, **(review | changes))

    with pytest.raises(WorkflowError):
        confirm(PLAYER)
    for changes in (
        dict(victim="other"),
        dict(captor="other"),
        dict(capture_event="other"),
        dict(scene_revision=0),
        dict(mission_revision=1),
        dict(account=""),
    ):
        with pytest.raises(WorkflowError):
            confirm(**changes)
    safety = SceneSafety(ledger)
    safety.change(PLAYER, "stop", relay.scene_channel, relay.scene, pause=True)
    with pytest.raises(WorkflowError, match="SAFETY_PAUSED"):
        confirm()
    safety.change(PLAYER, "resume", relay.scene_channel, relay.scene, pause=False)
    assert state(game) == before
    result = confirm()
    assert result == confirm()
    with ledger.engine.connect() as c:
        assert c.scalars(sa.select(t.events.c.id).where(t.events.c.kind == RELEASE)).all() == [
            result["release_event"]
        ]
    with pytest.raises(WorkflowError, match="STALE_STATE"):
        confirm(key="repeat")
    assert result["game_revision"] == before.revision + 1
    assert result["release_event"] not in str(missions.get(PLAYER, identity))
    assert state(game).world.npcs == tuple(
        x.model_copy(update={"captive_of": None}) if x == guard else x for x in before.world.npcs
    )
    assert game.rebuild() == result["game_revision"]
    missions.rebuild()
    ledger.engine.dispose()
    private = world.get(ADMIN, private=True)
    assert next(x for x in private["world"]["npcs"] if x["id"] == guard.id)["captive_of"] is None
    if outcome == "recaptured":
        with ledger.transaction() as c:
            current = state(game)
            current.world = before.world
            game.event(c, 1, "recaptured", "synthetic.recaptured", current)
        with pytest.raises(WorkflowError, match="current custody"):
            missions.end(ADMIN, "old-release", identity, result["revision"], True)
        return
    relay.end(result, "rescue", success=True, debrief="Guard freed.")
    assert missions.get(ADMIN, identity)["mission"]["success"]
    assert next(x for x in state(game).world.npcs if x.id == guard.id).captive_of is None


def test_field_offer(ledger, tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parent / "rules"))
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "tools"))
    from run_m5_model_campaign import Campaign

    relay = Campaign(ledger, tmp_path, True)
    relay.configure_world()
    relay.dispatch(*relay.setup())
    relay.phase, relay.beat = "field", 0
    relay.save_dossiers()
    triggers = {"keep_your_head": "The rail bends under load.", "not_legal": "Missing."}
    assert relay.field_options("Anwen", triggers) == []
    (brief,) = relay.field_options("Anwen", {"handler_brief": "The route changed."})
    assert brief["destination"] == "handler"
    assert brief["trigger"]
    from girlframe.ai.addressee import question_targets

    actors = relay.actors()
    pilot_name = next(name for name, actor in actors.items() if actor.kind == "pilot")
    labels = [(name, actor.token) for name, actor in actors.items()]
    pending = question_targets(f"Anwen, wait. {pilot_name}, will you stay? I can wait.", labels)
    assert pending == (actors[pilot_name].token,)
    cues = {"handler_brief": "The route changed.", "handler_escalate": "The fire spread."}
    before_window = state(relay.game)
    assert relay.field_window(replies=lambda: pending, handler_cues=cues)["disposition"] == "reply"
    assert "handler_offers" not in relay.field_window(replies=tuple, handler_cues=triggers)
    free = relay.field_window(replies=tuple, handler_cues=cues)
    assert {row["id"] for row in free["handler_offers"]} == set(cues)
    assert all(row["trigger"] and row["cue"] == cues[row["id"]] for row in free["handler_offers"])
    interrupted = iter([(), pending])
    late = relay.field_window(replies=lambda: next(interrupted), handler_cues=cues)
    assert late["disposition"] == "reply" and "handler_offers" not in late
    assert state(relay.game) == before_window
    (keep,) = relay.field_options("Lark", triggers)
    assert keep["id"] == "keep_your_head" and keep["trigger"]
    before = state(relay.game)
    proposal = dict(kind="SCENE_OFFER", text="Brace the rail.", source_refs=[], play_id=keep["id"])
    reviews = []

    def decide(name, contract, packet, default):
        assert packet["native_plays"] == [
            {key: keep[key] for key in ("id", "label", "trigger", "cue")}
        ]
        return proposal

    monkeypatch.setattr(relay, "exchange_decision", decide)

    def turn():
        return relay.pilot_turn(
            "Lark",
            "Risk a fall or wait for a rope.",
            triggers=triggers,
            review_offer=lambda owner, choice: reviews.append((owner, choice.play_id)),
        )

    assert turn() is None
    assert reviews == [(relay.pilots["Lark"], keep["id"])]
    proposal["play_id"] = "check_sensors"
    with pytest.raises(WorkflowError, match="offered Play"):
        turn()
    proposal = dict(kind="WAIT", reason="no_grounded_need")
    assert turn() is None and len(reviews) == 1
    assert state(relay.game) == before
