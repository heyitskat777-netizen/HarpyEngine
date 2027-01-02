"""Source-bound Strain effects; selection/description never substitutes for mechanics."""

import json
from typing import Any, Literal
from uuid import uuid4

import sqlalchemy as sa
from pydantic import ValidationError
from sqlalchemy import Connection

from girlframe.database import tables as t
from girlframe.engine import m3_strain_effects as rules
from girlframe.engine.m3_actor_state import ActorRef
from girlframe.engine.m3_benevolent_contact import RULE as BENEVOLENT_CONTACT
from girlframe.engine.m3_berserk_frame import RULE as BERSERK_FRAME
from girlframe.engine.m3_budget_hearing import RULE as BUDGET_HEARING
from girlframe.engine.m3_bunk_harpy import RULE as BUNK_HARPY
from girlframe.engine.m3_cadre_leak import RULE as CADRE_LEAK
from girlframe.engine.m3_civic_directive import RULES as CIVIC_DIRECTIVES
from girlframe.engine.m3_contraband_state import ContrabandFind
from girlframe.engine.m3_doppelganger_reveal import reveals as disguise_reveals
from girlframe.engine.m3_foundation_attack import RULE as FOUNDATION_ATTACK
from girlframe.engine.m3_harpy_raid import RULE as HARPY_RAID
from girlframe.engine.m3_npc_interest import RULE as NPC_INTEREST
from girlframe.engine.m3_pilot_fears import APPEARANCE as PUBLIC_APPEARANCE
from girlframe.engine.m3_pilot_fears import RULE as PILOT_FEARS
from girlframe.engine.m3_rebel_ambush import HUNT_RULE as REBEL_HUNT
from girlframe.engine.m3_rebel_ambush import RULE as REBEL_AMBUSH
from girlframe.engine.m3_rebel_ambush import SIEGE_RULE as REBEL_SIEGE
from girlframe.engine.m3_rebel_base_capture import RULE as REBEL_BASE_CAPTURE
from girlframe.engine.m3_rebel_bond_attack import RULE as REBEL_BOND_ATTACK
from girlframe.engine.m3_rebel_escape_offer import RULE as REBEL_ESCAPE_OFFER
from girlframe.engine.m3_rebel_frame_theft import RULE as REBEL_FRAME_THEFT
from girlframe.engine.m3_rebel_strafe import RULE as REBEL_STRAFE
from girlframe.engine.m3_rebel_taunt import RULE as REBEL_TAUNT
from girlframe.engine.m3_rebel_voice import RULE as REBEL_VOICE
from girlframe.engine.m3_supply_state import SupplyLoss
from girlframe.engine.m3_void_revelation import RULE as VOID_REVELATION
from girlframe.engine.m3_void_revelation import Revelation, revelations
from girlframe.engine.m3_void_rift import RULE as VOID_RIFT
from girlframe.engine.m3_void_signal import RULE as VOID_SIGNAL
from girlframe.engine.m3_void_spread import RULE as VOID_SPREAD
from girlframe.engine.m3_void_spread import Spread, select
from girlframe.engine.m3_world_state import Cell
from girlframe.engine.rolls import IndexSource, OsIndex
from girlframe.services.m2_state import load_state
from girlframe.services.m3_strain import StrainService
from girlframe.services.onboarding import WorkflowError
from girlframe.services.read_only_bot import GuildViewer


class EffectService:
    def __init__(self, strain: StrainService, *, selector: IndexSource | None = None):
        self.strain, self.store, self.game = strain, strain.store, strain.game
        self.selector = selector if selector is not None else OsIndex()
        self.selection_source: Literal["os", "test_injected"] = (
            "os" if selector is None else "test_injected"
        )

    def _row(self, c: Connection, identity: str) -> dict[str, Any]:
        table = t.m3["m3_required_work"]
        row = (
            c.execute(
                sa.select(table)
                .where(table.c.campaign_id == self.store.campaign_id, table.c.id == identity)
                .order_by(table.c.revision.desc())
                .limit(1)
            )
            .mappings()
            .first()
        )
        if row is None or row["kind"] != "strain_event":
            raise WorkflowError("Unknown Strain event effect.")
        return dict(row)

    def get(self, viewer: GuildViewer, identity: str) -> dict[str, Any]:
        with self.store.engine.connect() as c:
            self.game.authorize(c, viewer, game=False)
            self.strain.missions._handler(c, viewer)
            row = self._row(c, identity)
            if row["owner_id"] != str(viewer.user_id):
                raise WorkflowError("This effect belongs to its assigned Handler.")
            body = json.loads(row["body_json"])
            state = load_state(c, self.store.campaign_id)
            captured_base = None
            from girlframe.engine.m3_rebel_alignment import PORTED_EFFECTS
            from girlframe.services.m3_rebel_funding import for_row as funding_for_row

            involvement = funding_for_row(state, row)
            unported_foundation = (
                involvement is not None
                and involvement.side == "foundation"
                and body["rule_id"] not in PORTED_EFFECTS
            )
            if body["rule_id"] == REBEL_BASE_CAPTURE:
                from girlframe.engine.m3_handler_consequences import same_handler_body
                from girlframe.engine.m3_rebel_base_capture import captures

                actual = next((x for x in captures(state) if x.id == identity), None)
                if actual is not None and same_handler_body(state, actual.handler):
                    captured_base = dict(
                        base=actual.base,
                        frame=actual.frame.frame_instance,
                        freed=len(actual.released),
                        dead=len(actual.killed),
                    )
            supply = next((x for x in state.supply_losses if x.id == identity), None)
            label = "Original character"
            if supply is not None:
                try:
                    owner = int(supply.owner.entity)
                    if (
                        self.game.character_binding(c, state, owner, require_current_profile=False)
                        == supply.owner.incarnation
                    ):
                        label = state.sheets[str(owner)].callsign
                except WorkflowError:
                    pass
            return {
                **{k: row[k] for k in ("id", "revision", "state", "off_duty_id")},
                "rule_id": body["rule_id"],
                **(
                    {"capture_event": row["event_id"]}
                    if row["state"] == "resolved" and body["rule_id"] == rules.SPRITE_CAPTURE
                    else {}
                ),
                "supported": (body["rule_id"] in rules.SUPPORTED or body["rule_id"] == VOID_SPREAD)
                and not unported_foundation,
                "game_revision": state.revision,
                **(
                    {"pending_insurgent": involvement.id}
                    if involvement is not None
                    and not involvement.participation
                    and not unported_foundation
                    and row["state"] == "pending"
                    else {}
                ),
                **({"foundation_attention": True} if unported_foundation else {}),
                **({"captured_base": captured_base} if captured_base is not None else {}),
                **(
                    {
                        "spread": body.get("spread"),
                        "spread_started": bool(body.get("spread_started")),
                    }
                    if body["rule_id"] == VOID_SPREAD
                    else {}
                ),
                **(
                    {
                        "rift_duration": body.get("rift_duration"),
                        "trigger_roll": body.get("trigger_roll"),
                    }
                    if body["rule_id"] == VOID_RIFT
                    else {}
                ),
                "awaiting_rebel_offer": bool(body.get("offer_requested"))
                and row["state"] == "pending",
                "awaiting_civic_directive": bool(body.get("directive_requested"))
                and row["state"] == "pending",
                "awaiting_void_signal": bool(body.get("signal_requested"))
                and row["state"] == "pending",
                "awaiting_pilot_fears": bool(body.get("fear_requested"))
                and row["state"] == "pending",
                "awaiting_harpy_raid": bool(body.get("raid_requested"))
                and row["state"] == "pending",
                "awaiting_cadre_leak": bool(body.get("leak_requested"))
                and row["state"] == "pending",
                "awaiting_npc_interest": bool(body.get("interest_requested"))
                and row["state"] == "pending",
                "awaiting_rebel_strafe": bool(body.get("strafe_requested"))
                and row["state"] == "pending",
                "awaiting_rebel_taunt": bool(body.get("taunt_requested"))
                and row["state"] == "pending",
                "awaiting_rebel_voice": bool(body.get("voice_requested"))
                and row["state"] == "pending",
                "awaiting_budget_hearing": bool(body.get("hearing_requested"))
                and row["state"] == "pending",
                "awaiting_bunk_harpy": bool(body.get("bunk_requested"))
                and row["state"] == "pending",
                "awaiting_rebel_bond": bool(body.get("bond_attack_requested"))
                and row["state"] == "pending",
                "awaiting_rebel_siege": bool(body.get("siege_requested"))
                and row["state"] == "pending",
                "awaiting_foundation_attack": bool(body.get("foundation_attack_requested"))
                and row["state"] == "pending",
                "awaiting_frame_theft": bool(body.get("theft_requested"))
                and row["state"] == "pending",
                "supply_outcome": {
                    "recipient": label,
                    "resource": supply.resource,
                    "rng_source": supply.rng_source,
                    "population_size": len(supply.population),
                }
                if supply is not None
                else None,
            }

    def revelation(self, viewer: GuildViewer, identity: str) -> dict[str, str]:
        with self.store.engine.connect() as c:
            self.game.authorize(c, viewer, game=False)
            value = next(
                (x for x in revelations(load_state(c, self.store.campaign_id)) if x.id == identity),
                None,
            )
            if value is None or (
                value.handler != viewer.user_id
                and not any(role.controller == viewer.user_id for role in value.recipients)
            ):
                raise WorkflowError("This revelation belongs to its actual original audience")
            return dict(play=value.play, account=value.account)

    def disguise_revelation(self, viewer: GuildViewer, identity: str) -> dict[str, str]:
        with self.store.engine.connect() as c:
            self.game.authorize(c, viewer, game=False)
            value = next(
                (
                    x
                    for x in disguise_reveals(load_state(c, self.store.campaign_id))
                    if x.id == identity
                    and any(r.entity == str(viewer.user_id) for r in x.recipients)
                ),
                None,
            )
            if value is None:
                raise WorkflowError("Only the original audience receives this mask revelation")
            return dict(
                name=value.mask.name, gorgon_class=value.gorgon_class, account=value.account
            )

    def prepare_spread(
        self,
        viewer: GuildViewer,
        key: str,
        identity: str,
        revision: int,
        game_revision: int,
        *,
        cells: tuple[Cell, ...] | None = None,
    ) -> dict[str, Any]:
        def authorize(c: Connection) -> None:
            self.strain._authorize(c, viewer)
            self.strain.missions.access.authorize(c, viewer, "world")
            self.game.unpaused(c)

        def operation(c: Connection) -> dict[str, Any]:
            row = self._row(c, identity)
            self.strain._check(c, viewer, row, revision)
            state = self.strain._state(c, game_revision)
            body = json.loads(row["body_json"])
            if body["rule_id"] != VOID_SPREAD or state.world is None:
                raise WorkflowError("Open the saved High Void spread on the actual map")
            event_id = str(uuid4())
            if cells is None:
                if "spread" in body:
                    raise WorkflowError("The 2d6 are already saved for this effect")
                spread = Spread(
                    faces=(self.strain.dice.roll_d6(), self.strain.dice.roll_d6()),
                    rng_source=self.strain.rng_source,
                    roll_event=event_id,
                )
            else:
                if "spread" not in body:
                    raise WorkflowError("Save the actual 2d6 before choosing squares")
                spread = select(
                    state.world.board,
                    Spread.model_validate_json(json.dumps(body["spread"])),
                    cells,
                    event_id,
                )
            event = self.game.event(
                c,
                viewer.user_id,
                key,
                "m3.void_spread_rolled" if cells is None else "m3.void_spread_scoped",
                state if cells is not None else None,
                event_id=event_id,
                work_id=identity,
            )
            saved = spread.model_dump(mode="json")
            self.strain._save(c, row, event, body | {"spread": saved})
            return dict(id=identity, revision=revision + 1, state="pending", spread=saved)

        return self.strain.missions._write(
            viewer,
            key,
            "m3.void_spread_preparation",
            dict(id=identity, revision=revision, game_revision=game_revision, cells=cells),
            operation,
            authorize,
        )

    def apply(
        self,
        viewer: GuildViewer,
        key: str,
        identity: str,
        revision: int,
        game_revision: int,
        choice: rules.Choice,
    ) -> dict[str, Any]:
        choice = rules.Choice.model_validate_json(choice.model_dump_json())

        def authorize(c: Connection) -> None:
            self.strain._authorize(c, viewer)
            self.strain.missions.access.authorize(c, viewer, "world")
            self.game.unpaused(c)

        def operation(c: Connection) -> dict[str, Any]:
            from girlframe.engine.m3_actor_bonds import current_ref
            from girlframe.engine.m3_actors import resolve
            from girlframe.services.m3_actors import profiles

            row = self._row(c, identity)
            self.strain._check(c, viewer, row, revision)
            state = self.strain._state(c, game_revision)
            if json.loads(row["body_json"]).get("director_call"):
                from girlframe.services.m3_director_strain import prove_trigger

                prove_trigger(c, self.strain, state, row)
            from girlframe.engine.m3_promotional_opportunity import in_responsibility

            if state.world is not None and state.world.regions:
                from girlframe.services.m3_promotional_opportunity import prove_responsibility

                prove_responsibility(self.game, c, state)
            if json.loads(row["body_json"])["rule_id"] != choice.rule_id:
                raise WorkflowError(
                    "The selected effect does not match this actual saved Strain event."
                )
            from girlframe.services.m3_rebel_funding import require_participation

            require_participation(c, self.strain, state, row)
            if choice.rule_id in (REBEL_AMBUSH, REBEL_HUNT) and choice.target:
                from girlframe.engine.m3_rebel_ambush import attacker
                from girlframe.services.handler_setup import HandlerService

                controller = attacker(state, ActorRef(kind="external_pilot", entity=choice.target))
                members = HandlerService(self.store)
                if not members._member(c, controller):
                    raise WorkflowError("Recover the actual joined Rebel controller")
                if choice.rule_id == REBEL_HUNT and choice.victim in state.sheets:
                    assert choice.victim is not None
                    period = self.strain.periods._get(c, row["off_duty_id"])
                    if (
                        period.character_ids.get(choice.victim)
                        != current_ref(state, int(choice.victim)).incarnation
                        or choice.victim in period.ended_characters
                        or not members._member(c, int(choice.victim))
                    ):
                        raise WorkflowError(
                            "Choose an actual original Girl from this preparing period"
                        )
            base_capture = choice.rule_id == REBEL_BASE_CAPTURE
            needs_bond_attack = choice.rule_id == REBEL_BOND_ATTACK
            if needs_bond_attack and choice.target:
                from girlframe.engine.m3_rebel_bond_attack import actor as assailant
                from girlframe.services.handler_setup import HandlerService

                if not HandlerService(self.store)._member(
                    c, assailant(state, choice.target).controller
                ):
                    raise WorkflowError("Recover the original NPC's joined controller")
            if base_capture and choice.target and choice.victim:
                from girlframe.engine.m2 import GameState
                from girlframe.engine.m3_rebel_base_capture import frames, occupants, rebel
                from girlframe.engine.m3_rebel_base_capture import site as overrun_site
                from girlframe.services.handler_setup import HandlerService
                from girlframe.services.m3_prisoner_escape import _custody

                captured_base = overrun_site(state, choice.target)
                controller = rebel(state, choice.victim, captured_base).controller
                if not HandlerService(self.store)._member(c, controller):
                    raise WorkflowError("Recover the actual joined Rebel controlling the takeover")
                parked = next(
                    (
                        x
                        for x in frames(state, captured_base)
                        if x.frame_instance == choice.captured_frame
                    ),
                    None,
                )
                if parked is None:
                    raise WorkflowError("Recover the original unoccupied Frame at the overrun base")
                archive = c.scalar(
                    sa.select(t.m2["m2_state_history"].c.body_json).where(
                        t.m2["m2_state_history"].c.campaign_id == self.store.campaign_id,
                        t.m2["m2_state_history"].c.event_id == parked.source_event,
                    )
                )
                if (
                    archive is None
                    or parked not in GameState.model_validate_json(archive).parked_frames
                ):
                    raise WorkflowError("Recover the actual custody source of this parked Frame")
                for prisoner in occupants(state, captured_base)[0]:
                    _custody(self.game, c, state, ActorRef(kind="npc", entity=prisoner.id))
            if choice.rule_id == VOID_RIFT:
                from girlframe.engine.m3_void_rift import pending as pending_arrival

                rift, arrival = pending_arrival(state, identity)
                body = json.loads(row["body_json"])
                if (
                    row["event_id"] != arrival.source
                    or body.get("source_work") != rift.id
                    or body.get("trigger_roll", rift.id) != arrival.roll
                ):
                    raise WorkflowError(
                        "Recover the actual saved roll that triggered this rift arrival"
                    )
            event_id = str(uuid4())
            supply = None
            contraband = None
            public_appointment = None
            cleanup_index = None
            cleanup_rng = None
            revelation = None
            contact = None
            if choice.rule_id == BENEVOLENT_CONTACT:
                from girlframe.services.m3_benevolent_contact import ContactService

                if (
                    not choice.target
                    or not choice.victim
                    or choice.contact_play is None
                    or choice.contact_channel is None
                ):
                    raise WorkflowError(
                        "Choose the actual Benevolent Gorgon, Girl and printed Play"
                    )
                contact = ContactService(self.strain).performed(
                    c,
                    state,
                    viewer,
                    identity=identity,
                    event=event_id,
                    grant=identity,
                    play=choice.contact_play,
                    gorgon=ActorRef(kind="gorgon", entity=choice.target),
                    girl=choice.victim,
                    channel=choice.contact_channel,
                    account=choice.account,
                )
            if choice.rule_id == VOID_REVELATION:
                from girlframe.services.m3_actors import ActorService
                from girlframe.services.m3_cast import CastService

                if choice.revelation_channel is None or choice.revelation_play is None:
                    raise WorkflowError("Choose a printed revelation in an actual joined scene")
                cast, _ = CastService(ActorService(self.strain.missions))._current(
                    c, state, choice.revelation_channel
                )
                audience = tuple(role for role in cast.roles if role.actor.kind == "pilot")
                if cast.facilitator != viewer.user_id or not audience:
                    raise WorkflowError("Join as facilitator with an actual original audience")
                revelation = Revelation(
                    id=identity,
                    event=event_id,
                    scene=cast.id,
                    cast_revision=cast.revision,
                    handler=viewer.user_id,
                    play=choice.revelation_play,
                    recipients=audience,
                    account=choice.account.strip(),
                )
            if choice.rule_id == "strain.budget.high.6.1":
                from girlframe.services.m3_medical import MedicalService

                _, public_appointment = MedicalService(self.store)._handler(c)
            if choice.rule_id in (
                "strain.budget.low.1.1",
                "strain.budget.low.1.2",
                "strain.budget.low.2.1",
                "strain.budget.low.2.2",
                "strain.budget.low.4.1",
                "strain.budget.low.5.1",
                "strain.budget.low.6.1",
                "strain.budget.high.4.1",
                "strain.budget.high.6.1",
                "strain.rebellion.low.5.2",
                "strain.rebellion.high.4.2",
            ):
                period = self.strain.periods._get(c, row["off_duty_id"])
                if set(period.pilots) != set(state.order) or any(
                    period.character_ids.get(str(uid)) != state.sheets[str(uid)].character_id
                    for uid in period.pilots
                ):
                    raise WorkflowError("Review the original photoshoot participants before Tags")
                if choice.rule_id == "strain.budget.low.1.1":
                    from girlframe.services.m3_medical import MedicalService

                    _, public_appointment = MedicalService(self.store)._handler(c)
            if choice.rule_id == "strain.budget.high.4.1":
                from girlframe.services.m3_actors import ActorService
                from girlframe.services.m3_cast import CastService

                rules.fields(choice, {"target", "fighters", "fight_channel"})
                if (
                    choice.fight_channel is None
                    or len(set(choice.fighters)) != 2
                    or len(choice.fighters) != 2
                ):
                    raise WorkflowError("Choose two actual distinct Girls and this real Play scene")
                scene = self.game.scene(c, choice.fight_channel)
                cast, _ = CastService(ActorService(self.strain.missions))._current(
                    c, state, choice.fight_channel
                )
                fight_refs = tuple(current_ref(state, uid) for uid in choice.fighters)
                if (
                    scene["id"] != choice.target
                    or cast.facilitator != state.handler
                    or any(
                        not any(
                            x.actor == ref and x.controller == int(ref.entity) for x in cast.roles
                        )
                        for ref in fight_refs
                    )
                ):
                    raise WorkflowError(
                        "Join both original Girls and the actual facilitator to this fight scene"
                    )
                bodies = [
                    resolve(state, x, profiles(c, self.store.campaign_id)) for x in fight_refs
                ]
                if bodies[0].cell is None or bodies[0].cell != bodies[1].cell:
                    raise WorkflowError(
                        "Record known actual co-present fight bodies; no movement is inferred"
                    )
            if choice.rule_id == "strain.budget.low.4.1":
                rules.fields(choice, {"target", "victim", "cleanup_mode"})
                past = self.strain.missions._mission(c, choice.victim or "")
                site = (
                    next((x for x in state.world.locations if x.id == choice.target), None)
                    if state.world
                    else None
                )
                if past.phase != "complete" or site is None or choice.cleanup_mode is None:
                    raise WorkflowError("Choose a completed past mission and its actual map site")
                if choice.cleanup_mode == "exposure":
                    for uid in state.order:
                        actual = resolve(
                            state,
                            current_ref(state, uid),
                            profiles(c, self.store.campaign_id),
                            require_current_profile=False,
                        )
                        if (
                            actual.offstage_source
                            or actual.custody
                            or actual.subsumed
                            or actual.vitals_active is False
                            or actual.cell is not None
                            and actual.cell != site.cell
                        ):
                            raise WorkflowError(
                                "Recover cleanup exposure at this site before its random draw"
                            )
                    cleanup_index = self.selector.choose(len(state.order))
                    if type(cleanup_index) is not int or not 0 <= cleanup_index < len(state.order):
                        raise WorkflowError(
                            "The cleanup random source returned an invalid Cadre index"
                        )
                    cleanup_rng = self.selection_source
            if choice.rule_id == "strain.rebellion.low.2.2":
                rules.fields(choice, {"target"})
                period = self.strain.periods._get(c, row["off_duty_id"])
                base = (
                    next(
                        (
                            x
                            for x in state.world.locations
                            if x.id == choice.target
                            and x.kind == "base"
                            and x.allegiance == "foundation"
                            and x.condition != "destroyed"
                            and x.control_loss is None
                            and in_responsibility(state, x.cell)
                        ),
                        None,
                    )
                    if state.world
                    else None
                )
                if base is None or set(period.pilots) != set(state.order):
                    raise WorkflowError(
                        "Use the actual Cadre and surviving Foundation base for this find."
                    )
                population = tuple(
                    ActorRef(
                        kind="pilot",
                        entity=str(uid),
                        incarnation=self.game.character_binding(
                            c, state, uid, require_current_profile=False
                        ),
                    )
                    for uid in period.pilots
                )
                if any(period.character_ids.get(x.entity) != x.incarnation for x in population):
                    raise WorkflowError(
                        "Recover the original period characters before the random find."
                    )
                for actor in population:
                    actual = resolve(
                        state,
                        actor,
                        profiles(c, self.store.campaign_id),
                        require_current_profile=False,
                    )
                    if actual.cell is not None and actual.cell != base.cell:
                        raise WorkflowError(
                            "The event cannot move a known absent Girl to this base. "
                            "Resolve actual travel first."
                        )
                index = self.selector.choose(len(population))
                # Validate before indexing; bool/negative/out-of-range results never select a Girl.
                if type(index) is not int or not 0 <= index < len(population):
                    raise WorkflowError("The random source did not produce a valid Cadre index.")
                contraband = ContrabandFind(
                    id=identity,
                    period=period.id,
                    source_event=event_id,
                    base=base.id,
                    population=population,
                    index=index,
                    rng_source=self.selection_source,
                    label=state.sheets[population[index].entity].callsign,
                )
            if choice.rule_id == "strain.budget.low.3.2":
                rules.fields(choice, {"missing_resource"})
                if not choice.missing_resource or not choice.missing_resource.strip():
                    raise WorkflowError("Describe the actual resource missing from the shipment.")
                period = self.strain.periods._get(c, row["off_duty_id"])
                if period.phase != "preparing" or any(
                    x.roll is not None or x.action_id is not None for x in period.progress.values()
                ):
                    raise WorkflowError(
                        "The random supply loss must be bound before this period's Plays."
                    )
                population = tuple(
                    ActorRef(
                        kind="pilot",
                        entity=str(uid),
                        incarnation=self.game.character_binding(
                            c, state, uid, require_current_profile=False
                        ),
                    )
                    for uid in period.pilots
                )
                if any(period.character_ids.get(x.entity) != x.incarnation for x in population):
                    raise WorkflowError(
                        "Recover the actual unchanged period characters before drawing."
                    )
                index = self.selector.choose(len(population))
                supply = SupplyLoss(
                    id=identity,
                    period=period.id,
                    source_event=event_id,
                    population=population,
                    index=index,
                    rng_source=self.selection_source,
                    resource=choice.missing_resource,
                )
            aggressive_arrival = choice.rule_id == "strain.void.low.4.1" or (
                choice.rule_id == VOID_RIFT
                and choice.gorgon is not None
                and choice.gorgon.gorgon_class == "aggressive"
            )
            if (
                aggressive_arrival or choice.rule_id == rules.SPRITE_CAPTURE
            ) and choice.victim is not None:
                from girlframe.services.m3_world import require_onstage

                require_onstage(state, ActorRef(kind="npc", entity=choice.victim))
                victim_body = resolve(state, ActorRef(kind="npc", entity=choice.victim), ())
                if victim_body.cell is None or (
                    choice.gorgon is not None and victim_body.cell != choice.gorgon.cell
                ):
                    raise WorkflowError(
                        "Choose the present original NPC at the introduction's actual location."
                    )
            if aggressive_arrival or base_capture:
                from girlframe.services.m3_battle_director import bind_legacy_context_bodies

                state = bind_legacy_context_bodies(self.game, c, state)
            effective_choice = choice
            if choice.rule_id == "strain.budget.low.6.2":
                from girlframe.services.m3_politician_bribery import redirect

                effective_choice = redirect(self.game, c, state, row, choice, event_id)
            updated = rules.apply(
                state,
                effective_choice,
                identity,
                period_id=row["off_duty_id"],
                supply=supply,
                source_event=event_id,
                contraband=contraband,
                tag_setter_appointment=public_appointment,
                cleanup_index=cleanup_index,
                cleanup_rng=cleanup_rng,
                revelation=revelation,
                contact=contact,
            )
            needs_offer = choice.rule_id == REBEL_ESCAPE_OFFER
            needs_siege = choice.rule_id == REBEL_SIEGE
            if needs_siege:
                from girlframe.services.m3_rebel_ambush import stage_siege

                assert choice.target
                stage_siege(
                    c,
                    self.strain,
                    updated,
                    row,
                    event_id,
                    choice.target,
                    choice.account.strip(),
                    recruits=choice.siege_recruits,
                    faction=choice.faction,
                    victim=choice.victim or "ace",
                )
            needs_foundation_attack = choice.rule_id == FOUNDATION_ATTACK
            if needs_foundation_attack:
                from girlframe.services.m3_foundation_attack import stage as stage_foundation_attack

                assert choice.target and choice.victim
                stage_foundation_attack(
                    c,
                    self.strain,
                    updated,
                    row,
                    event_id,
                    choice.target,
                    choice.victim,
                    person=choice.foundation_person,
                )
            needs_theft = choice.rule_id == REBEL_FRAME_THEFT
            if needs_theft:
                from girlframe.services.m3_rebel_frame_theft import stage as stage_theft

                assert choice.target and choice.victim
                stage_theft(
                    c,
                    self.strain,
                    updated,
                    row,
                    event_id,
                    choice.target,
                    choice.victim,
                    choice.account.strip(),
                    self.selector,
                    self.selection_source,
                )
            if needs_offer:
                from girlframe.services.m3_rebel_escape_offer import stage

                stage(c, self.strain, updated, row, choice.target, event_id)
            needs_directive = choice.rule_id in CIVIC_DIRECTIVES
            if needs_directive:
                from girlframe.engine.m3_civic_directive import director
                from girlframe.services.handler_setup import HandlerService

                if not HandlerService(self.store)._member(
                    c, director(updated, choice.target).controller
                ):
                    raise WorkflowError("Recover the fictional Director's campaign controller")
            needs_signal = choice.rule_id == VOID_SIGNAL
            if needs_signal:
                from girlframe.services.m3_void_signal import stage as stage_void_signal

                stage_void_signal(
                    updated,
                    self.strain,
                    c,
                    row,
                    choice.target,
                    event_id,
                    self.selector,
                    self.selection_source,
                )
            needs_fear = choice.rule_id in (PILOT_FEARS, PUBLIC_APPEARANCE)
            if needs_fear:
                from girlframe.services.m3_pilot_fears import stage as stage_pilot_fears

                stage_pilot_fears(
                    c,
                    self.strain,
                    updated,
                    row,
                    choice.target,
                    event_id,
                    appearance=choice.account.strip()
                    if choice.rule_id == PUBLIC_APPEARANCE
                    else None,
                )
            needs_raid = choice.rule_id == HARPY_RAID
            if needs_raid:
                from girlframe.services.m3_harpy_raid import stage as stage_harpy_raid

                assert choice.target and choice.raid_base and choice.victim
                stage_harpy_raid(
                    c,
                    self.strain,
                    updated,
                    row,
                    event_id,
                    choice.target,
                    choice.raid_base,
                    int(choice.victim),
                    new=choice.new_raid_harpy,
                )
            needs_leak = choice.rule_id == CADRE_LEAK
            if needs_leak:
                from girlframe.services.m3_cadre_leak import stage as stage_cadre_leak

                assert choice.target and choice.leak_report
                stage_cadre_leak(
                    c,
                    self.strain,
                    updated,
                    identity,
                    event_id,
                    choice.target,
                    choice.leak_parties,
                    choice.leak_report.strip(),
                )
            needs_interest = choice.rule_id == NPC_INTEREST
            if needs_interest:
                from girlframe.services.m3_npc_interest import stage as stage_interest

                assert choice.target and choice.victim and choice.interest_timing
                stage_interest(
                    c,
                    self.strain,
                    updated,
                    row,
                    event_id,
                    choice.target,
                    int(choice.victim),
                    choice.interest_timing,
                    choice.account.strip(),
                    choice.interest_manifestation,
                )
            needs_strafe = choice.rule_id == REBEL_STRAFE
            if needs_strafe:
                from girlframe.services.m3_rebel_strafe import stage as stage_strafe

                stage_strafe(
                    c,
                    self.strain,
                    updated,
                    row,
                    event_id,
                    choice.victim,
                    choice.target,
                    choice.account.strip(),
                )
            needs_taunt = choice.rule_id == REBEL_TAUNT
            if needs_taunt:
                from girlframe.services.m3_rebel_taunt import stage as stage_taunt

                stage_taunt(
                    c, self.strain, updated, row, event_id, choice.target, choice.account.strip()
                )
            needs_voice = choice.rule_id == REBEL_VOICE
            if needs_voice:
                from girlframe.services.m3_rebel_voice import stage as stage_voice

                stage_voice(c, self.strain, updated, row, event_id, choice.target)
            needs_hearing = choice.rule_id == BUDGET_HEARING
            if needs_hearing:
                from girlframe.services.m3_budget_hearing import stage as stage_hearing

                assert choice.target and choice.victim
                stage_hearing(
                    c, self.strain, updated, row, event_id, choice.target, int(choice.victim)
                )
            needs_bunk = choice.rule_id == BUNK_HARPY
            if needs_bunk:
                from girlframe.services.m3_bunk_harpy import stage as stage_bunk

                assert choice.target
                stage_bunk(
                    c,
                    self.strain,
                    updated,
                    row,
                    event_id,
                    choice.target,
                    self.selector,
                    self.selection_source,
                )
            pending = (
                needs_offer
                or needs_directive
                or needs_signal
                or needs_fear
                or needs_raid
                or needs_leak
                or needs_interest
                or needs_strafe
                or needs_taunt
                or needs_voice
                or needs_hearing
                or needs_bunk
                or needs_bond_attack
                or needs_theft
                or needs_siege
                or needs_foundation_attack
            )
            scientific_period, scientific_events = None, []
            if choice.rule_id == "strain.budget.low.3.1":
                from girlframe.engine.m3_scientific_observation import materialize

                assert choice.scientific_demand is not None
                scientific_period = self.strain.periods._get(c, row["off_duty_id"])
                for subject in choice.scientific_demand.subjects:
                    character = self.game.character_binding(
                        c, updated, subject, require_current_profile=False
                    )
                    if scientific_period.character_ids.get(str(subject)) != character:
                        raise WorkflowError(
                            "Recover the actual scientific target's character first."
                        )
                    child_event = str(uuid4())
                    scientific_period, updated = materialize(
                        scientific_period,
                        updated,
                        viewer.user_id,
                        subject,
                        identity,
                        child_event,
                        character,
                    )
                    scientific_events.append((subject, child_event))
            event = self.game.event(
                c,
                viewer.user_id,
                key,
                "m3.strain_effect_applied",
                updated,
                event_id=event_id,
                work_id=identity,
                rule_id=choice.rule_id,
            )
            if choice.rule_id == BERSERK_FRAME:
                from girlframe.services.m3_berserk_frame import schedule as schedule_berserk

                schedule_berserk(c, self.game, updated, event)
            if choice.rule_id == rules.VOID_EXAMINATION:
                from girlframe.services.m3_void_examination import schedule

                schedule(c, self.strain.periods, row, updated, event)
            if aggressive_arrival or base_capture:
                from girlframe.services.m3_battle import synchronize_casts
                from girlframe.services.m3_battle_director import create_replacements
                from girlframe.services.m3_handler_void import synchronize_endings

                synchronize_casts(self.game, c, event)
                synchronize_endings(self.game, c, event, viewer, key)
                create_replacements(self.game, c, event)
            for event_index, (subject, child_event) in enumerate(scientific_events, start=1):
                self.game.event(
                    c,
                    viewer.user_id,
                    key,
                    "m3.scientific_observation_ordered",
                    event_id=child_event,
                    event_index=event_index,
                    source_work=identity,
                    subject=subject,
                )
            if scientific_period is not None:
                self.strain.periods._save(c, scientific_period, event)
            if choice.rule_id == "strain.budget.low.4.1":
                from girlframe.engine.m3_budget_cleanup import get as get_cleanup
                from girlframe.services.m3_work import related

                cleanup = get_cleanup(updated, identity + ":cleanup")
                owner = (
                    int(cleanup.people[cleanup.selected].entity)
                    if cleanup.selected is not None
                    else viewer.user_id
                )
                related(
                    c,
                    self.store,
                    row,
                    cleanup.id,
                    owner,
                    owner,
                    "budget_cleanup",
                    dict(cleanup=cleanup.id, source_work=identity),
                    event,
                )
            if choice.rule_id == "strain.budget.high.4.1":
                from girlframe.services.m3_work import related

                related(
                    c,
                    self.store,
                    row,
                    identity + ":fight",
                    viewer.user_id,
                    viewer.user_id,
                    "budget_fight",
                    dict(fight=identity + ":fight", source_work=identity, due_stage="active"),
                    event,
                )
            if choice.rule_id == "strain.budget.high.4.2":
                from girlframe.services.m3_work import related

                related(
                    c,
                    self.store,
                    row,
                    identity + ":candidate",
                    viewer.user_id,
                    int(choice.victim or "0"),
                    "budget_candidate",
                    dict(candidate=identity + ":candidate", source_work=identity),
                    event,
                )
            if choice.rule_id == "strain.budget.high.1.1":
                from girlframe.services.m3_work import related

                related(
                    c,
                    self.store,
                    row,
                    identity + ":meeting",
                    viewer.user_id,
                    viewer.user_id,
                    "budget_director_meeting",
                    dict(meeting=identity + ":meeting", source_work=identity),
                    event,
                )
            if choice.rule_id == "strain.budget.low.6.1":
                from girlframe.services.m3_work import related

                related(
                    c,
                    self.store,
                    dict(row)
                    | dict(off_duty_id=None, scene_id=None, mission_id=None, campaign_context=True),
                    identity + ":assassination",
                    viewer.user_id,
                    viewer.user_id,
                    "budget_assassination",
                    dict(
                        assignment=identity + ":assassination",
                        source_work=identity,
                        source_period=row["off_duty_id"],
                    ),
                    event,
                )
            if choice.rule_id == "strain.budget.high.6.1":
                from girlframe.services.m3_work import related

                assert choice.storage_owner is not None
                related(
                    c,
                    self.store,
                    dict(row)
                    | dict(off_duty_id=None, scene_id=None, mission_id=None, campaign_context=True),
                    identity + ":storage",
                    viewer.user_id,
                    choice.storage_owner,
                    "budget_storage",
                    dict(
                        storage=identity + ":storage",
                        source_work=identity,
                        source_period=row["off_duty_id"],
                    ),
                    event,
                )
            if choice.rule_id == "strain.budget.low.5.1":
                from girlframe.services.m3_work import related

                related(
                    c,
                    self.store,
                    row,
                    identity + ":visit",
                    viewer.user_id,
                    viewer.user_id,
                    "budget_visitor",
                    dict(visit=identity + ":visit", source_work=identity),
                    event,
                )
            if choice.rule_id == "strain.rebellion.low.5.2":
                from girlframe.services.m3_work import related

                related(
                    c,
                    self.store,
                    row,
                    identity + ":contact",
                    viewer.user_id,
                    viewer.user_id,
                    "rebel_contact",
                    dict(contact=identity + ":contact", source_work=identity),
                    event,
                )
            if choice.rule_id == "strain.budget.low.2.1":
                from girlframe.services.m3_work import related

                related(
                    c,
                    self.store,
                    row,
                    identity + ":function",
                    viewer.user_id,
                    viewer.user_id,
                    "political_function",
                    dict(function=identity + ":function", source_work=identity),
                    event,
                )
            self.strain._save(
                c,
                row,
                event,
                json.loads(row["body_json"])
                | {"choice": choice.model_dump(mode="json")}
                | ({"offer_requested": event} if needs_offer else {})
                | ({"directive_requested": event} if needs_directive else {})
                | ({"signal_requested": event} if needs_signal else {})
                | ({"fear_requested": event} if needs_fear else {})
                | ({"raid_requested": event} if needs_raid else {})
                | ({"leak_requested": event} if needs_leak else {})
                | ({"interest_requested": event} if needs_interest else {})
                | ({"strafe_requested": event} if needs_strafe else {})
                | ({"taunt_requested": event} if needs_taunt else {})
                | ({"voice_requested": event} if needs_voice else {})
                | ({"hearing_requested": event} if needs_hearing else {})
                | ({"bunk_requested": event} if needs_bunk else {})
                | ({"bond_attack_requested": event} if needs_bond_attack else {})
                | ({"theft_requested": event} if needs_theft else {})
                | ({"siege_requested": event} if needs_siege else {})
                | ({"foundation_attack_requested": event} if needs_foundation_attack else {}),
                resolved=not pending,
            )
            return {
                "id": identity,
                "state": "pending" if pending else "resolved",
                **(
                    {"capture_event": event}
                    if not pending and choice.rule_id == rules.SPRITE_CAPTURE
                    else {}
                ),
                "game_revision": updated.revision,
            }

        try:
            return self.strain.missions._write(
                viewer,
                key,
                "m3.strain_effect_applied",
                {
                    "id": identity,
                    "revision": revision,
                    "game_revision": game_revision,
                    "choice": choice.model_dump(mode="json"),
                },
                operation,
                authorize,
            )
        except ValidationError:
            raise WorkflowError(
                "Invalid Strain effect choices; reopen the current world review."
            ) from None
