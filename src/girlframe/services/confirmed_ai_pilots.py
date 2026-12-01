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
                    exclude={"girl_playbook", "frame_playbook"}
                ).values()
            )
        )
    )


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
        planned, plan = current.seats, current.plan_proposal
    else:
        planned, plan = record.seats, record.plan
    seats = {seat.callsign: seat for seat in planned.ai_pilots} if planned else {}
    if not seats:
        return {}
    native_seats = {str(ai_pilot_id(campaign, seat.callsign)): seat for seat in seats.values()}
    members = {
        owner: role
        for owner, role in c.execute(
            sa.select(t.members.c.user_id, t.members.c.role).where(
                t.members.c.campaign_id == campaign, t.members.c.active.is_(True)
            )
        )
    }
    confirmed = {}
    for owner, actor in pilots.items():
        if is_ai_pilot_id(int(owner)):
            seat = native_seats.get(owner)
            if members.get(owner) != AI_PILOT_ROLE or seat is None or not _filed_portrayal(seat):
                continue
            registration = c.execute(
                sa.select(t.events.c.id, t.events.c.actor_id).where(
                    t.events.c.campaign_id == campaign,
                    t.events.c.kind == REGISTERED,
                    sa.func.json_extract(t.events.c.payload_json, "$.pilot") == owner,
                    sa.func.json_extract(t.events.c.payload_json, "$.character_id")
                    == actor.incarnation,
                )
            ).first()
            if registration is not None:
                # The approved plan filed the portrayal. Activation confirmed this exact
                # registered body, so a later replacement cannot recover the same source.
                controller = int(seat.controller_id or registration.actor_id)
                confirmed[actor] = ConfirmedAIPilot(
                    f"{plan}:{registration.id}",
                    controller,
                    DirectorDossierService._pilot_profile(seat),
                )
            continue
        if record is None or int(owner) not in record.audience:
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
