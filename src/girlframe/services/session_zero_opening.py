"""Transactional Session Zero launch on the existing calendar and scene ledger."""

import sqlalchemy as sa
from sqlalchemy import Connection

from girlframe.database import tables as t
from girlframe.engine.campaign_opening import CampaignSeats, Opening
from girlframe.engine.session_zero import SessionZero
from girlframe.scenes.campaign_time import Anchor, Cut, Position, ScenePlan
from girlframe.services import campaign_time_history as calendar
from girlframe.services.campaign_difficulty import EVENT, historical_mission, opening
from girlframe.services.campaign_time import CampaignTimeService
from girlframe.services.m2_state import load_state
from girlframe.services.m3_access import Access
from girlframe.services.onboarding import OnboardingStore, WorkflowError
from girlframe.services.read_only_bot import GuildViewer

CHAPTER = "Cadre Introduction"
DEFAULT_ROLEPLAY_DAYS = 3


def launch(
    c: Connection,
    store: OnboardingStore,
    viewer: GuildViewer,
    key: str,
    session: SessionZero,
    channel: int,
    introduction: str,
    days: int | None,
    *,
    reuse_empty: bool = False,
    handler: int | None = None,
    location: str | None = None,
) -> Opening:
    if opening(c, store.campaign_id) is not None:
        raise WorkflowError("The campaign introduction is already open.")
    if historical_mission(c, store.campaign_id):
        raise WorkflowError("The introduction belongs before the campaign's first mission.")
    if session.single_intro_scene:
        if days is not None:
            raise WorkflowError("Open a single introductory scene through Campaign Setup.")
    elif type(days) is not int or not 2 <= days <= 7:
        raise WorkflowError("Choose two to seven fictional days for the introductory window.")
    introduction = introduction.strip()
    if not introduction or len(introduction) > 1200:
        raise WorkflowError("Write the Handler's introduction in 1–1200 characters.")
    if session.plan_proposal is None:
        raise WorkflowError("Agree on the short-term campaign plan first.")

    time = CampaignTimeService(store)
    time.game.unpaused(c)
    if time.game.pending_actions(c):
        raise WorkflowError("Resolve pending Plays before opening the introduction.")
    if time._phase(c):
        raise WorkflowError("Finish the active rules phase before opening the introduction.")
    saved = calendar.anchor(c, store.campaign_id)
    start = saved[1].position if saved else Position(day=1, slot="morning")
    earliest = start.day + (days or 0)
    if earliest > 999_999:
        raise WorkflowError("There is no room left for these days on the campaign calendar.")
    plan = ScenePlan(
        chapter=CHAPTER,
        start=start,
        end=start if session.single_intro_scene else Position(day=earliest - 1, slot="night"),
        participants=tuple(
            member
            for member in session.members
            if not session.facilitator_only or member != session.facilitator
        ),
        allow_late_narration=True,
        narrative_only=not session.single_intro_scene,
    )
    rows = time._scene_rows(c)
    schedules = time._scenes(c, rows)
    reserved = None
    for scene_id, row in rows.items():
        if not row["open"]:
            continue
        other = schedules.get(scene_id)
        if (
            reuse_empty
            and other is None
            and row["channel_id"] == str(channel)
            and row["revision"] == 1
            and row["participants_json"] == "[]"
        ):
            reserved = scene_id
            continue
        if other is None or (
            other.plan.overlaps(plan) and set(other.plan.participants).intersection(session.pilots)
        ):
            raise WorkflowError("Close or schedule other open scenes before the introduction.")

    starting_scenario = session.starting_scenario
    if starting_scenario is not None:
        state = load_state(c, store.campaign_id)
        if state.strain is None:
            from girlframe.services.m3_strain import initialize_strain

            Access(store).authorize(c, viewer, "strain")
            initialize_strain(
                c,
                time.game,
                viewer.user_id,
                key,
                state,
                starting_scenario.scenario,
                frozenset(starting_scenario.high),
                event_index=5,
                plan=session.plan_proposal,
            )
        else:
            starting_scenario = None
    if saved is None:
        store._audit(
            c,
            viewer.user_id,
            key,
            calendar.INITIALIZED,
            {"anchor": Anchor(chapter=CHAPTER, position=start).model_dump(mode="json")},
            event_index=1,
            ruleset_version="timeline-v1",
        )
    if reserved is None:
        reserved = str(
            time.game._bind_scene_in_transaction(c, viewer.user_id, key, channel, event_index=2)[
                "scene"
            ]
        )
    store._audit(
        c,
        viewer.user_id,
        key,
        calendar.SCHEDULED,
        {
            "scene": reserved,
            "channel": channel,
            "chapter": CHAPTER,
            "plan": plan.model_dump(mode="json"),
        },
        event_index=3,
        ruleset_version="timeline-v1",
    )
    result = Opening(
        scene=reserved,
        channel=channel,
        handler=handler if handler is not None else viewer.user_id,
        facilitator=session.facilitator,
        facilitator_only=session.facilitator_only,
        audience=session.members,
        plan=session.plan_proposal,
        goals=session.goals,
        difficulty=session.difficulty,
        introduction=introduction,
        location=location,
        first_mission_day=earliest,
        single_intro_scene=session.single_intro_scene,
        handler_control=session.handler.control if session.handler is not None else None,
        seats=session.seats.without_starting_kits()
        if session.seats
        else CampaignSeats(player_count=session.human_players),
        starting_scenario=starting_scenario,
    )
    store._audit(
        c,
        viewer.user_id,
        key,
        EVENT,
        result.model_dump(mode="json"),
        event_index=4,
        ruleset_version="session-zero-v1",
    )
    if reuse_empty and session.single_intro_scene:
        # Record one Activity policy, never a fabricated action by another participant.
        store._audit(
            c,
            viewer.user_id,
            key,
            "campaign_bible.activity_defaults",
            {"scene": result.scene, "hooks": True, "cast_bonds": True},
            event_index=6,
            ruleset_version="session-zero-v1",
        )
    return result


def next_day_cut(
    c: Connection, time: CampaignTimeService, expected_anchor: str, record: Opening
) -> Cut:
    if record.single_intro_scene:
        raise WorkflowError("End the introductory scene in Scenes to finish the introduction.")
    anchor_receipt, current = time._current(c)
    if anchor_receipt != expected_anchor:
        raise WorkflowError("STALE_CUT: refresh today's opening scene before moving forward.")
    if current.position.day >= record.first_mission_day:
        raise WorkflowError("The introductory window is complete.")
    next_day = current.position.day + 1
    return Cut(
        target=Anchor(
            chapter=CHAPTER if next_day < record.first_mission_day else "First Mission",
            position=Position(day=next_day, slot="morning"),
        )
    )


def advance(
    c: Connection,
    store: OnboardingStore,
    viewer: GuildViewer,
    key: str,
    expected_anchor: str,
    record: Opening,
) -> dict[str, object]:
    time = CampaignTimeService(store)
    cut = next_day_cut(c, time, expected_anchor, record)
    preview, late = time._preview(c, viewer, cut)
    return time._record_cut(c, viewer, key, preview, late)


def dispatch_scene(
    c: Connection,
    store: OnboardingStore,
    viewer: GuildViewer,
    key: str,
    participants: tuple[int, ...],
) -> dict[str, int | str]:
    time = CampaignTimeService(store)
    record = opening(c, store.campaign_id)
    if record is None:
        raise WorkflowError("Recover the agreed campaign introduction first.")
    _, current = time._current(c)
    table = t.m2["m2_scenes"]
    original = c.execute(
        sa.select(table.c.id, table.c.open).where(
            table.c.campaign_id == store.campaign_id,
            table.c.channel_id == str(record.channel),
        )
    ).first()
    if original is None or original.id != record.scene or original.open:
        raise WorkflowError("Close and retain the original introduction before dispatching.")
    binding = time.game._bind_scene_in_transaction(
        c,
        viewer.user_id,
        key,
        record.channel,
        event_index=1,
    )
    plan = ScenePlan(
        start=current.position,
        end=current.position,
        participants=(*participants, viewer.user_id),
    )
    store._audit(
        c,
        viewer.user_id,
        key,
        calendar.SCHEDULED,
        {
            "scene": binding["scene"],
            "channel": record.channel,
            "chapter": "First Mission" if record.single_intro_scene else current.chapter,
            "plan": plan.model_dump(mode="json"),
        },
        event_index=2,
        ruleset_version="timeline-v1",
    )
    return {"scene": binding["scene"], "channel": record.channel}
