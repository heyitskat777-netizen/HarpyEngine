"""Private, source-bound review of the proposed first campaign mission."""

import hashlib
import json
from typing import Annotated

import sqlalchemy as sa
from pydantic import Field, StringConstraints

from girlframe.ai.contracts import Contract
from girlframe.database import tables as t
from girlframe.engine.campaign_opening import Opening
from girlframe.services import campaign_time_history as calendar

GATE = "campaign_bible.reviewed"
CLOSE = "m2.scene_closed"
CONSENT = "campaign_bible.source_consent"
Prose = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]
Source = Annotated[str, StringConstraints(pattern=r"^(line|sheet)-[0-9]+$")]


class Theme(Contract):
    tension: Prose
    counterpoint: Prose
    sheet: Source
    intro: Source


class Arc(Contract):
    trigger: Prose
    player_choice: Prose
    possible_consequences: list[Prose] = Field(min_length=2, max_length=3)
    if_declined: Prose
    sheet: Source
    intro: Source


class FirstMission(Contract):
    objective: Prose
    opening_situation: Prose
    location_or_contact: Prose
    briefing_options: list[Prose] = Field(min_length=2, max_length=2)
    stakes: Prose
    immediate_choice: Prose
    approaches: list[Prose] = Field(min_length=2, max_length=4)
    way_out: Prose
    end_condition: Prose
    sheet: Source
    intro: Source


class BibleProposal(Contract):
    """All generated content is proposed material; the server owns the evidence and grants."""

    themes: list[Theme] = Field(min_length=1, max_length=4)
    arcs: list[Arc] = Field(min_length=1, max_length=5)
    first_mission: FirstMission

    def uses_sources(self, sheets: set[str], lines: set[str]) -> bool:
        items: tuple[Theme | Arc | FirstMission, ...] = (*self.themes, *self.arcs, self.first_mission)
        return all(item.sheet in sheets and item.intro in lines for item in items)


def digest(value: object) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
    return hashlib.sha256(encoded).hexdigest()


def current_close(c: sa.Connection, campaign: str, record: Opening) -> str | None:
    scenes = t.m2["m2_scenes"]
    still_open = c.scalar(
        sa.select(scenes.c.id).where(
            scenes.c.campaign_id == campaign,
            scenes.c.id == record.scene,
            scenes.c.channel_id == str(record.channel),
            scenes.c.open.is_(True),
        )
    )
    if still_open is not None:
        return None
    event = c.execute(
        calendar.query(campaign, CLOSE)
        .with_only_columns(t.events.c.id)
        .where(sa.func.json_extract(t.events.c.payload_json, "$.scene_id") == record.scene)
        .order_by(t.events.c.seq.desc())
        .limit(1)
    ).scalar_one_or_none()
    return str(event) if event is not None else None


def consent_receipts(c: sa.Connection, campaign: str, record: Opening) -> dict[str, str]:
    receipts: dict[str, str] = {}
    seen: set[str] = set()
    rows = c.execute(
        calendar.query(campaign, CONSENT)
        .where(sa.func.json_extract(t.events.c.payload_json, "$.scene") == record.scene)
        .order_by(t.events.c.seq.desc())
    ).mappings()
    for row in rows:
        actor = row["actor_id"]
        if actor not in seen and json.loads(row["payload_json"])["allow"]:
            receipts[actor] = row["id"]
        seen.add(actor)
    return receipts


def reviewed_objective(c: sa.Connection, campaign: str, record: Opening) -> str | None:
    close = current_close(c, campaign, record)
    if close is None:
        return None
    saved = c.scalar(
        calendar.query(campaign, GATE)
        .with_only_columns(t.events.c.payload_json)
        .where(
            sa.func.json_extract(t.events.c.payload_json, "$.scene") == record.scene,
            sa.func.json_extract(t.events.c.payload_json, "$.close") == close,
        )
        .order_by(t.events.c.seq.desc())
        .limit(1)
    )
    if saved is None:
        return None
    review = json.loads(saved)
    members = set(
        c.scalars(
            sa.select(t.members.c.user_id).where(
                t.members.c.campaign_id == campaign,
                t.members.c.active.is_(True),
            )
        )
    )
    consents = consent_receipts(c, campaign, record)
    if set(consents) <= members and review["consents"] == consents:
        return str(review["objective"])
    return None
