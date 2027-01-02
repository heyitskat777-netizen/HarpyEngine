"""Decision memory recovers a proven status rather than just remembered wording."""

import sys
from collections.abc import Iterable
from importlib import import_module
from pathlib import Path

import pytest
from test_director_continuity import carry, new_scene, roles
from test_director_conversation import routed as routed
from test_director_observation import observed as observed
from test_director_observation import send
from test_ledger import ADMIN, OTHER, PLAYER
from test_ledger import ledger as ledger
from test_m2_game import state
from test_worldbuilding_knowledge import VISIBLE, established

from girlframe.ai.activity_batch import ActionUse, FictionBeat
from girlframe.ai.director_dossiers import (
    DecisionEvidence,
    DossierMemoryEdit,
    DossierProfile,
    DossierState,
)
from girlframe.services.activity_fiction import ActivityFiction
from girlframe.services.director_context import DirectorContextService
from girlframe.services.director_dossiers import DirectorDossierService
from girlframe.services.onboarding import WorkflowError
from girlframe.services.sheet_portrayal import SheetPortrayalService

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
try:
    trace_tools = import_module("director_rehearsal_trace")
finally:
    sys.path.pop(0)


def words(context, scene, key, viewer, text, listeners):
    _, source = send(context.observations, scene, key, text=text, viewer=viewer)
    with context.store.engine.connect() as c:
        order = len(context._references(c, scene))
    return context.record(
        ADMIN, key + ":known", scene, source.source_id, order, known_by=listeners
    )["id"]


def dossier(context, scene, actor, owner, version, cases: Iterable[DecisionEvidence], key):
    service = DirectorDossierService(context)
    draft = service.propose(
        ADMIN,
        key + ":draft",
        scene,
        actor,
        version,
        DossierProfile(voice="Sparse, practical promises."),
        DossierState(decision_evidence=tuple(cases)),
    )
    reviewed = service.review(owner, scene, draft["id"])
    assert reviewed.expected_version == version
    saved = service.confirm(owner, key + ":confirm", scene, draft["id"])
    assert service.confirm(owner, key + ":confirm", scene, draft["id"]) == saved
    return reviewed, saved


def test_kept_promise_needs_two_parties_and_an_actual_result_then_reopens(routed):
    observer, context, scene, game, _ = routed
    handler, pilot = roles(observer, scene)
    listeners = (handler, pilot)
    offer = words(
        context,
        scene,
        "key-promise",
        ADMIN,
        "I'll hang a brass key beside the relay panel.",
        listeners,
    )
    answer = words(context, scene, "key-accept", PLAYER, "Yes, put it there.", listeners)
    hearsay = words(context, scene, "key-claim", ADMIN, "I put it there, surely.", listeners)
    actual = DecisionEvidence(
        key="hang-key",
        kind="commitment",
        status="kept",
        subject=pilot,
        reference=hearsay,
        acknowledgement=offer,
        acceptance_reference=answer,
    )
    with pytest.raises(WorkflowError, match="DECISION_EVIDENCE"):
        dossier(context, scene, handler, ADMIN, 0, (actual,), "speech-is-not-work")
    world, commit = established(routed)
    placement = world.disclose(ADMIN, "prove-key", scene, commit["id"], VISIBLE, listeners)
    proof = placement["reference_ids"][0]
    kept = actual.model_copy(update={"reference": proof})
    wrong_party = kept.model_copy(update={"acceptance_reference": hearsay})
    with pytest.raises(WorkflowError, match="DECISION_EVIDENCE"):
        dossier(context, scene, handler, ADMIN, 0, (wrong_party,), "not-independent")
    before = state(game).model_dump(mode="json", exclude={"facts", "revision"})
    sheets = SheetPortrayalService(DirectorDossierService(context))
    draft = sheets.draft(
        ADMIN,
        "kept-decision",
        handler,
        0,
        scene=scene,
        memory=DossierMemoryEdit(kind="decision_evidence", text="Key handover", decision=kept),
    )
    with pytest.raises(WorkflowError):
        sheets.confirm(PLAYER, "cannot-confirm-as-pilot", handler, draft["id"])
    saved = sheets.confirm(ADMIN, "kept-confirm", handler, draft["id"])
    assert sheets.confirm(ADMIN, "kept-confirm", handler, draft["id"]) == saved
    later = new_scene(observer)
    carry(context, scene, later, (offer, answer, proof))
    observer.store.engine.dispose()
    recovered = DirectorDossierService(DirectorContextService(observer))
    own = recovered.role_packet(ADMIN, later, handler)
    assert own.state.decision_evidence == (kept,)
    assert own.revision and own.dossier_id == saved["id"]
    assert next(
        ref for ref in own.context.references if ref.origin_reference == proof
    ).text.endswith(VISIBLE)
    with observer.store.engine.connect() as c:
        other = observer._authorize_input(c, OTHER, later, "pilot")[2]
    outsider = recovered.role_packet(OTHER, later, other)
    assert VISIBLE not in outsider.model_dump_json() and outsider.state is None
    assert state(game).model_dump(mode="json", exclude={"facts", "revision"}) == before


def test_tide_dial_is_not_attested_by_a_key_and_refusal_is_action_specific(routed):
    observer, context, scene, game, _ = routed
    handler, pilot = roles(observer, scene)
    world, commit = established(routed)
    result = world.disclose(ADMIN, "prove-key", scene, commit["id"], VISIBLE, (handler, pilot))
    proof = result["reference_ids"][0]
    refusal = words(context, scene, "no-key-help", PLAYER, "Don't touch my key.", (handler, pilot))
    route = DecisionEvidence(
        key="relay-key", kind="route", status="available", reference=proof, subject=pilot
    )
    blocked = DecisionEvidence(
        key=route.key, kind="boundary", status="refused", reference=refusal, subject=pilot
    )
    can_offer_own = route.model_copy(update={"subject": None})
    fake_route = route.model_copy(update={"key": "tide-dial"})
    with pytest.raises(WorkflowError, match="DECISION_EVIDENCE"):
        dossier(context, scene, handler, ADMIN, 0, (fake_route,), "not-a-dial")
    dossier(context, scene, handler, ADMIN, 0, (route, blocked, can_offer_own), "typed-boundary")
    service = ActivityFiction(context)
    action = FictionBeat(
        own_action="I check the relay key.", uses=ActionUse(key=route.key, reference=proof)
    )
    before = state(game).model_dump_json()
    with observer.store.engine.connect() as c:
        with pytest.raises(WorkflowError, match="FICTION_ACTION_UNAVAILABLE"):
            service.check_use(
                c,
                scene,
                handler,
                FictionBeat(
                    own_action="I turn the tide dial.",
                    uses=ActionUse(key="tide-dial", reference=proof),
                ),
            )
        # Asking for information neither needs an affordance nor records its use.
        service.check(c, scene, handler, pilot, FictionBeat(), text="Is there a tide dial?")
        with pytest.raises(WorkflowError, match="FICTION_ACTION_REFUSED"):
            service.check_use(
                c,
                scene,
                handler,
                action.model_copy(
                    update={"uses": ActionUse(key=route.key, reference=proof, subject=pilot)}
                ),
            )
        with pytest.raises(WorkflowError, match="FICTION_ACTION_AUDIENCE"):
            service.check(c, scene, handler, pilot, action, recipients=(pilot,), citations=())
        service.check(c, scene, handler, pilot, action, recipients=(pilot,), citations=(proof,))
    assert state(game).model_dump_json() == before


def test_negative_comparisons_score_each_committed_choice_not_callback_words():
    def trace(coordination, *evidence, lane="scripted"):
        return trace_tools.DecisionTrace(
            evidence=evidence,
            cited=evidence,
            proposed={"dispatch": "go"},
            proposal="p",
            review="r",
            receipt="c",
            reopened="c",
            actual={
                "coordination": coordination,
                "protect_hand": "yes",
                "dispatch": "missed",
            },
            evidence_lane=lane,
        )

    a = trace("repeat unloaded test", "missed reading")
    b = trace("skip unloaded test", "completed reading")
    assert trace_tools.compare_choices(a, b) == {
        "coordination": "changed",
        "dispatch": "same",
        "protect_hand": "same",
    }
    assert set(
        trace_tools.compare_choices(a, trace("repeat unloaded test", "different memory")).values()
    ) == {"same"}
    with pytest.raises(ValueError, match="outside"):
        trace_tools.DecisionTrace(
            evidence=(), cited=("unestablished lift",), proposed={}, proposal="p"
        )
    with pytest.raises(ValueError, match="draft"):
        trace_tools.DecisionTrace(
            evidence=(), cited=(), proposed={}, proposal="p", actual={"dispatch": "go"}
        )
    assert (
        trace_tools.blind_excerpt(
            "Lark: Right then. I'll miss the tram for Kite.", ("Lark", "Kite"), ("Right then. ",)
        )
        == "Cast 1: I'll miss the tram for Cast 2."
    )


@pytest.mark.parametrize("grant", [True, False], ids=["alternate-open", "alternate-denied"])
def test_four_scene_hearing_fallout_is_not_the_first_offer(routed, grant):
    """A deterministic fixture tests scope and receipts, not quality of independent play."""
    from test_director_worldbuilding import detail, propose, ready

    from girlframe.ai.director_reactions import ReactionProposal
    from girlframe.engine.m3_actor_state import ActorRef
    from girlframe.engine.m3_world_state import Npc
    from girlframe.services.director_reactions import DirectorReactionService
    from girlframe.services.m3_actors import ActorService
    from girlframe.services.m3_cast import CastService
    from girlframe.services.m3_npc_roles import NpcRoleService

    observer, context, hearing, game, _ = routed
    handler, sponsored = roles(observer, hearing)
    with observer.store.engine.connect() as c:
        passed_over = observer._authorize_input(c, OTHER, hearing, "pilot")[2]
    world = ready(routed)

    def file(scene, key, title, text, recipients):
        request, proposed, _ = propose(world, scene, detail(key=key, title=title, text=text), key)
        world.review(ADMIN, key + ":review", scene, proposed["id"], "approve", "Scoped fixture.")
        committed = world.confirm(ADMIN, key + ":confirm", scene, proposed["id"])
        assert world.confirm(ADMIN, key + ":confirm", scene, proposed["id"]) == committed
        disclosed = world.disclose(
            ADMIN, key + ":disclose", scene, committed["id"], text, recipients
        )
        return request, proposed, committed, disclosed["reference_ids"][0]

    refusal = words(
        context, hearing, "no-name", OTHER, "Do not use my name.", (handler, passed_over)
    )
    _, _, slot, booked = file(
        hearing,
        "one-hearing-slot",
        "Single slot",
        "The one slot is booked for the equipment request, not the privacy complaint.",
        (handler, sponsored, passed_over),
    )
    assert slot["canon_committed"]
    interval = new_scene(observer, 901)
    carry(context, hearing, interval, (booked, refusal))
    alternate_ask = words(
        context,
        interval,
        "own-venture",
        OTHER,
        "I'll ask the records clerk about an anonymous written route.",
        (passed_over,),
    )
    assert alternate_ask not in context.build(PLAYER, interval, actor=sponsored).model_dump_json()

    desk = new_scene(observer, 902, 901)
    carry(context, interval, desk, (alternate_ask,), "carry-own-venture")
    clerk = ActorRef(kind="npc", entity="records-clerk")
    npc_roles = NpcRoleService(world.world)
    invitation = npc_roles.offer(
        ADMIN,
        "offer-clerk",
        state(game).revision,
        Npc(
            id=clerk.entity,
            name="Risa",
            jobs=("guard",),
            detail="Won't reopen the full hearing docket.",
            controller=PLAYER.user_id,
            cell=(0, 0),
        ),
    )
    npc_roles.respond(PLAYER, "accept-clerk", invitation["id"], state(game).revision, "accept")
    casting = CastService(ActorService(world.world.missions))
    for owner, actor in (
        (PLAYER, clerk),
        (PLAYER, sponsored),
        (OTHER, passed_over),
        (ADMIN, handler),
    ):
        current = casting.view(owner, 902)
        if any(role["ref"] == actor.model_dump(mode="json") for role in current["roles"]):
            continue
        casting.change(
            owner,
            "clerk-cast:" + actor.kind + ":" + actor.entity,
            902,
            current["game_revision"],
            current["cast_revision"],
            "join",
            actor,
        )
    _, petition = send(
        observer, desk, "request-clerk", "Can I file a note without naming the witness?", OTHER
    )
    reactions = DirectorReactionService(context)
    request = reactions.open(ADMIN, "clerk-open", desk, clerk, petition.source_id)
    clerk_packet = reactions.packet(ADMIN, desk, request["id"])
    assert "Do not use my name." not in str(clerk_packet)
    response = "I can file it without names." if grant else "This docket cannot accept that note."
    suggested = reactions.propose(
        ADMIN,
        "clerk-proposal",
        desk,
        request["id"],
        ReactionProposal(
            request_id=request["id"],
            kind="COMPROMISE" if grant else "REFUSE",
            text=response,
            rationale="The clerk protects the scope of the docket.",
        ),
    )
    with pytest.raises(WorkflowError, match="REACTION_NOT_OWNED"):
        reactions.review(OTHER, "not-clerk", desk, suggested["id"], "approve", "No proxy.")
    reviewed = reactions.review(
        PLAYER, "clerk-review", desk, suggested["id"], "approve", "Independent controller."
    )
    assert reviewed["publication"] == "private_review_only"
    assert not reviewed["effects_applied"]
    outcome = (
        "An anonymous written submission is available at the records slot."
        if grant
        else "The records slot cannot accept an anonymous submission."
    )
    _, proposed, committed, proof = file(
        desk, "anonymous-records-slot", "File route", outcome, (passed_over,)
    )
    with observer.store.engine.connect() as c:
        real, _ = world._prove_commit(c, desk, committed["id"])
        assert real["proposal_id"] == proposed["id"]
        native_id = real["native_event"]
    final = new_scene(observer, 903, 902)
    links = carry(context, desk, final, (proof,), "carry-records-outcome")
    observer.store.engine.dispose()
    context = DirectorContextService(observer)
    service = DirectorDossierService(context)
    option = DecisionEvidence(
        key="anonymous-records-slot",
        kind="route",
        status="available" if grant else "unavailable",
        reference=links["references"][proof],
    )
    dossier(context, final, passed_over, OTHER, 0, (option,), "later-reconsider")
    packet = service.role_packet(OTHER, final, passed_over)
    assert packet.state.decision_evidence == (option,)
    for owner, role in ((ADMIN, handler), (PLAYER, sponsored)):
        assert outcome not in service.role_packet(owner, final, role).model_dump_json()
    with observer.store.engine.connect() as c:
        reopened, _ = world._prove_commit(c, desk, committed["id"])
        trace = trace_tools.DecisionTrace(
            evidence=packet.source_refs,
            cited=(option.reference,),
            proposed={"route": "written submission"},
            proposal=proposed["id"],
            review=proposed["id"] + ":review",
            receipt=native_id,
            reopened=reopened["native_event"],
            actual={"route": option.status},
        )
        assert trace.evidence_lane == "scripted"
        attempt = FictionBeat(
            own_action="I approach the records slot.",
            uses=ActionUse(key=option.key, reference=option.reference),
        )
        unchanged = state(game).model_dump_json()
        if grant:
            ActivityFiction(context).check_use(c, final, passed_over, attempt)
        else:
            with pytest.raises(WorkflowError, match="FICTION_ACTION_UNAVAILABLE"):
                ActivityFiction(context).check_use(c, final, passed_over, attempt)
        assert state(game).model_dump_json() == unchanged


def test_private_witness_does_not_follow_a_late_cast_or_a_shared_account(routed):
    from girlframe.engine.m3_actor_state import ActorRef
    from girlframe.engine.m3_world_state import Npc
    from girlframe.services.m3_actors import ActorService
    from girlframe.services.m3_cast import CastService
    from girlframe.services.m3_npc_roles import NpcRoleService

    observer, context, scene, game, _ = routed
    handler, witness = roles(observer, scene)
    world, commit = established(routed)
    observation = world.disclose(ADMIN, "witness-only", scene, commit["id"], VISIBLE, (witness,))
    original = observation["reference_ids"][0]
    with observer.store.engine.connect() as c:
        other = observer._authorize_input(c, OTHER, scene, "pilot")[2]
    assert (
        original in DirectorDossierService(context).role_packet(PLAYER, scene, witness).source_refs
    )
    assert (
        original not in DirectorDossierService(context).role_packet(OTHER, scene, other).source_refs
    )
    assert (
        original
        not in DirectorDossierService(context).role_packet(ADMIN, scene, handler).source_refs
    )

    people = NpcRoleService(world.world)
    # One character is a separate controller's late arrival, the other shares the
    # witness's account. Neither was the original witnessing incarnation.
    late = ActorRef(kind="npc", entity="late-mirror")
    shared = ActorRef(kind="npc", entity="same-account-mirror")
    casting = CastService(ActorService(world.world.missions))
    for owner, actor in ((OTHER, late), (PLAYER, shared)):
        offer = people.offer(
            ADMIN,
            actor.entity + ":offer",
            state(game).revision,
            Npc(
                id=actor.entity,
                name=actor.entity,
                jobs=("guard",),
                detail="Arrived after the earlier incident.",
                controller=owner.user_id,
                cell=(0, 0),
            ),
        )
        people.respond(owner, actor.entity + ":accept", offer["id"], state(game).revision, "accept")
        view = casting.view(owner, 900)
        casting.change(
            owner,
            actor.entity + ":join",
            900,
            view["game_revision"],
            view["cast_revision"],
            "join",
            actor,
        )
    service = DirectorDossierService(context)
    assert original not in service.role_packet(OTHER, scene, late).source_refs
    assert original not in service.role_packet(PLAYER, scene, shared).source_refs


def test_current_custody_does_not_treat_a_superseded_world_fact_as_live(routed):
    from test_director_worldbuilding import detail, propose

    observer, context, scene, _, _ = routed
    handler, pilot = roles(observer, scene)
    world, old = established(routed)
    proof = world.disclose(
        ADMIN, "earlier-key-custody", scene, old["id"], VISIBLE, (handler, pilot)
    )["reference_ids"][0]
    first = DecisionEvidence(key="relay-key", kind="custody", status="accepted", reference=proof)
    dossier(context, scene, pilot, PLAYER, 0, (first,), "first-key")
    text = "The maintenance Pilot now holds the key. The old hook is empty."
    _, proposal, _ = propose(
        world,
        scene,
        detail(key="relay-key", text=text, supersedes=old["native"]["id"]),
        "key-changes-owner",
    )
    world.review(ADMIN, "review-key", scene, proposal["id"], "approve", "Verified change.")
    committed = world.confirm(ADMIN, "key-owner-commit", scene, proposal["id"])
    assert committed["canon_committed"]
    service = DirectorDossierService(context)
    # Proven past was not erased, but is no longer presented as present custody.
    packet = service.role_packet(PLAYER, scene, pilot)
    assert proof in packet.source_refs and not packet.state.decision_evidence
    updated = world.disclose(ADMIN, "accepted-key", scene, committed["id"], text, (pilot,))[
        "reference_ids"
    ][0]
    revised = first.model_copy(update={"reference": updated})
    dossier(context, scene, pilot, PLAYER, 1, (revised,), "retrieve-current-custody")
    observer.store.engine.dispose()
    packet = DirectorDossierService(DirectorContextService(observer)).role_packet(
        PLAYER, scene, pilot
    )
    assert packet.state.decision_evidence == (revised,)
    assert next(ref for ref in packet.context.references if ref.id == updated).text.endswith(text)
    assert updated not in context.build(ADMIN, scene, actor=handler).model_dump_json()


def test_masked_scorecard_leaves_unseen_dimensions_blank():
    score = trace_tools.scorecard
    row = score("cut", "A", {"I": (0, "T8"), "S": (2, "T10, N3")})
    assert row["Observed"] == "2/4" and row["R"] == ""
    assert score("cut", "B", {})["Observed"] == ""
    with pytest.raises(ValueError, match="alternative"):
        score("cut", "B", {"R": (2, "T8")})
    with pytest.raises(ValueError, match="evidence"):
        score("cut", "B", {"V": (1, "")})


def test_relationship_payoff_needs_a_later_independent_choice_with_a_live_alternative():
    from dataclasses import replace

    later = trace_tools.DecisionTrace(
        evidence=("prior",),
        cited=("prior",),
        proposed={},
        proposal="request",
        review="review",
        receipt="filed",
        reopened="filed",
        actual={"access": "redacted"},
        evidence_lane="independent",
    )

    def score(trace, options):
        return trace_tools.scorecard(
            "masked",
            "A",
            {"R": (2, "E4, E37")},
            later=trace,
            prior_reference="prior",
            feasible=options,
            chosen="redacted",
            alternative="named",
        )

    both = ("redacted", "named")
    assert score(later, both)["Observed"] == "2/2"
    for trace, options in (
        (later, ("redacted",)),
        (replace(later, cited=()), both),
        (replace(later, evidence_lane="scripted"), both),
        (replace(later, reopened=None), both),
    ):
        with pytest.raises(ValueError, match="alternative"):
            score(trace, options)
