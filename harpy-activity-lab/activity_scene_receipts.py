"""Use the native ledger and public outbox to identify real scene roll receipts."""

import sqlalchemy as sa
from scene_plays import TRANSCRIPT_PLAYS

from girlframe.database import tables

ROLL_EVENTS = ("m2.rolled", "m3.rolled")


def committed_rolls(c, campaign, after, through):
    """Read only commits backed by the exact saved roll and a public receipt filing."""
    events = tables.events
    actions, rolls, outbox = (
        tables.m2[name] for name in ("m2_actions", "m2_receipts", "m2_outbox")
    )
    filing = events.alias("original_filing")
    first_key = (
        sa.select(filing.c.command_key)
        .where(
            filing.c.campaign_id == campaign,
            sa.func.json_extract(filing.c.payload_json, "$.action_id") == actions.c.id,
        )
        .order_by(filing.c.seq)
        .limit(1)
        .scalar_subquery()
    )
    public = (
        sa.select(1)
        .select_from(outbox)
        .where(
            outbox.c.campaign_id == campaign,
            outbox.c.action_id == actions.c.id,
            outbox.c.channel_id == actions.c.channel_id,
            sa.func.json_extract(outbox.c.body_json, "$.kind") == "receipt",
            sa.func.json_extract(outbox.c.body_json, "$.receipt.id") == rolls.c.id,
            sa.func.json_type(outbox.c.body_json, "$.private_recipient").is_(None),
        )
        .exists()
    )
    return c.execute(
        sa.select(
            events.c.seq,
            events.c.created_utc.label("created"),
            events.c.actor_id.label("rolled_by"),
            actions.c.id,
            actions.c.actor_id,
            actions.c.scene_id,
            actions.c.channel_id,
            actions.c.body_json,
            rolls.c.id.label("roll_id"),
            first_key.label("filed_key"),
        )
        .select_from(
            events.join(
                rolls,
                sa.and_(
                    rolls.c.campaign_id == events.c.campaign_id,
                    rolls.c.action_id == sa.func.json_extract(events.c.payload_json, "$.action_id"),
                    rolls.c.id == sa.func.json_extract(events.c.payload_json, "$.receipt_id"),
                ),
            ).join(
                actions,
                sa.and_(
                    actions.c.campaign_id == rolls.c.campaign_id, actions.c.id == rolls.c.action_id
                ),
            )
        )
        .where(
            events.c.campaign_id == campaign,
            events.c.seq > after,
            events.c.seq <= through,
            events.c.kind.in_(ROLL_EVENTS),
            sa.func.json_extract(actions.c.body_json, "$.play").in_(TRANSCRIPT_PLAYS),
            sa.func.json_type(actions.c.body_json, "$.private_audience").is_(None),
            public,
        )
        .order_by(events.c.seq)
    ).mappings()
