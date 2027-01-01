"""Trusted v1 campaign roles for the ordinary Activity launcher.

GIRLFRAME_ACTIVITY_AI_ROLES_<uppercase UUID hex> is a server-only JSON object:
version 1, campaign UUID, roles ["pilot"] and/or ["bonds"], project, model,
revision (saved models), policy_revision. Migration is explicit and read-only.
Only a Bonds grant can use the legacy key, with a matching OPENAI_PROJECT_ID.
No campaign nomination, saved model, global default or CLI option grants a role.
"""

import json
from dataclasses import dataclass, field
from os import environ
from pathlib import Path
from typing import Literal
from uuid import UUID

import sqlalchemy as sa
from activity_ai_trial import MODEL_SELECTION, ActivityAIHost, ActivityAITrial, ReviewedResponses
from pydantic import Field

from girlframe.ai import model_transport
from girlframe.ai.contracts import Contract
from girlframe.ai.model_transport import ModelLimits, ModelUnavailable
from girlframe.database import tables
from girlframe.services.onboarding import WorkflowError

ROLES = "GIRLFRAME_ACTIVITY_AI_ROLES_"


class Grant(Contract):
    version: int = Field(ge=1, le=1)
    campaign: UUID
    roles: tuple[Literal["pilot", "bonds"], ...] = Field(min_length=1, max_length=2)
    project: str = Field(pattern=r"^proj_[A-Za-z0-9_-]{1,128}$")
    model: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
    revision: int = Field(gt=0)
    policy_revision: int = Field(gt=0)


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Ambiguous campaign configuration.")
    return result


def resolve_exchange(approval, provider):
    # Deployment supplies the qualified exchange. No direct HTTP fallback.
    if not Path(__file__).with_name("activity_pilot_exchange.py").is_file():
        return None
    try:
        from activity_pilot_exchange import resolve_exchange as resolve
    except ImportError:
        return None
    return resolve(approval, provider)


def managed_host(path, slots, env=environ):
    """Intersect native nominations with explicit role and route authority."""
    campaigns = {}
    for campaign, options in ActivityAIHost.configuration(path, env).items():
        suffix = UUID(campaign).hex.upper()
        try:
            raw = env.get(ROLES + suffix, "")
            json.loads(raw, object_pairs_hook=unique)
            grant = Grant.model_validate_json(raw)
        except (ValueError, TypeError):
            continue
        if str(grant.campaign) != campaign or len(set(grant.roles)) != len(grant.roles):
            continue
        key = None
        if "bonds" in grant.roles and env.get("OPENAI_PROJECT_ID") == grant.project:
            candidate = env.get("OPENAI_API_KEY", "")
            if (
                candidate
                and candidate.isascii()
                and candidate.isprintable()
                and " " not in candidate
            ):
                key = candidate
        exchange = None
        if "pilot" in grant.roles and campaign in slots:
            approval, provider = slots[campaign]
            if (
                approval.project == grant.project
                and approval.model == grant.model
                and approval.revision == grant.revision
                and approval.policy_revision == grant.policy_revision
            ):
                try:
                    exchange = resolve_exchange(approval, provider)
                except Exception:
                    # An unavailable route cannot confer authority or stop a peer.
                    exchange = None
        if callable(exchange) or key:
            campaigns[campaign] = ManagedTrial(
                **options,
                key=key,
                grant=grant,
                pilot_exchange=exchange if callable(exchange) else None,
            )
    return ActivityAIHost(campaigns)


class Unavailable:
    """The reviewed scene requires a Handler adapter, even with the Handler off."""

    def generate(self, *_args, **_kwargs):
        raise ModelUnavailable("No general generation role is authorized.")


@dataclass(frozen=True)
class ManagedTrial(ActivityAITrial):
    grant: Grant = field(kw_only=True)
    _observer: object = field(default=None, init=False, repr=False, compare=False)

    @property
    def bonds_enabled(self):
        return "bonds" in self.grant.roles and bool(self.key)

    def _select_models(self, selection):
        # Keep native settings readable. Never construct a generic generation client.
        with self._lock:
            self._models.update(selection["models"])
            self._active_limits.update(selection["limits"])
        return {"handler": Unavailable(), "pilot": None, "director": None}

    def status(self):
        with self._lock:
            return {
                "usage": {
                    "attempts": self.budget.used(self.campaign),
                    "attempt_limit": self._active_limits["attempts"],
                },
                "roles": dict.fromkeys(self._models),
            }

    def check(self, role, key):
        raise ModelUnavailable("General model checks are unavailable.")

    def _reserve(self, model, output_tokens, role, task):
        raise ModelUnavailable("No general generation role is authorized.")

    def adapter(self, game, **kwargs):
        adapter = super().adapter(game, **kwargs)
        object.__setattr__(self, "_observer", adapter.session.observer)
        return adapter

    def authorize(self, c, role):
        grant, observer = self.grant, self._observer
        if (
            observer is None
            or role not in grant.roles
            or (role == "pilot" and not callable(self.pilot_exchange))
            or (role == "bonds" and not self.bonds_enabled)
        ):
            raise WorkflowError("No current role authority.")
        policy = observer._activity_policy(c)
        selection = self.model_selection(c)
        facilitator = observer.facilitator(c)
        members = tables.members
        if (
            policy["enabled"] is not True
            or type(policy["revision"]) is not int
            or policy["revision"] != grant.policy_revision
            or type(selection["revision"]) is not int
            or selection["revision"] != grant.revision
            or selection["models"]["pilot"] != grant.model
            or selection["limits"] != self._active_limits
            or not observer.store._binding_matches(c)
            or facilitator is None
            or not c.scalar(
                sa.select(members.c.active).where(
                    members.c.campaign_id == self.campaign, members.c.user_id == str(facilitator)
                )
            )
        ):
            raise WorkflowError("Role approval is stale.")
        events = tables.events
        for kind in (MODEL_SELECTION, observer._activity_event()):
            owner = c.scalar(
                sa.select(events.c.actor_id)
                .where(events.c.campaign_id == self.campaign, events.c.kind == kind)
                .order_by(events.c.seq.desc())
                .limit(1)
            )
            if owner != str(facilitator):
                raise WorkflowError("Role approval needs the current facilitator.")

        return selection

    def reserve_pilot(self, model, output_tokens):
        if self._observer is None:
            raise ModelUnavailable("Unbound Pilot campaign.")
        with self._observer.store.engine.connect() as c:
            self.authorize(c, "pilot")
        super().reserve_pilot(model, output_tokens)

    def generate_pilot_bond(self, store, instructions, packet, result_type):
        if self._observer is None or store is not self._observer.store:
            raise ModelUnavailable("Wrong Bonds campaign.")

        def current():
            try:
                with store.engine.connect() as c:
                    self.authorize(c, "bonds")
            except WorkflowError:
                raise ModelUnavailable("Bonds authorization changed.") from None

        def reserve(model, output_tokens, role, task):
            current()
            return self._reserve_checked(model, output_tokens, role="pilot", task=task)

        def post(request, timeout):
            current()
            request.add_header("OpenAI-Project", self.grant.project)
            return model_transport._https_post(request, timeout)

        current()
        client = ReviewedResponses(
            model=self.grant.model,
            api_key=self.key,
            limits=ModelLimits(**self._active_limits),
            reserve=reserve,
            post=post,
        )
        return client.generate(instructions, packet, result_type, usage_role="pilot")
