"""A signed Handler ruling, followed by separate native filing and performance."""

import json
import sqlite3
from contextlib import ExitStack, closing

import sqlalchemy as sa
from deferred_handler_play import DeferredHandlerPlay
from ordinary_handler_reply import MAX_AGE_SECONDS, PunishDecision, PunishPrompt

from girlframe.ai.conversation import RULES_IN_PROSE
from girlframe.database import tables as t
from girlframe.engine import m3_role_punishments as roles
from girlframe.engine.m3_actor_bonds import depth
from girlframe.engine.m3_actor_state import ActorRef
from girlframe.engine.m3_handler_play_state import Effect
from girlframe.engine.m3_punishments import Details, validate
from girlframe.engine.m3_role_punishment_state import Instruction
from girlframe.services.campaign_difficulty import require_consequence
from girlframe.services.m2_state import load_state
from girlframe.services.m3_access import Access
from girlframe.services.m3_actors import profiles
from girlframe.services.m3_handler_plays import HandlerPlayService, _open_role_punishment, _source
from girlframe.services.m3_role_punishments import available_for_case
from girlframe.services.onboarding import WorkflowError
from girlframe.services.read_only_bot import GuildViewer

OPTIONS = ("quality_time", "reduced_socialization", "strict_regulations")


class ManagedPunishRulings(DeferredHandlerPlay):
    recover_chosen = False

    def __init__(self, handler):
        super().__init__(handler, "punish")
        self.reviewed = "activity.handler_punish_reviewed"
        self.accepted = "activity.handler_punish_executor_accepted"
        self.filed = "activity.handler_punish_filed"
        self.stages += (self.reviewed, self.accepted, self.filed)

    def _prepare(self, c, db, grant, room, author, fields, *, operator=None):
        state, source = _source(c, self.game, grant)
        handler = source.chooser_actor
        roster = [
            ActorRef(kind="pilot", entity=uid, incarnation=sheet.character_id)
            for uid, sheet in state.sheets.items()
            if sheet.character_id
        ]
        executor = next(
            (ref for ref in (handler, *roster) if ref and ref.token == fields["executor"]), None
        )
        if executor is None:
            raise WorkflowError("Choose the original Handler or a current human Pilot executor.")
        extra = () if executor == handler else (int(executor.entity),)
        control, scope, _, target = self._scope(
            c,
            db,
            grant,
            room,
            authored_by=author,
            operator=operator,
            additional=extra,
        )
        Access(self.store).authorize(c, self.bot, "discipline")
        if executor == target or author in extra:
            raise WorkflowError("Use a separate, independently signed executor.")
        if extra:
            person = GuildViewer(extra[0], self.store.policy.guild_id, True, False)
            self.game.authorize(c, person, game=False)
        effect = Effect(kind="punish", account=fields["account"], target=target, executor=executor)
        # This is a copy of canonical state. Native allocation and role eligibility run
        # on the copy; the review and choice stages create no case or required work.
        preview = _open_role_punishment(self.game, c, state, source, effect, source.source_event)
        case = preview.role_punishments[-1]
        if case.executor != executor or case.executor_controller != int(executor.entity):
            raise WorkflowError("The actual executor or controller changed.")
        scope.update(executor=case.executor_controller, executor_frame=case.executor_frame)
        if case.subject != target or case.subject_controller != scope["pilot"]:
            return control, scope, effect, {}, "reassignment"
        bound = profiles(c, self.store.campaign_id)
        scope["roles"] = {
            "subject": roles.view(state, case.subject, bound).label,
            "executor": roles.view(state, case.executor, bound).label,
        }
        available = available_for_case(preview, case, bound)
        menu = {}
        for kind, terms in fields["options"].items():
            require_consequence(c, self.store.campaign_id, kind)
            if kind not in available:
                raise WorkflowError(
                    "The chosen instruction is unavailable to these original roles."
                )
            if kind == "quality_time":
                if depth(state, target, executor) >= 2:
                    raise WorkflowError(
                        "An Intense Bond requires a separate review of its overflow."
                    )
                details = Details(kind=kind, tag=terms)
            elif kind == "reduced_socialization":
                if not depth(state, target, executor):
                    raise WorkflowError("Choose the parties' actual current Bond.")
                details = Details(kind=kind, bond_with=int(executor.entity))
                terms = "Reduce the existing Bond with the original executor by one."
            else:
                details = Details(kind=kind, regulation=terms)
            severity = validate(details)
            menu[kind.upper()] = {
                "kind": kind,
                "terms": terms,
                "severity": severity,
                "instruction": Instruction(
                    kind=kind, details_json=details.model_dump_json()
                ).model_dump(),
            }
        return control, scope, effect, menu, None

    def _context(self, c, db, grant, approval, *, operator=None):
        control, scope, effect, menu, hold = self._prepare(
            c,
            db,
            grant,
            approval["room"],
            approval["actor"],
            approval["fields"],
            operator=operator,
        )
        if (
            effect.model_dump(mode="json") != approval["effect"]
            or menu != approval["menu"]
            or hold != approval["hold"]
        ):
            raise WorkflowError("The native options or the original roles changed.")
        return control, scope

    def _handoff(self, c, db, grant, approval):
        control, scope = self._context(c, db, grant, approval)
        self._prove_transfer(c, control, scope, approval)
        if approval["hold"]:
            raise WorkflowError("The actual recipient requires a new signed resolution.")
        return control

    def _prompt(self, approval):
        return PunishPrompt(
            approval["fields"]["account"],
            tuple((choice, row["terms"]) for choice, row in approval["menu"].items()),
        )

    def _audit_step(self, c, viewer_id, grant, kind, payload):
        return self.store._audit(c, viewer_id, f"{kind}:{grant}", kind, payload)

    def apply(self, grant, packet, decision):
        with self.store.transaction() as c, self.work.write() as db:
            events = self._events(c, grant)
            claim = events.get(self.claimed)
            if claim is None or self.closed in events or self.chosen in events:
                return
            try:
                approval, released = self._verify(c, db, grant, events)
                if (
                    packet != self._prompt(approval)
                    or claim["actor"] != self.bot.user_id
                    or claim["approval"] != approval["event"]
                    or claim["release"] != released["event"]
                ):
                    raise WorkflowError("Recover the original decision packet.")
            except WorkflowError:
                self._close(c, grant, self.bot.user_id, "blocked")
                return
            if not isinstance(decision, PunishDecision) or decision.choice not in approval["menu"]:
                waiting = isinstance(decision, PunishDecision) and decision.choice == "WAIT"
                self._close(c, grant, self.bot.user_id, "waiting" if waiting else "unavailable")
                return
            self._audit_step(
                c,
                self.bot.user_id,
                grant,
                self.chosen,
                {
                    "claim": claim["event"],
                    "choice": decision.choice,
                },
            )

    def _reviewer(self, c, viewer, approval):
        return viewer.user_id not in {
            approval["scope"]["pilot"],
            approval["scope"]["executor"],
        } and (self.handler._facilitator(c, viewer))

    def _roles(self, c, viewer, approval, events):
        self.game.authorize(c, viewer, game=False)
        scope = approval["scope"]
        operator = viewer.user_id == approval["actor"]
        subject = viewer.user_id == scope["pilot"]
        choice = events.get(self.chosen, {}).get("choice")
        option = approval["menu"].get(choice)
        review_needed = (
            approval["hold"]
            or option is not None
            and (option["severity"] != "minor" or scope["executor"] != self.bot.user_id)
        )
        reviewer = review_needed and self._reviewer(c, viewer, approval)
        executor = (
            viewer.user_id == scope["executor"] != self.bot.user_id
            and self.reviewed in events
            and events[self.reviewed]["approve"]
        )
        if viewer.ai_pilot or not (operator or subject or reviewer or executor):
            raise WorkflowError("This ruling is private to the original participants and reviewer.")
        return operator, subject, bool(reviewer), executor

    def _proposal(self, events, approval):
        chosen = events.get(self.chosen)
        claim = events.get(self.claimed)
        released = events.get(self.released)
        if (
            chosen is None
            or claim is None
            or released is None
            or chosen["actor"] != self.bot.user_id
            or claim["actor"] != self.bot.user_id
            or claim["approval"] != approval["event"]
            or claim["release"] != released["event"]
            or chosen["claim"] != claim["event"]
            or chosen["choice"] not in approval["menu"]
            or released["actor"] != approval["scope"]["pilot"]
            or released["approval"] != approval["event"]
            or self.store.clock() < released["ready"]
        ):
            raise WorkflowError("Recover the signed release and exact original AI ruling.")
        return chosen, approval["menu"][chosen["choice"]]

    def _gates(self, c, approved, proposed, option, events):
        external = approved["scope"]["executor"] != self.bot.user_id
        required = external or option["severity"] != "minor"
        review = events.get(self.reviewed)
        consent = events.get(self.accepted)
        reviewer = (
            GuildViewer(review["actor"], self.store.policy.guild_id, True, False)
            if review
            else None
        )
        review_valid = bool(
            review
            and review["approve"]
            and review["proposal"] == proposed["event"]
            and self._reviewer(c, reviewer, approved)
        )
        executor_valid = bool(
            consent
            and consent["actor"] == approved["scope"]["executor"]
            and consent["proposal"] == proposed["event"]
            and review_valid
            and consent["review"] == review["event"]
        )
        return required, review_valid, external, executor_valid

    def _project(self, c, viewer, grant, events):
        approval = events.get(self.approved)
        if approval is None:
            raise WorkflowError("This signed Handler ruling is unavailable.")
        operator, subject, reviewer, executor = self._roles(c, viewer, approval, events)
        response = {"id": grant, "approval": approval["event"], "actions": []}
        if self.closed in events:
            return response | {"status": events[self.closed]["status"]}
        if receipt := self._receipt(c, grant):
            state = load_state(c, self.store.campaign_id)
            case = next(x for x in state.role_punishments if x.id == receipt["case"])
            if case.effect_event is None and (operator or subject or executor):
                response["actions"].append("withdraw")
            return response | {"status": "filed", "receipt": receipt}
        if self.store.clock() > approval["expires"]:
            return response | {"status": "expired"}
        if approval["hold"]:
            if reviewer:
                response["actions"].append("review")
            if operator or subject:
                response["actions"].append("withdraw")
            return response | {"status": "reassignment_review", "proposal": approval["event"]}
        response["account"] = approval["fields"]["account"]
        response["delegated"] = approval["scope"]["executor"] != self.bot.user_id
        response["roles"] = approval["scope"]["roles"]
        if operator or subject or executor:
            response["actions"].append("withdraw")
        if self.chosen not in events:
            if subject and self.released not in events:
                response["actions"].append("release")
            status = "released" if self.released in events else "approved"
            options = [
                dict(kind=row["kind"], terms=row["terms"], severity=row["severity"])
                for row in approval["menu"].values()
            ]
            return response | {"status": status, "options": options}
        chosen, option = self._proposal(events, approval)
        review_required, reviewed, separate, accepted = self._gates(
            c, approval, chosen, option, events
        )
        status = "ready"
        if review_required and not reviewed:
            status = "facilitator_review"
            if reviewer:
                response["actions"].append("review")
        elif separate and not accepted:
            status = "executor_consent"
            if executor:
                response["actions"].append("accept")
        elif operator and self.handler.control.allows(c, viewer):
            response["actions"].append("file")
        return response | {
            "status": status,
            "proposal": chosen["event"],
            "options": [
                dict(kind=option["kind"], terms=option["terms"], severity=option["severity"])
            ],
        }

    def view(self, viewer, grant):
        with self.store.engine.connect() as c:
            return self._project(c, viewer, grant, self._events(c, grant))

    def list(self, viewer):
        with self.store.engine.connect() as c:
            self.game.authorize(c, viewer, game=False)
            sources = c.scalars(
                sa.select(sa.func.json_extract(t.events.c.payload_json, "$.grant"))
                .where(
                    t.events.c.campaign_id == self.store.campaign_id,
                    t.events.c.kind == self.approved,
                )
                .order_by(t.events.c.seq.desc())
            )
            result = []
            for grant in sources:
                try:
                    row = self._project(c, viewer, grant, self._events(c, grant))
                except WorkflowError:
                    continue
                if row["actions"] or row["status"] in (
                    "released",
                    "ready",
                    "facilitator_review",
                    "executor_consent",
                ):
                    result.append(row)
            return result

    def preparations(self, viewer):
        """Only the signed desk can see the original rooms for its pending Punish grants."""
        with (
            self.store.engine.connect() as c,
            closing(sqlite3.connect(self.work.records.path)) as db,
        ):
            if not self.handler.control.allows(c, viewer):
                return {}
            try:
                state, _, _ = self.handler._actor(c, controller=viewer.user_id)
                self.handler._enabled(c, db)
                access = Access(self.store)
                access.authorize(c, self.bot, "plays")
                access.authorize(c, self.bot, "discipline")
                access.require_specialist_rule("handler.handler.punish-them")
            except (ValueError, WorkflowError):
                return {}
            scenes = t.m2["m2_scenes"]
            result = {}
            for grant in state.handler_plays:
                if (
                    grant.offered_play != "punish"
                    or grant.source != "ordinary"
                    or grant.state != "pending"
                    or grant.chooser_actor != self.handler.enrollment.actor
                    or len(grant.targets) != 1
                    or grant.targets[0].kind != "pilot"
                    or self.approved in self._events(c, grant.id)
                ):
                    continue
                channel = c.scalar(
                    sa.select(scenes.c.channel_id).where(
                        scenes.c.campaign_id == self.store.campaign_id,
                        scenes.c.id == grant.scope.scene_id,
                        scenes.c.open.is_(True),
                    )
                )
                room = db.execute(
                    "SELECT room FROM room_channels WHERE channel=?", (channel,)
                ).fetchone()
                if room:
                    result[grant.id] = room[0]
            return result

    @staticmethod
    def _fields(data):
        if data.keys() != {"action", "room", "revision", "account", "executor", "options"}:
            raise ValueError("Choose the original authorized Punishment fields.")
        fields = {name: data[name] for name in ("account", "executor", "options")}
        if type(data["revision"]) is not int or not all(
            isinstance(data[name], str) and data[name].strip()
            for name in ("room", "account", "executor")
        ):
            raise ValueError("Use the current original scene and roles.")
        options = fields["options"]
        if not isinstance(options, dict) or not options or set(options) - set(OPTIONS):
            raise ValueError("Choose the available prepared, non-severe options.")
        for kind, terms in options.items():
            limit = 120 if kind == "quality_time" else 1200
            if (
                not isinstance(terms, str)
                or terms != terms.strip()
                or len(terms) > limit
                or bool(terms) == (kind == "reduced_socialization")
                or RULES_IN_PROSE.search(terms)
            ):
                raise ValueError("Use the exact terms for the selected original option.")
        if RULES_IN_PROSE.search(fields["account"]):
            raise ValueError("Use the original fictional account.")
        return fields

    def perform(self, viewer, grant, key, data):
        action = data.get("action")
        if action == "release":
            return super().perform(viewer, grant, key, data)
        if action == "file" and data.keys() == {"action", "proposal"}:
            return self._file(viewer, grant, key, data["proposal"])
        if action == "approve":
            fields = self._fields(data)
        elif action == "review" and data.keys() == {"action", "proposal", "approve"}:
            if type(data["approve"]) is not bool:
                raise ValueError("Sign the exact review decision.")
        elif not (
            action == "accept"
            and data.keys() == {"action", "proposal"}
            or action == "withdraw"
            and data.keys() == {"action", "approval"}
        ):
            raise ValueError("Choose the original signed Punishment action.")

        def operation(c):
            events = self._events(c, grant)
            approval = events.get(self.approved)
            with self.work.write() as db:
                if action == "approve":
                    if approval is not None or not self.handler.control.allows(c, viewer):
                        raise WorkflowError(
                            "The assigned operator can prepare one ruling per grant."
                        )
                    control, scope, effect, menu, hold = self._prepare(
                        c,
                        db,
                        grant,
                        data["room"],
                        viewer.user_id,
                        fields,
                        operator=viewer.user_id,
                    )
                    if data["revision"] != scope["game_revision"]:
                        raise WorkflowError("The original Play changed. Reopen its form.")
                    event = self._audit_step(
                        c,
                        viewer.user_id,
                        grant,
                        self.approved,
                        dict(
                            grant=grant,
                            room=data["room"],
                            controller=control,
                            scope=scope,
                            fields=fields,
                            effect=effect.model_dump(mode="json"),
                            menu=menu,
                            hold=hold,
                            expires=self.store.clock() + MAX_AGE_SECONDS,
                        ),
                    )
                    return {
                        "status": "reassignment_review" if hold else "approved",
                        "approval": event,
                    }
                if approval is None or self.closed in events:
                    raise WorkflowError("Recover the original open signed ruling.")
                operator, subject, reviewer, executor = self._roles(c, viewer, approval, events)
                if action == "withdraw":
                    if (
                        not (operator or subject or executor)
                        or data["approval"] != approval["event"]
                    ):
                        raise WorkflowError("Only the original signed participants may withdraw.")
                    if receipt := self._receipt(c, grant):
                        state = load_state(c, self.store.campaign_id)
                        if next(
                            x for x in state.role_punishments if x.id == receipt["case"]
                        ).effect_event:
                            raise WorkflowError(
                                "The original native effect has already been performed."
                            )
                    self._close(c, grant, viewer.user_id, "withdrawn")
                    return {"status": "withdrawn"}
                if approval["hold"]:
                    if (
                        not reviewer
                        or action != "review"
                        or data["proposal"] != approval["event"]
                        or data["approve"]
                    ):
                        raise WorkflowError(
                            "Actual reassignment requires a new venue and signed authority."
                        )
                    self._close(c, grant, viewer.user_id, "reassignment_referred")
                    return {"status": "reassignment_referred"}
                self._verify(c, db, grant, events)
                chosen, option = self._proposal(events, approval)
                required, reviewed, external, _ = self._gates(c, approval, chosen, option, events)
                if chosen["event"] != data["proposal"]:
                    raise WorkflowError("Review or accept the exact original proposal.")
                if action == "review" and reviewer and required and self.reviewed not in events:
                    self._audit_step(
                        c,
                        viewer.user_id,
                        grant,
                        self.reviewed,
                        {
                            "proposal": chosen["event"],
                            "approve": data["approve"],
                        },
                    )
                    if not data["approve"]:
                        self._close(c, grant, viewer.user_id, "declined")
                    return {"status": "reviewed" if data["approve"] else "declined"}
                if (
                    action == "accept"
                    and executor
                    and external
                    and reviewed
                    and self.accepted not in events
                ):
                    self._audit_step(
                        c,
                        viewer.user_id,
                        grant,
                        self.accepted,
                        {
                            "proposal": chosen["event"],
                            "review": events[self.reviewed]["event"],
                        },
                    )
                    return {"status": "accepted"}
                raise WorkflowError("This choice belongs to its original Facilitator or executor.")

        return self.store._write(
            viewer,
            f"handler-punish-request:{viewer.user_id}:{key}",
            self.approved,
            {"id": grant, **data},
            operation,
            auto_audit=False,
            authorize=lambda c: self.game.authorize(c, viewer, game=False),
        )

    def _file(self, viewer, grant, key, proposal):
        def original(c):
            self.game.authorize(c, viewer, game=False)
            events = self._events(c, grant)
            approval = events.get(self.approved)
            if approval is None or approval["actor"] != viewer.user_id:
                raise WorkflowError("Only the original signed Handler operator files this ruling.")
            chosen, option = self._proposal(events, approval)
            if proposal != chosen["event"]:
                raise WorkflowError("File the exact original AI ruling.")
            return events, approval, chosen, option

        with self.store.engine.connect() as c:
            events, approval, chosen, option = original(c)
            if receipt := self._receipt(c, grant):
                return {"status": "filed", "receipt": receipt}
        with ExitStack() as stack:

            def guard(c):
                events, saved, proposed, selected = original(c)
                if self._receipt(c, grant):
                    return
                if self.closed in events or not self.handler.control.allows(c, viewer):
                    raise WorkflowError("Return the Handler desk to its original operator to file.")
                db = stack.enter_context(self.work.write())
                control, scope = self._context(c, db, grant, saved, operator=viewer.user_id)
                handoff = self._previous_controller(c, control)
                if (
                    handoff is None
                    or handoff.seq != events[self.released]["controller"]
                    or int(json.loads(handoff.payload_json)["controller"]) != self.bot.user_id
                ):
                    raise WorkflowError("Return the desk directly from the original AI handoff.")
                self._prove_transfer(c, handoff.seq, scope, saved)
                required, reviewed, external, accepted = self._gates(
                    c, saved, proposed, selected, events
                )
                if required and not reviewed or external and not accepted:
                    raise WorkflowError(
                        "File only after Facilitator review and original executor consent."
                    )
                self._audit_step(
                    c,
                    viewer.user_id,
                    grant,
                    self.filed,
                    {
                        "proposal": proposal,
                        "approval": saved["event"],
                        "release": events[self.released]["event"],
                        "review": events.get(self.reviewed, {}).get("event"),
                        "executor": events.get(self.accepted, {}).get("event"),
                        "instruction": selected["instruction"],
                        "request": key,
                    },
                )

            with self.store.source_guard(guard):
                receipt = HandlerPlayService(self.store).submit(
                    self.bot,
                    self.dispatch_prefix + grant,
                    grant,
                    approval["scope"]["game_revision"],
                    "punish",
                    Effect.model_validate_json(json.dumps(approval["effect"])),
                    managed_ruling=(
                        chosen["event"],
                        Instruction.model_validate(option["instruction"]),
                    ),
                )
        return {"status": "filed", "receipt": receipt}
