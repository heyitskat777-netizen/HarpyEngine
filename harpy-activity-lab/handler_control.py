"""Who operates the Activity's existing bot-appointed Handler."""

import json

import sqlalchemy as sa

from girlframe.database import tables as t
from girlframe.services.handler_setup import HandlerService
from girlframe.services.onboarding import WorkflowError

EVENT = "activity.handler_control_changed"


class HandlerControl:
    def __init__(self, store):
        self.store = store
        self.handler = HandlerService(store)
        self.bot = store.policy.application_id

    def current(self, connection):
        record = connection.execute(
            sa.select(t.events.c.seq, t.events.c.payload_json)
            .where(t.events.c.campaign_id == self.store.campaign_id, t.events.c.kind == EVENT)
            .order_by(t.events.c.seq.desc())
            .limit(1)
        ).first()
        if record is None:
            return 0, self.bot
        return record.seq, int(json.loads(record.payload_json)["controller"])

    def supported(self, connection):
        return self.handler.current(connection)[1].handler_id == self.bot

    def human_control(self, connection):
        return self.supported(connection) and self.current(connection)[1] != self.bot

    def allows(self, connection, viewer):
        return (
            viewer.user_id != self.bot
            and self.current(connection)[1] == viewer.user_id
            and self.supported(connection)
            and self.handler._member(connection, viewer.user_id)
        )

    def change(self, viewer, key, expected, controller, *, owner):
        def authorize(connection):
            self.store._membership(connection, viewer)
            if viewer.user_id != owner:
                raise WorkflowError("Only the campaign owner can change the Handler controller.")
            if not self.supported(connection):
                raise WorkflowError(
                    "This campaign does not have a HarpyEngine Handler to hand over."
                )

        def apply(connection):
            revision, current = self.current(connection)
            if expected != revision:
                raise WorkflowError("The Handler controller changed. Refresh the group worksheet.")
            if not self.handler._member(connection, controller):
                raise WorkflowError("Choose HarpyEngine or an active campaign member.")
            if controller != current:
                self.store._audit(
                    connection, viewer.user_id, key, EVENT, {"controller": str(controller)}
                )
                revision, _ = self.current(connection)
            return {"revision": revision, "current": str(controller)}

        return self.store._write(
            viewer,
            key,
            EVENT,
            {"revision": expected, "controller": controller},
            apply,
            auto_audit=False,
            authorize=authorize,
        )
