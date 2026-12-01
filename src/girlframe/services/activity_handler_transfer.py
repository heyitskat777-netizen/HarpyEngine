"""Reviewed Activity appointment without migrating a Handler character or authority."""

import hashlib
import json
from dataclasses import asdict, dataclass
from typing import Any

import sqlalchemy as sa
from sqlalchemy import Connection

from girlframe.database import tables as t
from girlframe.engine.m2 import GameState
from girlframe.engine.session_zero import SessionZero
from girlframe.services.campaign_difficulty import (
    BOUND_FACILITATOR,
    bound_facilitator,
    historical_mission,
    opening,
    review_facilitator,
)
from girlframe.services.handler_setup import HandlerService
from girlframe.services.m2_game import GameService
from girlframe.services.m2_state import load_state
from girlframe.services.m3_handler_creation import AGREEMENT, KIND, NPC_AGREEMENT
from girlframe.services.onboarding import OnboardingStore, WorkflowError
from girlframe.services.read_only_bot import GuildViewer
from girlframe.services.session_zero import EVENT, SessionZeroService

TRANSFER = "activity.prezero_handler_transferred"


@dataclass(frozen=True)
class HandlerTransfer:
    campaign: str
    previous: int | None
    nominee: int
    setup_revision: int
    worksheet_revision: int
    game_revision: int
    facilitator: int | None
    resets: tuple[str, ...]
    blockers: tuple[str, ...]

    def fingerprint(self) -> str:
        return hashlib.sha256(json.dumps(asdict(self), sort_keys=True).encode()).hexdigest()


class ActivityHandlerTransfer:
    def __init__(self, store: OnboardingStore):
        self.store = store
        self.handler = HandlerService(store)
        self.zero = SessionZeroService(store)
        self.game = GameService(store)

    def _work(self, c: Connection, handler: int | None) -> tuple[bool, bool]:
        if handler is None:
            return False, False
        work = t.m3["m3_required_work"]
        latest = (
            sa.select(work.c.id, sa.func.max(work.c.revision).label("revision"))
            .where(work.c.campaign_id == self.store.campaign_id)
            .group_by(work.c.id)
            .subquery()
        )
        rows = c.execute(
            sa.select(work.c.kind, work.c.owner_id)
            .join(latest, sa.and_(work.c.id == latest.c.id, work.c.revision == latest.c.revision))
            .where(
                work.c.campaign_id == self.store.campaign_id,
                work.c.state.in_(("pending", "submitted", "awaiting_effect")),
                sa.or_(
                    work.c.owner_id == str(handler),
                    sa.and_(
                        work.c.kind.in_((AGREEMENT, NPC_AGREEMENT)),
                        work.c.subject_id == str(handler),
                    ),
                ),
            )
        )
        draft = pending = False
        for kind, owner in rows:
            if kind == KIND and owner == str(handler):
                draft = True  # The old appointment's workbook, not a submitted decision.
            else:
                pending = True
        return draft, pending

    def _review(
        self, c: Connection, nominee: int, worksheet: SessionZero, game: GameState
    ) -> HandlerTransfer:
        campaign = self.store.campaign_id
        revision, setup = self.handler.current(c)
        old = setup.handler_id
        facilitator = review_facilitator(c, self.store)
        draft, pending = self._work(c, old)
        resets = [
            label
            for present, label in (
                (setup.mentors, "Draft Mentor nominations"),
                (setup.status_order, "Draft Status assignments (committed ranks stay)"),
                (
                    setup.creation_rulings_explicit or setup.creation_rulings is not None,
                    "Handler creation rulings (host-approved defaults still apply)",
                ),
                (setup.late_wings, "Draft late Wing placements"),
                (setup.starting_bond_test_bypasses, "Starting-Bond test bypasses"),
                (setup.princess_exceptions, "Princess starting Status exceptions"),
                (draft, "The former Handler's creation draft will not carry over"),
                (
                    worksheet.handler is not None
                    or worksheet.proposal
                    or worksheet.approvals
                    or worksheet.handler_approval,
                    "Session Zero Handler profile, proposal and approvals",
                ),
                (
                    worksheet.plan_proposal or worksheet.plan_approvals,
                    "Session Zero plan approval (review the plan again with the new Handler)",
                ),
                (worksheet.starting_status, "Worksheet Status selection (committed ranks stay)"),
                (
                    worksheet.facilitator == nominee and worksheet.facilitator_only,
                    "Facilitator-only seat becomes a combined Handler and Facilitator seat",
                ),
            )
            if present
        ]
        blockers = []
        if opening(c, campaign) is not None or historical_mission(c, campaign):
            blockers.append("Session Zero has opened or mission play has begun.")
        if (
            nominee == old
            or not self.handler._member(c, nominee)
            or nominee == self.store.policy.application_id
        ):
            blockers.append("Choose a different, active human enrolled in this campaign.")
        elif worksheet.members and nominee not in worksheet.members:
            blockers.append("Add the nominee to the current Session Zero group first.")
        if self.game.pending_actions(c) or any(
            play.state in ("pending", "awaiting_effect") for play in game.handler_plays
        ):
            blockers.append("Finish or recover the in-flight Play first.")
        if pending or any(
            obligation.owner == old and obligation.state == "pending"
            for obligation in game.obligations
        ):
            blockers.append("Resolve the former Handler's pending decisions and agreements first.")
        if (
            game.handler not in (None, old)
            or game.handler_persona is not None
            or game.handler_archives
            or game.handler_heat
            or game.handler_tags
            or game.handler_consequences
            or game.handler_injuries
        ):
            blockers.append(
                "Existing Handler gameplay or a filed persona needs native replacement."
            )
        if any(str(nominee) in pair.split(":") and depth for pair, depth in game.bonds.items()):
            blockers.append("Recover the nominee's legacy numeric Bonds before adding a role.")
        return HandlerTransfer(
            campaign,
            old,
            nominee,
            revision,
            worksheet.revision,
            game.revision,
            facilitator,
            tuple(resets),
            tuple(blockers),
        )

    def preview(self, viewer: GuildViewer, nominee: int) -> HandlerTransfer:
        self.store.administrator(viewer)
        with self.store.engine.connect() as c:
            c.exec_driver_sql("BEGIN")
            if not self.store._binding_matches(c):
                raise WorkflowError("The recorded campaign is unavailable.")
            worksheet = self.zero._latest(c)
            game = load_state(c, self.store.campaign_id)
            return self._review(c, nominee, worksheet, game)

    def confirm(self, viewer: GuildViewer, key: str, reviewed: HandlerTransfer) -> dict[str, Any]:
        if reviewed.campaign != self.store.campaign_id or reviewed.blockers:
            raise WorkflowError("A current, unblocked review is required.")

        def recheck(c: Connection) -> None:
            worksheet = self.zero._latest(c)
            game = load_state(c, self.store.campaign_id)
            current = self._review(c, reviewed.nominee, worksheet, game)
            if current != reviewed:
                raise WorkflowError("The Handler transfer changed. Review the current setup again.")
            evidence = {
                "previous": reviewed.previous,
                "nominee": reviewed.nominee,
                "reviewed_setup_revision": reviewed.setup_revision,
                "reviewed_worksheet_revision": reviewed.worksheet_revision,
                "reviewed_game_revision": reviewed.game_revision,
                "reviewed_source": reviewed.fingerprint(),
            }
            if game.handler is not None:
                game.handler = reviewed.nominee
                self.game.event(
                    c, viewer.user_id, key, TRANSFER, game, event_index=1, review=evidence
                )
            else:
                self.store._audit(
                    c, viewer.user_id, key, TRANSFER, {"review": evidence}, event_index=1
                )
            if worksheet.revision:
                new = worksheet.model_copy(
                    update={
                        "revision": worksheet.revision + 1,
                        "handler": None,
                        "proposal": None,
                        "approvals": (),
                        "handler_approval": None,
                        "plan_proposal": None,
                        "plan_approvals": (),
                        "starting_status": None,
                        "facilitator_only": worksheet.facilitator_only
                        and worksheet.facilitator != reviewed.nominee,
                    }
                )
                self.store._audit(
                    c,
                    viewer.user_id,
                    key,
                    EVENT,
                    new.model_dump(mode="json"),
                    event_index=2,
                    ruleset_version="session-zero-v1",
                )
            # Preserve an approved appointment when its earlier plan is superseded.
            if reviewed.facilitator is not None and reviewed.facilitator != bound_facilitator(
                c, self.store.campaign_id
            ):
                self.store._audit(
                    c,
                    viewer.user_id,
                    key,
                    BOUND_FACILITATOR,
                    {
                        "facilitator": reviewed.facilitator,
                        "preserved_from_plan": worksheet.plan_proposal,
                    },
                    event_index=3,
                )

        return self.handler.appoint(
            viewer,
            key,
            reviewed.setup_revision,
            reviewed.nominee,
            apply_check=recheck,
            reviewed_source=reviewed.fingerprint(),
        )
