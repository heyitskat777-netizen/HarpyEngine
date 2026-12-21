"""Durable signed Pilot release for a single existing Handler-owned native choice."""

import hashlib
import json
import sqlite3
from contextlib import ExitStack, closing

import sqlalchemy as sa
from ordinary_handler_reply import MAX_AGE_SECONDS, QUIET_SECONDS

from girlframe.database import tables as t
from girlframe.services.onboarding import WorkflowError


def canonical_roll_event(c, campaign, action, pilot):
    receipts = t.m2["m2_receipts"]
    proof = c.execute(
        sa.select(receipts.c.id, receipts.c.body_json).where(
            receipts.c.campaign_id == campaign,
            receipts.c.action_id == action["id"],
        )
    ).one_or_none()
    if proof is None or json.loads(proof.body_json) != action["data"]["receipt"]:
        raise WorkflowError("Recover the actual original roll receipt.")
    rolled = c.scalar(
        sa.select(t.events.c.id).where(
            t.events.c.campaign_id == campaign,
            t.events.c.kind.in_(("m2.rolled", "m3.rolled")),
            t.events.c.actor_id == str(pilot),
            sa.func.json_extract(t.events.c.payload_json, "$.action_id") == action["id"],
            sa.func.json_extract(t.events.c.payload_json, "$.receipt_id") == proof.id,
        )
    )
    if rolled is None:
        raise WorkflowError("Recover the canonical roll event.")
    return rolled


class SignedHandlerSelection:
    release_action = "disclose"

    def __init__(self, handler):
        self.handler = handler
        self.store, self.game, self.work = handler.store, handler.game, handler.work
        self.bot = handler.setup.handler
        prefix = "activity.handler_" + self.namespace
        self.disclosed = prefix + "_disclosed"
        self.claimed = prefix + "_claimed"
        self.chosen = prefix + "_chosen"
        self.closed = prefix + "_closed"
        self.stages = (self.disclosed, self.claimed, self.chosen, self.closed)

    def resource(self, identity, viewer):
        return identity

    def public_id(self, identity):
        return identity

    def _events(self, c, identity):
        return {
            kind: json.loads(body) | {"actor": int(actor), "event": event}
            for kind, body, actor, event in c.execute(
                sa.select(
                    t.events.c.kind,
                    t.events.c.payload_json,
                    t.events.c.actor_id,
                    t.events.c.id,
                ).where(
                    t.events.c.campaign_id == self.store.campaign_id,
                    t.events.c.kind.in_(self.stages),
                    t.events.c.command_key.in_(kind + ":" + identity for kind in self.stages),
                )
            )
        }

    def _audit(self, c, identity, kind, actor, data):
        return self.store._audit(c, actor, f"{kind}:{identity}", kind, {"choice": identity, **data})

    def _receipt(self, c, identity):
        body = c.scalar(
            sa.select(t.commands.c.outcome_json).where(
                t.commands.c.campaign_id == self.store.campaign_id,
                t.commands.c.interaction_key == self.native_key + identity,
            )
        )
        return json.loads(body) if body else None

    @staticmethod
    def _stamp(scope):
        return hashlib.sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()

    def _project(self, c, db, viewer, identity):
        history = self._events(c, identity)
        saved = history.get(self.disclosed)
        if saved is not None and saved["actor"] != viewer.user_id:
            raise WorkflowError("The original Pilot owns this private disclosure.")
        if saved is None:
            scope = self._scope(c, db, identity, viewer.user_id)
            return {
                "id": self.public_id(identity),
                "status": "available",
                "scope": self._stamp(scope),
                **self.options(scope),
            }
        if self.closed in history:
            return {"id": self.public_id(identity), "status": history[self.closed]["status"]}
        if receipt := self._receipt(c, identity):
            return {
                "id": self.public_id(identity),
                "status": "filed",
                "native": self.receipt_id(receipt),
            }
        if self.store.clock() > saved["expires"]:
            return {"id": self.public_id(identity), "status": "expired"}
        status = "chosen" if self.chosen in history else "released"
        return {
            "id": self.public_id(identity),
            "status": status,
            "disclosure": saved["event"],
            **self.options(saved["scope"]),
        }

    def list(self, viewer):
        if viewer.ai_pilot or viewer == self.bot:
            return []
        with (
            self.store.engine.connect() as c,
            closing(sqlite3.connect(self.work.records.path)) as db,
        ):
            self.game.authorize(c, viewer, game=False)
            pending = self._pending(c, viewer)
            recent = c.scalars(
                sa.select(sa.func.json_extract(t.events.c.payload_json, "$.choice")).where(
                    t.events.c.campaign_id == self.store.campaign_id,
                    t.events.c.kind == self.disclosed,
                    t.events.c.actor_id == str(viewer.user_id),
                    sa.func.json_extract(t.events.c.payload_json, "$.expires")
                    >= self.store.clock(),
                )
            ).all()
            cards = []
            for identity in dict.fromkeys([*pending, *recent]):
                try:
                    cards.append(self._project(c, db, viewer, identity))
                except WorkflowError:
                    continue
            return cards

    def view(self, viewer, identity):
        with (
            self.store.engine.connect() as c,
            closing(sqlite3.connect(self.work.records.path)) as db,
        ):
            self.game.authorize(c, viewer, game=False)
            if viewer.ai_pilot or viewer == self.bot:
                raise WorkflowError("The original human Pilot owns this disclosure.")
            return self._project(c, db, viewer, identity)

    def perform(self, viewer, identity, key, data):
        action = data.get("action")
        value = (
            {self.release_action: "scope", "withdraw": "disclosure"}.get(action)
            if isinstance(action, str)
            else None
        )
        if value is None or data.keys() != {"action", value} or not isinstance(data[value], str):
            raise ValueError("Use the exact signed disclosure or withdrawal.")

        def authorize(c):
            self.game.authorize(c, viewer, game=False)
            if viewer.ai_pilot or viewer == self.bot:
                raise WorkflowError("The original human Pilot owns this disclosure.")

        def operation(c):
            history = self._events(c, identity)
            saved = history.get(self.disclosed)
            if saved is not None and saved["actor"] != viewer.user_id:
                raise WorkflowError("Use the original pending Handler choice.")
            if self.closed in history or self._receipt(c, identity):
                raise WorkflowError("The original managed disclosure is already closed.")
            if action == "withdraw":
                if not saved or (saved["actor"], saved["event"]) != (
                    viewer.user_id,
                    data["disclosure"],
                ):
                    raise WorkflowError("Withdraw only your original signed disclosure.")
                self._audit(c, identity, self.closed, viewer.user_id, {"status": "withdrawn"})
                return {"status": "withdrawn"}
            if history:
                raise WorkflowError("This choice already has its one signed disclosure.")
            with self.work.write() as db:
                scope = self._scope(c, db, identity, viewer.user_id)
                if self._stamp(scope) != data["scope"]:
                    raise WorkflowError("The source or choice changed. Reopen the disclosure.")
                now = self.store.clock()
                event = self._audit(
                    c,
                    identity,
                    self.disclosed,
                    viewer.user_id,
                    {
                        "scope": scope,
                        "ready": now + QUIET_SECONDS,
                        "expires": now + MAX_AGE_SECONDS,
                    },
                )
                return {"status": "released", "disclosure": event}

        return self.store._write(
            viewer,
            f"handler-{self.namespace}-request:{viewer.user_id}:{key}",
            self.disclosed,
            {"id": identity, **data},
            operation,
            auto_audit=False,
            authorize=authorize,
        )

    def _next(self, c):
        event = t.events
        stage = event.alias()
        identity = sa.func.json_extract(event.c.payload_json, "$.choice")

        def recorded(kind):
            return sa.exists(
                sa.select(stage.c.id).where(
                    stage.c.campaign_id == self.store.campaign_id,
                    stage.c.command_key == kind + ":" + identity,
                )
            )

        return c.scalar(
            sa.select(identity)
            .where(
                event.c.campaign_id == self.store.campaign_id,
                event.c.kind == self.disclosed,
                sa.func.json_extract(event.c.payload_json, "$.ready") <= self.store.clock(),
                ~recorded(self.closed),
                sa.or_(~recorded(self.claimed), recorded(self.chosen)),
                ~sa.exists(
                    sa.select(t.commands.c.interaction_key).where(
                        t.commands.c.campaign_id == self.store.campaign_id,
                        t.commands.c.interaction_key == self.native_key + identity,
                    )
                ),
            )
            .order_by(event.c.seq)
            .limit(1)
        )

    def _verify(self, c, db, identity, history):
        saved = history.get(self.disclosed)
        if (
            saved is None
            or self.closed in history
            or self._receipt(c, identity)
            or not saved["ready"] <= self.store.clock() <= saved["expires"]
            or self._scope(c, db, identity, saved["actor"]) != saved["scope"]
        ):
            raise WorkflowError("The original signed release or native choice changed.")
        return saved

    def _close(self, c, identity, status):
        self._audit(c, identity, self.closed, self.bot.user_id, {"status": status})

    def claim(self):
        with self.store.transaction() as c, self.work.write() as db:
            identity = self._next(c)
            if identity is None:
                return
            history = self._events(c, identity)
            try:
                saved = self._verify(c, db, identity, history)
            except WorkflowError:
                self._close(c, identity, "blocked")
                return
            if self.chosen not in history:
                self._audit(
                    c, identity, self.claimed, self.bot.user_id, {"disclosure": saved["event"]}
                )
                return identity, self.prompt(saved["scope"])
        self._dispatch(identity, saved)

    def apply(self, identity, packet, decision):
        with self.store.transaction() as c, self.work.write() as db:
            history = self._events(c, identity)
            claim = history.get(self.claimed)
            if (
                claim is None
                or self.closed in history
                or self.chosen in history
                or self._receipt(c, identity)
            ):
                return
            try:
                saved = self._verify(c, db, identity, history)
                if (
                    claim["actor"] != self.bot.user_id
                    or claim["disclosure"] != saved["event"]
                    or packet != self.prompt(saved["scope"])
                ):
                    raise WorkflowError("The original signed selection packet changed.")
            except WorkflowError:
                self._close(c, identity, "blocked")
                return
            if not isinstance(decision, self.decision_type) or not self.allowed(
                packet, decision.choice
            ):
                waiting = isinstance(decision, self.decision_type) and decision.choice == "WAIT"
                self._close(c, identity, "waiting" if waiting else "unavailable")
                return
            self._audit(
                c,
                identity,
                self.chosen,
                self.bot.user_id,
                {"claim": claim["event"], "choice": decision.choice},
            )
        self._dispatch(identity, saved)

    def _dispatch(self, identity, saved):
        try:
            with self.store.engine.connect() as c:
                chosen = self._events(c, identity).get(self.chosen)
            packet = self.prompt(saved["scope"])
            if chosen is None or not self.allowed(packet, chosen["choice"]):
                raise WorkflowError("Recover the exact saved Handler choice.")

            with ExitStack() as stack:

                def guard(c):
                    history = self._events(c, identity)
                    current = self._verify(
                        c, stack.enter_context(self.work.write()), identity, history
                    )
                    claim = history.get(self.claimed)
                    if (
                        current != saved
                        or claim is None
                        or history.get(self.chosen) != chosen
                        or claim["actor"] != self.bot.user_id
                        or chosen["actor"] != self.bot.user_id
                        or chosen["claim"] != claim["event"]
                        or claim["disclosure"] != current["event"]
                    ):
                        raise WorkflowError("Recover the exact saved Handler choice.")

                self.file(identity, saved["scope"], chosen["choice"], guard)
        except WorkflowError:
            with self.store.transaction() as c:
                if self.closed not in self._events(c, identity) and not self._receipt(c, identity):
                    self._close(c, identity, "blocked")
