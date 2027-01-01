"""Run AI-owned Bond choices through the campaign's native Bond services."""

import json
from hashlib import sha256
from uuid import uuid4

import sqlalchemy as sa
from pydantic import Field

from girlframe.ai.contracts import Contract
from girlframe.ai.model_transport import ModelUnavailable
from girlframe.database import tables
from girlframe.engine.bonds import PROMPTS, BondProposal, starting_kind
from girlframe.services.confirmed_ai_pilots import native_ai_portrayals
from girlframe.services.live_bond_knowledge import shared_bond_knowledge
from girlframe.services.live_bonds import AIBondReply, held_automatic_attempt
from girlframe.services.m2_state import load_state
from girlframe.services.onboarding import WorkflowError
from girlframe.services.read_only_bot import GuildViewer

WORK = "activity.ai_pilot_bond_work"
RETRY_SECONDS = 120
REPLY = (
    "Speak as the pilot to the counterpart. Decide whether to accept, refuse, or wait. "
    "Use your dossier for voice and values and only the supplied shared facts. Keep private "
    "material private. Do not infer anyone else's consent or claim the sheet has changed."
)


class StartingProposal(Contract):
    option: int | None = Field(ge=0)
    prompt: int = Field(ge=0, le=1)
    note: str = Field(max_length=500)


class LiveProposal(Contract):
    option: int | None = Field(ge=0)
    depth: int = Field(ge=1, le=2)
    note: str = Field(max_length=800)


def signature(value):
    return sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


class ActivityAIBonds:
    def __init__(self, setup, trial, director, current, notify, commit_lock):
        self.setup, self.store = setup, setup.store
        self.starting, self.live = setup.bonds, setup.live_bonds
        self.trial, self.director = trial, director
        self.current, self.notify = current, notify
        self.commit_lock = commit_lock

    def _policy(self, c):
        self.trial.authorize(c, "bonds")
        observer = self.director.session.observer
        selected = self.trial.model_selection(c)
        policy = observer._activity_policy(c)
        if (
            not self.current()
            or not policy["enabled"]
            or observer.facilitator(c) is None
            or not selected["models"]["pilot"]
        ):
            raise WorkflowError("AI Pilot Bond work is unavailable.")
        self.setup.game.unpaused(c)
        return policy["revision"], selected["revision"]

    def _guard(self, c, actor, proof, policy):
        if (
            self._policy(c) != policy
            or native_ai_portrayals(c, self.store, enrollment=True).get(actor) != proof
        ):
            raise WorkflowError("The AI Pilot's current Bond context changed.")

    def _result(self, c, key):
        event = tables.events
        raw = c.scalar(
            sa.select(event.c.payload_json)
            .where(
                event.c.campaign_id == self.store.campaign_id,
                event.c.kind == WORK,
                sa.func.json_extract(event.c.payload_json, "$.work") == key,
            )
            .order_by(event.c.seq.desc())
            .limit(1)
        )
        return json.loads(raw) if raw else {}

    def _generate(self, viewer, guard, key, instructions, packet, contract):
        # One durable claim per source. A completed result is reusable after process loss.
        command = key + ":" + uuid4().hex
        basis = signature(packet)
        with self.store.transaction() as c:
            guard(c)
            commands = tables.commands
            if c.scalar(
                sa.select(commands.c.interaction_key).where(
                    commands.c.campaign_id == self.store.campaign_id,
                    commands.c.interaction_key == key + ":apply",
                )
            ):
                return False, None
            prior = self._result(c, key)
            if prior.get("status") == "ready":
                if prior.get("basis") != basis:
                    return False, None
                return False, contract.model_validate_json(json.dumps(prior["result"]))
            if held_automatic_attempt(prior, basis):
                return False, None
            if prior and self.store.clock() - prior["started"] < RETRY_SECONDS:
                return False, None
            claim = {"work": key, "started": self.store.clock(), "attempt": command, "basis": basis}
            self.store._audit(c, viewer.user_id, command, WORK, claim | {"status": "drafting"})
        try:
            choice = self.trial.generate_pilot_bond(self.store, instructions, packet, contract)
            result = {"status": "ready", "result": choice.model_dump(mode="json")}
        except ModelUnavailable as error:
            choice, result = None, {"status": "unavailable"}
            if error.status == "timeout":
                result["uncertain"] = True
        with self.store.transaction() as c:
            guard(c)
            if self._result(c, key).get("attempt") != command:
                return True, None
            self.store._audit(c, viewer.user_id, command, WORK, claim | result, event_index=1)
        return True, choice

    def _live_reply(self, viewer, guard, record):
        if not record.get("automatic_target") or not record["incoming"]:
            return False
        identity = record["id"]
        attempted = False

        def generate(packet):
            nonlocal attempted
            attempted = True
            return self.trial.generate_pilot_bond(self.store, REPLY, packet, AIBondReply)

        status = self.live.recommend(
            viewer,
            uuid4().hex,
            identity,
            generate,
            context=self.director.session.context,
            guard=guard,
        )["ai_status"]
        if status == "ready":
            with self.store.engine.connect() as c:
                guard(c)
                reply = self.live._reply(c, identity)
            decision = {"accept": "accept", "refuse": "decline"}.get(reply["reply"]["stance"])
            if decision:
                with self.commit_lock:
                    self.live.decide(viewer, "ai-bond-response:" + identity, identity, decision)
                return True
        return attempted

    def _starting_reply(self, viewer, guard, proof, row, name, counterpart):
        kind = starting_kind(row["girl_playbook"])
        packet = {
            "pilot": name,
            "dossier": proof.profile.model_dump(mode="json"),
            "counterpart": counterpart,
            "current_bond": "None",
            "proposed_bond": kind,
            "starting_prompt": PROMPTS[row["girl_playbook"]][row["prompt"]],
            "proposal_note": row["context"],
        }
        key = "ai-bond:" + signature(
            ["starting-reply", row["id"], row["revision"], proof.confirmation]
        )
        used, reply = self._generate(viewer, guard, key, REPLY, packet, AIBondReply)
        if reply is not None and reply.stance != "wait":
            with self.commit_lock:
                self.starting.decide(
                    viewer,
                    key + ":apply",
                    row["id"],
                    row["revision"],
                    "accept" if reply.stance == "accept" else "decline",
                    ai_reply=reply.text,
                )
            return True
        return used

    def _enrollment(self, viewer, guard, actor, proof, name, rows, native, approved):
        review = self.setup.review.get(viewer)
        sheet = review.sheet
        primary = sheet.primary_starting_bond
        additional = primary is not None and (
            sheet.required_starting_bonds == 2 and not sheet.creation.additional_starting_bond_id
        )
        if approved and sheet.ready_for_rules_review:

            def approved_sheet(c):
                if native_ai_portrayals(c, self.store).get(actor) != proof:
                    raise WorkflowError("The approved AI Pilot plan changed.")

            with self.commit_lock, self.store.source_guard(approved_sheet):
                key = "ai-pilot-enrollment:" + signature([actor.token, review.fingerprint])
                if not review.saved_current:
                    self.setup.review.save(
                        viewer, key + ":review", review.saved_revision, review.fingerprint
                    )
                self.setup.game.activate(viewer, key + ":activate", review.fingerprint)
            return True
        # Selecting either slot uses an actual accepted Bond at the required depth.
        eligible = next(
            (
                bond
                for bond in sheet.bonds
                if (primary is None and sheet.can_use_starting_bond(bond))
                or (
                    additional
                    and primary is not None
                    and bond.counterpart != primary.counterpart
                    and bond.depth == "Personal"
                )
            ),
            None,
        )
        if eligible:
            with self.commit_lock:
                self.setup.review.select_bond(
                    viewer,
                    "ai-bond-select:"
                    + signature([actor.token, sheet.creation_revision, eligible.id, additional]),
                    sheet.creation_revision,
                    sheet.character_revision,
                    sheet.creation,
                    eligible.id,
                    additional=additional,
                )
            return True
        if primary is not None and (
            not additional or starting_kind(sheet.creation.girl_playbook) != "Personal"
        ):
            return False
        options = self.starting.enrollment_options(viewer)
        current_rows = [row for row in rows if not row["stale"]]
        if any(row["state"] == "pending" for row in current_rows):
            return False
        seen = self.starting._counterparts(current_rows, actor.entity)
        targets = [
            target
            for target in options["targets"]
            if target["id"] not in seen and (not target.get("ai_pilot") or target["id"] in native)
        ]
        if not targets:
            return False
        prompts = options["prompts"]
        packet = {
            "pilot": name,
            "dossier": proof.profile.model_dump(mode="json"),
            "starting_prompts": prompts,
            "candidates": [
                {"option": index, "callsign": target["callsign"]}
                for index, target in enumerate(targets)
            ],
        }
        key = "ai-bond:" + signature(
            [
                "starting-proposal",
                actor.token,
                proof.confirmation,
                options["source_revision"],
                targets,
            ]
        )
        used, choice = self._generate(
            viewer,
            guard,
            key,
            "Choose an eligible starting Bond and one listed prompt. Use null for option to wait. "
            "Suggest shared history briefly in character. Leave the recipient free to answer. "
            "The prompts and callsigns are the only facts you have.",
            packet,
            StartingProposal,
        )
        if (
            choice is not None
            and choice.option is not None
            and (choice.option < len(targets) and choice.prompt < len(prompts))
        ):
            target = targets[choice.option]
            with self.commit_lock:
                receipt = self.starting.propose(
                    viewer,
                    key + ":apply",
                    options["source_revision"],
                    target["revision"],
                    BondProposal(
                        target_id=int(target["id"]),
                        prompt=choice.prompt,
                        context=choice.note.strip(),
                    ),
                )
            self.notify("bond", viewer, receipt)
            return True
        return used

    def _live_proposal(self, actor, proof, viewer, guard, name, state, view, pilots):
        if any(row["status"] == "pending" for row in view["requests"]):
            return False
        # A newly activated pilot can reach out once. Later passes need new shared accounts
        # or a new character in the roster, rather than unrelated changes to the ledger.
        candidates = []
        evidence = []
        with self.store.engine.connect() as c:
            c.exec_driver_sql("BEGIN")
            guard(c)
            for option in sorted(view["options"], key=lambda row: row["token"]):
                other = pilots[option["pilot"]]
                shared = shared_bond_knowledge(
                    c, self.director.session.context, proof, other, actor
                )
                evidence.append((other.token, shared))
                levels = list(range(option["depth"] + 1, 3))
                if levels:
                    candidates.append((option, levels, shared))
        if not candidates:
            return False
        key = "ai-bond:" + signature(["live-proposal", actor.token, proof.confirmation, evidence])
        packet = {
            "pilot": name,
            "dossier": proof.profile.model_dump(mode="json"),
            "candidates": [
                {
                    "option": index,
                    "callsign": option["callsign"],
                    "current_depth": option["depth"],
                    "available_depths": levels,
                    "shared_accounts": shared,
                }
                for index, (option, levels, shared) in enumerate(candidates)
            ],
        }
        used, choice = self._generate(
            viewer,
            guard,
            key,
            "Choose a Bond to propose only if the pilot has a reason to reach out. Use null for "
            "option to pass. Choose a listed depth. Write a short in-character invitation to the "
            "counterpart. Avoid assuming a history or agreement you do not have.",
            packet,
            LiveProposal,
        )
        if choice is not None and choice.option is not None and choice.option < len(candidates):
            option, levels, _ = candidates[choice.option]
            if choice.depth in levels and choice.note.strip():
                with self.commit_lock:
                    receipt = self.live.propose(
                        viewer,
                        key + ":apply",
                        actor.token,
                        option["token"],
                        state.revision,
                        choice.depth,
                        note=choice.note.strip(),
                    )
                self.notify("live_bond", viewer, receipt)
                return True
        return used

    def tick(self):
        with self.store.engine.connect() as c:
            c.exec_driver_sql("BEGIN")
            if not self.current():
                return
            native = native_ai_portrayals(c, self.store, enrollment=True)
            if not native:
                return
            policy = self._policy(c)
            state = load_state(c, self.store.campaign_id)
            pilots = self.live._pilots(c, state)
            approved = native_ai_portrayals(c, self.store)
            roster = self.setup.handler_setup._roster(c)
        for actor, proof in native.items():
            viewer = GuildViewer(
                int(actor.entity), self.store.policy.guild_id, True, False, ai_pilot=True
            )
            name = roster.get(viewer.user_id, {}).get("callsign")
            if not name:
                continue

            def guard(c, actor=actor, proof=proof):
                self._guard(c, actor, proof, policy)

            try:
                with self.store.source_guard(guard):
                    with self.store.engine.connect() as c:
                        c.exec_driver_sql("BEGIN")
                        guard(c)
                        rows = [
                            row | {"stale": self.starting._stale(c, row)}
                            for row in self.starting._latest(c, actor.entity)
                        ]
                    for row in rows:
                        if (
                            row["target_id"] != actor.entity
                            or row["state"] != "pending"
                            or row["stale"]
                        ):
                            continue
                        counterpart = roster.get(int(row["source_id"]), {}).get("callsign")
                        if counterpart and self._starting_reply(
                            viewer, guard, proof, row, name, counterpart
                        ):
                            return
                    if actor in approved and pilots.get(actor.entity) == actor:
                        with self.store.engine.connect() as c:
                            c.exec_driver_sql("BEGIN")
                            live = self.live.view(c, viewer, state)
                        for record in live["requests"]:
                            if record["status"] == "pending" and self._live_reply(
                                viewer, guard, record
                            ):
                                return
                        if self._live_proposal(
                            actor, proof, viewer, guard, name, state, live, pilots
                        ):
                            return
                    elif actor.entity not in state.sheets and self._enrollment(
                        viewer,
                        guard,
                        actor,
                        proof,
                        name,
                        rows,
                        {ref.entity for ref in native},
                        actor in approved,
                    ):
                        return
            except WorkflowError:
                continue
