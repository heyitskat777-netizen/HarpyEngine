"""Private, source-bound review of the proposed first campaign mission."""

import hashlib
import json
from typing import Annotated, Any

import sqlalchemy as sa
from pydantic import Field, StringConstraints

from girlframe.ai.contracts import Contract
from girlframe.ai.mission_direction import CharacterHook, HookContext, MissionIdea
from girlframe.database import tables as t
from girlframe.engine.campaign_opening import Opening
from girlframe.services import campaign_time_history as calendar

GATE = "campaign_bible.reviewed"
CLOSE = "m2.scene_closed"
CONSENT = "campaign_bible.source_consent"
DEFAULTS = "campaign_bible.activity_defaults"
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
    hooks: list[CharacterHook] = Field(
        default_factory=list, max_length=8, exclude_if=lambda x: not x
    )
    direction: MissionIdea | None = Field(default=None, exclude_if=lambda x: x is None)

    def uses_sources(
        self, sheets: set[str], lines: set[str], sources: set[str] | None = None
    ) -> bool:
        items: list[Theme | Arc | FirstMission] = [*self.themes, *self.arcs, self.first_mission]
        refs = {hook.source for hook in self.hooks}
        return (
            len(refs) == len(self.hooks)
            and refs <= (sources or set())
            and all(hook.intro in lines for hook in self.hooks)
            and all(item.sheet in sheets and item.intro in lines for item in items)
        )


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
    default = c.scalar(
        calendar.query(campaign, DEFAULTS)
        .with_only_columns(t.events.c.id)
        .where(sa.func.json_extract(t.events.c.payload_json, "$.scene") == record.scene)
    )
    if default and record.single_intro_scene:
        for member in map(str, record.audience):
            if member not in seen:
                receipts[member] = default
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


def character_sources(
    c: sa.Connection, store: Any, record: Opening, current: Any, consents: dict[str, str]
) -> tuple[list[dict[str, Any]], dict[str, dict[str, str]]]:
    """Build a private allowlist. A legacy transcript grant covers no personal hooks."""
    from girlframe.engine.m3_actor_bonds import current_depth
    from girlframe.services.character_direction import CharacterDirectionService
    from girlframe.services.m2_state import load_state

    shared: set[int] = set()
    cast_grants: set[int] = set()
    default = c.scalar(
        calendar.query(store.campaign_id, DEFAULTS)
        .with_only_columns(t.events.c.id)
        .where(sa.func.json_extract(t.events.c.payload_json, "$.scene") == record.scene)
    )
    if default and record.single_intro_scene:
        for uid in record.audience:
            if consents.get(str(uid)) == default:
                shared.add(uid)
                cast_grants.add(uid)
    for row in c.execute(
        calendar.query(store.campaign_id, CONSENT).where(t.events.c.id.in_(list(consents.values())))
    ).mappings():
        grant = json.loads(row["payload_json"])
        actor = row["actor_id"]
        if (
            not grant.get("allow")
            or grant.get("scene") != record.scene
            or consents.get(actor) != row["id"]
        ):
            continue
        if grant.get("hooks") is True:
            shared.add(int(actor))
        if grant.get("cast_bonds") is True:
            cast_grants.add(int(actor))
    if not (shared or cast_grants):
        return [], {}
    state = load_state(c, store.campaign_id)
    direction = CharacterDirectionService(store)
    available = {}
    sources: list[dict[str, Any]] = []
    bindings: dict[str, dict[str, str]] = {}
    for index, uid in enumerate(current.pilots, 1):
        sheet = state.sheets.get(str(uid))
        if (
            uid not in shared | cast_grants
            or not sheet
            or not sheet.character_id
            or sheet.frame_scrapped
        ):
            continue
        sub = current.submissions.get(str(uid))
        if not sub or sub.sheet.character != sheet.character_id:
            continue
        if uid in cast_grants:
            for item, target in _cast_sources(c, store, state, record, cast_grants, uid, index):
                sources.append(item)
                bindings[item["ref"]] = {str(uid): sheet.character_id, "target": target}
        if uid not in shared:
            continue
        saved = direction.stored(c, str(uid), sheet.character_id)
        notes = saved.notes if saved else sub.notes
        available[uid] = sheet
        text = {
            key: getattr(notes, key)
            for key in ("goal", "hook", "spotlight")
            if getattr(notes, key).strip()
        }
        if text:
            ref = f"story-{index}"
            sources.append({"ref": ref, "cast": [sheet.callsign], "notes": text})
            bindings[ref] = {str(uid): sheet.character_id}
    seen = set()
    for uid, sheet in available.items():
        for bond in sheet.review.bonds:
            other = available.get(bond.counterpart)
            if not other or not sheet.character_id or not other.character_id:
                continue
            if bond.id in seen or not bond.outgoing:
                continue
            # Both activated sheets must attest to the same accepted history.
            if not any(
                x.id == bond.id
                and x.revision == bond.revision
                and x.counterpart == uid
                and x.context == bond.context
                for x in other.review.bonds
            ):
                continue
            depth = current_depth(state, uid, bond.counterpart)
            if not depth:
                continue
            seen.add(bond.id)
            ref = f"bond-{len(seen)}"
            sources.append(
                {
                    "ref": ref,
                    "cast": [sheet.callsign, other.callsign],
                    "depth": depth,
                    "history": bond.context,
                }
            )
            bindings[ref] = {
                str(uid): sheet.character_id,
                str(bond.counterpart): other.character_id,
            }
    return sources, bindings


def _cast_sources(
    c: sa.Connection,
    store: Any,
    state: Any,
    record: Opening,
    grants: set[int],
    uid: int,
    index: int,
) -> list[tuple[dict[str, Any], str]]:
    """Only the pilot's approved perspective and proved, shared starting wording."""
    from girlframe.engine.m3_actor_bonds import current_ref, depth
    from girlframe.engine.m3_actor_state import ActorRef
    from girlframe.engine.m3_handler_consequences import active_handler
    from girlframe.engine.npc_bonds import NPC_ROLES
    from girlframe.services.m3_handler_creation import HandlerCreationService

    pilot = current_ref(state, uid)
    sheet = state.sheets[str(uid)]
    result: list[tuple[dict[str, Any], str]] = []
    persona = state.handler_persona
    handler = active_handler(state)
    automated = (
        record.handler == store.policy.application_id
        and record.handler_control != "player"
        and (record.handler_control == "ai" or store.managed_activity)
    )
    if automated:
        control = c.scalar(
            calendar.query(store.campaign_id, "activity.handler_control_changed")
            .with_only_columns(t.events.c.payload_json)
            .order_by(t.events.c.seq.desc())
            .limit(1)
        )
        if control and int(json.loads(control)["controller"]) != record.handler:
            automated = False
    if (
        handler
        and persona
        and persona.owner == state.handler == record.handler
        and (automated or record.handler in grants)
    ):
        history = HandlerCreationService(store)._accepted_pilot_history(c, state, pilot)
        if history and (level := depth(state, pilot, handler)):
            result.append(
                (
                    {
                        "ref": f"handler-{index}",
                        "cast": [sheet.callsign, persona.draft.name],
                        "history": history,
                        "depth": level,
                        "kind": "accepted_handler_history",
                    },
                    handler.token,
                )
            )
    world = state.world
    if world is None:
        return result
    for link in world.starting_npc_links:
        if link.owner != uid or link.character_id != pilot.incarnation:
            continue
        saved = next((b for b in sheet.review.creation.npc_bonds if b.slot == link.slot), None)
        npc = next((n for n in world.npcs if n.id == link.npc and n.alive and n.revealed), None)
        roles = NPC_ROLES.get(sheet.girl, ())
        if not saved or not npc or not 0 <= link.slot < len(roles):
            continue
        target = ActorRef(kind="npc", entity=npc.id)
        if level := depth(state, pilot, target):
            viewpoint = saved.feelings.strip()
            history = roles[link.slot]
            if viewpoint:
                history += f". {sheet.callsign}'s starting perspective only: {viewpoint}"
            result.append(
                (
                    {
                        "ref": f"npc-{4 * (index - 1) + link.slot + 1}",
                        "cast": [sheet.callsign, npc.name],
                        "history": history,
                        "depth": level,
                        "kind": "linked_starting_npc",
                    },
                    target.token,
                )
            )
    return result


def cast_basis(
    sources: list[dict[str, Any]], bindings: dict[str, dict[str, str]]
) -> dict[str, str]:
    return {
        row["ref"]: digest([{k: v for k, v in row.items() if k != "depth"}, bindings[row["ref"]]])
        for row in sources
        if "target" in bindings[row["ref"]]
    }


def history_basis(sources: list[dict[str, Any]], bindings: dict[str, dict[str, str]]) -> str:
    # Depth changes with play. Recheck that the Bond is still positive and
    # send its current value, but bind approval to the people and history.
    # Spending an NPC Bond must not cancel the other approved histories.
    ordinary = {ref: value for ref, value in bindings.items() if "target" not in value}
    stable = [
        {k: v for k, v in row.items() if k != "depth"} for row in sources if row["ref"] in ordinary
    ]
    return digest([stable, ordinary])


def approved_hooks(
    c: sa.Connection, store: Any, participants: set[int], previous: set[str]
) -> tuple[HookContext, ...]:
    """Recheck the reviewed sources and return only references belonging to this cast."""
    from girlframe.services.campaign_difficulty import opening
    from girlframe.services.session_zero import SessionZeroService

    record = opening(c, store.campaign_id)
    if (
        not record
        or not record.single_intro_scene
        or not reviewed_objective(c, store.campaign_id, record)
    ):
        return ()
    raw = c.scalar(
        calendar.query(store.campaign_id, GATE)
        .with_only_columns(t.events.c.payload_json)
        .where(sa.func.json_extract(t.events.c.payload_json, "$.scene") == record.scene)
        .order_by(t.events.c.seq.desc())
        .limit(1)
    )
    if raw is None:
        return ()
    review = json.loads(raw)
    if not review.get("hooks"):
        return ()
    current = SessionZeroService(store)._latest(c)
    sources, bindings = character_sources(c, store, record, current, review["consents"])
    if history_basis(sources, bindings) != review.get("hook_basis"):
        return ()
    by_ref = {item["ref"]: item for item in sources}
    verified = cast_basis(sources, bindings)
    eligible = []
    for data in review["hooks"]:
        ref = data["source"]
        if ref not in by_ref:
            continue
        if ref in verified and verified[ref] != review.get("cast_basis", {}).get(ref):
            continue
        if any(int(uid) not in participants for uid in bindings[ref] if uid != "target"):
            continue
        source = by_ref[ref]
        eligible.append(
            HookContext.model_validate_json(
                json.dumps(
                    {
                        "hook": data,
                        "cast": source["cast"],
                        "source_text": json.dumps(
                            {k: v for k, v in source.items() if k not in ("cast", "ref")},
                            ensure_ascii=False,
                        ),
                        "last_suggested": ref in previous,
                    }
                )
            )
        )
    return tuple(sorted(eligible, key=lambda h: h.last_suggested)[:6])
