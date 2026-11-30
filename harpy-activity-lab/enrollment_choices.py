"""Private HarpyEngine setup work shared between a recruit and its actual authors."""

import json

from rulebook_text import BOND_PROMPTS, DESIRES, STANDARDS

from girlframe.engine.bonds import starting_kind
from girlframe.engine.creation_catalog import CATALOG
from girlframe.engine.creation_details import (
    DesireChoice,
    StandardChoice,
)
from girlframe.engine.handler_setup import PilotRef
from girlframe.engine.pair_assets import PairNames
from girlframe.engine.shared_setup import AM_ROLES, CallsignChoice, CourtChoice
from girlframe.services.activity_timing import _snowflake
from girlframe.services.bonds import BondService
from girlframe.services.creation_coordination import CoordinationService
from girlframe.services.handler_setup import HandlerService
from girlframe.services.m2_state import load_state
from girlframe.services.onboarding import WorkflowError
from girlframe.services.pair_assets import PairService
from girlframe.services.player_reset import awaiting_replacement
from girlframe.services.shared_setup import SharedSetupService


def _pilot_ref(raw):
    if not isinstance(raw, dict):
        raise ValueError("Use an exact pilot reference.")
    return PilotRef.model_validate(raw | {"user_id": _snowflake(raw.get("user_id"))})


class EnrollmentChoices:
    def __init__(self, game):
        self.game = game
        self.store = game.store
        self.shared = SharedSetupService(self.store)
        self.coordination = CoordinationService(self.store)
        self.pair = PairService(self.store)
        self.handler = HandlerService(self.store)
        self.bonds = BondService(self.store, enrollment=True)

    @staticmethod
    def _matching_mentor_bond(open_bonds, owner, mentor):
        return next(
            (
                bond
                for bond in open_bonds
                if {bond["source_id"], bond["target_id"]} == {str(owner), str(mentor)}
            ),
            None,
        )

    def mentor_bonds(self, connection, viewer, *, may_observe):
        self.game.authorize(connection, viewer, game=False)
        state = load_state(connection, self.store.campaign_id)
        revision, setup = self.handler.current(connection)
        is_handler = setup.handler_id == viewer.user_id
        may_assign = is_handler or (
            may_observe and setup.handler_id == self.store.policy.application_id
        )
        roster = {
            uid: {
                "id": str(uid),
                "callsign": row["callsign"],
                "revision": row["revision"],
                "newgirl": row["girl_playbook"] == "NEWGIRL",
            }
            for uid, row in self.handler._roster(connection).items()
            if row["callsign"] != "RECRUIT"
        }
        rows = []
        for owner, pilot in sorted(roster.items(), key=lambda item: item[1]["callsign"].casefold()):
            if (
                not pilot["newgirl"]
                or str(owner) in state.sheets
                or awaiting_replacement(state, owner)
            ):
                continue
            assignment = self.handler.mentor_for(connection, owner)
            mentor_id = assignment.mentor.user_id if assignment else None
            owns_proposal = viewer.user_id == owner
            owns_decision = viewer.user_id == mentor_id
            if not (owns_proposal or owns_decision or is_handler or may_observe):
                continue
            row = {
                "newgirl": pilot,
                "mentor": roster.get(mentor_id),
                "depth": starting_kind("NEWGIRL"),
                "state": "unassigned",
            }
            open_bonds = self.bonds._open(connection, str(owner))
            current = self._matching_mentor_bond(open_bonds, owner, mentor_id)
            if may_assign and not current:
                peers = [peer for uid, peer in roster.items() if uid != owner]
                if peers:
                    row["assignment"] = {"revision": revision, "options": peers}
            if row["mentor"] is None:
                if owns_proposal and len(roster) > 1:
                    row["request_assignment"] = True
                rows.append(row)
                continue
            row["state"] = current["state"] if current else "unfiled"
            if not current and owns_proposal:
                blocker = self.bonds._enrollment_blocker(
                    connection, state, str(owner), str(mentor_id), open_bonds, mentor=True
                )
                if blocker:
                    row["blocker"] = blocker
                else:
                    row["offer"] = {
                        "target": str(mentor_id),
                        "source_revision": assignment.newgirl.character_revision,
                        "target_revision": assignment.mentor.character_revision,
                        "prompt": 0,
                    }
                    row["prompt"] = BOND_PROMPTS["NEWGIRL"][0]
            elif current:
                girl = current["girl_playbook"]
                row["depth"] = starting_kind(girl)
                if current["state"] == "pending":
                    row["waiting_on"] = roster[int(current["target_id"])]["callsign"]
                if owns_proposal or owns_decision:
                    row["prompt"] = BOND_PROMPTS[girl][current["prompt"]]
                    row["context"] = current["context"]
                    row["record"] = {"id": current["id"], "revision": current["revision"]}
                    if current["state"] == "pending":
                        row["decisions"] = (
                            ["accept", "decline"]
                            if str(viewer.user_id) == current["target_id"]
                            else ["withdraw"]
                        )
                    elif current["state"] == "accepted":
                        context, name = self.shared.prepare_mentor_callsign(
                            connection, mentor_id, owner
                        )
                        row["activation_callsign"] = name or pilot["callsign"]
                        if owns_decision:
                            row["callsign_edit"] = {"target": str(owner), "context": context}
            rows.append(row)
        return {"records": rows}

    def assign_mentor(self, viewer, key, data, *, handler, may_manage):
        if (
            data.keys() != {"operation", "revision", "newgirl", "mentor"}
            or type(data["revision"]) is not int
        ):
            raise ValueError("Use the current Mentor assignment record.")
        newgirl = _pilot_ref(data["newgirl"])
        mentor = _pilot_ref(data["mentor"])
        delegated = viewer.user_id != handler.user_id

        def guard(connection):
            self.game.authorize(connection, viewer, game=False)
            if delegated and (
                handler.user_id != self.store.policy.application_id or not may_manage(connection)
            ):
                raise WorkflowError(
                    "Only the Handler or an authorized campaign organizer can file this assignment."
                )
            if self.handler.current(connection)[0] != data["revision"]:
                return  # HarpyEngine handles exact retries and stale setup revisions.
            state = load_state(connection, self.store.campaign_id)
            if str(newgirl.user_id) in state.sheets or awaiting_replacement(state, newgirl.user_id):
                raise WorkflowError("Choose a Newgirl still in enrollment.")
            roster = self.handler._roster(connection)
            if any(
                roster.get(ref.user_id, {}).get("callsign", "RECRUIT") == "RECRUIT"
                for ref in (newgirl, mentor)
            ):
                raise WorkflowError("Both pilots must have a filed callsign.")
            current = self.handler.mentor_for(connection, newgirl.user_id)
            if current and current.mentor == mentor:
                raise WorkflowError("This Mentor is already assigned.")
            if current and self._matching_mentor_bond(
                self.bonds._open(connection, str(newgirl.user_id)),
                newgirl.user_id,
                current.mentor.user_id,
            ):
                raise WorkflowError(
                    "Resolve the existing Mentor Bond before changing the assignment."
                )

        with self.store.source_guard(guard):
            return self.handler.mentor(
                handler if delegated else viewer,
                f"activity-mentor:{viewer.user_id}:{key}" if delegated else key,
                data["revision"],
                newgirl,
                mentor,
            )

    def view(self, viewer, bonds):
        with self.store.engine.connect() as c:
            self.game.authorize(c, viewer, game=False)
            active = load_state(c, self.store.campaign_id).sheets
            roster = {
                str(uid): row
                for uid, row in self.handler._roster(c).items()
                if row["callsign"] != "RECRUIT"
            }
            current = roster.get(str(viewer.user_id))
            handler_revision, appointment = self.handler.current(c)
            is_handler = appointment.handler_id == viewer.user_id
            court = [
                row
                for row in self.shared.list(viewer)
                if row["kind"] == "court"
                and row["state"] in ("accepted", "pending")
                and not row["stale"]
            ]
            coordinated = [
                row | {"stale": self.coordination._stale(c, row)}
                for row in self.coordination._latest(c, viewer.user_id)
            ]
            choices = self.coordination.tasks(c, viewer)
        work = []
        for row in court:
            if row["source_id"] not in active:
                work.append(self.request(row, "shared", "court", "target_id", viewer))
        for row in coordinated:
            if (
                row["owner_id"] not in active
                and not row["stale"]
                and row["state"] in ("accepted", "pending")
            ):
                work.append(self.request(row, "coordination", row["role"], "owner_id", viewer))

        proposals = []
        author = str(viewer.user_id)
        if (
            current
            and current["frame_playbook"] == "THE RED QUEEN"
            and author not in active
            and not any(row["source_id"] == author for row in court)
        ):
            for target, row in roster.items():
                if target == author:
                    continue
                try:
                    context = self.shared.prepare(viewer, int(target), "court")
                except WorkflowError:
                    continue
                proposals.append(
                    {
                        "kind": "court",
                        "target": target,
                        "callsign": row["callsign"],
                        "context": context,
                    }
                )
        for choice in choices:
            target = str(choice["owner"])
            if target not in active and target in roster:
                proposals.append(
                    {
                        "kind": choice["role"],
                        "target": target,
                        "callsign": roster[target]["callsign"],
                        "context": choice["context"],
                    }
                )
        pairs = []
        for bond in bonds:
            if bond["state"] != "accepted":
                continue
            try:
                data = self.pair.prepare(viewer, bond["id"])
            except WorkflowError:
                continue
            if str(data["owner_id"]) not in active:
                pairs.append(
                    {k: data[k] for k in ("bond_id", "bond_revision", "names", "revision")}
                    | {"callsign": bond["counterpart"]}
                )

        mentors = (
            [
                {
                    "id": target,
                    "revision": row["revision"],
                    "callsign": row["callsign"],
                    "newgirl": row["girl_playbook"] == "NEWGIRL" and target not in active,
                }
                for target, row in roster.items()
            ]
            if is_handler
            else []
        )
        if not any(item["newgirl"] for item in mentors) or len(mentors) < 2:
            mentors = []
        return {
            "requests": work,
            "proposals": proposals,
            "pairs": pairs,
            "mentors": mentors,
            "handler_revision": handler_revision,
            "roles": AM_ROLES,
            "standards": STANDARDS,
            "desires": DESIRES,
            "pair_assets": CATALOG["BONDED"]["assets"],
        }

    @staticmethod
    def request(row, family, kind, recipient, viewer):
        incoming = row[recipient] == str(viewer.user_id)
        state = row["state"]
        return {
            "id": row["id"],
            "revision": row["revision"],
            "family": family,
            "kind": kind,
            "incoming": incoming,
            "state": state,
            "choice": json.loads(row["choice_json"]),
            "decisions": ["accept", "decline"] if incoming and state == "pending" else ["withdraw"],
        }

    def perform(self, viewer, key, data):
        op = data.get("operation")
        if op == "decide":
            args = (viewer, key, data["id"], data["revision"], data["decision"])
            if data["family"] == "shared":
                return self.shared.decide(*args, allow_legacy_callsign=False)
            if data["family"] == "coordination":
                return self.coordination.decide(*args)
        if op == "mentor-callsign":
            if data.keys() != {"operation", "target", "context", "callsign"}:
                raise ValueError("Use the current callsign record from Campaign Setup.")
            return self.shared.file_mentor_callsign(
                viewer,
                key,
                _snowflake(data["target"]),
                data["context"],
                CallsignChoice(callsign=data["callsign"]),
            )
        if op == "mentor":
            return self.handler.mentor(
                viewer,
                key,
                data["revision"],
                _pilot_ref(data["newgirl"]),
                _pilot_ref(data["mentor"]),
            )
        if op == "pair":
            return self.pair.choose(
                viewer,
                key,
                data["id"],
                data["bond_revision"],
                data["revision"],
                PairNames.model_validate_json(json.dumps(data["choice"])),
            )
        if op == "propose":
            kind, target = data["kind"], int(data["target"])
            choice = json.dumps(data["choice"])
            if kind == "court":
                return self.shared.propose(
                    viewer,
                    key,
                    target,
                    kind,
                    data["context"],
                    CourtChoice.model_validate_json(choice),
                )
            if kind in ("princess_peer", "princess_handler", "vatgrown_handler"):
                model = DesireChoice if kind == "vatgrown_handler" else StandardChoice
                return self.coordination.propose(
                    viewer,
                    key,
                    target,
                    kind,
                    data["context"],
                    model.model_validate_json(choice),
                )
        raise ValueError("Choose an available enrollment decision.")
