"""Managed Activity Handler approval is owned by one current appointment."""

from dataclasses import replace

import pytest
from test_ledger import ADMIN, OTHER, PLAYER
from test_ledger import ledger as ledger
from test_session_zero import FACILITATOR, PROFILE, approve, group

from girlframe.engine.campaign_opening import Opening
from girlframe.services import campaign_difficulty
from girlframe.services.activity_session_zero import SessionZeroDesk
from girlframe.services.m2_game import GameService
from girlframe.services.onboarding import OnboardingStore, WorkflowError
from girlframe.services.p1_facilitator import FacilitatorService
from girlframe.services.session_zero import EVENT, SessionZeroService


@pytest.fixture
def proposal(ledger):
    for viewer in (ADMIN, PLAYER, OTHER, FACILITATOR):
        ledger.join(viewer, f"join-{viewer.user_id}")
    legacy = SessionZeroService(ledger)
    identity = group(legacy)
    managed = OnboardingStore(ledger.engine, ledger.policy, ledger.clock, managed_activity=True)
    service = SessionZeroService(managed)
    return legacy, service, identity


def test_legacy_votes_and_draft_plan_do_not_authorize_a_handler(proposal, ledger):
    legacy, service, identity = proposal
    approve(legacy, identity)
    legacy.handler.appoint(ADMIN, "legacy-appointment", 0, ADMIN.user_id)
    legacy.goals(
        ADMIN,
        "legacy-draft-plan",
        legacy.view(ADMIN)["revision"],
        "Watch the bridge.",
        facilitator=OTHER.user_id,
    )
    assert legacy.view(ADMIN)["approved"] and not legacy.view(ADMIN)["plan_approved"]
    view = service.view(ADMIN)
    assert not view["approved"] and view["handler_ready"] is None
    assert view["handler_review"] == {
        "status": "unassigned",
        "can_decide": False,
        "appointment": None,
    }
    for viewer in (ADMIN, PLAYER, OTHER):
        with pytest.raises(WorkflowError, match="Assign a named Facilitator"):
            service.decide(
                viewer, f"wrong-{viewer.user_id}", identity, approve=True, appointment="unassigned"
            )
    with ledger.transaction() as c:
        bound = ledger._audit(
            c,
            ADMIN.user_id,
            "activity-bind",
            campaign_difficulty.BOUND_FACILITATOR,
            {"facilitator": ADMIN.user_id},
        )
    assert not service.view(ADMIN)[
        "approved"
    ]  # Even the Facilitator's old group vote was not this.
    decision = dict(approve=True, appointment=bound)
    saved = service.decide(ADMIN, "actual-approval", identity, **decision)
    assert service.decide(ADMIN, "actual-approval", identity, **decision) == saved
    restored = SessionZeroDesk(SessionZeroService(service.store), 900)
    player = restored.read(PLAYER, "session-zero")
    assert player["handler_ready"] == str(ADMIN.user_id)
    assert player["profile"] == {
        "member": str(ADMIN.user_id),
        "control": "player",
        "source": "handler_sheet",
        "sheet": {"status": "unfiled"},
    }
    assert restored.read(OTHER, "session-zero")["handler_review"]["status"] == "approved"
    assert restored.read(ADMIN, "session-zero")["plan_approvals"] == 0


def test_approval_rechecks_proposal_and_appointment_and_scopes_outside_reviewer(proposal, ledger):
    _, service, identity = proposal
    rulings = FacilitatorService(GameService(ledger))
    first = rulings.configure(ADMIN, "assign-reviewer", "user", FACILITATOR.user_id)["event"]
    own = service.view(FACILITATOR)
    assert own["handler_review"]["can_decide"] and own["handler_review"]["appointment"] == first
    assert not own["in_group"] and own["profile"]["name"] == PROFILE.name
    assert "sheets" not in own and "own_notes" not in own and "goals" not in own
    with pytest.raises(WorkflowError, match="Only the assigned Facilitator"):
        service.decide(ADMIN, "owner-cannot-vote", identity, approve=True, appointment=first)
    with pytest.raises(WorkflowError, match="Only members"):
        service.activity_worksheet(FACILITATOR, own["revision"])
    first_intent = dict(approve=True, appointment=first)
    service.decide(FACILITATOR, "fac-accepts", identity, **first_intent)
    assert service.view(PLAYER)["approved"]

    second = rulings.configure(ADMIN, "change-reviewer", "user", PLAYER.user_id)["event"]
    assert not service.view(OTHER)["approved"]
    with pytest.raises(WorkflowError, match="Only the assigned Facilitator"):
        service.decide(FACILITATOR, "fac-accepts", identity, **first_intent)
    with pytest.raises(WorkflowError, match="STALE_FACILITATOR"):
        service.decide(PLAYER, "copied-form", identity, **first_intent)
    with pytest.raises(WorkflowError, match="Facilitator-approved"):
        service.appoint(ADMIN, "premature-appoint", 0, identity, ADMIN.user_id)

    current = service.view(OTHER)
    service.propose(
        OTHER,
        "replace-proposal",
        current["revision"],
        PROFILE.model_copy(update={"personality": "Keeps one hand free."}),
    )
    current = service.view(PLAYER)
    newest = current["proposal"]
    with pytest.raises(WorkflowError, match="STALE_PROPOSAL"):
        service.decide(PLAYER, "stale-proposal", identity, approve=True, appointment=second)
    service.decide(PLAYER, "new-auth", newest, approve=True, appointment=second)
    assert service.view(OTHER)["approved"]
    service.decide(PLAYER, "withdraw", newest, approve=False, appointment=second)
    assert not service.view(OTHER)["approved"]
    service.decide(PLAYER, "refile", newest, approve=True, appointment=second)

    # Returning to the same person is a new appointment. Their prior consent is not revived.
    rulings.configure(ADMIN, "move-away", "user", FACILITATOR.user_id)
    third = rulings.configure(ADMIN, "move-back", "user", PLAYER.user_id)["event"]
    assert third != second and not service.view(OTHER)["approved"]
    service.decide(PLAYER, "accept-new-appointment", newest, approve=True, appointment=third)
    assert service.appoint(ADMIN, "reviewed-appoint", 0, newest, ADMIN.user_id)["revision"] == 1


def test_legacy_role_recipient_cannot_replace_a_named_person(proposal, ledger):
    _, service, identity = proposal
    with ledger.transaction() as c:
        ledger._audit(
            c,
            ADMIN.user_id,
            "original-binding",
            campaign_difficulty.BOUND_FACILITATOR,
            {"facilitator": ADMIN.user_id},
        )
    assert service.view(ADMIN)["handler_review"]["can_decide"]
    role = 333
    event = FacilitatorService(GameService(ledger)).configure(
        ADMIN,
        "legacy-role",
        "role",
        role,
    )["event"]
    member = replace(PLAYER, role_ids=frozenset({role}))
    assert service.view(ADMIN)["handler_review"]["status"] == "unassigned"
    for viewer in (ADMIN, member):
        assert not service.view(viewer)["handler_review"]["can_decide"]
        with pytest.raises(WorkflowError, match="Assign a named Facilitator"):
            service.decide(
                viewer,
                "role-is-not-a-person",
                identity,
                approve=True,
                appointment=event,
            )


def test_opened_legacy_campaign_keeps_its_handler_without_new_approval(proposal, ledger):
    legacy, service, identity = proposal
    approve(legacy, identity)
    legacy.appoint(ADMIN, "legacy-appointment", 0, identity, ADMIN.user_id)
    legacy.goals(ADMIN, "legacy-plan", legacy.view(ADMIN)["revision"], "Check the pump.")
    for pilot in (ADMIN, PLAYER, OTHER):
        legacy.decide_plan(
            pilot, f"plan-vote-{pilot.user_id}", legacy.view(ADMIN)["plan_proposal"], approve=True
        )
    # A legacy opening receipt represents a campaign that opened under the old policy.
    opened = Opening(
        scene="prior-introduction",
        channel=900,
        handler=ADMIN.user_id,
        audience=(1, 2, 3),
        plan=legacy.view(ADMIN)["plan_proposal"],
        goals="Check the pump.",
        difficulty="normal",
        introduction="The pump room is unlocked.",
        first_mission_day=3,
    )
    with ledger.transaction() as c:
        ledger._audit(
            c,
            ADMIN.user_id,
            "prior-opening",
            campaign_difficulty.EVENT,
            opened.model_dump(mode="json"),
        )
        bound = ledger._audit(
            c,
            ADMIN.user_id,
            "activity-bind",
            campaign_difficulty.BOUND_FACILITATOR,
            {"facilitator": ADMIN.user_id},
        )
        assert c.exec_driver_sql("SELECT COUNT(*) FROM events WHERE kind=?", (EVENT,)).scalar() > 0
    before = service.view(PLAYER)
    assert before["approved"] and before["handler_ready"] == ADMIN.user_id
    assert before["opening"]["scene"] == "prior-introduction" and before["plan_approved"]
    assert not before["handler_review"]["can_decide"]
    with pytest.raises(WorkflowError, match="already complete"):
        service.decide(ADMIN, "would-reopen", identity, approve=True, appointment=bound)
    ledger.engine.dispose()
    assert service.view(PLAYER) == before
