"""Private Activity invitations use the original completed Harpy Flirt."""

import pytest
from specialist_work import SpecialistWork
from test_harpy_flirt import CANARY, prepared, questions, start_native
from test_ledger import ADMIN, OTHER, PLAYER
from test_ledger import ledger as ledger
from test_m2_game import state, tick
from test_specialist_work import file

from girlframe.engine.m3_actor_bonds import current_ref
from girlframe.services.m3_harpy_intimacy import RULE, HarpyIntimacyService, put, records
from girlframe.services.onboarding import WorkflowError

ROOMS = {900: ("relay", "Relay ward")}


def invite_cards(work):
    return [x for x in work.list(PLAYER)["work"] if x["kind"] == "advancement_invite"]


def allow_fixture(ledger):
    # Simulate an independently approved source only in this synthetic store.
    policy = ledger.policy.m3_approval
    ledger.policy = ledger.policy.model_copy(
        update={"m3_approval": policy.model_copy(update={"activity_specialist_rules": {RULE}})}
    )


def test_harpy_invitation_requires_exact_completed_flirt_and_separate_consent(ledger):
    _, game, _, actor, worker, gateway = prepared(ledger)
    work = SpecialistWork(game, ROOMS)
    action = start_native(game, actor, worker, gateway)
    allow_fixture(ledger)
    assert not invite_cards(work)
    questions(game)
    tick(worker, gateway, 5)
    (card,) = invite_cards(work)
    identity = card["id"]
    with pytest.raises(WorkflowError):
        work.read(OTHER, card["kind"], identity)
    with pytest.raises(WorkflowError):
        SpecialistWork(game).read(PLAYER, card["kind"], identity)
    invitation = work.read(PLAYER, card["kind"], identity)
    assert CANARY not in str(invitation)
    assert [x[0] for x in invitation["operations"][0]["fields"][0]["options"]] == [action]
    with pytest.raises(WorkflowError):
        file(work, PLAYER, invitation, "file", source="unrelated")
    result = file(work, PLAYER, invitation, "file", source=action)
    (case,) = records(state(game))
    assert case.id == result["id"] and case.flirt == action
    assert case.girl == current_ref(state(game), OTHER.user_id)
    assert case.phase == "consent" and not case.consent and not case.action
    assert not invite_cards(work)
    ledger.engine.dispose()
    reopened = SpecialistWork(game, ROOMS)
    with pytest.raises(WorkflowError):
        reopened.read(ADMIN, "advancement_private", case.id)
    review = reopened.read(OTHER, "advancement_private", case.id)
    assert action not in str(review) and CANARY not in str(review)
    with pytest.raises(WorkflowError):
        file(reopened, PLAYER, review, "file", choice="accept")
    file(reopened, OTHER, review, "file", choice="accept")
    escape = reopened.read(OTHER, "advancement_private", case.id)
    file(reopened, OTHER, escape, "file", choice="withdraw")
    (ended,) = records(state(game))
    assert ended.phase == "complete" and ended.flirt == action and ended.consent
    assert not invite_cards(reopened)
    with pytest.raises(WorkflowError, match="unused"):
        HarpyIntimacyService(game).offer(
            PLAYER, "reuse", 900, actor, state(game).revision, case.girl.token, flirt=action
        )
    assert game.dice.calls == 1


def test_unbound_native_invitation_cannot_borrow_proof_from_a_later_flirt(ledger):
    _, game, _, actor, worker, gateway = prepared(ledger)
    allow_fixture(ledger)
    service = HarpyIntimacyService(game)
    canon = state(game)
    target = current_ref(canon, OTHER.user_id).token
    service.offer(PLAYER, "legacy", 900, actor, canon.revision, target)
    action = start_native(game, actor, worker, gateway)
    questions(game)
    tick(worker, gateway, 5)
    (case,) = records(state(game))
    work = SpecialistWork(game, ROOMS)
    original = work.read(OTHER, "advancement_private", case.id)
    assert original["operations"][0]["fields"][0]["options"] == [["decline", "Decline"]]
    with pytest.raises(WorkflowError):
        file(work, OTHER, original, "file", choice="accept")
    with ledger.transaction() as connection:
        canon = state(game)
        put(canon, case.model_copy(update={"flirt": action}))
        game.event(connection, ADMIN.user_id, "mismatch", "synthetic.mismatch", canon)
    with pytest.raises(WorkflowError, match="original invitation"):
        service.respond(OTHER, "bad", case.id, state(game).revision, "consent", "accept")
    assert not records(state(game))[0].consent


@pytest.mark.parametrize("accept", [False, True])
def test_changed_receipt_blocks_progress_but_preserves_private_exit(ledger, accept):
    _, game, _, actor, worker, gateway = prepared(ledger)
    work = SpecialistWork(game, ROOMS)
    action = start_native(game, actor, worker, gateway)
    questions(game)
    tick(worker, gateway, 5)
    assert not invite_cards(work)
    allow_fixture(ledger)
    service = HarpyIntimacyService(game)
    canon = state(game)
    target = current_ref(canon, OTHER.user_id).token
    args = PLAYER, "original", 900, actor, canon.revision, target
    original = service.offer(*args, flirt=action)
    assert service.offer(*args, flirt=action) == original
    identity = original["id"]
    if accept:
        service.respond(OTHER, "consent", identity, state(game).revision, "consent", "accept")
    with ledger.transaction() as connection:
        row = game.action(connection, action)
        row["data"]["receipt"]["pre_total"] += 1
        game.save_action(connection, row)
    ledger.engine.dispose()
    review = work.read(OTHER, "advancement_private", identity)
    choice = "withdraw" if accept else "decline"
    assert review["operations"][0]["fields"][0]["options"] == [[choice, choice.title()]]
    with pytest.raises(WorkflowError, match="original invitation"):
        service.respond(
            OTHER,
            "blocked",
            identity,
            state(game).revision,
            "escape" if accept else "consent",
            "stay" if accept else "accept",
        )
    if accept:
        import asyncio

        from test_harpy_flirt import submit_form

        from girlframe.discord_adapter.m3_harpy_intimacy import open_intimacy_choice

        asyncio.run(
            submit_form(
                OTHER,
                lambda click: open_intimacy_choice(click, service, identity),
                dict(choice=(choice,)),
                93728,
            )
        )
    else:
        file(work, OTHER, review, "file", choice=choice)
    (case,) = records(state(game))
    assert case.phase == "complete" and not case.ruling and game.dice.calls == 1
