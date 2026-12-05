"""Private starting-Bond setup agreements with immutable revisions."""

from __future__ import annotations

import builtins
import json
from typing import TYPE_CHECKING, Any, Literal
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy import Connection

from girlframe.database import tables as t
from girlframe.engine.ai_pilot_intake import AI_PILOT_ROLE, is_ai_pilot_id
from girlframe.engine.bonds import PROMPTS, BondProposal, starting_role
from girlframe.engine.m2 import GameState
from girlframe.services.handler_setup import HandlerService
from girlframe.services.m2_state import load_state
from girlframe.services.onboarding import OnboardingStore, WorkflowError
from girlframe.services.read_only_bot import GuildViewer

if TYPE_CHECKING:
    from girlframe.services.ai_pilot_intake import AIPilotIntake

Decision = Literal["accept", "decline", "withdraw"]


class BondService:
    def __init__(self, store: OnboardingStore, *, enrollment: bool = False):
        self.store = store
        self.enrollment = enrollment

    def _authorize(self, connection: Connection, viewer: GuildViewer) -> None:
        self.store.guild_member(viewer)
        self.store._membership(connection, viewer)

    def authorize(self, viewer: GuildViewer) -> None:
        with self.store.engine.connect() as connection:
            self._authorize(connection, viewer)

    def _authorize_decision(self, c: Connection, viewer: GuildViewer) -> None:
        self._authorize(c, viewer)
        if viewer.ai_pilot:
            from girlframe.services.confirmed_ai_pilots import native_ai_portrayals
            from girlframe.services.m2_game import GameService

            GameService(self.store).unpaused(c)
            if not self.enrollment or not any(
                actor.entity == str(viewer.user_id)
                for actor in native_ai_portrayals(c, self.store, enrollment=True)
            ):
                raise WorkflowError(
                    "File this AI Pilot's own portrayal before making Bond choices."
                )

    def _profile(self, connection: Connection, user: str) -> dict[str, Any] | None:
        row = (
            connection.execute(
                sa.select(
                    t.characters.c.campaign_id,
                    t.characters.c.user_id,
                    t.characters.c.revision,
                    t.characters.c.public_json,
                )
                .join(
                    t.members,
                    sa.and_(
                        t.characters.c.campaign_id == t.members.c.campaign_id,
                        t.characters.c.user_id == t.members.c.user_id,
                    ),
                )
                .where(
                    t.characters.c.campaign_id == self.store.campaign_id,
                    t.characters.c.user_id == user,
                    t.members.c.active.is_(True),
                )
            )
            .mappings()
            .first()
        )
        return dict(row) if row else None

    def _profiles(
        self, connection: Connection, source: int, target: int
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        if source == target:
            raise WorkflowError("Choose another joined player with a saved character profile.")
        own, other = self._profile(connection, str(source)), self._profile(connection, str(target))
        if own is None or other is None:
            raise WorkflowError("Both players must be active campaign members with saved profiles.")
        return own, other

    def prepare(self, viewer: GuildViewer, target: int) -> dict[str, Any]:
        with self.store.engine.connect() as connection:
            self._authorize(connection, viewer)
            own, other = self._profiles(connection, viewer.user_id, target)
            girl = json.loads(own["public_json"])["girl_playbook"]
            assignment = (
                HandlerService(self.store).mentor_for(connection, viewer.user_id)
                if girl == "NEWGIRL"
                else None
            )
            if girl == "NEWGIRL" and (assignment is None or assignment.mentor.user_id != target):
                raise WorkflowError(
                    "UNSUPPORTED_RULE: propose only to your currently Handler-assigned Mentor."
                )
            return {
                "source_revision": own["revision"],
                "target_revision": other["revision"],
                "girl_playbook": girl,
            }

    def _latest(self, connection: Connection, user: str) -> list[dict[str, Any]]:
        table = t.bond_revisions
        return self._current_rows(
            connection, sa.or_(table.c.source_id == user, table.c.target_id == user)
        )

    def _current_rows(
        self, connection: Connection, condition: sa.ColumnElement[bool]
    ) -> builtins.list[dict[str, Any]]:
        table = t.bond_revisions
        latest = (
            sa.select(table.c.id, sa.func.max(table.c.revision).label("last"))
            .where(table.c.campaign_id == self.store.campaign_id)
            .group_by(table.c.id)
            .subquery()
        )
        return [
            dict(row)
            for row in connection.execute(
                sa.select(table)
                .join(latest, sa.and_(table.c.id == latest.c.id, table.c.revision == latest.c.last))
                .where(
                    table.c.campaign_id == self.store.campaign_id,
                    condition,
                )
            ).mappings()
        ]

    def _stale(self, connection: Connection, row: dict[str, Any]) -> bool:
        if row["girl_playbook"] == "NEWGIRL":
            assignment = HandlerService(self.store).mentor_for(connection, int(row["source_id"]))
            if assignment is None or assignment.assignment_id != row["mentor_assignment_id"]:
                return True
        for party in ("source", "target"):
            profile = self._profile(connection, row[party + "_id"])
            if profile is None or profile["revision"] != row[party + "_revision"]:
                return True
        return False

    def _party(self, connection: Connection, viewer: GuildViewer, identity: str) -> dict[str, Any]:
        self._authorize(connection, viewer)
        try:
            identity = str(UUID(identity))
        except ValueError:
            raise WorkflowError("This proposal is unavailable.") from None
        rows = self._current_rows(connection, t.bond_revisions.c.id == identity)
        if not rows:
            raise WorkflowError("This proposal is unavailable.")
        row = rows[0]
        if str(viewer.user_id) not in (row["source_id"], row["target_id"]):
            raise WorkflowError("This proposal is unavailable.")
        return row

    def _record(
        self, connection: Connection, row: dict[str, Any], state: GameState | None = None
    ) -> dict[str, Any]:
        ai_target = self._ai_target(connection, int(row["target_id"]))
        reply = None
        if ai_target and row["state"] in ("accepted", "declined"):
            reply = connection.scalar(
                sa.select(sa.func.json_extract(t.events.c.payload_json, "$.ai_reply")).where(
                    t.events.c.campaign_id == self.store.campaign_id,
                    t.events.c.id == row["event_id"],
                    t.events.c.actor_id == row["target_id"],
                )
            )
        record = row | {
            "stale": self._stale(connection, row),
            "ai_target": ai_target,
            "reviewer_id": None if is_ai_pilot_id(int(row["target_id"])) else row["target_id"],
            **({"ai_reply": reply} if reply else {}),
        }
        if state is not None:
            record["can_accept"] = not record["stale"] and self._enrollment_recipient_open(
                state,
                row["source_id"],
                row["target_id"],
                mentor=row["girl_playbook"] == "NEWGIRL",
                ai_source=self._ai_target(connection, int(row["source_id"])),
                ai_target=ai_target,
            )
        return record

    def get(self, viewer: GuildViewer, identity: str) -> dict[str, Any]:
        with self.store.engine.connect() as connection:
            row = self._party(connection, viewer, identity)
            return self._record(connection, row)

    def list(self, viewer: GuildViewer, before: str | None = None) -> list[dict[str, Any]]:
        with self.store.engine.connect() as connection:
            self._authorize(connection, viewer)
            rows = [
                row
                for row in self._latest(connection, str(viewer.user_id))
                if str(viewer.user_id) in (row["source_id"], row["target_id"])
                and (before is None or row["id"] < before)
            ]
            rows.sort(key=lambda row: row["id"], reverse=True)
            rows = rows[:20]
            incoming = {
                row["id"]
                for row in rows
                if self.enrollment
                and self.store.managed_activity
                and not viewer.ai_pilot
                and row["state"] == "pending"
                and row["target_id"] == str(viewer.user_id)
                and is_ai_pilot_id(int(row["source_id"]))
            }
            state = load_state(connection, self.store.campaign_id) if incoming else None
            return [
                self._record(connection, row, state if row["id"] in incoming else None)
                for row in rows
            ]

    def pending_for(self, viewer: GuildViewer, identity: str) -> bool:
        """Check reminder ownership without revealing a proposal to a former reviewer."""
        with self.store.engine.connect() as connection:
            self._authorize(connection, viewer)
            return any(
                row["state"] == "pending"
                and row["target_id"] == str(viewer.user_id)
                and not self._stale(connection, row)
                for row in self._current_rows(connection, t.bond_revisions.c.id == identity)
            )

    def _open(self, connection: Connection, user: str) -> builtins.list[dict[str, Any]]:
        return [
            row
            for row in self._latest(connection, user)
            if row["state"] in ("pending", "accepted") and not self._stale(connection, row)
        ]

    @staticmethod
    def _counterparts(rows: builtins.list[dict[str, Any]], source: str) -> set[str]:
        return {
            row["target_id"] if row["source_id"] == source else row["source_id"] for row in rows
        }

    @staticmethod
    def _enrollment_recipient_open(
        state: GameState,
        source: str,
        target: str,
        *,
        mentor: bool,
        ai_source: bool,
        ai_target: bool,
    ) -> bool:
        if mentor:
            return source not in state.sheets
        return (
            target not in state.sheets
            or ai_target
            or (ai_source and source not in state.sheets and not is_ai_pilot_id(int(target)))
        )

    def _enrollment_blocker(
        self,
        connection: Connection,
        state: GameState,
        source: str,
        target: str,
        open_bonds: builtins.list[dict[str, Any]],
        *,
        mentor: bool,
        ai_source: bool,
    ) -> str | None:
        ai_target = self._ai_target(connection, int(target))
        if not self._enrollment_recipient_open(
            state, source, target, mentor=mentor, ai_source=ai_source, ai_target=ai_target
        ):
            if mentor:
                return "Mentor Bond intake belongs to a Newgirl still in enrollment."
            return "Choose a pilot who is still completing enrollment."
        peers = self._counterparts(open_bonds, source)
        if target in peers:
            return "An active starting proposal exists; review or withdraw it first."
        if len(peers) >= 2 or (
            (target not in state.sheets or ai_target)
            and len(self._counterparts(self._open(connection, target), target) - {source}) >= 2
        ):
            return "Both pilots need an available starting Bond slot."
        return None

    def _ai_target(self, connection: Connection, owner: int) -> bool:
        return (
            self.enrollment
            and self.store.managed_activity
            and is_ai_pilot_id(owner)
            and connection.scalar(
                sa.select(t.members.c.role).where(
                    t.members.c.campaign_id == self.store.campaign_id,
                    t.members.c.user_id == str(owner),
                    t.members.c.active.is_(True),
                )
            )
            == AI_PILOT_ROLE
        )

    def _ai_intake(self) -> AIPilotIntake:
        from girlframe.services.ai_pilot_intake import AIPilotIntake
        from girlframe.services.session_zero import SessionZeroService

        return AIPilotIntake(SessionZeroService(self.store))

    def enrollment_options(self, viewer: GuildViewer) -> dict[str, Any]:
        with self.store.engine.connect() as connection:
            self._authorize(connection, viewer)
            source = str(viewer.user_id)
            handler = HandlerService(self.store)
            profiles = handler._roster(connection)
            own = profiles.get(viewer.user_id)
            if own is None:
                return {"slots": 0, "targets": [], "prompts": []}
            open_bonds = self._open(connection, source)
            slots = max(0, 2 - len(self._counterparts(open_bonds, source)))
            state = load_state(connection, self.store.campaign_id)
            girl = own["girl_playbook"]
            assignment = (
                handler.mentor_for(connection, viewer.user_id) if girl == "NEWGIRL" else None
            )
            targets = [
                {
                    "id": str(uid),
                    "callsign": profile["callsign"],
                    "revision": profile["revision"],
                    **(
                        {"ai_pilot": True, "enrolling": str(uid) not in state.sheets}
                        if self._ai_target(connection, uid)
                        else {}
                    ),
                }
                for uid, profile in profiles.items()
                if uid != viewer.user_id
                and (
                    girl != "NEWGIRL"
                    or (assignment is not None and uid == assignment.mentor.user_id)
                )
                and self._enrollment_blocker(
                    connection,
                    state,
                    source,
                    str(uid),
                    open_bonds,
                    mentor=assignment is not None,
                    ai_source=viewer.ai_pilot and self.store.managed_activity,
                )
                is None
            ]
            if self.enrollment and self.store.managed_activity and slots and girl != "NEWGIRL":
                current_plan, pending = self._ai_intake().starting_bond_targets(connection)
                known_callsigns = {row["callsign"].casefold() for row in profiles.values()}
                targets.extend(
                    {
                        "id": str(uid),
                        "callsign": seat.callsign,
                        "revision": 0,
                        "plan": current_plan,
                        "ai_pilot": True,
                        "enrolling": True,
                    }
                    for uid, seat in pending.items()
                    if uid not in profiles and seat.callsign.casefold() not in known_callsigns
                )
            targets.sort(key=lambda entry: (entry["callsign"].casefold(), entry["id"]))
            return {
                "slots": slots,
                "targets": targets,
                "prompts": PROMPTS[girl],
                "role": starting_role(girl),
                "source_revision": own["revision"],
            }

    def propose(
        self,
        viewer: GuildViewer,
        key: str,
        source_revision: int,
        target_revision: int,
        proposal: BondProposal,
        *,
        target_plan: str | None = None,
    ) -> dict[str, Any]:
        proposal = BondProposal.model_validate_json(proposal.model_dump_json())

        def operation(connection: Connection) -> dict[str, Any]:
            target_id = proposal.target_id
            if target_plan is not None:
                if not (
                    self.enrollment
                    and self.store.managed_activity
                    and is_ai_pilot_id(target_id)
                    and target_revision == 0
                    and self._profile(connection, str(target_id)) is None
                ):
                    raise WorkflowError("STALE_PLAN: reopen Starting Bonds to use the filed pilot.")
                # Registration and the first proposal either both commit or both roll back.
                self._ai_intake().register_bond_target(
                    connection, viewer, key, target_id, target_plan
                )
            own, other = self._profiles(connection, viewer.user_id, target_id)
            if own["revision"] != source_revision or (
                target_plan is None and other["revision"] != target_revision
            ):
                raise WorkflowError("STALE_REVISION: reopen the proposal; profiles changed.")
            girl = json.loads(own["public_json"])["girl_playbook"]
            assignment = (
                HandlerService(self.store).mentor_for(connection, viewer.user_id)
                if girl == "NEWGIRL"
                else None
            )
            if girl == "NEWGIRL" and (
                assignment is None or assignment.mentor.user_id != proposal.target_id
            ):
                raise WorkflowError(
                    "UNSUPPORTED_RULE: propose only to your currently Handler-assigned Mentor."
                )
            if proposal.prompt >= len(PROMPTS[girl]):
                raise WorkflowError("Choose a starting prompt from your current Girl playbook.")
            source, target = str(viewer.user_id), str(proposal.target_id)
            open_bonds = self._open(connection, source)
            if self.enrollment:
                error = self._enrollment_blocker(
                    connection,
                    load_state(connection, self.store.campaign_id),
                    source,
                    target,
                    open_bonds,
                    mentor=assignment is not None,
                    ai_source=viewer.ai_pilot,
                )
                if error:
                    raise WorkflowError(error)
            elif target in self._counterparts(open_bonds, source):
                raise WorkflowError(
                    "An active starting proposal exists; review or withdraw it first."
                )
            outgoing_count = sum(row["source_id"] == source for row in open_bonds)
            outgoing_limit = (
                2
                if self.enrollment
                else 1
                if girl in ("NEWGIRL", "BONDED")
                else self.store.policy.owner_starting_bond_count
            )
            if outgoing_count >= outgoing_limit:
                raise WorkflowError(
                    "An active starting proposal exists for each available slot; "
                    "review or withdraw one first."
                )
            result = {"id": str(uuid4()), "revision": 1, "state": "pending"}
            event = self.store._audit(
                connection, viewer.user_id, key, "character.bond_proposed", result
            )
            fields = dict(
                campaign_id=self.store.campaign_id,
                source_id=source,
                target_id=target,
                source_revision=source_revision,
                target_revision=other["revision"],
                girl_playbook=girl,
                mentor_assignment_id=assignment.assignment_id if assignment else None,
                prompt=proposal.prompt,
                context=proposal.context,
            )
            connection.execute(t.bond_revisions.insert().values(**fields, **result, event_id=event))
            return result

        return self.store._write(
            viewer,
            key,
            "character.bond_proposed",
            {
                "source_revision": source_revision,
                "target_revision": target_revision,
                "proposal": proposal.model_dump(mode="json"),
            }
            | ({"target_plan": target_plan} if target_plan is not None else {}),
            operation,
            auto_audit=False,
            authorize=lambda c: self._authorize_decision(c, viewer),
        )

    def decide(
        self,
        viewer: GuildViewer,
        key: str,
        identity: str,
        revision: int,
        decision: Decision,
        *,
        ai_reply: str = "",
    ) -> dict[str, Any]:
        self.get(viewer, identity)  # Includes current membership on idempotent replay.
        if ai_reply and (not viewer.ai_pilot or len(ai_reply) > 800 or decision == "withdraw"):
            raise WorkflowError("Only the AI recipient can file its own short reply.")

        def operation(connection: Connection) -> dict[str, Any]:
            row = self._party(connection, viewer, identity)
            if row["revision"] != revision:
                raise WorkflowError("STALE_REVISION: reopen /character bonds; proposal preserved.")
            ai_target = self._ai_target(connection, int(row["target_id"]))
            target = row["target_id"] == str(viewer.user_id)
            participant = str(viewer.user_id) in (row["source_id"], row["target_id"])
            state = row["state"]
            if viewer.ai_pilot and self._stale(connection, row):
                raise WorkflowError("The current starting Bond context changed.")
            if decision == "accept" and target and state == "pending":
                if self._stale(connection, row):
                    raise WorkflowError("STALE_PROFILE: profiles changed; request a new proposal.")
                if self.enrollment:
                    if not self._enrollment_recipient_open(
                        load_state(connection, self.store.campaign_id),
                        row["source_id"],
                        row["target_id"],
                        mentor=row["girl_playbook"] == "NEWGIRL",
                        ai_source=self._ai_target(connection, int(row["source_id"])),
                        ai_target=ai_target,
                    ):
                        raise WorkflowError(
                            "Starting Bond acceptance belongs to a pilot still in enrollment."
                        )
                new_state = "accepted"
            elif decision == "decline" and target and state == "pending":
                new_state = "declined"
            elif (
                decision == "withdraw"
                and participant
                and (
                    state == "accepted"
                    or (state == "pending" and row["source_id"] == str(viewer.user_id))
                )
            ):
                new_state = "withdrawn"
            else:
                raise WorkflowError("This decision is not available to you for this proposal.")
            result = {"id": row["id"], "revision": revision + 1, "state": new_state}
            event = self.store._audit(
                connection,
                viewer.user_id,
                key,
                "character.bond_decided",
                result | ({"ai_reply": ai_reply} if ai_reply else {}),
            )
            connection.execute(
                t.bond_revisions.insert().values(**(row | result | {"event_id": event}))
            )
            return result

        return self.store._write(
            viewer,
            key,
            "character.bond_decided",
            {
                "id": identity,
                "revision": revision,
                "decision": decision,
            }
            | ({"ai_reply": ai_reply} if ai_reply else {}),
            operation,
            auto_audit=False,
            authorize=lambda c: self._authorize_decision(c, viewer),
        )
