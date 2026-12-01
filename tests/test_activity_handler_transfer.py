"""Native reviewed appointment and canonical pre-opening safeguards."""

import pytest
from test_ledger import ADMIN, PLAYER
from test_ledger import ledger as ledger
from test_m2_game import setup_game, start, state

from girlframe.services.activity_handler_transfer import TRANSFER, ActivityHandlerTransfer
from girlframe.services.m3_handler_creation import AGREEMENT
from girlframe.services.onboarding import WorkflowError
from girlframe.services.read_only_bot import GuildViewer

NEXT = GuildViewer(43, 200, True, False)


def test_transfer_keeps_activated_pilot_sheets_rank_and_saved_history(ledger):
    game, _, _, _ = setup_game(ledger)
    ledger.join(NEXT, "incoming-handler")
    transfer = ActivityHandlerTransfer(ledger)
    before = state(game)
    with ledger.engine.connect() as connection:
        assert transfer.handler.current(connection)[1].status_order
    reviewed = transfer.preview(ADMIN, NEXT.user_id)
    assert not reviewed.blockers
    assert any("Draft Status assignments" in item for item in reviewed.resets)
    assert state(game) == before
    first = transfer.confirm(ADMIN, "prezero-transfer", reviewed)
    assert transfer.confirm(ADMIN, "prezero-transfer", reviewed) == first
    with pytest.raises(WorkflowError, match="STALE_REVISION"):
        transfer.confirm(ADMIN, "fresh-key-for-stale-review", reviewed)
    ledger.engine.dispose()
    after = state(game)
    assert after == before.model_copy(
        update={"handler": NEXT.user_id, "revision": before.revision + 1}
    )
    assert transfer.handler.roster(NEXT)["revision"] == first["revision"]
    with pytest.raises(WorkflowError, match="explicitly appointed"):
        transfer.handler.roster(ADMIN)
    with ledger.engine.connect() as connection:
        events = connection.exec_driver_sql(
            "SELECT COUNT(*) FROM events WHERE campaign_id=? AND kind=?",
            (ledger.campaign_id, TRANSFER),
        )
        assert events.scalar_one() == 1


def test_queued_native_play_blocks_unchanged_appointment(ledger):
    game, _, _, _ = setup_game(ledger)
    ledger.join(NEXT, "incoming-handler")
    transfer = ActivityHandlerTransfer(ledger)
    reviewed = transfer.preview(ADMIN, NEXT.user_id)
    assert not reviewed.blockers
    start(game)
    assert any("in-flight Play" in item for item in transfer.preview(ADMIN, NEXT.user_id).blockers)
    with pytest.raises(WorkflowError, match="Review the current setup"):
        transfer.confirm(ADMIN, "before-play-review", reviewed)
    assert transfer.handler.roster(ADMIN)


def test_pending_linked_handler_decision_is_not_inherited(ledger):
    from girlframe.services.m3_work import related

    _, _, _, _ = setup_game(ledger)
    ledger.join(NEXT, "incoming-handler")
    transfer = ActivityHandlerTransfer(ledger)
    unblocked = transfer.preview(ADMIN, NEXT.user_id)
    with ledger.transaction() as connection:
        source = ledger._audit(connection, ADMIN.user_id, "pending", "synthetic.agreement", {})
        related(
            connection,
            ledger,
            {"campaign_id": ledger.campaign_id, "campaign_context": True},
            "synthetic-pending-handler-agreement",
            PLAYER.user_id,
            ADMIN.user_id,
            AGREEMENT,
            {"decision": "pending"},
            source,
        )
    blocked = transfer.preview(ADMIN, NEXT.user_id)
    assert any("pending decisions and agreements" in item for item in blocked.blockers)
    with pytest.raises(WorkflowError, match="Review the current setup"):
        transfer.confirm(ADMIN, "pending-confirm", unblocked)
    assert transfer.handler.roster(ADMIN)
