"""Role-scoped chances to act on an existing agenda without a dialogue trigger."""

import json
from typing import Any

import sqlalchemy as sa
from sqlalchemy import Connection

from girlframe.ai.director import KnowledgeReference
from girlframe.ai.director_dossiers import DossierPacket, DossierPressure
from girlframe.ai.observation import Observation
from girlframe.database import tables as t
from girlframe.engine.m2 import GameState
from girlframe.engine.m3_actor_state import ActorRef, ActorView, CastRole
from girlframe.engine.m3_janus import can_speak
from girlframe.engine.pilot_portrayal import PilotPortrayal
from girlframe.services.activity_dialogue import npc_owned
from girlframe.services.activity_scene_opening import ActivitySceneOpening
from girlframe.services.campaign_difficulty import opening
from girlframe.services.director_context import DirectorContextService
from girlframe.services.director_dossiers import DirectorDossierService
from girlframe.services.director_evidence import reference_map
from girlframe.services.director_fronts import DirectorFrontService
from girlframe.services.director_knowledge import DirectorKnowledgeService
from girlframe.services.director_observation import _digest
from girlframe.services.director_play_options import NativePlayOption, initiative_play_options
from girlframe.services.m2_state import load_state
from girlframe.services.m3_sentinel import require_communication
from girlframe.services.onboarding import WorkflowError
from girlframe.services.read_only_bot import GuildViewer
from girlframe.services.scene_safety import EVENT as SCENE_SAFETY

ALTERNATE_REFERRALS = {
    "npc": (
        "Independent NPC Flirt",
        "The native NPC Flirt needs a Pilot's original Flirt or another typed producer. "
        "Independent NPC initiation has no native form.",
    ),
    "external_pilot": (
        "Masked Harpy Disobey Orders",
        "The Mask Order has no native Disobey continuation for this original Harpy body.",
    ),
    "gorgon": (
        "Source-bound Gorgon consequence",
        "Use the original Class, Type, opponent and scene source for any follow-up "
        "that has no matching Activity control.",
    ),
}


class DirectorInitiative:
    def __init__(self, context: DirectorContextService):
        self.context = context
        self.observer = context.observations
        self.store = context.store
        self.knowledge = DirectorKnowledgeService(context)
        self.dossiers = DirectorDossierService(context)
        self.fronts = DirectorFrontService(context)

    def _alternate_roles(self, c: Connection, row: dict[str, Any]) -> dict[ActorRef, CastRole]:
        state = load_state(c, self.store.campaign_id)
        cast = next((x for x in state.scene_casts if x.id == row["id"] and x.open), None)
        if cast is None:
            return {}
        actual = {x.ref: x for x in self.knowledge._actor_views(c, row)}
        return {
            role.actor: role
            for role in cast.roles
            if role.actor in actual
            and role.controller == actual[role.actor].controller
            and not actual[role.actor].offstage_source
            and (
                role.actor.kind in ("gorgon", "npc")
                or role.actor.kind == "external_pilot"
                and actual[role.actor].girl == "harpy"
            )
        }

    def _control(self, c: Connection, scene: str, actor: ActorRef) -> dict[str, Any]:
        events = t.events
        row = c.execute(
            sa.select(events.c.id, events.c.actor_id, events.c.payload_json)
            .where(
                events.c.campaign_id == self.store.campaign_id,
                events.c.kind == "director.alternate_control_changed",
                sa.func.json_extract(events.c.payload_json, "$.scene") == scene,
                sa.func.json_extract(events.c.payload_json, "$.actor") == actor.token,
            )
            .order_by(events.c.seq.desc())
            .limit(1)
        ).first()
        if row is None:
            return {}
        payload: dict[str, Any] = json.loads(row.payload_json)
        return payload | {"controller": int(row.actor_id), "event": row.id}

    def _delegated(self, c: Connection, row: dict[str, Any], role: CastRole) -> str | None:
        current = self._control(c, row["id"], role.actor)
        if (
            current.get("enabled")
            and current.get("controller") == role.controller
            and current.get("cast_source") == role.source_event
        ):
            return str(current["event"])
        return None

    def alternate_controls(self, viewer: GuildViewer, scene: str) -> list[dict[str, Any]]:
        with self.store.engine.connect() as c:
            row = self.observer._scene(c, scene, viewer)
            roles = self._alternate_roles(c, row)
            state = self.observer._state(c, scene)
            consented = state.policy.mode == "shadow" and self.observer._consented(c, row, state)
            result = []
            for actor in self.knowledge._actor_views(c, row):
                if actor.ref not in roles or actor.controller != viewer.user_id:
                    continue
                enabled = bool(self._delegated(c, row, roles[actor.ref]))
                native = (
                    initiative_play_options(self.context, c, scene, actor.ref, alternate=True)
                    if enabled and consented and actor.rules != "director"
                    else ()
                )
                result.append(
                    dict(
                        actor=actor.ref.model_dump(mode="json"),
                        token=actor.ref.token,
                        label=actor.label,
                        enabled=enabled,
                        revision=self._control(c, scene, actor.ref).get("event"),
                        referral=ALTERNATE_REFERRALS[actor.ref.kind][0]
                        if actor.rules != "director"
                        else None,
                        plays=[
                            dict(
                                id=play["id"],
                                label=play["label"],
                                target=play["alternate"]["target_token"],
                                reach=play["alternate"]["reach"],
                                costs=play["alternate"]["costs"],
                                choices=play["alternate"]["choices"],
                            )
                            for play in native
                        ],
                    )
                )
            return result

    def control_alternate(
        self,
        viewer: GuildViewer,
        key: str,
        scene: str,
        actor: ActorRef,
        enabled: bool,
        revision: str | None,
    ) -> dict[str, Any]:
        def authorize(c: Connection) -> None:
            self.observer._scope()
            row = self.observer._scene(c, scene, viewer)
            role = self._alternate_roles(c, row).get(actor)
            if role is None or role.controller != viewer.user_id:
                raise WorkflowError("INITIATIVE_CONTROL_OWNER: choose your actual cast actor.")
            if enabled:
                self.observer.game.scene_unpaused(c, scene)
                state = self.observer._state(c, scene)
                if state.policy.mode != "shadow" or not self.observer._consented(c, row, state):
                    raise WorkflowError("OBSERVATION_DISABLED: current scene consent required.")

        def operation(c: Connection) -> dict[str, Any]:
            row = self.observer._scene(c, scene, viewer)
            role = self._alternate_roles(c, row)[actor]
            if self._control(c, scene, actor).get("event") != revision:
                raise WorkflowError("INITIATIVE_CONTROL_STALE: reopen the current actor setting.")
            event = self.store._audit(
                c,
                viewer.user_id,
                key,
                "director.alternate_control_changed",
                dict(
                    scene=scene, actor=actor.token, enabled=enabled, cast_source=role.source_event
                ),
            )
            return {"enabled": enabled, "revision": event}

        return self.store._write(
            viewer,
            key,
            "director.alternate_control_changed",
            dict(scene=scene, actor=actor.token, enabled=enabled, revision=revision),
            operation,
            authorize=authorize,
            auto_audit=False,
        )

    def refer_alternate(
        self,
        viewer: GuildViewer,
        key: str,
        scene: str,
        actor: ActorRef,
    ) -> dict[str, Any]:
        from girlframe.services.p1_facilitator import UNLISTED_ACTION, FacilitatorService

        def scoped(c: Connection) -> tuple[int, int]:
            row = self.observer._scene(c, scene, viewer)
            state = self.observer._state(c, scene)
            role = self._alternate_roles(c, row).get(actor)
            if (
                role is None
                or role.controller != viewer.user_id
                or self._delegated(c, row, role) is None
            ):
                raise WorkflowError("INITIATIVE_CONTROL_OWNER: choose your actual cast actor.")
            if state.policy.mode != "shadow" or not self.observer._consented(c, row, state):
                raise WorkflowError("OBSERVATION_DISABLED: current scene consent required.")
            canon = load_state(c, self.store.campaign_id)
            if actor.kind == "npc" and self.dossiers._actor(c, scene, actor).rules == "director":
                raise WorkflowError("INITIATIVE_REFERRAL: use the Director's own native route.")
            return int(row["channel_id"]), canon.revision

        with self.store.engine.connect() as c:
            channel, revision = scoped(c)
        title, missing = ALTERNATE_REFERRALS[actor.kind]

        def guard(c: Connection) -> None:
            scoped(c)

        return FacilitatorService(self.observer.game).request(
            viewer,
            key,
            channel,
            "scene",
            scene,
            UNLISTED_ACTION,
            revision,
            f"{title} for {actor.token}. {missing}",
            shared=True,
            source_guard=guard,
        )

    def scope(self, c: Connection, viewer: GuildViewer, scene: str) -> None:
        self.knowledge._scope(c, viewer, scene)
        self.observer.game.scene_unpaused(c, scene)
        if self.observer.reviewed_activity_trial and (
            not viewer.activity_review or viewer.user_id != self.observer.facilitator(c)
        ):
            raise WorkflowError("INITIATIVE_REVIEW_OWNER: use the approved facilitator.")

    def _recent_comms(
        self, c: Connection, row: dict[str, Any], actors: tuple[ActorView, ...]
    ) -> tuple[Observation, ...]:
        table = t.director["inputs"]
        recent = self.observer._pending(row["id"], 0, include_handled=True).where(
            table.c.kind == "message",
            sa.func.json_extract(table.c.body_json, "$.fictional_channel") == "comms",
        )
        capture = {actor.ref.token: actor.controller for actor in actors}
        audience = tuple(sorted(str(uid) for uid in row["participants"]))
        sources = tuple(
            item
            for raw in c.scalars(
                recent.with_only_columns(table.c.body_json)
                .order_by(table.c.sequence.desc())
                .limit(20)
            )
            if (item := Observation.model_validate_json(raw)).cast_controllers == capture
            and item.audience_ids == audience
            and not item.gm_addressed
        )
        reserved = npc_owned(
            c, self.store.campaign_id, row["id"], tuple(item.source_id for item in sources)
        )
        return tuple(item for item in sources if item.source_id not in reserved)

    def _reply_source(
        self,
        c: Connection,
        scene: str,
        canon: GameState,
        actor: ActorRef,
        sources: tuple[Observation, ...],
    ) -> Observation | None:
        from girlframe.services.director_npc_delivery import NpcDeliveryService, heard_episode

        delivery = NpcDeliveryService(self.context)
        try:
            can_speak(canon, actor)
        except ValueError:
            return None
        for source in sources:
            if source.actor == actor:
                continue
            episode = heard_episode(actor, source.source_id, source.source_revision)
            if delivery._record(c, scene, episode):
                # Keep the reply attached to this turn. An older turn does not regain the floor.
                return None
            try:
                require_communication(c, self.store.campaign_id, canon, source.actor, (actor,))
            except WorkflowError:
                continue
            return source
        return None

    def candidates(
        self, c: Connection, scene: str, *, claimed: str | None = None
    ) -> list[dict[str, Any]]:
        row = self.observer._scene(c, scene)
        self.observer.game.scene_unpaused(c, scene)
        state = self.observer._state(c, scene)
        if state.policy.mode != "shadow" or not self.observer._consented(c, row, state):
            raise WorkflowError("OBSERVATION_DISABLED: current scene consent required.")
        approved = opening(c, self.store.campaign_id)
        if approved is None:
            return []
        framing = ActivitySceneOpening(self.context).current(c, row)
        pilots = self.dossiers.activity_pilots(c, scene)
        references = self.context._current(c, scene)
        native_guard = self.observer._guard(c, row, state)
        result = []
        alternate = self._alternate_roles(c, row)
        grants = {
            actor: grant
            for actor, role in alternate.items()
            if (grant := self._delegated(c, row, role)) is not None
        }
        actors = self.knowledge._actor_views(c, row)
        labels = {actor.ref: actor.label for actor in actors}
        comms = (
            self._recent_comms(c, row, actors)
            if state.activity_epoch is not None and grants
            else ()
        )
        canon = load_state(c, self.store.campaign_id) if grants else None
        for role in actors:
            actor = role.ref
            delegated = grants.get(actor)
            if delegated:
                plays = (
                    initiative_play_options(self.context, c, scene, actor, alternate=True)
                    if role.rules != "director"
                    else ()
                )
                reply = (
                    self._reply_source(c, scene, canon, actor, comms)
                    if canon is not None and comms and actor not in pilots
                    else None
                )
                if plays or reply:
                    dossier = self.dossiers._role_packet(
                        c, scene, actor, omit_stale_portrayal=True, activity_pilot=True
                    )
                    refs = self.context._actor_references(references, actor)
                    portrayal = dossier.profile.pilot_portrayal if dossier.profile else None
                    direction = dossier.profile.character_setup if dossier.profile else None
                    narrates = actor.kind == "gorgon" and not (
                        direction and direction.gorgon_speech
                    )
                    agendas = self._agendas(c, scene, dossier, refs, portrayal, "")
                    subject, agenda = next(iter(agendas), ("Act in the current scene", {}))
                    identity: dict[str, Any] = {"kind": actor.kind}
                    if actor.kind == "npc":
                        identity["jobs"] = list(role.jobs)
                    elif actor.kind == "external_pilot":
                        identity.update(kind="harpy", frame=role.frame)
                    elif canon and canon.world:
                        gorgon = next(x for x in canon.world.gorgons if x.id == actor.entity)
                        identity.update(gorgon_class=gorgon.gorgon_class, types=list(gorgon.types))
                    base = dict(
                        controller=str(role.controller),
                        dossier=dossier.model_dump(mode="json"),
                        references=[ref.model_dump(mode="json") for ref in refs],
                        agenda=agenda,
                        competing=[other for _, other in agendas[1:3]],
                        role_identity=identity,
                        native_guard=native_guard,
                        alternate=delegated,
                    )
                    if plays:
                        episodes: dict[tuple[str | None, str | None], list[NativePlayOption]] = {}
                        for play in plays:
                            binding = play["alternate"]
                            group = (binding["turn"], binding.get("source_work"))
                            episodes.setdefault(group, []).append(play)
                        for (turn, work), options in episodes.items():
                            native_source = (scene, actor.token, delegated, turn)
                            source_id = "native:" + _digest(
                                (*native_source, work) if work else native_source
                            )
                            result.append(
                                dict(
                                    **base,
                                    option=dict(
                                        id=_digest((source_id, "alternate")),
                                        actor=actor.model_dump(mode="json"),
                                        label=role.label,
                                        source=dict(kind="native", id=source_id),
                                        subject=options[0]["label"] if work else subject,
                                    ),
                                    trigger={
                                        "kind": "source_choice"
                                        if work
                                        else "current_turn"
                                        if turn
                                        else "current_scene"
                                    },
                                    native_plays=options,
                                )
                            )
                    if reply:
                        source = (actor.token, delegated, reply.source_id, reply.source_revision)
                        result.append(
                            dict(
                                **base,
                                option=dict(
                                    id=_digest(source),
                                    actor=actor.model_dump(mode="json"),
                                    label=role.label,
                                    source=dict(kind="comms", id=reply.source_id),
                                    subject="Comms reply",
                                    quote=reply.text,
                                    speaker=labels.get(reply.actor, reply.actor.kind.title()),
                                ),
                                trigger={"kind": "heard_comms", "revision": reply.source_revision},
                                response="NARRATION" if narrates else "DIALOGUE",
                            )
                        )
            pilot = pilots.get(actor)
            handler = (
                actor.kind == "handler"
                and approved.handler_control == "ai"
                and role.controller == approved.handler
            )
            if pilot is None and not handler:
                continue
            dossier = self.dossiers._role_packet(
                c, scene, actor, activity_pilot=pilot is not None, omit_stale_portrayal=True
            )
            refs = self.context._actor_references(references, actor)
            agendas = self._agendas(
                c,
                scene,
                dossier,
                refs,
                pilot[1] if pilot else None,
                approved.goals if handler else "",
                claimed=claimed,
            )
            for subject, agenda in agendas:
                sources = []
                if framing:
                    sources.append(("opening", framing.receipt, framing.model_dump(mode="json")))
                # An event must already be heard/known by this actor and linked to its agenda.
                event = next(
                    (
                        ref
                        for ref in reversed(refs)
                        if ref.id in agenda["evidence"]
                        and ref.classification
                        in ("committed_play", "approved_outcome", "established_world")
                    ),
                    None,
                )
                if event is not None:
                    sources.append(("event", event.id, event.model_dump(mode="json")))
                for kind, source_id, trigger in sources:
                    result.append(
                        {
                            "option": {
                                "id": _digest((actor.token, agenda, kind, source_id)),
                                "actor": actor.model_dump(mode="json"),
                                "label": pilot[0] if pilot is not None else "Handler",
                                "source": {"kind": kind, "id": source_id},
                                "subject": subject,
                            },
                            "controller": str(role.controller),
                            "dossier": dossier.model_dump(mode="json"),
                            "references": [ref.model_dump(mode="json") for ref in refs],
                            "agenda": agenda,
                            "competing": [
                                other
                                for _, other in agendas
                                if other != agenda
                                and (kind == "opening" or source_id in other["evidence"])
                            ][:2],
                            # A competing personal obligation may come from a different
                            # incident. Never look at another controller's dossier.
                            "other_pressures": [
                                other
                                for label, other in agendas
                                if label == "Unfinished agenda"
                                and other != agenda
                                and other["evidence"]
                            ][:2],
                            "trigger": trigger,
                            "native_guard": native_guard,
                        }
                    )
        return result

    def _agendas(
        self,
        c: Connection,
        scene: str,
        dossier: DossierPacket,
        references: tuple[KnowledgeReference, ...],
        portrayal: PilotPortrayal | None,
        handler_goals: str,
        *,
        claimed: str | None = None,
    ) -> list[tuple[str, dict[str, Any]]]:
        source_map = reference_map(references)
        visible = set(source_map)
        pressures = dossier.state.pressures if dossier.state else ()
        active = [
            (
                "Unfinished agenda",
                {
                    "id": item.pressure_id,
                    "plan": item.pressure.model_dump(mode="json"),
                    "evidence": [source_map[identity].id for identity in item.knowledge_refs],
                },
            )
            for item in pressures
            if isinstance(item, DossierPressure)
            and item.pressure.status == "open"
            and item.pressure.next_step
            and set(item.knowledge_refs) <= visible
        ]
        # The current pressure list supersedes a starting aim when one has been filed.
        setup = dossier.profile.character_setup if dossier.profile else None
        aim = (setup.drive if setup else "") or (portrayal.goal if portrayal else "")
        aim = aim or handler_goals
        if not pressures and aim.strip():
            active.append(
                (
                    "Standing objective",
                    {
                        "id": "standing_objective",
                        "plan": {"stake": aim},
                        "evidence": [],
                    },
                )
            )
        move = (
            self.fronts.tracked_portrayal(c, scene, dossier.actor, claimed=claimed)
            if claimed and dossier.actor.kind == "npc"
            else None
        )
        if move is None:
            move = self.fronts.portrayal_move(c, scene, dossier.actor)
        if move is not None and set(move.source_refs) <= visible:
            active.append(
                (
                    "Front opportunity",
                    {
                        "id": move.id,
                        "plan": {"next_step": move.text},
                        "evidence": list(move.source_refs),
                    },
                )
            )
        return active

    CAMPAIGN_HOLDS = ("invitations", "settlement", "begin_off_duty")

    def rehearsal_campaign(self, c: Connection) -> str | None:
        """Return only a route. Details and decisions stay on each owner's dashboard."""
        campaign = self.store.campaign_id
        missions = t.m3["m3_missions"]
        phases = set(
            c.scalars(
                sa.select(missions.c.phase).where(
                    missions.c.campaign_id == campaign,
                    missions.c.phase.not_in(("complete", "cancelled")),
                )
            )
        )
        if phases & {"ending", "awaiting_consequences"}:
            return "settlement"
        if phases:
            return "field" if "active" in phases else "invitations"
        periods = t.m3["m3_off_duty"]
        if c.scalar(
            sa.select(periods.c.id)
            .where(periods.c.campaign_id == campaign, periods.c.phase != "complete")
            .limit(1)
        ):
            return "off_duty"
        # In a full rehearsal, check the space between settlement and begin().
        # Rewards can complete a mission directly. A refusal cannot start a cycle.
        approval = self.store.policy.m3_approval
        if approval and "strain" in approval.subsystems:
            kinds = ("m3.mission_rewards_committed", "m3.mission_completed", "m3.off_duty_end")
            latest = c.scalar(
                sa.select(t.events.c.kind)
                .where(t.events.c.campaign_id == campaign, t.events.c.kind.in_(kinds))
                .order_by(t.events.c.seq.desc())
                .limit(1)
            )
            if latest in kinds[:2]:
                return "begin_off_duty"
        return None

    def rehearsal_blocker(self, c: Connection, scene: str) -> str | None:
        """Reserve the floor for real choices, replies and the ordinary batch first."""
        from girlframe.services.activity_human_floor import has_pending_point
        from girlframe.services.director_play_review import DirectorPlayReviewService

        if not self.observer.synthetic or not self.observer.activity_shadow:
            raise WorkflowError("SYNTHETIC_ONLY: use an isolated Activity rehearsal.")
        row = self.observer._scene(c, scene)
        work = DirectorPlayReviewService(self.context)._work(c, scene, None)
        if self.observer.game.pending_actions(c) or any(work.values()):
            return "native"
        state = self.observer._state(c, scene)
        if has_pending_point(c, self.observer, row):
            return "reply"
        runs = t.director["runs"]
        if self.observer._failed_review(c, scene, state) is not None:
            return "failed_review"
        if (
            state.sequence > state.reviewed_sequence
            and c.execute(self.observer._pending(scene, state.reviewed_sequence).limit(1)).first()
        ):
            return "batch"
        if c.scalar(
            sa.select(runs.c.run_id)
            .where(
                runs.c.campaign_id == self.store.campaign_id,
                runs.c.scene_id == scene,
                runs.c.status == "running",
            )
            .limit(1)
        ):
            return "batch"
        return None

    def rehearsal_options(self, c: Connection, scene: str) -> list[dict[str, Any]]:
        """Rank optional turns only. A recorded request consumes its actor's source even on WAIT."""
        table = t.director_context["shadow"]
        used = set()
        for raw in c.scalars(
            sa.select(table.c.body_json).where(
                table.c.campaign_id == self.store.campaign_id,
                table.c.scene_id == scene,
                sa.func.json_extract(table.c.body_json, "$.record_type") == "reaction_request",
                sa.func.json_extract(table.c.body_json, "$.packet.initiative").is_not(None),
            )
        ):
            packet = json.loads(raw)["packet"]
            used.add((_digest(packet["actor"]), packet["source_id"]))

        options = []
        seen = set()
        # Prefer the evidenced event over the generic opening for the same pressure.
        for entry in sorted(
            self.candidates(c, scene),
            key=lambda x: (
                x["option"]["source"]["kind"] != "event",
                x["option"]["subject"] != "Front opportunity",
            ),
        ):
            option = entry["option"]
            source = option["source"]
            if source["kind"] not in ("event", "opening") or not entry["agenda"]["evidence"]:
                continue
            actor = _digest(option["actor"])
            agenda = (actor, entry["agenda"]["id"])
            if agenda in seen:
                continue
            seen.add(agenda)
            if (actor, source["id"]) not in used:
                options.append(option)
        return options

    @staticmethod
    def _focus(role: dict[str, Any]) -> dict[str, list[int]]:
        """Index this actor's existing evidence. Never copy another perspective."""
        refs = role["references"]
        state = role["dossier"].get("state") or {}
        evidence = set(role["initiative"]["agenda"]["evidence"])
        for other in role["initiative"].get("competing_priorities", ()):
            evidence.update(other["evidence"])
        # Dossiers keep source IDs while the same knowledge receives a fresh
        # local ID on carry. Use only aliases in this actor's current packet.
        evidence.update(
            {
                ref["origin_reference"]
                for ref in refs
                if ref["id"] in evidence and ref.get("origin_reference")
            }
        )
        known = [
            i
            for i, ref in enumerate(refs)
            if ref["classification"] in ("approved_outcome", "established_world")
            and ref["id"] in evidence
        ]
        focus = {"references": known[-3:]}
        for name in (
            "decision_evidence",
            "terms",
            "relationships",
            "promises",
            "obligations",
            "continuity",
        ):
            indices = []
            for i, item in enumerate(state.get(name, ())):
                if evidence.intersection(item.get("knowledge_refs", ())) or any(
                    item.get(field) in evidence
                    for field in ("reference", "acknowledgement", "acceptance_reference")
                ):
                    indices.append(i)
            if indices:
                focus[name] = indices[-3:]
        # A later pressure can cite a different event from the promise or
        # boundary with this counterpart. Keep direct evidence first.
        related = ("relationships", "terms", "decision_evidence", "continuity")
        peers = [
            state[name][i]["subject"]
            for name in related
            for i in focus.get(name, ())
            if state[name][i].get("subject")
        ]
        for name in related:
            indices = focus.get(name, [])
            for i, item in reversed(list(enumerate(state.get(name, ())))):
                if len(indices) < 3 and i not in indices and item.get("subject") in peers:
                    indices.append(i)
            if indices:
                focus[name] = indices
        return focus

    def packet(
        self,
        c: Connection,
        scene: str,
        option: str,
        *,
        rehearsal: bool = False,
        claimed: str | None = None,
    ) -> dict[str, Any]:
        # An owner task can arrive after the operator reads a turn. This check
        # also runs when revalidating a request before proposal and review.
        if rehearsal and (
            self.rehearsal_blocker(c, scene) or self.rehearsal_campaign(c) in self.CAMPAIGN_HOLDS
        ):
            raise WorkflowError("REHEARSAL_BUSY: finish the current turn first.")
        candidate = next(
            (
                entry
                for entry in self.candidates(c, scene, claimed=claimed)
                if entry["option"]["id"] == option
            ),
            None,
        )
        if candidate is None:
            raise WorkflowError("INITIATIVE_STALE: refresh the approved opening or event.")
        selected = candidate["option"]
        actor = ActorRef.model_validate(selected["actor"])
        dialogue = selected["source"]["kind"] == "comms"
        role = {
            "actor": selected["actor"],
            "label": selected["label"],
            "dossier": candidate["dossier"],
            "references": candidate["references"],
            "initiative": {
                "source": selected["source"],
                "trigger": candidate["trigger"],
                "agenda": candidate["agenda"],
            },
            "available_actions": ["WAIT", candidate["response"] if dialogue else "SCENE_OFFER"],
            **({"identity": candidate["role_identity"]} if candidate.get("alternate") else {}),
            "native_plays": list(
                ()
                if dialogue
                else candidate["native_plays"]
                if candidate.get("alternate")
                else initiative_play_options(self.context, c, scene, actor)
            ),
        }
        if candidate.get("competing"):
            role["initiative"]["competing_priorities"] = candidate["competing"]
        tracked = None
        if rehearsal:
            if selected["subject"] == "Front opportunity" and actor.kind == "npc":
                move = self.fronts.tracked_portrayal(c, scene, actor, claimed=claimed)
                if move and move.id == candidate["agenda"]["id"]:
                    tracked = move.id
            priorities = list(candidate.get("competing", ()))
            for pressure in candidate.get("other_pressures", ()):
                if pressure not in priorities:
                    priorities.append(pressure)
            if priorities:
                role["initiative"]["competing_priorities"] = priorities[:2]
            focus = self._focus(role)
            role["initiative"]["personal_focus"] = focus
            if focus.get("relationships"):
                from girlframe.engine.m3_actor_bonds import depth

                canon = load_state(c, self.store.campaign_id)
                relationships = role["dossier"]["state"]["relationships"]
                bonds = {}
                for index in focus["relationships"]:
                    counterpart = ActorRef.model_validate(relationships[index]["subject"])
                    if strength := depth(canon, actor, counterpart):
                        bonds[str(index)] = strength
                if bonds:
                    role["initiative"]["bond_depths"] = bonds
        if dialogue:
            role["question"] = selected["quote"]
        # A pause and resume can leave the cast, source and native work unchanged.
        # Keep pre-Stop requests stale without exposing safety history in the role packet.
        safety = c.scalar(
            sa.select(sa.func.max(t.events.c.seq)).where(
                t.events.c.campaign_id == self.store.campaign_id,
                t.events.c.kind == SCENE_SAFETY,
                sa.func.json_extract(t.events.c.payload_json, "$.scene") == scene,
            )
        )
        guard = candidate["native_guard"]
        if safety is not None:
            guard = _digest((guard, safety))
        revision = _digest((role, guard))
        return {
            "request_id": "reaction-initiative:" + _digest((option, revision)),
            "scene_id": scene,
            "source_id": selected["source"]["id"],
            "run_id": None,
            "actor": selected["actor"],
            "controller": candidate["controller"],
            "role": role,
            "revision": revision,
            "initiative": option,
            **({"rehearsal": True} if rehearsal else {}),
            **({"tracked_move": tracked} if tracked else {}),
            **(
                {"activity_alternate_dialogue": candidate["alternate"]}
                if dialogue
                else {"activity_alternate": candidate["alternate"]}
                if candidate.get("alternate")
                else {"activity_pilot": True}
                if actor.kind != "handler"
                else {}
            ),
        }
