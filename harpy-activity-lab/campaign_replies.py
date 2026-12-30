"""Campaign settings for ordinary Activity replies, independent from proposed native effects."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from hashlib import sha256

import sqlalchemy as sa
from scene_questions import SceneQuestions

from girlframe.database import tables as t
from girlframe.services.campaign_difficulty import uses_single_intro_scene
from girlframe.services.onboarding import WorkflowError

SWITCH = "activity.campaign_replies"
ASSISTANCE = "director.reviewed_activity_policy"
PILOTS = "activity.background_pilots_policy"


def latest(c, campaign, kind, *where):
    return c.execute(
        sa.select(t.events.c.seq, t.events.c.payload_json)
        .where(t.events.c.campaign_id == campaign, t.events.c.kind == kind, *where)
        .order_by(t.events.c.seq.desc())
        .limit(1)
    ).first()


def epoch(*parts):
    # Opaque, exactly representable by a browser. No actor or provider identifiers in the UI.
    return int(sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:12], 16) + 1


class CampaignReplies:
    """Bound only after the launcher's own campaign, credential and roster checks."""

    def __init__(self, runtime, pilot_ready):
        self.runtime = runtime
        self.setup = runtime.setup
        self.store = self.setup.store
        self.pilots = runtime.pilot_background
        self.handler = runtime.ordinary_handler
        self.pilot_ready = pilot_ready
        self.managed_turns = None
        self.questions = SceneQuestions(self)
        with self.store.engine.connect() as c:
            # A new worker must not wake a choice it never saw open.
            self.first_event = (
                c.scalar(
                    sa.select(sa.func.max(t.events.c.seq)).where(
                        t.events.c.campaign_id == self.store.campaign_id
                    )
                )
                or 0
            )
        if self.pilots is not None:
            self.pilots.observer.reply_policy = self
        if runtime.pilot_comms is not None:
            runtime.pilot_comms.observer.reply_policy = self
        if self.handler is not None:
            from handler_scene_turns import HandlerSceneTurns

            self.handler.reply_policy = self
            self.managed_turns = HandlerSceneTurns(self)

    def current(self):
        return not self.runtime.retired and not self.runtime.resetting

    def switch(self, c):
        """An explicit reply pause survives a change to reviewed assistance and vice versa."""
        campaign = self.store.campaign_id
        specific = latest(c, campaign, SWITCH)
        general = latest(c, campaign, ASSISTANCE)
        number = max(specific[0] if specific else 0, general[0] if general else 0)
        if not self.current() or not self.store._binding_matches(c):
            return number, False
        if specific and json.loads(specific[1]).get("enabled") is not True:
            return number, False
        if general and general[0] == number:
            return number, json.loads(general[1]).get("enabled") is True
        if specific:
            return number, True
        # A legacy role approval applies only to the role that was approved.
        return 0, None

    def pilot_policy(self, c, original, *, ordinary):
        number, enabled = self.switch(c)
        if original["revision"] or not ordinary:
            active = original["enabled"]
        elif enabled is None:
            active = (
                self.pilots is not None
                and self.pilot_ready()
                and uses_single_intro_scene(c, self.store.campaign_id)
                and bool(self.pilots.roster(c))
            )
        else:
            active = enabled
        return {
            "enabled": active and enabled is not False,
            "revision": epoch(number, original["revision"]) if number else original["revision"],
        }

    def handler_policy(self, c, db):
        revision, enabled = self.handler._policy(db)
        number, active = self.switch(c)
        # A credential change, Controller Stop or old unmatched scope is never an unset seat.
        if not revision:
            if active is None:
                enabled = self.handler_default(c)
            else:
                enabled = active
        return (epoch(number, revision) if number else revision), enabled and active is not False

    def handler_default(self, c):
        if not self.handler.enrollment.ready() or not uses_single_intro_scene(
            c, self.store.campaign_id
        ):
            return False
        try:
            # Permission follows the assigned AI Handler through human review.
            # Each Play still checks its required controller before acting.
            _, controller = self.handler.control.current(c)
            self.handler._actor(c, controller=controller)
        except WorkflowError:
            return False
        return True

    def withdrawn(self, c, scene_id):
        # Legacy consent=False may have been acknowledged without storing a zero
        # (e.g. before an actor ever joined observation). Retain that explicit
        # decision. Absence of a decision is different from a refusal.
        event = t.events.c
        decisions = {}
        for owner, allowed in c.execute(
            sa.select(event.actor_id, sa.func.json_extract(event.payload_json, "$.consent"))
            .where(
                event.campaign_id == self.store.campaign_id,
                event.kind == "director.consent",
                sa.func.json_extract(event.payload_json, "$.scene_id") == scene_id,
            )
            .order_by(event.seq.desc())
        ):
            decisions.setdefault(str(owner), allowed)
        return {owner: 0 for owner, allowed in decisions.items() if allowed == 0}

    def manage(self, c, viewer):
        if viewer.ai_pilot or not self.current() or not self.store._binding_matches(c):
            return False
        if self.handler and not self.handler._facilitator(c, viewer):
            return False
        return self.pilots is None or self.pilots.observer.facilitator(c) == viewer.user_id

    def read(self, c, viewer):
        self.setup.game.authorize(c, viewer, game=False)
        number, switch = self.switch(c)
        pilot_revision, pilot, stopped = 0, False, False
        if self.pilots is not None:
            observer = self.pilots.observer
            original = observer.original_policy(c)
            pilot_revision = original["revision"]
            stopped = bool(pilot_revision and not original["enabled"])
            pilot = self.pilot_policy(c, original, ordinary=True)["enabled"]
        handler_revision, handler, held = 0, False, False
        if self.handler is not None:
            with closing(sqlite3.connect(self.setup.records.path)) as db:
                db.execute("BEGIN")
                handler_revision, was_on = self.handler._policy(db)
                held = bool(handler_revision and not was_on)
                handler = self.handler_policy(c, db)[1]
        active = switch is True or pilot or handler
        return {
            "revision": epoch(number, pilot_revision, handler_revision),
            "manage": self.manage(c, viewer),
            "enabled": active,
            "paused": switch is False,
            "pilots": pilot,
            "handler": handler,
            "pilot_stop": stopped,
            "handler_stop": held,
            "pilot_available": self.pilots is not None and self.pilot_ready(),
            "handler_available": self.handler is not None and self.handler.enrollment.ready(),
        }

    def view(self, viewer, room=None):
        with self.store.engine.connect() as c:
            result = self.read(c, viewer)
            if room is not None and self.managed_turns is not None:
                result.update(self.managed_turns.status(c, viewer, room))
            if room is not None and result["enabled"] and not result["paused"]:
                try:
                    result["questions"] = self.questions.visible(c, viewer, room)
                except (WorkflowError, ValueError, sqlite3.Error, sa.exc.SQLAlchemyError):
                    # Clearing a projection is safer than displaying a stale question.
                    result["questions"] = None
            return result

    def room_post(self, viewer, key, data, *, pilot_mode):
        previous = data.get("question")
        parent = None
        if "question" in data:
            if data.keys() != {"target", "text", "question"} or not isinstance(data["text"], str):
                raise ValueError
            if (
                type(previous) is not int
                or not 0 < previous < 2**63
                or not isinstance(data["target"], str)
            ):
                raise ValueError
            with closing(sqlite3.connect(self.setup.records.path)) as db:
                saved = db.execute(
                    """SELECT d.rowid FROM dialogue d JOIN scene_questions q ON q.entry=d.rowid
                       WHERE d.actor=? AND d.room=? AND d.request_key=? AND d.body=?
                         AND q.previous=?""",
                    (viewer.user_id, data["target"], key, data["text"].strip(), previous),
                ).fetchone()
                if saved:
                    return {"entry": saved[0]}
            parent = self.questions.check(viewer, data["target"], previous, data["text"])
            data = {"text": data["text"], "target": data["target"]}

        def capture(entry):
            route = self.managed_turns or self.pilots
            if route:
                followup = (
                    None
                    if parent
                    else self.questions.followup(viewer, data["target"], data["text"], entry)
                )
                target = route.capture(
                    viewer, data["target"], data["text"], entry, followup=followup
                )
                if target:
                    self.questions.remember(viewer, data["target"], entry, target, parent)

        return self.setup.perform(
            viewer, key, "room-post", data, pilot_mode=pilot_mode, after_dialogue=capture
        )

    def configure(self, viewer, key, data):
        if data.keys() != {"enabled", "revision"} or (
            type(data["enabled"]) is not bool or type(data["revision"]) is not int
        ):
            raise ValueError("Use the displayed campaign reply setting.")

        def authorize(c):
            self.setup.game.authorize(c, viewer, game=False)
            if not self.manage(c, viewer):
                raise WorkflowError("Only the current campaign facilitator can change AI replies.")

        def operation(c):
            before = self.read(c, viewer)
            if before["revision"] != data["revision"]:
                raise WorkflowError("AI reply settings changed. Refresh before continuing.")
            if before["enabled"] == data["enabled"]:
                raise WorkflowError("AI replies already have that setting.")
            return {"enabled": data["enabled"]}

        return self.store._write(viewer, key, SWITCH, data, operation, authorize=authorize)

    def floor(self, c, scene):
        """Never re-run a Play across service, policy, consent or safety boundaries."""
        ev = t.events.c
        field = sa.func.json_extract
        return max(
            self.first_event,
            c.scalar(
                sa.select(sa.func.max(ev.seq)).where(
                    ev.campaign_id == self.store.campaign_id,
                    sa.or_(
                        ev.kind.in_((SWITCH, ASSISTANCE, PILOTS, "safety.changed")),
                        sa.and_(
                            ev.kind.in_(("director.consent", "director.policy")),
                            field(ev.payload_json, "$.scene_id") == scene,
                        ),
                        sa.and_(
                            ev.kind == "safety.scene_changed",
                            field(ev.payload_json, "$.scene") == scene,
                        ),
                    ),
                )
            )
            or 0,
        )

    def new_play(self, c, scene, action):
        ev = t.events.c
        started = c.scalar(
            sa.select(sa.func.min(ev.seq)).where(
                ev.campaign_id == self.store.campaign_id,
                ev.kind == "m2.play_confirmed",
                sa.func.json_extract(ev.payload_json, "$.action_id") == action,
            )
        )
        return bool(started and started > self.floor(c, scene))
