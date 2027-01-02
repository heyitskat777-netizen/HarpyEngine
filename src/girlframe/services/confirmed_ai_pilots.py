"""Current, source-proved AI Pilot identities and their actual human controllers."""

from dataclasses import dataclass

import sqlalchemy as sa
from sqlalchemy import Connection

from girlframe.ai.director_dossiers import DossierProfile, RelationshipPerspective
from girlframe.database import tables as t
from girlframe.engine.ai_pilot_intake import AI_PILOT_ROLE, ai_pilot_id, is_ai_pilot_id
from girlframe.engine.campaign_opening import PlannedAIPilot
from girlframe.engine.m2 import GameState
from girlframe.engine.m3_actor_state import ActorRef
from girlframe.engine.m3_actors import resolve
from girlframe.services.ai_pilot_intake import REGISTERED
from girlframe.services.campaign_difficulty import opening
from girlframe.services.director_dossiers import DirectorDossierService
from girlframe.services.m3_actors import profiles
from girlframe.services.onboarding import OnboardingStore
from girlframe.services.session_zero import SessionZeroService


@dataclass(frozen=True)
class ConfirmedAIPilot:
    confirmation: str
    controller: int | None
    profile: DossierProfile
    relationships: tuple[RelationshipPerspective, ...] = ()


def _filed_portrayal(seat: PlannedAIPilot) -> bool:
    portrayal = seat.portrayal
    return bool(
        portrayal
        and (
            seat.concept.strip()
            or any(
                value.strip()
                for value in portrayal.model_dump(
                    exclude={"girl_playbook", "frame_playbook", "voice_mode"}
                ).values()
            )
        )
    )


def native_ai_portrayals(
    c: Connection, store: OnboardingStore, *, enrollment: bool = False
) -> dict[ActorRef, ConfirmedAIPilot]:
    """Find current AI-owned characters with an actual filed portrayal and registration."""
    if not store.managed_activity:
        return {}
    campaign = store.campaign_id
    record = opening(c, campaign)
    if record is None:
        current = SessionZeroService(store)._latest(c)
        if not enrollment and not current.plan_approved:
            return {}
        seats, plan = current.seats, current.plan_proposal
    else:
        seats, plan = record.seats, record.plan
    if not seats or not plan:
        return {}
    filed = {
        str(ai_pilot_id(campaign, seat.callsign)): seat
        for seat in seats.ai_pilots
        if _filed_portrayal(seat)
    }
    if not filed:
        return {}
    characters = t.characters
    registered = t.events
    rows = c.execute(
        sa.select(characters.c.user_id, characters.c.id, registered.c.id)
        .join(
            t.members,
            sa.and_(
                t.members.c.campaign_id == characters.c.campaign_id,
                t.members.c.user_id == characters.c.user_id,
            ),
        )
        .join(
            registered,
            sa.and_(
                registered.c.campaign_id == characters.c.campaign_id,
                registered.c.kind == REGISTERED,
                sa.func.json_extract(registered.c.payload_json, "$.pilot") == characters.c.user_id,
                sa.func.json_extract(registered.c.payload_json, "$.character_id")
                == characters.c.id,
            ),
        )
        .where(
            characters.c.campaign_id == campaign,
            characters.c.user_id.in_(filed),
            t.members.c.active.is_(True),
            t.members.c.role == AI_PILOT_ROLE,
        )
        .order_by(registered.c.seq)
    )
    return {
        ActorRef(kind="pilot", entity=owner, incarnation=body): ConfirmedAIPilot(
            f"{plan}:{source}",
            int(controller) if (controller := filed[owner].controller_id) else None,
            DirectorDossierService._pilot_profile(filed[owner]),
        )
        for owner, body, source in rows
    }


def confirmed_ai_pilots(
    c: Connection, store: OnboardingStore, state: GameState, pilots: dict[str, ActorRef]
) -> dict[ActorRef, ConfirmedAIPilot]:
    if not store.managed_activity or not pilots:
        return {}
    campaign = store.campaign_id
    record = opening(c, campaign)
    if record is None:
        current = SessionZeroService(store)._latest(c)
        if not current.plan_approved:
            return {}
        planned = current.seats
    else:
        planned = record.seats
    seats = {seat.callsign: seat for seat in planned.ai_pilots} if planned else {}
    if not seats:
        return {}
    confirmed = {
        actor: ai
        for actor, ai in native_ai_portrayals(c, store).items()
        if pilots.get(actor.entity) == actor
    }
    for owner, actor in pilots.items():
        if is_ai_pilot_id(int(owner)) or record is None or int(owner) not in record.audience:
            continue
        history = DirectorDossierService._records(state, actor)
        if not history:
            continue
        dossier = history[-1]
        origin = dossier.pilot_origin
        if (
            origin is None
            or origin.plan != record.plan
            or dossier.controller != int(owner)
            or (seat := seats.get(origin.callsign)) is None
        ):
            continue
        try:
            actual = resolve(state, actor, profiles(c, campaign), require_current_profile=False)
        except ValueError:
            continue
        if DirectorDossierService._matches_pilot(actual, seat):
            confirmed[actor] = ConfirmedAIPilot(
                dossier.id, dossier.controller, dossier.profile, dossier.state.relationships
            )
    return confirmed
