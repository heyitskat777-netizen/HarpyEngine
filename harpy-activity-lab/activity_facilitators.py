"""Campaign-owner appointments for the Activity's facilitator desk."""

import json

import sqlalchemy as sa

from girlframe.database import tables as t
from girlframe.engine.ai_pilot_intake import AI_PILOT_ROLE
from girlframe.services.campaign_difficulty import review_facilitator
from girlframe.services.handler_setup import HandlerService
from girlframe.services.onboarding import WorkflowError

EVENT = "activity.facilitators_filed"


def appointments(c, store):
    row = c.execute(
        sa.select(t.events.c.seq, t.events.c.payload_json)
        .where(t.events.c.campaign_id == store.campaign_id, t.events.c.kind == EVENT)
        .order_by(t.events.c.seq.desc())
        .limit(1)
    ).first()
    return (row.seq, tuple(json.loads(row.payload_json)["members"])) if row else (0, ())


def may_facilitate(c, store, viewer):
    if viewer.ai_pilot or viewer.user_id == store.policy.application_id:
        return False
    return review_facilitator(c, store) == viewer.user_id or (
        store.managed_activity and str(viewer.user_id) in appointments(c, store)[1]
    )


class CampaignFacilitators:
    def __init__(self, setup, owner):
        self.store, self.records = setup.store, setup.records
        self.owner = owner

    def _authorize(self, c, viewer):
        self.store.guild_member(viewer)
        self.store._membership(c, viewer)
        if not self.store.managed_activity or self.owner != viewer.user_id:
            raise WorkflowError("Only the campaign owner can manage its facilitators.")

    def _members(self, c):
        return set(
            c.scalars(
                sa.select(t.members.c.user_id).where(
                    t.members.c.campaign_id == self.store.campaign_id,
                    t.members.c.active.is_(True),
                    t.members.c.role != AI_PILOT_ROLE,
                    t.members.c.user_id != str(self.store.policy.application_id),
                )
            )
        )

    def view(self, viewer):
        with self.store.engine.connect() as c:
            self._authorize(c, viewer)
            lead = review_facilitator(c, self.store)
            revision, assigned = appointments(c, self.store)
            profiles = HandlerService(self.store)._roster(c)
            members = self._members(c)
        names = self.records.discord_names()

        def label(identity):
            callsign = profiles.get(int(identity), {}).get("callsign")
            return (
                callsign
                if callsign and callsign.casefold() != "recruit"
                else names.get(identity) or "Campaign member · " + identity[-4:]
            )

        return {
            "revision": revision,
            "lead": label(str(lead)) if lead is not None else None,
            "members": [
                {"id": identity, "name": label(identity), "selected": identity in assigned}
                for identity in sorted(
                    members - {str(lead)}, key=lambda key: (label(key).casefold(), key)
                )
            ],
        }

    def change(self, viewer, key, expected, members):
        members = tuple(sorted(members))

        def apply(c):
            revision, prior = appointments(c, self.store)
            if revision != expected:
                raise WorkflowError("The facilitator roster changed. Reopen Campaign Setup.")
            lead = review_facilitator(c, self.store)
            if len(set(members)) != len(members) or not set(members) <= self._members(c) - {
                str(lead)
            }:
                raise WorkflowError(
                    "Choose current human campaign members for the facilitator roster."
                )
            if members != prior:
                self.store._audit(c, viewer.user_id, key, EVENT, {"members": list(members)})
                revision, _ = appointments(c, self.store)
            return {"revision": revision}

        return self.store._write(
            viewer,
            "activity-facilitators:" + key,
            EVENT,
            {"revision": expected, "members": members},
            apply,
            authorize=lambda c: self._authorize(c, viewer),
            auto_audit=False,
        )
