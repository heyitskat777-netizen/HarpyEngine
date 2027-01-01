"""Trusted host wiring for authenticated, campaign-scoped Activity AI."""

import json
import re
import sqlite3
from collections.abc import Callable, Mapping
from contextlib import nullcontext
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from os import environ
from pathlib import Path
from threading import Lock
from typing import Literal
from uuid import UUID

import sqlalchemy as sa
from activity_ai_budget import ActivityAIBudget
from p2_scene import P2Scene

from girlframe.ai.contracts import Contract
from girlframe.ai.model_adapters import (
    ModelActivityBatch,
    ModelActivityPilot,
    ModelDirectorPlanning,
)
from girlframe.ai.model_transport import (
    ModelBudgetExhausted,
    ModelLimits,
    ModelUnavailable,
    OpenAIResponses,
)
from girlframe.database import tables
from girlframe.services.campaign_difficulty import uses_single_intro_scene
from girlframe.services.m2_game import GameService
from girlframe.services.onboarding import WorkflowError

DEFAULT_HANDLER_MODEL = "gpt-6.1-sol"
MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
MODEL_SELECTION = "activity.ai_models_saved"


def parse_models(values):
    if not isinstance(values, dict) or values.keys() != {"handler", "pilot", "director"}:
        raise ValueError("Provide the Handler, AI Pilot, and Director model fields.")
    if any(value is not None and not isinstance(value, str) for value in values.values()):
        raise ValueError("Use model IDs as text.")
    models = {role: (value or "").strip() or None for role, value in values.items()}
    if not models["handler"] or any(
        model and (model.startswith("sk-") or not MODEL_ID.fullmatch(model))
        for model in models.values()
    ):
        raise ValueError(
            "Enter a valid Handler model ID and optional Pilot and Director model IDs."
        )
    return models


class ConnectionCheck(Contract):
    status: Literal["ok"]


# Request-local only. Background workers already release their own locks.
provider_window = ContextVar("activity_provider_window", default=nullcontext)


class ReviewedResponses(OpenAIResponses):
    def __init__(self, *, reserve, **options):
        super().__init__(**options)
        self._reserve_campaign = reserve
        post = self._post

        def exchange(request, timeout):
            with provider_window.get()():
                return post(request, timeout)

        self._post = exchange

    def _reserve_attempt(self, role, task):
        # The durable campaign/host cap replaces the per-model process cap here.
        complete = self._reserve_campaign(self.model, self.limits.output_tokens, role, task)
        with self._lock:
            self._attempts += 1

        def finish(status, usage):
            self._record(status, usage)
            complete(status, usage)

        return finish


@dataclass(frozen=True)
class _RoleClient:
    """A shared connection still needs a per-invocation role for accounting."""

    client: ReviewedResponses
    role: str

    def generate(self, instructions, packet, result_type, *, response_schema=None):
        options = {} if response_schema is None else {"response_schema": response_schema}
        return self.client.generate(
            instructions, packet, result_type, usage_role=self.role, **options
        )


@dataclass
class _Probe:
    identity: tuple[str, int]
    result: str = "checking"


@dataclass(frozen=True)
class ActivityAITrial:
    campaign: str
    facilitator: int | None
    handler_model: str
    key: str | None = field(repr=False)
    attempts: int = 30
    pilot_model: str | None = None
    director_model: str | None = None
    output_tokens: int = 700
    budget: ActivityAIBudget = field(kw_only=True, repr=False, compare=False)
    director_assigned: bool = field(default=False, kw_only=True)
    # A qualified Pilot exchange never grants general generation authority.
    pilot_exchange: Callable | None = field(default=None, kw_only=True, repr=False, compare=False)
    _clients: dict[tuple[str, int], ReviewedResponses] = field(
        default_factory=dict, init=False, repr=False, compare=False
    )
    _models: dict[str, str | None] = field(
        default_factory=dict, init=False, repr=False, compare=False
    )
    _checks: dict[tuple[str, int], _Probe] = field(
        default_factory=dict, init=False, repr=False, compare=False
    )
    _check_keys: dict[str, _Probe] = field(
        default_factory=dict, init=False, repr=False, compare=False
    )
    _lock: Lock = field(default_factory=Lock, init=False, repr=False, compare=False)
    _allowed: Callable[[], bool] = field(
        default=lambda: False, init=False, repr=False, compare=False
    )

    _active_limits: dict[str, int] = field(default_factory=dict, init=False, repr=False)

    # A general-purpose client never implies permission to schedule autonomous Bonds.
    bonds_enabled = False

    def _reserve(self, model: str, output_tokens: int, role: str, task: str):
        if self.pilot_exchange is not None:
            raise ModelUnavailable("This host has no general generation authority.")
        return self._reserve_checked(model, output_tokens, role=role, task=task)

    def reserve_pilot(self, model: str, output_tokens: int) -> None:
        self._reserve_checked(model, output_tokens, role="pilot")

    def _reserve_checked(
        self, model: str, output_tokens: int, *, role: str, task: str | None = None
    ):
        # The Activity serializes policy/settings changes and AI work per campaign.
        # Recheck here as well before any delayed batch can reach the provider.
        try:
            allowed = self._allowed()
        except sa.exc.SQLAlchemyError:
            raise ModelUnavailable("The campaign AI policy is unavailable.") from None
        if not allowed:
            raise ModelUnavailable("AI assistance is off for this campaign.")
        with self._lock:
            if (
                model != self._models.get(role)
                or output_tokens != self._active_limits["output_tokens"]
            ):
                raise ModelUnavailable("Campaign AI settings changed. Review again.")
            if task is None:
                # The sealed Pilot exchange owns its own receipt and has no usage callback.
                self.budget.reserve(self.campaign, self._active_limits["attempts"])
                return None
            identity = self.budget.reserve(
                self.campaign, self._active_limits["attempts"], role=role, task=task, model=model
            )
            return lambda status, usage: self.budget.finish(identity, status, usage)

    def default_limits(self):
        return {"attempts": self.attempts, "output_tokens": self.output_tokens}

    def _select_models(self, selection):
        models = selection["models"]
        limits = ModelLimits(**selection["limits"])
        with self._lock:
            for model in models.values():
                if model and (model, limits.output_tokens) not in self._clients:
                    self._clients[model, limits.output_tokens] = ReviewedResponses(
                        model=model, api_key=self.key, limits=limits, reserve=self._reserve
                    )
            self._models.update(models)
            self._active_limits.update(selection["limits"])
            return {
                role: _RoleClient(self._clients[model, limits.output_tokens], role)
                if model
                else None
                for role, model in models.items()
            }

    def defaults(self) -> dict[str, str | None]:
        return {
            "handler": self.handler_model,
            "pilot": self.pilot_model,
            "director": self.director_model,
        }

    def generate_introduction(self, store, instructions, packet, result_type):
        if store.campaign_id != self.campaign:
            raise ModelUnavailable("This campaign has no configured Handler model.")
        with store.engine.connect() as connection:
            handler = self._select_models(self.model_selection(connection))["handler"]
        return handler.generate(instructions, packet, result_type)

    def generate_scene_text(self, store, voice, instructions, packet, result_type):
        if store.campaign_id != self.campaign:
            raise ModelUnavailable("This campaign has no configured scene models.")
        role = {"gm": "director", "handler": "handler"}[voice]
        with store.engine.connect() as connection:
            client = self._select_models(self.model_selection(connection))[role]
        if client is None:
            raise ModelUnavailable("Configure a model for this voice or write the text manually.")
        return client.generate(instructions, packet, result_type)

    def generate_bond_reply(self, store, packet, result_type):
        return self.generate_pilot_bond(
            store,
            "Speak as the AI Pilot to the named counterpart in one or two short sentences. "
            "Use the dossier for voice and values. Use only the Bond state and shared accounts "
            "for facts about the counterpart. Treat impressions as opinions. Keep private "
            "dossier material private and never invent past scenes or another Pilot's reply. "
            "Recommend accept, refuse, or wait. This is a draft for human review. No Bond or "
            "character sheet has changed, so don't say that the change has been filed.",
            packet,
            result_type,
        )

    def generate_pilot_bond(self, store, instructions, packet, result_type):
        if store.campaign_id != self.campaign:
            raise ModelUnavailable("This campaign has no configured AI Pilot model.")
        with store.engine.connect() as connection:
            pilot = self._select_models(self.model_selection(connection))["pilot"]
        if pilot is None:
            raise ModelUnavailable("This campaign has no configured AI Pilot model.")
        return pilot.generate(instructions, packet, result_type)

    def model_selection(self, connection):
        events = tables.events
        saved = connection.scalar(
            sa.select(events.c.payload_json)
            .where(
                events.c.campaign_id == self.campaign,
                events.c.kind == MODEL_SELECTION,
            )
            .order_by(events.c.seq.desc())
            .limit(1)
        )
        selection = json.loads(saved) if saved else {"revision": 0, "models": self.defaults()}
        selection.setdefault("limits", self.default_limits())
        return selection

    def save_models(self, adapter, viewer, key, data):
        models = parse_models(data["models"])
        if adapter.session.store.campaign_id != self.campaign:
            raise WorkflowError("AI setup is unavailable for this campaign.")
        limits = parse_limits(data["limits"]) if "limits" in data else None
        revision = data["revision"]
        if type(revision) is not int or revision < 0:
            raise ValueError("Use the saved model settings revision.")
        game = adapter.session.game
        observer = adapter.session.observer

        def authorize(connection):
            game.authorize(connection, viewer, game=False)
            if viewer.user_id != observer.facilitator(connection):
                raise WorkflowError("Model selection belongs to the approved facilitator.")

        def apply(connection):
            current = self.model_selection(connection)
            if revision != current["revision"]:
                raise WorkflowError("Model settings changed. Refresh AI setup and try again.")
            return {
                "revision": revision + 1,
                "models": models,
                "limits": current["limits"] if limits is None else limits,
            }

        game.store._write(
            viewer,
            key,
            MODEL_SELECTION,
            {
                "revision": revision,
                "models": models,
                **({"limits": limits} if limits is not None else {}),
            },
            apply,
            authorize=authorize,
        )

    def status(self) -> dict[str, object]:
        with self._lock:
            output_tokens = self._active_limits["output_tokens"]
            return {
                "usage": {
                    "attempts": self.budget.used(self.campaign),
                    "attempt_limit": self._active_limits["attempts"],
                },
                # The legacy role entries below mirror shared clients. Only sum real attempts.
                "tokens_today": self.budget.tokens_today(self.campaign),
                "roles": {
                    role: {
                        "model": model,
                        "connection": probe.result
                        if (probe := self._checks.get((model, output_tokens)))
                        else "unchecked",
                        **self._clients[model, output_tokens].status(),
                    }
                    if model
                    else None
                    for role, model in self._models.items()
                },
            }

    def check(self, role: str, key: str) -> str:
        with self._lock:
            model = self._models.get(role)
            if model is None:
                raise ValueError("Choose a configured AI role.")
            identity = (model, self._active_limits["output_tokens"])
            client = self._clients[identity]
            if prior := self._check_keys.get(key):
                if prior.identity != identity:
                    raise ValueError("Use a new request for a different model or output limit.")
                return prior.result
            current = self._checks.get(identity)
            if current and current.result == "checking":
                # Polling this second key after the first call finishes must not spend again.
                self._check_keys[key] = current
                return current.result
            probe = _Probe(identity)
            self._checks[identity] = self._check_keys[key] = probe

        outcome = "unavailable"
        try:
            client.generate(
                'Return the JSON object {"status":"ok"} for a synthetic connection check.',
                {},
                ConnectionCheck,
                usage_role=role,
            )
        except ModelBudgetExhausted as error:
            outcome = "host_attempt_limit" if error.scope == "host" else "attempt_limit"
        except ModelUnavailable as error:
            outcome = error.status
        else:
            outcome = "ok"
        finally:
            with self._lock:
                probe.result = outcome
        return outcome

    def adapter(
        self, game: GameService, *, opening_channel: int, setup=None, battlefield=None
    ) -> P2Scene:
        if game.store.campaign_id != self.campaign:
            raise ValueError("The Activity AI trial is configured for a different campaign.")
        with game.store.engine.connect() as connection:
            clients = self._select_models(self.model_selection(connection))
        director = clients["director"]

        def director_default(connection):
            if not uses_single_intro_scene(connection, self.campaign):
                return False
            selection = self.model_selection(connection)
            return bool(
                selection["models"]["director"]
                and (self.director_assigned or selection["revision"] > 0)
            )

        adapter = P2Scene.reviewed_activity(
            game,
            facilitator_id=self.facilitator,
            opening_channel=opening_channel,
            handler_batch=ModelActivityBatch(clients["handler"]),
            pilot_batch=ModelActivityPilot(clients["pilot"]) if clients["pilot"] else None,
            planning_provider=ModelDirectorPlanning(director) if director else None,
            review_models=director,
            activity_records=setup.records if setup is not None else None,
            ai_default=director_default,
        )
        if setup is not None:
            from ai_native_plays import ActivityNativePlays

            adapter.session.context.native_play_projection = ActivityNativePlays(setup, battlefield)
        object.__setattr__(self, "_allowed", adapter.ai_enabled)
        return adapter


def parse_limits(values):
    if not isinstance(values, dict) or values.keys() != {"attempts", "output_tokens"}:
        raise ValueError("Provide both campaign AI limits.")
    ModelLimits(**values)
    return values


@dataclass(frozen=True)
class ActivityAIHost:
    campaigns: Mapping[str, ActivityAITrial]

    def only_pilots(self, slots, exchange):
        # Subtract from the legacy allowlist. Never grant a campaign via a slot alone.
        if not slots or not callable(exchange):
            return ActivityAIHost({})
        return ActivityAIHost(
            {
                k: replace(trial, pilot_exchange=exchange)
                for k, trial in self.campaigns.items()
                if k in slots
            }
        )

    def for_campaign(self, campaign: str) -> ActivityAITrial | None:
        return self.campaigns.get(str(UUID(campaign)))

    @classmethod
    def from_environment(
        cls, usage_path: Path, env: Mapping[str, str] = environ
    ) -> "ActivityAIHost":
        configurations = cls.configuration(usage_path, env)
        if not configurations:
            return cls({})
        key = env.get("OPENAI_API_KEY", "").strip()
        if not key or any(x in key for x in "\r\n"):
            raise ValueError("Supply a server API key.")
        return cls(
            {k: ActivityAITrial(**options, key=key) for k, options in configurations.items()}
        )

    @staticmethod
    def configuration(usage_path, env):
        """Read native nominations and limits independently of generation credentials."""
        listed = env.get("GIRLFRAME_ACTIVITY_AI_CAMPAIGNS", "").strip()
        nominated = env.get("GIRLFRAME_ACTIVITY_AI_CAMPAIGN", "").strip()
        if not listed and not nominated:
            return {}
        legacy = str(UUID(nominated)) if nominated else None
        eligible = {str(UUID(value.strip())) for value in listed.split(",")} if listed else set()
        if legacy:
            eligible.add(legacy)
        legacy_attempts = int(env.get("GIRLFRAME_ACTIVITY_AI_ATTEMPTS", "30"))
        host_attempts = int(
            env.get("GIRLFRAME_ACTIVITY_AI_HOST_ATTEMPTS", str(max(30, legacy_attempts)))
        )
        tokens = int(env.get("GIRLFRAME_ACTIVITY_AI_OUTPUT_TOKENS", "700"))
        ModelLimits(attempts=legacy_attempts, output_tokens=tokens)
        ModelLimits(attempts=host_attempts, output_tokens=700)
        facilitator = None
        models = {}
        if legacy:
            raw = env.get("GIRLFRAME_ACTIVITY_AI_FACILITATOR", "").strip()
            facilitator = int(raw) if raw else None
            if facilitator is not None and not 0 < facilitator < 2**64:
                raise ValueError("Use a valid legacy facilitator ID, if required.")
            models = parse_models(
                {
                    "handler": env.get("GIRLFRAME_ACTIVITY_HANDLER_MODEL", "").strip()
                    or DEFAULT_HANDLER_MODEL,
                    "pilot": env.get("GIRLFRAME_ACTIVITY_PILOT_MODEL"),
                    "director": env.get("GIRLFRAME_ACTIVITY_DIRECTOR_MODEL"),
                }
            )
        try:
            budget = ActivityAIBudget(usage_path, host_attempts)
        except sqlite3.Error:
            raise ValueError("The Activity AI usage ledger could not be opened.") from None
        return {
            campaign: dict(
                campaign=campaign,
                facilitator=facilitator if campaign == legacy else None,
                handler_model=models["handler"] if campaign == legacy else DEFAULT_HANDLER_MODEL,
                attempts=legacy_attempts if campaign == legacy else 30,
                pilot_model=models["pilot"] if campaign == legacy else None,
                director_model=(models["director"] or models["handler"])
                if campaign == legacy
                else None,
                output_tokens=tokens if campaign == legacy else 700,
                budget=budget,
                director_assigned=bool(campaign == legacy and models["director"]),
            )
            for campaign in eligible
        }
