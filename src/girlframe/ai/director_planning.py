"""A private Director proposal over existing character plans and sourced Fronts."""

from typing import Literal, Protocol

from pydantic import Field, model_validator

from girlframe.ai.contracts import Contract
from girlframe.ai.director import KnowledgeReference, SceneTime
from girlframe.ai.director_dossiers import DossierProfile, DossierState
from girlframe.ai.director_fronts import Front
from girlframe.ai.mission_direction import ArcRevision, EditorialMemory, HookContext, Rhythm
from girlframe.engine.m3_actor_state import ActorRef
from girlframe.scenes.opening import SceneOpening

PlanningKind = Literal["outcome", "closeout"]


class PlanningSource(Contract):
    kind: PlanningKind
    scene: str
    source: str
    label: str


class PlanningActor(Contract):
    actor: ActorRef
    label: str
    profile: DossierProfile | None
    state: DossierState | None
    known_refs: tuple[str, ...]


class PlanningFront(Contract):
    front: Front
    evidence: tuple[str, ...]
    actors: tuple[ActorRef, ...]


class DirectorPlanningPacket(Contract):
    scene: str
    opening: SceneOpening | None = None
    fictional_time: SceneTime | None = None
    source: PlanningSource
    trigger_refs: tuple[str, ...]
    references: tuple[KnowledgeReference, ...]
    actors: tuple[PlanningActor, ...]
    fronts: tuple[PlanningFront, ...]
    revision: str
    character_hooks: tuple[HookContext, ...] = Field(default=(), exclude_if=lambda x: not x)
    editorial_memory: EditorialMemory | None = Field(default=None, exclude_if=lambda x: x is None)
    rhythm: Rhythm | None = Field(default=None, exclude_if=lambda x: x is None)


class PlannedMove(Contract):
    front: str = Field(min_length=1, max_length=100)
    actor: ActorRef
    text: str = Field(min_length=1, max_length=400)
    evidence: tuple[str, ...] = Field(min_length=1, max_length=6)
    why: str = Field(min_length=1, max_length=600)

    @model_validator(mode="after")
    def usable(self) -> "PlannedMove":
        if (
            not self.text.strip()
            or not self.why.strip()
            or len(set(self.evidence)) != len(self.evidence)
        ):
            raise ValueError(
                "Use a concise move, private rationale and distinct source references."
            )
        return self


class DirectorPlanningDecision(Contract):
    moves: tuple[PlannedMove, ...] = Field(default=(), max_length=3)
    reasoning: str = Field(min_length=1, max_length=1600)
    arc_revision: ArcRevision | None = Field(default=None, exclude_if=lambda x: x is None)

    @model_validator(mode="after")
    def unique_proposals(self) -> "DirectorPlanningDecision":
        if (
            not self.reasoning.strip()
            or len({move.front for move in self.moves}) != len(self.moves)
            or len({move.actor for move in self.moves}) != len(self.moves)
        ):
            raise ValueError("Give each affected Front and character at most one move.")
        return self


class DirectorPlanningProvider(Protocol):
    def propose(self, packet: DirectorPlanningPacket) -> DirectorPlanningDecision: ...


class TransitionReview(Contract):
    """GM assessment of meaning. Only references, never a fabricated result or dispatch."""

    change: Literal["same", "objective", "price", "declined"] = "same"
    gains: tuple[str, ...] = Field(default=(), max_length=6)
    costs: tuple[str, ...] = Field(default=(), max_length=6)
    condition: str | None = None

    def compare(
        self,
        packet: DirectorPlanningPacket,
        decision: DirectorPlanningDecision,
        *,
        objective: str,
        completion: str,
    ) -> Literal["continue", "defer", "handler_review"]:
        """A fresh trigger is necessary but never sufficient to authorize a mission."""
        arc = decision.arc_revision
        if self.change == "declined" or not arc or not arc.next_job:
            return "defer"
        job = arc.next_job
        facts = {
            ref.id
            for ref in packet.references
            if ref.id in packet.trigger_refs
            and ref.id in arc.evidence
            and ref.classification in ("approved_outcome", "established_world")
            and ref.topic not in ("objective", "scope", "completion")
        }
        cited = (*self.gains, *self.costs)
        if not set(cited) <= facts or (self.condition and self.condition not in facts):
            raise ValueError("Use current confirmed trigger evidence cited by the arc.")
        if any(len(set(group)) != len(group) for group in (self.gains, self.costs)):
            raise ValueError("Cite each source once per category.")
        if not objective.strip() or not completion.strip():
            return "defer"

        def normalized(value: str) -> list[str]:
            return value.casefold().strip(" .!?\n").split()

        if self.change == "same" or (
            self.change == "objective"
            and (
                normalized(job.objective) == normalized(objective)
                or normalized(job.completion) == normalized(completion)
            )
        ):
            return "continue"
        if (
            not cited
            or not self.condition
            or not job.only_if.strip()
            or (self.change == "price" and not self.costs)
            or (packet.rhythm and packet.rhythm.off_duty)
            or (packet.opening and packet.opening.off_duty)
        ):
            return "defer"
        return "handler_review"
