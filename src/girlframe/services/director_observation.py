"""Synthetic-only Activity observation; short transactions, no model or delivery.

Internal worker methods are not browser endpoints. The default service is Off;
only a trusted local synthetic harness may explicitly enable this development slice.
"""

import hashlib
import json
from collections.abc import Callable
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy import Connection

from girlframe.ai.observation import (
    AppendSceneInput,
    InputResult,
    Observation,
    ObservationPolicy,
    ObservationStatus,
    ReviewBatch,
    ReviewCompletion,
    SceneObservationState,
    review_eligibility,
)
from girlframe.database import tables as t
from girlframe.engine.m3_actor_state import ActorRef
from girlframe.engine.m3_actors import resolve
from girlframe.services.activity_dialogue import current_turn, npc_owned
from girlframe.services.campaign_difficulty import review_facilitator
from girlframe.services.handler_setup import HandlerService
from girlframe.services.m2_game import GameService
from girlframe.services.m2_state import load_state
from girlframe.services.m3_actors import profiles
from girlframe.services.onboarding import OnboardingStore, WorkflowError
from girlframe.services.read_only_bot import GuildViewer


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


class DirectorObservationService:
    reviewed_scope = "reviewed_activity_trial"

    def __init__(
        self,
        store: OnboardingStore,
        *,
        synthetic: bool = False,
        activity_shadow: bool = False,
        reviewed_activity_trial: bool = False,
        facilitator_id: int | None = None,
    ):
        if (activity_shadow and not (synthetic or reviewed_activity_trial)) or (
            reviewed_activity_trial and (synthetic or not activity_shadow)
        ):
            raise ValueError(
                "Use a synthetic fixture or an explicitly configured reviewed Activity trial."
            )
        self.store = store
        self.game = GameService(store)
        self.synthetic = synthetic
        self.activity_shadow = activity_shadow
        self.reviewed_activity_trial = reviewed_activity_trial
        self.facilitator_id = facilitator_id

    def facilitator(self, c: Connection) -> int | None:
        return review_facilitator(c, self.store, self.facilitator_id)

    def _check_activity_reviewer(self, c: Connection, viewer: GuildViewer) -> None:
        if viewer.activity_review and (
            not self.reviewed_activity_trial or viewer.user_id != self.facilitator(c)
        ):
            raise WorkflowError("Review access requires the current Activity facilitator.")

    def _scope(self) -> None:
        if not (self.synthetic or self.reviewed_activity_trial):
            raise WorkflowError("SYNTHETIC_ONLY: Activity observation requires an enabled trial.")

    def _activity_event(self, *, reviewed: bool = False) -> str:
        return (
            "director.reviewed_activity_policy"
            if reviewed or self.reviewed_activity_trial
            else "director.activity_policy"
        )

    def _activity_policy(self, c: Connection, *, reviewed: bool = False) -> dict[str, Any]:
        raw = c.scalar(
            sa.select(t.events.c.payload_json)
            .where(
                t.events.c.campaign_id == self.store.campaign_id,
                t.events.c.kind == self._activity_event(reviewed=reviewed),
            )
            .order_by(t.events.c.seq.desc())
            .limit(1)
        )
        return dict(json.loads(raw)) if raw else {"enabled": False, "revision": 0}

    def activity_policy(self, viewer: GuildViewer) -> dict[str, Any]:
        self._scope()
        if not self.activity_shadow:
            raise WorkflowError("ACTIVITY_SHADOW_UNAVAILABLE: use the offline readiness fixture.")
        self.store.administrator(viewer)
        with self.store.engine.connect() as c:
            self.game.authorize(c, viewer, game=False)
            self._check_activity_settings_owner(c, viewer)
            return self._activity_policy(c)

    def _check_activity_settings_owner(self, c: Connection, viewer: GuildViewer) -> None:
        if self.reviewed_activity_trial and viewer.user_id != self.facilitator(c):
            raise WorkflowError("AI settings belong to the approved campaign facilitator.")

    def configure_activity(
        self, viewer: GuildViewer, key: str, revision: int, enabled: bool
    ) -> dict[str, Any]:
        self._scope()
        if not self.activity_shadow or type(enabled) is not bool or type(revision) is not int:
            raise WorkflowError("ACTIVITY_SHADOW_UNAVAILABLE: use the offline readiness fixture.")

        def authorize(c: Connection) -> None:
            self.store.administrator(viewer)
            self.game.authorize(c, viewer, game=False)
            self._check_activity_settings_owner(c, viewer)

        def operation(c: Connection) -> dict[str, Any]:
            current = self._activity_policy(c)
            if current["revision"] != revision:
                raise WorkflowError("STALE_ACTIVITY_POLICY: reopen campaign observation settings.")
            if current["enabled"] == enabled:
                raise WorkflowError(
                    "ACTIVITY_POLICY_UNCHANGED: the campaign already has this setting."
                )
            return {"enabled": enabled, "revision": revision + 1}

        return self.store._write(
            viewer,
            key,
            self._activity_event(),
            {
                "enabled": enabled,
                "revision": revision,
            },
            operation,
            authorize=authorize,
        )

    def _native_head(self, c: Connection) -> int:
        return int(
            c.scalar(
                sa.select(sa.func.max(t.events.c.seq)).where(
                    t.events.c.campaign_id == self.store.campaign_id,
                )
            )
            or 0
        )

    def _scene(
        self,
        c: Connection,
        scene_id: str,
        viewer: GuildViewer | None = None,
        *,
        allow_closed: bool = False,
        participant_only: bool = False,
    ) -> dict[str, Any]:
        if not self.store._binding_matches(c):
            raise WorkflowError("SCENE_UNAVAILABLE: campaign binding is unavailable.")
        if viewer is not None:
            self.game.authorize(c, viewer, game=False)
            self._check_activity_reviewer(c, viewer)
        table = t.m2["m2_scenes"]
        row = (
            c.execute(
                sa.select(table).where(
                    table.c.campaign_id == self.store.campaign_id,
                    table.c.id == scene_id,
                    sa.true() if allow_closed else table.c.open.is_(True),
                )
            )
            .mappings()
            .first()
        )
        context = (
            c.execute(
                sa.select(t.m3["m3_scene_contexts"]).where(
                    t.m3["m3_scene_contexts"].c.campaign_id == self.store.campaign_id,
                    t.m3["m3_scene_contexts"].c.id == scene_id,
                )
            )
            .mappings()
            .first()
        )
        if not row or not context or row["channel_id"] != context["channel_id"]:
            raise WorkflowError("SCENE_UNAVAILABLE: use the actual open bound scene.")
        scene = dict(row) | {
            "participants": json.loads(row["participants_json"]),
            "binding_event": context["binding_event"],
        }
        if (
            viewer is not None
            and viewer.user_id not in scene["participants"]
            and (
                participant_only
                or not viewer.activity_review
                or not self.store.policy.allow_guild_administrators
                or viewer.user_id != review_facilitator(c, self.store)
            )
        ):
            raise WorkflowError("SCENE_UNAVAILABLE: join this scene before accessing observations.")
        return scene

    def _state(self, c: Connection, scene_id: str) -> SceneObservationState:
        table = t.director["state"]
        body = c.scalar(
            sa.select(table.c.body_json).where(
                table.c.campaign_id == self.store.campaign_id,
                table.c.scene_id == scene_id,
            )
        )
        return SceneObservationState.model_validate_json(body) if body else SceneObservationState()

    def _save(self, c: Connection, scene_id: str, state: SceneObservationState) -> None:
        table = t.director["state"]
        where = (table.c.campaign_id == self.store.campaign_id, table.c.scene_id == scene_id)
        if c.execute(sa.select(table.c.scene_id).where(*where)).first():
            c.execute(table.update().where(*where).values(body_json=state.model_dump_json()))
        else:
            c.execute(
                table.insert().values(
                    campaign_id=self.store.campaign_id,
                    scene_id=scene_id,
                    body_json=state.model_dump_json(),
                )
            )

    def _attendance_consent(self, c: Connection, scene: dict[str, Any]) -> bool | None:
        return None

    def _consented(
        self, c: Connection, scene: dict[str, Any], state: SceneObservationState
    ) -> bool:
        if self.reviewed_activity_trial and state.policy.scope != self.reviewed_scope:
            return False
        attendance = self._attendance_consent(c, scene)
        if self.activity_shadow or state.activity_epoch is not None:
            current = self._activity_policy(
                c, reviewed=state.policy.scope == "reviewed_activity_trial"
            )
            if (
                not current["enabled"]
                or state.activity_epoch != current["revision"]
                or (
                    attendance is not True
                    and state.activity_audience != tuple(sorted(scene["participants"]))
                )
            ):
                return False
        people = {str(x) for x in scene["participants"]}
        required = self._required_consenters(c, people)
        active = set(
            c.scalars(
                sa.select(t.members.c.user_id).where(
                    t.members.c.campaign_id == self.store.campaign_id,
                    t.members.c.active.is_(True),
                    t.members.c.user_id.in_(people),
                )
            )
        )
        consented = (
            attendance and all(state.consents.get(uid) != 0 for uid in required)
            if attendance is not None
            else all(state.consents.get(uid) == state.policy_revision for uid in required)
        )
        return bool(required) and people == active and consented and state.policy_revision > 0

    def _required_consenters(self, c: Connection, people: set[str]) -> set[str]:
        bot = self.store.policy.application_id
        if (
            self.reviewed_activity_trial
            and str(bot) in people
            and HandlerService(self.store).current(c)[1].handler_id == bot
            and load_state(c, self.store.campaign_id).handler == bot
        ):
            return people - {str(bot)}
        return people

    def _authorize_input(
        self, c: Connection, viewer: GuildViewer, scene_id: str, speaker: str
    ) -> tuple[dict[str, Any], SceneObservationState, ActorRef]:
        self._scope()
        scene = self._scene(c, scene_id, viewer, participant_only=True)
        state = self._state(c, scene_id)
        if state.policy.mode != "shadow" or not self._consented(c, scene, state):
            raise WorkflowError("OBSERVATION_DISABLED: current participant consent is required.")
        canon = load_state(c, self.store.campaign_id)
        if speaker == "handler":
            HandlerService(self.store).authorize(c, viewer)
            from girlframe.engine.m3_handler_consequences import active_handler

            ref = active_handler(canon)
            if ref is None or ref.entity != str(viewer.user_id):
                raise WorkflowError("ACTOR_UNAVAILABLE: recover the actual Handler binding.")
        else:
            ref = ActorRef(
                kind="pilot",
                entity=str(viewer.user_id),
                incarnation=self.game.character_binding(
                    c, canon, viewer.user_id, require_current_profile=False
                ),
            )
        try:
            actor = resolve(
                canon, ref, profiles(c, self.store.campaign_id), require_current_profile=False
            )
            cast = next((x for x in canon.scene_casts if x.id == scene_id and x.open), None)
            if cast is not None:
                from girlframe.engine.m3_cast import validate_role

                validate_role(cast, actor)
            if actor.controller != viewer.user_id or not actor.alive:
                raise ValueError("Actor unavailable")
        except ValueError:
            raise WorkflowError("ACTOR_UNAVAILABLE: use your actual current scene role.") from None
        return scene, state, ref

    def _policy_for_scene(self, policy: ObservationPolicy) -> ObservationPolicy:
        if self.reviewed_activity_trial:
            return ObservationPolicy(
                mode=policy.mode,
                scope="reviewed_activity_trial",
                retention_ref="reviewed-activity-trial-v1",
            )
        if policy.scope != "synthetic_only" or policy.retention_ref != "synthetic-fixture-v1":
            raise WorkflowError("OBSERVATION_SCOPE: use the configured server mode.")
        return policy

    def configure_scene(
        self,
        viewer: GuildViewer,
        key: str,
        scene_id: str,
        expected_policy_revision: int,
        policy: ObservationPolicy,
    ) -> dict[str, Any]:
        """Configure the server's observation mode and refresh everyone's notice."""
        self._scope()
        policy = self._policy_for_scene(policy)
        policy = ObservationPolicy.model_validate_json(policy.model_dump_json())

        def authorize(c: Connection) -> None:
            self.store.administrator(viewer)
            self._scene(c, scene_id, viewer)

        def operation(c: Connection) -> dict[str, Any]:
            state = self._state(c, scene_id)
            if state.policy_revision != expected_policy_revision:
                raise WorkflowError("STALE_POLICY: refresh observation settings.")
            if (
                state.policy_revision
                and state.policy.scope != policy.scope
                and "live_activity_pilots" in (state.policy.scope, policy.scope)
            ):
                raise WorkflowError(
                    "OBSERVATION_SCOPE: retain the existing scene's consent policy."
                )
            activity = {}
            consents: dict[str, int] = {}
            if policy.scope == "live_activity_pilots":
                consents = {uid: value for uid, value in state.consents.items() if value == 0}
            if self.activity_shadow or state.activity_epoch is not None:
                campaign_policy = self._activity_policy(c)
                if not self.activity_shadow or not campaign_policy["enabled"]:
                    raise WorkflowError(
                        "ACTIVITY_OPT_IN_REQUIRED: enable private campaign observation first."
                    )
                scene = self._scene(c, scene_id)
                if self._attendance_consent(c, scene) is not None:
                    consents = {uid: value for uid, value in state.consents.items() if value == 0}
                activity = dict(
                    activity_epoch=campaign_policy["revision"],
                    capture_floor=state.sequence,
                    native_cursor=self._native_head(c),
                    reviewed_sequence=state.sequence,
                    activity_audience=tuple(sorted(scene["participants"])),
                )
            state = state.model_copy(
                update={
                    "policy": policy,
                    "policy_revision": state.policy_revision + 1,
                    "consents": consents,
                    "consent_generation": state.consent_generation + 1,
                    "generation": state.generation + 1,
                    **activity,
                }
            )
            self._save(c, scene_id, state)
            return {
                "scene_id": scene_id,
                "policy_revision": state.policy_revision,
                "mode": policy.mode,
            }

        return self.store._write(
            viewer,
            key,
            "director.policy",
            {"scene_id": scene_id, "policy": policy.model_dump(mode="json")},
            operation,
            authorize=authorize,
        )

    def set_consent(
        self,
        viewer: GuildViewer,
        key: str,
        scene_id: str,
        expected_policy_revision: int,
        *,
        consent: bool,
    ) -> dict[str, Any]:
        self._scope()

        def authorize(c: Connection) -> None:
            # A former participant can always withdraw use of a closed scene's
            # carried references. Granting new consent still requires an open scene.
            try:
                self._scene(
                    c, scene_id, viewer, allow_closed=consent is False, participant_only=True
                )
            except WorkflowError as error:
                if consent is not False or not str(error).startswith("SCENE_UNAVAILABLE:"):
                    raise
                from girlframe.services.director_closeout import report_participant

                self.game.authorize(c, viewer, game=False)
                if not self.store._binding_matches(c) or not report_participant(
                    self.store, c, scene_id, viewer.user_id
                ):
                    raise

        def operation(c: Connection) -> dict[str, Any]:
            state = self._state(c, scene_id)
            if state.policy_revision != expected_policy_revision or not state.policy_revision:
                raise WorkflowError("STALE_POLICY: review the current observation notice.")
            if self.reviewed_activity_trial and state.policy.scope != self.reviewed_scope:
                raise WorkflowError("OBSERVATION_SCOPE: use the original scene consent controls.")
            if type(consent) is not bool:
                raise WorkflowError("INVALID_CONSENT: choose an explicit boolean decision.")
            activity = {}
            if self.activity_shadow or state.activity_epoch is not None:
                campaign_policy = self._activity_policy(c)
                try:
                    scene = self._scene(c, scene_id, allow_closed=not consent)
                except WorkflowError:
                    if consent:
                        raise
                    # Authorization above also recognizes a retained closeout audience.
                    scene = None
                attendance = self._attendance_consent(c, scene) if scene else None
                if consent and (
                    not campaign_policy["enabled"]
                    or state.activity_epoch != campaign_policy["revision"]
                    or (
                        attendance is not True
                        and scene is not None
                        and state.activity_audience != tuple(sorted(scene["participants"]))
                    )
                ):
                    raise WorkflowError(
                        "ACTIVITY_OPT_IN_REQUIRED: refresh the current scene notice."
                    )
                decision = state.consents.get(str(viewer.user_id))
                acknowledged = decision == state.policy_revision or (
                    decision is None and attendance is True
                )
                if consent == acknowledged:
                    return {
                        "scene_id": scene_id,
                        "consent": consent,
                        "policy_revision": state.policy_revision,
                    }
                activity["native_cursor"] = self._native_head(c)
                if not consent:
                    activity.update(capture_floor=state.sequence, reviewed_sequence=state.sequence)
            state = state.model_copy(
                update={
                    "consents": state.consents
                    | {str(viewer.user_id): state.policy_revision if consent else 0},
                    "consent_generation": state.consent_generation + 1,
                    "generation": state.generation + 1,
                    **activity,
                }
            )
            self._save(c, scene_id, state)
            return {
                "scene_id": scene_id,
                "consent": consent,
                "policy_revision": state.policy_revision,
            }

        return self.store._write(
            viewer,
            key,
            "director.consent",
            {"scene_id": scene_id, "policy_revision": expected_policy_revision, "consent": consent},
            operation,
            authorize=authorize,
        )

    def _latest_source(self, c: Connection, source_id: str) -> Observation | None:
        table = t.director["inputs"]
        row = c.execute(
            sa.select(table.c.scene_id, table.c.sequence, table.c.body_json)
            .where(
                table.c.campaign_id == self.store.campaign_id,
                table.c.source_id == source_id,
            )
            .order_by(table.c.source_revision.desc())
            .limit(1)
        ).first()
        if not row or row.sequence <= self._state(c, row.scene_id).capture_floor:
            return None
        return Observation.model_validate_json(row.body_json)

    def _append(
        self, c: Connection, scene_id: str, state: SceneObservationState, observation: Observation
    ) -> InputResult:
        c.execute(
            t.director["inputs"]
            .insert()
            .values(
                campaign_id=self.store.campaign_id,
                scene_id=scene_id,
                sequence=observation.sequence,
                source_id=observation.source_id,
                source_revision=observation.source_revision,
                owner_id=observation.author_id,
                kind=observation.kind,
                accepted_at=observation.accepted_at,
                body_json=observation.model_dump_json(),
            )
        )
        state = state.model_copy(
            update={
                "sequence": observation.sequence,
                "generation": state.generation + 1,
                "last_input_at": observation.accepted_at
                if observation.kind == "message"
                else state.last_input_at,
            }
        )
        self._save(c, scene_id, state)
        return InputResult(
            scene_id=scene_id,
            source_id=observation.source_id,
            source_revision=observation.source_revision,
            sequence=observation.sequence,
            generation=state.generation,
        )

    def append_scene_input(
        self,
        viewer: GuildViewer,
        scene_id: str,
        command: AppendSceneInput,
        *,
        after_input: Callable[[Connection, Observation], None] | None = None,
    ) -> InputResult:
        command = AppendSceneInput.model_validate_json(command.model_dump_json())

        def authorize(c: Connection) -> None:
            self._authorize_input(c, viewer, scene_id, command.speaker)
            if command.source_id:
                source = self._latest_source(c, command.source_id)
                if (
                    source is None
                    or source.author_id != str(viewer.user_id)
                    or source.kind != "message"
                ):
                    raise WorkflowError("SOURCE_UNAVAILABLE: edit only your own scene input.")
                table = t.director["inputs"]
                if not c.scalar(
                    sa.select(table.c.source_id)
                    .where(
                        table.c.campaign_id == self.store.campaign_id,
                        table.c.scene_id == scene_id,
                        table.c.source_id == command.source_id,
                    )
                    .limit(1)
                ):
                    raise WorkflowError("SOURCE_UNAVAILABLE: use this input's original scene.")

        def operation(c: Connection) -> dict[str, Any]:
            scene, state, actor = self._authorize_input(c, viewer, scene_id, command.speaker)
            self.game.unpaused(c)
            if scene["revision"] != command.expected_scene_revision:
                raise WorkflowError("STALE_SCENE: refresh the actual scene binding.")
            if command.classification == "ooc":
                return InputResult(
                    scene_id=scene_id, generation=state.generation, status="ignored_ooc"
                ).model_dump(mode="json")
            if command.source_id is None:
                self.game.scene(c, scene["channel_id"])
            else:
                self.game.scene_unpaused(c, scene_id)
            if self.activity_shadow:
                self._catch_up_plays(c, scene, state)
                state = self._state(c, scene_id)
            lock = self.game.lock(c, scene["channel_id"])
            if lock and lock["state"] != "released":
                raise WorkflowError("SCENE_BUSY: finish the pending Play before adding IC input.")
            old = self._latest_source(c, command.source_id) if command.source_id else None
            if old and (
                old.source_revision != command.expected_source_revision or old.actor != actor
            ):
                raise WorkflowError("STALE_SOURCE: refresh the original input and role.")
            audience = tuple(sorted(str(x) for x in scene["participants"]))
            if old and old.audience_ids != audience:
                raise WorkflowError(
                    "SOURCE_SCOPE_CHANGED: sharing with new participants needs review."
                )
            if old and old.fictional_channel != command.fictional_channel:
                raise WorkflowError("SOURCE_CHANNEL_CHANGED: report through a new message.")
            cast = old.cast_controllers if old else None
            if state.activity_epoch is not None and old is None:
                from girlframe.services.director_context import DirectorContextService
                from girlframe.services.director_knowledge import DirectorKnowledgeService

                cast = {
                    role.ref.token: role.controller
                    for role in DirectorKnowledgeService(DirectorContextService(self))._actor_views(
                        c, scene
                    )
                }
            if command.covers_turn:
                target = current_turn(c, self.store.campaign_id, scene_id, command.covers_turn)
                if (
                    state.activity_epoch is None
                    or cast is None
                    or target is None
                    or target.sequence <= state.capture_floor
                    or target.actor.kind != "pilot"
                    or target.actor == actor
                    or target.author_id == str(viewer.user_id)
                    or target.fictional_channel != "comms"
                    or target.gm_addressed
                    or target.cast_controllers != cast
                    or target.covers_turn is not None
                    or npc_owned(c, self.store.campaign_id, scene_id, (target.source_id,))
                ):
                    raise WorkflowError(
                        "PEER_TURN_UNAVAILABLE: choose a current shared Pilot turn."
                    )
            observation = Observation(
                sequence=state.sequence + 1,
                generation=state.generation + 1,
                source_id=old.source_id if old else str(uuid4()),
                source_revision=old.source_revision + 1 if old else 1,
                kind="message",
                author_id=str(viewer.user_id),
                actor=actor,
                audience_ids=audience,
                accepted_at=float(self.store.clock()),
                cast_controllers=cast,
                text=command.text,
                fictional_channel=command.fictional_channel,
                covers_turn=command.covers_turn,
            )
            if command.reserve_point_for is not None or command.point_answer is not None:
                from girlframe.services.activity_human_floor import record_answer, record_request

                if command.reserve_point_for is not None:
                    record_request(
                        c,
                        self,
                        scene,
                        state,
                        viewer,
                        observation,
                        command.reserve_point_for,
                        command.command_key,
                    )
                if command.point_answer is not None:
                    record_answer(
                        c,
                        self,
                        scene,
                        state,
                        viewer,
                        observation,
                        command.point_answer,
                        command.command_key,
                    )
            result = self._append(c, scene_id, state, observation)
            if after_input is not None:
                after_input(c, observation)
            return result.model_dump(mode="json")

        semantic = command.model_dump(
            mode="json",
            exclude={"command_key", "expected_scene_revision", "expected_source_revision"},
        )
        result = self.store._write(
            viewer,
            command.command_key,
            "director.input",
            {"scene_id": scene_id, **semantic},
            operation,
            authorize=authorize,
        )
        return InputResult.model_validate(result)

    def _prove_committed_play(
        self, c: Connection, scene_id: str, action_id: str
    ) -> tuple[
        dict[str, Any],
        SceneObservationState,
        dict[str, Any],
        dict[str, Any],
        dict[str, Any],
        ActorRef,
    ]:
        """Shared native source proof; callers retain their current transaction."""
        self._scope()
        scene = self._scene(c, scene_id)
        state = self._state(c, scene_id)
        if state.policy.mode != "shadow" or not self._consented(c, scene, state):
            raise WorkflowError("OBSERVATION_DISABLED: current participant consent is required.")
        self.game.unpaused(c)
        self.game.scene_unpaused(c, scene_id)
        action = self.game.action(c, action_id)
        data = action["data"]
        supported = (
            ("keep_your_head", "check_sensors") if self.activity_shadow else ("keep_your_head",)
        )
        if {str(x) for x in data.get("participants", ())} != {
            str(x) for x in scene["participants"]
        }:
            raise WorkflowError("SOURCE_SCOPE_CHANGED: retain the original Play audience.")
        if (
            action["scene_id"] != scene_id
            or action["parent_id"] is not None
            or data.get("play") not in supported
            or any(
                data.get(key)
                for key in (
                    "m3",
                    "actor_basic",
                    "gorgon_play",
                    "void_keep",
                    "handler_play_m3",
                    "kicked_puppy",
                    "nightmare_core",
                    "dampener",
                    "princess_child",
                    "ankou_feedback_child",
                    "bonded_child",
                    "red_queen_child",
                    "changeling_child",
                )
            )
            or data.get("private_audience")
        ):
            raise WorkflowError(
                "UNSUPPORTED_PLAY_SOURCE: this Play needs a separately reviewed source adapter."
            )
        if action["state"] != "complete" or self.game.pending(c, action_id):
            raise WorkflowError("PLAY_PENDING: preserve the actual outstanding player choices.")
        actions = t.m2["m2_actions"]
        if c.execute(
            sa.select(actions.c.id).where(
                actions.c.campaign_id == self.store.campaign_id,
                actions.c.parent_id == action_id,
            )
        ).first():
            raise WorkflowError(
                "UNSUPPORTED_PLAY_SOURCE: child workflows need their source adapter."
            )
        work = t.m3["m3_required_work"]
        latest = {
            row["id"]: row
            for row in c.execute(
                sa.select(work)
                .where(
                    work.c.campaign_id == self.store.campaign_id,
                    work.c.scene_id == scene_id,
                )
                .order_by(work.c.revision)
            ).mappings()
        }
        canon = load_state(c, self.store.campaign_id)
        self.game.action_characters(c, action, canon)
        if any(row["state"] != "resolved" for row in latest.values()) or any(
            x.action == action_id and x.state == "pending" for x in canon.obligations
        ):
            raise WorkflowError("PLAY_PENDING: complete the actual required source work.")
        receipt = (
            c.execute(
                sa.select(t.m2["m2_receipts"]).where(
                    t.m2["m2_receipts"].c.campaign_id == self.store.campaign_id,
                    t.m2["m2_receipts"].c.action_id == action_id,
                )
            )
            .mappings()
            .first()
        )
        event = (
            c.execute(
                sa.select(t.events).where(
                    t.events.c.campaign_id == self.store.campaign_id,
                    t.events.c.id == data.get("response_event"),
                    t.events.c.kind == "m2.choice_resolved",
                )
            )
            .mappings()
            .first()
        )
        history = c.scalar(
            sa.select(t.m2["m2_state_history"].c.event_id).where(
                t.m2["m2_state_history"].c.campaign_id == self.store.campaign_id,
                t.m2["m2_state_history"].c.event_id == data.get("response_event"),
            )
        )
        if (
            not receipt
            or not event
            or not history
            or json.loads(event["payload_json"]).get("action_id") != action_id
            or json.loads(receipt["body_json"]) != data.get("receipt")
        ):
            raise WorkflowError(
                "UNPROVEN_PLAY: the original committed outcome and receipt are required."
            )
        actor = ActorRef(
            kind="pilot",
            entity=str(action["actor_id"]),
            incarnation=self.game.character_binding(
                c, canon, int(action["actor_id"]), require_current_profile=False
            ),
        )
        return scene, state, action, dict(receipt), dict(event), actor

    def observe_committed_play(self, scene_id: str, action_id: str) -> InputResult:
        """Trusted source adapter for native Keep Your Head only; no browser success flags."""
        with self.store.transaction() as c:
            if self.activity_shadow or self._state(c, scene_id).activity_epoch is not None:
                raise WorkflowError(
                    "ACTIVITY_NATIVE_CURSOR: the private intake reads native commits in order."
                )
            return self._observe_committed_play(c, scene_id, action_id)

    def _observe_committed_play(self, c: Connection, scene_id: str, action_id: str) -> InputResult:
        scene, state, action, receipt, event, actor = self._prove_committed_play(
            c, scene_id, action_id
        )
        source_id = "play:" + action_id
        old = self._latest_source(c, source_id)
        if old:
            return InputResult(
                scene_id=scene_id,
                source_id=old.source_id,
                source_revision=old.source_revision,
                sequence=old.sequence,
                generation=old.generation,
            )
        # Only references enter the batch; private Handler answers/results do not.
        observation = Observation(
            sequence=state.sequence + 1,
            generation=state.generation + 1,
            source_id=source_id,
            source_revision=1,
            kind="completed_play",
            author_id=str(action["actor_id"]),
            actor=actor,
            audience_ids=tuple(sorted(str(x) for x in scene["participants"])),
            accepted_at=float(self.store.clock()),
            action_id=action_id,
            receipt_id=receipt["id"],
            event_id=event["id"],
        )
        result = self._append(c, scene_id, state, observation)
        self.store._audit(
            c,
            action["actor_id"],
            "director:play:" + action_id,
            "director.play_observed",
            result.model_dump(mode="json"),
            ruleset_version="p2-observation-synthetic-v1",
        )
        return result

    def _catch_up_plays(
        self, c: Connection, scene: dict[str, Any], state: SceneObservationState
    ) -> None:
        head = self._native_head(c)
        if head <= state.native_cursor:
            return
        actions, events = t.m2["m2_actions"], t.events
        rows = c.execute(
            sa.select(events.c.seq, actions.c.id)
            .join_from(
                events,
                actions,
                sa.and_(
                    events.c.campaign_id == actions.c.campaign_id,
                    events.c.id == sa.func.json_extract(actions.c.body_json, "$.response_event"),
                ),
            )
            .where(
                events.c.campaign_id == self.store.campaign_id,
                events.c.kind == "m2.choice_resolved",
                events.c.seq > state.native_cursor,
                events.c.seq <= head,
                actions.c.scene_id == scene["id"],
                actions.c.state == "complete",
            )
            .order_by(events.c.seq)
        ).all()
        cursor = head
        for seq, action in rows:
            try:
                self._observe_committed_play(c, scene["id"], action)
            except WorkflowError as error:
                code = str(error).split(":", 1)[0]
                if code == "PLAY_PENDING":
                    cursor = seq - 1
                    break
                if code not in {
                    "UNSUPPORTED_PLAY_SOURCE",
                    "SOURCE_SCOPE_CHANGED",
                    "UNPROVEN_PLAY",
                    "STALE_ACTOR",
                    "STALE_CHARACTER",
                }:
                    raise
        current = self._state(c, scene["id"])
        self._save(c, scene["id"], current.model_copy(update={"native_cursor": cursor}))

    def _pending(
        self, scene_id: str, frontier: int, *, include_handled: bool = False
    ) -> sa.Select[Any]:
        table = t.director["inputs"]
        newer = table.alias("newer")
        state = t.director["state"]
        floor = (
            sa.select(sa.func.json_extract(state.c.body_json, "$.capture_floor"))
            .where(
                state.c.campaign_id == table.c.campaign_id,
                state.c.scene_id == table.c.scene_id,
            )
            .scalar_subquery()
        )
        query = sa.select(table).where(
            table.c.campaign_id == self.store.campaign_id,
            table.c.scene_id == scene_id,
            table.c.sequence > frontier,
            table.c.sequence > sa.func.coalesce(floor, 0),
            ~sa.exists(
                sa.select(newer.c.source_id).where(
                    newer.c.campaign_id == table.c.campaign_id,
                    newer.c.source_id == table.c.source_id,
                    newer.c.source_revision > table.c.source_revision,
                )
            ),
        )
        if not include_handled:
            outcomes = t.director_context["shadow"]
            query = query.where(
                ~sa.exists(
                    sa.select(outcomes.c.id).where(
                        outcomes.c.campaign_id == table.c.campaign_id,
                        outcomes.c.scene_id == table.c.scene_id,
                        sa.func.json_extract(outcomes.c.body_json, "$.record_type").in_(
                            ("conversation_exchange", "gm_play_review")
                        ),
                        sa.func.json_extract(outcomes.c.body_json, "$.route") == "gm",
                        sa.func.json_extract(outcomes.c.body_json, "$.source_id")
                        == table.c.source_id,
                        sa.func.json_extract(outcomes.c.body_json, "$.source_revision")
                        == table.c.source_revision,
                    )
                )
            )
        return query

    def _failed_review(
        self, c: Connection, scene_id: str, state: SceneObservationState
    ) -> ReviewBatch | None:
        """Earliest failed Activity review still covering current synthetic input."""
        if (
            not self.synthetic
            or not self.activity_shadow
            or state.sequence <= state.reviewed_sequence
        ):
            return None
        pending = self._pending(scene_id, state.reviewed_sequence).subquery()
        first = sa.select(sa.func.min(pending.c.sequence)).scalar_subquery()
        records, runs = t.director_context["shadow"], t.director["runs"]
        frontier = sa.func.json_extract(records.c.body_json, "$.frontier")
        raw = c.scalar(
            sa.select(runs.c.body_json)
            .join_from(
                runs,
                records,
                sa.and_(
                    records.c.campaign_id == runs.c.campaign_id,
                    records.c.scene_id == runs.c.scene_id,
                    records.c.id == "activity-readiness:" + runs.c.run_id,
                ),
            )
            .where(
                runs.c.campaign_id == self.store.campaign_id,
                runs.c.scene_id == scene_id,
                runs.c.status == "failed",
                sa.func.json_extract(records.c.body_json, "$.model_outcome.status") == "failed",
                frontier >= first,
            )
            .order_by(frontier)
            .limit(1)
        )
        return ReviewBatch.model_validate_json(raw) if raw else None

    def _review_inputs(self, scene_id: str, state: SceneObservationState) -> sa.Select[Any]:
        pending = self._pending(scene_id, state.reviewed_sequence)
        if not self.activity_shadow:
            return pending
        # Preserve failed reviews for inspection without polling the same model work
        # again. The transcript, manual commands and ordinary lease recovery are separate.
        records = t.director_context["shadow"]
        held = (
            sa.select(sa.func.max(sa.func.json_extract(records.c.body_json, "$.frontier")))
            .where(
                records.c.campaign_id == self.store.campaign_id,
                records.c.scene_id == scene_id,
                records.c.id.startswith("activity-readiness:"),
                sa.func.json_extract(records.c.body_json, "$.model_outcome.status") == "failed",
            )
            .scalar_subquery()
        )
        return pending.where(t.director["inputs"].c.sequence > sa.func.coalesce(held, 0))

    def _stats(
        self, c: Connection, scene_id: str, state: SceneObservationState
    ) -> tuple[int, int, float | None]:
        # Newer inputs must not carry a synthetic cursor past unacknowledged work.
        if self._failed_review(c, scene_id, state) is not None:
            return 0, 0, None
        pending = self._review_inputs(scene_id, state).subquery()
        messages, triggers, oldest = c.execute(
            sa.select(
                sa.func.count().filter(pending.c.kind == "message"),
                sa.func.count().filter(pending.c.kind == "completed_play"),
                sa.func.min(pending.c.accepted_at).filter(pending.c.kind == "message"),
            )
        ).one()
        return messages, triggers, oldest

    def _guard(self, c: Connection, scene: dict[str, Any], state: SceneObservationState) -> str:
        members = list(
            c.execute(
                sa.select(t.members.c.user_id, t.members.c.active, t.members.c.role)
                .where(t.members.c.campaign_id == self.store.campaign_id)
                .order_by(t.members.c.user_id)
            ).tuples()
        )
        canonical = c.scalar(
            sa.select(t.m2["m2_state"].c.revision).where(
                t.m2["m2_state"].c.campaign_id == self.store.campaign_id
            )
        )
        safety = c.scalar(
            sa.select(sa.func.max(t.events.c.seq)).where(
                t.events.c.campaign_id == self.store.campaign_id,
                t.events.c.kind == "safety.changed",
            )
        )
        actions = t.m2["m2_actions"]
        action_versions = list(
            c.execute(
                sa.select(actions.c.id, actions.c.revision, actions.c.state)
                .where(
                    actions.c.campaign_id == self.store.campaign_id,
                    actions.c.scene_id == scene["id"],
                )
                .order_by(actions.c.id)
            ).tuples()
        )
        choices = t.m2["m2_choices"]
        choice_versions = list(
            c.execute(
                sa.select(choices.c.id, choices.c.revision, choices.c.state)
                .join(
                    actions,
                    sa.and_(
                        actions.c.campaign_id == choices.c.campaign_id,
                        actions.c.id == choices.c.action_id,
                    ),
                )
                .where(
                    actions.c.campaign_id == self.store.campaign_id,
                    actions.c.scene_id == scene["id"],
                )
                .order_by(choices.c.id)
            ).tuples()
        )
        work = t.m3["m3_required_work"]
        work_versions = list(
            c.execute(
                sa.select(work.c.id, work.c.revision, work.c.state)
                .where(work.c.campaign_id == self.store.campaign_id, work.c.scene_id == scene["id"])
                .order_by(work.c.id, work.c.revision)
            ).tuples()
        )
        lock = self.game.lock(c, scene["channel_id"])
        # Policy sets have no order. Their JSON array order can change with the
        # process hash seed; that must not make unchanged saved proposals stale.
        runtime_policy = self.store.policy.model_dump(mode="json")
        runtime_policy["status_user_ids"] = sorted(runtime_policy["status_user_ids"])
        approval = runtime_policy.get("m3_approval")
        if approval is not None:
            for name in ("subsystems", "activity_specialist_rules", "native_risk_plays"):
                if name in approval:
                    approval[name] = sorted(approval[name])
        from girlframe.services.activity_scene_opening import opening_head
        from girlframe.services.director_time import scene_time

        time = scene_time(c, self.store.campaign_id, scene["id"])
        opening = opening_head(c, self.store.campaign_id, scene["id"])
        return _digest(
            {
                "generation": state.generation,
                "scene_revision": scene["revision"],
                "binding": scene["binding_event"],
                "people": scene["participants"],
                "members": [tuple(row) for row in members],
                "canonical": canonical,
                "safety": safety,
                "runtime_policy": runtime_policy,
                "actions": [tuple(row) for row in action_versions],
                "choices": [tuple(row) for row in choice_versions],
                "required_work": [tuple(row) for row in work_versions],
                "lock": (lock["action_id"], lock["state"]) if lock else None,
                **({"scene_opening": opening.id} if opening else {}),
                **({"fictional_time": time.model_dump(mode="json")} if time else {}),
            }
        )

    def claim_review(self, scene_id: str) -> ReviewBatch | None:
        if not (self.synthetic or self.reviewed_activity_trial):
            return None
        with self.store.transaction() as c:
            scene = self._scene(c, scene_id)
            state = self._state(c, scene_id)
            if state.policy.mode == "off" or not self._consented(c, scene, state):
                return None
            self.game.unpaused(c)
            self.game.scene_unpaused(c, scene_id)
            if self.activity_shadow:
                self._catch_up_plays(c, scene, state)
                state = self._state(c, scene_id)
            now = float(self.store.clock())
            guard = self._guard(c, scene, state)
            runs = t.director["runs"]
            active = (
                c.execute(
                    sa.select(runs).where(
                        runs.c.campaign_id == self.store.campaign_id,
                        runs.c.scene_id == scene_id,
                        runs.c.status == "running",
                    )
                )
                .mappings()
                .first()
            )
            if active:
                batch = ReviewBatch.model_validate_json(active["body_json"])
                if active["lease_until"] > now and batch.guard_digest == guard:
                    return None
                c.execute(
                    runs.update()
                    .where(
                        runs.c.run_id == active["run_id"],
                        runs.c.campaign_id == self.store.campaign_id,
                    )
                    .values(status="stale")
                )
            messages, triggers, oldest = self._stats(c, scene_id, state)
            reason, _ = review_eligibility(
                state.policy,
                now=now,
                messages=messages,
                triggers=triggers,
                oldest_at=oldest,
                latest_at=state.last_input_at,
                last_review_at=state.last_review_at,
            )
            if reason is None:
                return None
            rows = (
                c.execute(
                    self._review_inputs(scene_id, state)
                    .order_by(t.director["inputs"].c.sequence)
                    .limit(20)
                )
                .mappings()
                .all()
            )
            inputs = tuple(Observation.model_validate_json(row["body_json"]) for row in rows)
            people = tuple(sorted(str(x) for x in scene["participants"]))
            if any(x.audience_ids != people for x in inputs):
                raise WorkflowError("SOURCE_SCOPE_CHANGED: retained input needs privacy review.")
            # A bounded tail is reference material, not another unreviewed episode.
            tail_rows = (
                c.execute(
                    self._pending(scene_id, 0)
                    .where(
                        t.director["inputs"].c.sequence <= state.reviewed_sequence,
                        t.director["inputs"].c.kind == "message",
                    )
                    .order_by(t.director["inputs"].c.sequence.desc())
                    .limit(3)
                )
                .mappings()
                .all()
            )
            tail = tuple(
                Observation.model_validate_json(row["body_json"]) for row in reversed(tail_rows)
            )
            if any(x.audience_ids != people for x in tail):
                tail = ()
            batch = ReviewBatch(
                campaign_id=self.store.campaign_id,
                scene_id=scene_id,
                run_id=str(uuid4()),
                lease_token=str(uuid4()),
                lease_until=now + 120,
                generation=state.generation,
                frontier=inputs[-1].sequence,
                scene_revision=scene["revision"],
                policy_revision=state.policy_revision,
                consent_generation=state.consent_generation,
                canonical_revision=load_state(c, self.store.campaign_id).revision,
                binding_event=scene["binding_event"],
                guard_digest=guard,
                reason=reason,
                inputs=inputs,
                recent_tail=tail,
            )
            c.execute(
                runs.insert().values(
                    campaign_id=self.store.campaign_id,
                    scene_id=scene_id,
                    run_id=batch.run_id,
                    lease_token=batch.lease_token,
                    lease_until=batch.lease_until,
                    status="running",
                    body_json=batch.model_dump_json(),
                )
            )
            return batch

    def acknowledge_review(
        self, run_id: str, lease_token: str, *, success: bool
    ) -> ReviewCompletion:
        self._scope()
        if type(success) is not bool:
            raise WorkflowError("INVALID_COMPLETION: supply an explicit synthetic review outcome.")
        with self.store.transaction() as c:
            return self.complete_in_transaction(c, run_id, lease_token, success=success)

    def complete_in_transaction(
        self, c: Connection, run_id: str, lease_token: str, *, success: bool
    ) -> ReviewCompletion:
        """Internal atomic seam for the shadow outcome consumer."""
        self._scope()
        table = t.director["runs"]
        row = (
            c.execute(
                sa.select(table).where(
                    table.c.campaign_id == self.store.campaign_id,
                    table.c.run_id == run_id,
                    table.c.lease_token == lease_token,
                )
            )
            .mappings()
            .first()
        )
        if row is None:
            raise WorkflowError("STALE_CLAIM: use the actual worker claim.")
        batch = ReviewBatch.model_validate_json(row["body_json"])
        scene = self._scene(c, batch.scene_id)
        state = self._state(c, batch.scene_id)
        if row["status"] in ("reviewed", "failed"):
            if success != (row["status"] == "reviewed"):
                raise WorkflowError("IDEMPOTENCY_CONFLICT: review completion changed.")
            return ReviewCompletion(run_id=run_id, status=row["status"], frontier=batch.frontier)
        self.game.unpaused(c)
        self.game.scene_unpaused(c, batch.scene_id)
        if (
            row["status"] != "running"
            or row["lease_until"] <= self.store.clock()
            or state.policy.mode != "shadow"
            or not self._consented(c, scene, state)
            or batch.guard_digest != self._guard(c, scene, state)
        ):
            raise WorkflowError("STALE_CLAIM: source, authority or worker claim changed.")
        if success:
            self._save(
                c,
                batch.scene_id,
                state.model_copy(
                    update={
                        "reviewed_sequence": batch.frontier,
                        "last_review_at": float(self.store.clock()),
                    }
                ),
            )
        result = ReviewCompletion(
            run_id=run_id, status="reviewed" if success else "failed", frontier=batch.frontier
        )
        c.execute(
            table.update()
            .where(
                table.c.campaign_id == self.store.campaign_id,
                table.c.run_id == run_id,
                table.c.lease_token == lease_token,
            )
            .values(status=result.status)
        )
        return result

    def status(self, viewer: GuildViewer, scene_id: str) -> ObservationStatus:
        with self.store.transaction() as c:
            scene = self._scene(c, scene_id, viewer)
            state = self._state(c, scene_id)
            messages, triggers, oldest = self._stats(c, scene_id, state)
            consented = self._consented(c, scene, state)
            mode = state.policy.mode if self.synthetic or self.reviewed_activity_trial else "off"
            if not consented and (self.activity_shadow or state.activity_epoch is not None):
                messages, triggers = 0, 0
            phase: Any = "off"
            next_at = None
            if mode != "off":
                if not consented:
                    phase = "awaiting_consent"
                elif c.execute(
                    sa.select(t.pauses).where(t.pauses.c.campaign_id == self.store.campaign_id)
                ).first():
                    phase = "paused"
                else:
                    reason, next_at = review_eligibility(
                        state.policy,
                        now=float(self.store.clock()),
                        messages=messages,
                        triggers=triggers,
                        oldest_at=oldest,
                        latest_at=state.last_input_at,
                        last_review_at=state.last_review_at,
                    )
                    phase = "ready" if reason else "waiting" if messages or triggers else "idle"
                    runs = t.director["runs"]
                    active = c.scalar(
                        sa.select(runs.c.body_json).where(
                            runs.c.campaign_id == self.store.campaign_id,
                            runs.c.scene_id == scene_id,
                            runs.c.status == "running",
                            runs.c.lease_until > self.store.clock(),
                        )
                    )
                    if active and ReviewBatch.model_validate_json(
                        active
                    ).guard_digest == self._guard(c, scene, state):
                        phase = "running"
            if (self.activity_shadow or state.activity_epoch is not None) and not (
                viewer.is_administrator and self.store.policy.allow_guild_administrators
            ):
                messages, triggers, next_at = 0, 0, None
                if phase in {"ready", "waiting", "running"}:
                    phase = "idle"
            return ObservationStatus(
                scene_id=scene_id,
                scene_revision=scene["revision"],
                policy_revision=state.policy_revision,
                mode=mode,
                consented=consented,
                phase=phase,
                pending_messages=messages,
                pending_triggers=triggers,
                generation=state.generation,
                reviewed_sequence=state.reviewed_sequence,
                next_review_at=next_at,
            )
