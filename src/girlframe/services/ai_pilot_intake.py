"""Register Activity AI seats and scope their native enrollment controls."""

import json
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
from sqlalchemy import Connection

from girlframe.database import tables as t
from girlframe.engine.ai_pilot_intake import (
    AI_PILOT_ROLE,
    ai_pilot_id,
    frame_kit,
    girl_kit,
    refresh_kit_descriptions,
)
from girlframe.engine.campaign_opening import PlannedAIPilot
from girlframe.engine.creation import CreationDraft
from girlframe.engine.drafts import DraftInput
from girlframe.engine.frame_setup import frame_setup
from girlframe.engine.session_zero import SessionZero
from girlframe.services.character_transfer import CharacterTransferService
from girlframe.services.creation import CreationService
from girlframe.services.m2_state import active, load_state
from girlframe.services.onboarding import WorkflowError
from girlframe.services.read_only_bot import GuildViewer

if TYPE_CHECKING:
    from girlframe.services.session_zero import SessionZeroService

REGISTERED = "character.ai_pilot_registered"


class AIPilotIntake:
    def __init__(self, zero: "SessionZeroService"):
        self.zero = zero
        self.store = zero.store

    def _can_control(self, c: Connection, viewer: GuildViewer, plan: SessionZero) -> bool:
        return (
            self.store.managed_activity
            and viewer.user_id in plan.members
            and plan.plan_approved
            and self.zero._active_group(c, plan)
            and self.zero.handler._member(c, viewer.user_id)
            and viewer.user_id == (plan.facilitator or self.zero._ready_handler(c, plan))
        )

    def seats(self, plan: SessionZero) -> dict[int, PlannedAIPilot]:
        return {
            ai_pilot_id(self.store.campaign_id, seat.callsign): seat
            for seat in (plan.seats.ai_pilots if plan.seats else ())
        }

    def registered(self, c: Connection) -> set[int]:
        return {
            int(owner)
            for owner in c.scalars(
                sa.select(t.members.c.user_id).where(
                    t.members.c.campaign_id == self.store.campaign_id,
                    t.members.c.active.is_(True),
                    t.members.c.role == AI_PILOT_ROLE,
                )
            )
        }

    def starting_bond_targets(self, c: Connection) -> tuple[str, dict[int, PlannedAIPilot]]:
        plan = self.zero._latest(c)
        registered = set(
            int(owner)
            for owner in c.scalars(
                sa.select(t.members.c.user_id).where(
                    t.members.c.campaign_id == self.store.campaign_id
                )
            )
        )
        return str(plan.plan_proposal or plan.revision), {
            owner: seat
            for owner, seat in self.seats(plan).items()
            if owner not in registered
            and 1 <= len(seat.callsign) <= 32
            and seat.callsign.casefold() != "recruit"
            and seat.portrayal
            and seat.portrayal.girl_playbook
            and seat.portrayal.frame_playbook
        }

    def register_bond_target(
        self, c: Connection, viewer: GuildViewer, key: str, owner: int, expected_plan: str
    ) -> None:
        plan, seats = self.starting_bond_targets(c)
        if plan != expected_plan or owner not in seats:
            raise WorkflowError("STALE_PLAN: reopen Starting Bonds to use the filed AI Pilot.")
        self._register(c, viewer, key, owner, seats[owner])

    def view(self, c: Connection, viewer: GuildViewer, plan: SessionZero) -> dict[str, Any]:
        registered = self.registered(c)
        state = load_state(c, self.store.campaign_id)
        return {
            "can_control": self._can_control(c, viewer, plan),
            "pilots": [
                {
                    "id": str(owner),
                    "callsign": pilot.callsign,
                    "registered": owner in registered,
                    "active": owner in registered and str(owner) in state.sheets,
                    "playbooks_filed": bool(
                        pilot.portrayal
                        and pilot.portrayal.girl_playbook
                        and pilot.portrayal.frame_playbook
                    ),
                }
                for owner, pilot in self.seats(plan).items()
            ],
        }

    def dossier(self, viewer: GuildViewer, owner: int) -> dict[str, Any]:
        with self.store.engine.connect() as c:
            c.exec_driver_sql("BEGIN")
            plan = self.zero._latest(c)
            self.zero._group_member(c, viewer, plan)
            if owner not in self.seats(plan) or owner not in self.registered(c):
                raise WorkflowError("Choose a registered AI Pilot from this campaign plan.")
            controls = self._can_control(c, viewer, plan)
            roster = self.zero.handler._roster(c) if controls else {}
            actor = (
                GuildViewer(owner, viewer.guild_id, True, False, ai_pilot=True)
                if controls
                else viewer
            )
            snapshot = CharacterTransferService(self.store).snapshot(
                actor, "owner" if controls else "public", owner, connection=c
            )
            result = snapshot.model_dump(mode="json")
            result["members"] = {
                member: roster[int(member)]["callsign"]
                for bond in snapshot.sheet.get("bonds", ())
                if (member := bond.get("counterpart_id", "")).isdecimal() and int(member) in roster
            }
            return result

    def _approved(self, c: Connection, viewer: GuildViewer, owner: int) -> PlannedAIPilot:
        self.store.guild_member(viewer)
        self.store._membership(c, viewer)
        plan = self.zero._latest(c)
        if not self._can_control(c, viewer, plan):
            raise WorkflowError("Only the approved AI Pilot controller can open this enrollment.")
        seat = self.seats(plan).get(owner)
        if seat is None:
            raise WorkflowError("Choose an AI Pilot on the current approved campaign plan.")
        return seat

    def actor(
        self, c: Connection, viewer: GuildViewer, owner: int, *, enrolling: bool = False
    ) -> GuildViewer:
        self._approved(c, viewer, owner)
        actor = GuildViewer(owner, viewer.guild_id, True, False, ai_pilot=True)
        self.store._membership(c, actor)
        if enrolling and active(c, self.store.campaign_id, owner):
            raise WorkflowError("Starting Bond setup is closed for this active AI Pilot.")
        return actor

    def _register(
        self, c: Connection, viewer: GuildViewer, key: str, owner: int, seat: PlannedAIPilot
    ) -> dict[str, Any]:
        portrayal = seat.portrayal
        if not portrayal or not portrayal.girl_playbook or not portrayal.frame_playbook:
            raise WorkflowError("File a Girl and Frame on this AI Pilot's campaign plan first.")
        if not 1 <= len(seat.callsign) <= 32 or seat.callsign.casefold() == "recruit":
            raise WorkflowError("Give the AI Pilot a unique callsign of up to 32 characters.")
        profile = DraftInput(
            callsign=seat.callsign,
            girl_playbook=portrayal.girl_playbook,
            frame_playbook=portrayal.frame_playbook,
        )
        roster = self.zero.handler._roster(c)
        if owner in roster:
            old = roster[owner]
            if owner not in self.registered(c) or any(
                old[k] != v for k, v in profile.model_dump(exclude={"notes"}).items()
            ):
                raise WorkflowError(
                    "The registered AI Pilot's name and playbooks are already on file."
                )
            return {"registered": True, "pilot": str(owner)}
        if any(row["callsign"].casefold() == seat.callsign.casefold() for row in roster.values()):
            raise WorkflowError("Choose a callsign that no other pilot in this campaign has filed.")
        actor = GuildViewer(owner, viewer.guild_id, True, False, ai_pilot=True)
        self.store._join_member(c, owner, role=AI_PILOT_ROLE)
        saved = self.store._save_draft_in_transaction(c, actor, 0, profile)
        event = self.store._audit(
            c,
            viewer.user_id,
            key + ":registration",
            REGISTERED,
            {"pilot": str(owner), "character_id": saved["id"]},
        )
        self.store._snapshot_draft(c, owner, event)
        draft = seat.creation
        if draft is None:
            recap = girl_kit(profile.girl_playbook, 0) | frame_kit(profile.frame_playbook, 0)
            draft = CreationDraft.model_validate_json(
                json.dumps(
                    recap
                    | {
                        "girl_playbook": profile.girl_playbook,
                        "frame_playbook": profile.frame_playbook,
                    }
                )
            )
        draft = refresh_kit_descriptions(draft).model_copy(
            update={"frame_setup": frame_setup(profile.frame_playbook)}
        )
        creation = CreationService(self.store)
        creation._authorize_save(c, actor, draft, None)
        creation._save_in_transaction(c, actor, key + ":kit", 0, saved["revision"], draft)
        return {"registered": True, "pilot": str(owner)}

    def register(self, viewer: GuildViewer, key: str, owner: int) -> dict[str, Any]:
        def authorize(c: Connection) -> None:
            self._approved(c, viewer, owner)

        return self.store._write(
            viewer,
            key,
            "character.ai_pilot_enroll",
            {"pilot": str(owner)},
            lambda c: self._register(c, viewer, key, owner, self._approved(c, viewer, owner)),
            authorize=authorize,
            auto_audit=False,
        )

    def register_approved(
        self, c: Connection, viewer: GuildViewer, key: str, plan: SessionZero
    ) -> None:
        if not self._can_control(c, viewer, plan):
            return
        registered = self.registered(c)
        for owner, pilot in self.seats(plan).items():
            if pilot.creation is not None and owner not in registered:
                self._register(c, viewer, f"{key}:ai:{owner}", owner, pilot)
