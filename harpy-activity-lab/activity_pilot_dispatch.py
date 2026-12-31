"""Managed Pilot launch. Only private, explicitly matched project slots can dispatch.

For each campaign, provide two JSON objects in GIRLFRAME_ACTIVITY_PILOT_APPROVAL_<UUIDHEX>
and GIRLFRAME_ACTIVITY_PILOT_PROVIDER_<UUIDHEX> (uppercase suffix). The first pins both
saved revisions and the Pilot role. The second carries a non-secret opaque
slot selector. Only a separately trusted local owner can resolve it. No fallback.
"""

import json
import logging
from typing import Literal
from urllib.request import Request
from uuid import UUID

import sqlalchemy as sa
from activity_ai_roles import unique
from activity_pilot_worker import PilotBinding, start_pilot_worker
from pydantic import Field

from girlframe.ai import model_transport
from girlframe.ai.contracts import Contract
from girlframe.ai.model_transport import ModelLimits
from girlframe.database import tables
from girlframe.services.confirmed_ai_pilots import native_ai_portrayals
from girlframe.services.onboarding import WorkflowError

LOG = logging.getLogger(__name__)
APPROVAL = "GIRLFRAME_ACTIVITY_PILOT_APPROVAL_"
PROVIDER = "GIRLFRAME_ACTIVITY_PILOT_PROVIDER_"


class Approval(Contract):
    campaign: UUID
    project: str = Field(pattern=r"^proj_[A-Za-z0-9_-]{1,128}$")
    enabled: bool
    role: Literal["pilot"]
    model: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
    revision: int = Field(gt=0)
    policy_revision: int = Field(gt=0)


class Provider(Contract):
    campaign: UUID
    slot: str = Field(pattern=r"^slot_[a-f0-9]{32}$")


def take_providers(env):
    """Consume opaque selectors only. Reject old or mixed slot formats."""
    slots = {}
    for name in tuple(env):
        if name.startswith(PROVIDER):
            slots[name.removeprefix(PROVIDER)] = env.pop(name)
    approved = {}
    for suffix, raw in slots.items():
        try:
            approval = env.get(APPROVAL + suffix, "")
            for value in (approval, raw):
                json.loads(value, object_pairs_hook=unique)
            grant = Approval.model_validate_json(approval)
            provider = Provider.model_validate_json(raw)
            if (
                grant.enabled
                and grant.campaign.hex.upper() == suffix
                and grant.campaign == provider.campaign
            ):
                approved[str(grant.campaign)] = (grant, provider)
        except ValueError:
            LOG.warning("An Activity Pilot slot was unavailable.")
    return approved


def start_managed_pilots(slots, host, bindings, managed_runtime, activity_work, workers):
    # Give each approved campaign its own existing worker. No host-wide lock or
    # scheduler is held during inference. Include dormant runtimes on restart.
    mounted = {}
    for binding in bindings():
        try:
            campaign = str(UUID(binding.id))
            trial = host.for_campaign(campaign)
            if trial is None or campaign not in slots or not callable(trial.pilot_exchange):
                continue
            runtime = managed_runtime(binding)
            resolver = ManagedPilot(runtime, trial, *slots[campaign], binding, bindings)
            if resolver.ready():
                worker = start_pilot_worker(
                    lambda r=runtime: (r,), resolver, activity_work, ordinary_rooms=True
                )
                resolver.stop = worker[0]
                workers.append(worker)
                mounted[campaign] = resolver
        except Exception:
            LOG.warning("Could not mount an approved Activity Pilot campaign.")

    def resolve(runtime):
        # Reuse only a mounted worker. The resolver also checks runtime identity
        # and current approval before admitting a new ordinary room post.
        resolver = mounted.get(runtime.setup.store.campaign_id)
        return resolver(runtime) if resolver is not None else ()

    return resolve


class ManagedPilot:
    def __init__(self, runtime, trial, grant, provider, binding, bindings):
        self.stop = None
        self.runtime, self.trial, self.grant = runtime, trial, grant
        self.binding, self.bindings = binding, bindings
        self.director = runtime.reviewed_director
        self.store = runtime.setup.store
        with self.store.engine.connect() as c:
            limits = trial.model_selection(c)["limits"]
        self.limits = ModelLimits(**limits)

        self.slot = provider.slot

    def authorize(self, c):
        runtime, grant, trial = self.runtime, self.grant, self.trial
        if (
            (self.stop is not None and self.stop.is_set())
            or not runtime.managed
            or runtime.retired
            or runtime.resetting
            or runtime.ai_trial is not trial
            or runtime.reviewed_director is not self.director
            or self.director is None
            or self.director.session.store is not self.store
            or trial.campaign != self.store.campaign_id
            or trial.campaign != str(grant.campaign)
            or self.binding not in self.bindings()
            or trial.pilot_exchange.identity.slot != self.slot
        ):
            raise WorkflowError("Pilot campaign binding changed.")
        selection = trial.authorize(c, "pilot")
        if ModelLimits(**selection["limits"]) != self.limits:
            raise WorkflowError("Pilot limits changed.")

    def ready(self):
        try:
            with self.store.engine.connect() as c:
                self.authorize(c)
        except WorkflowError:
            return False
        return True

    def reserve(self, ticket, model, output_tokens):
        with self.runtime.work_lock:
            with self.store.engine.connect() as c:
                self.authorize(c)
            ticket.check(self, model, output_tokens)
            self.trial.reserve_pilot(model, output_tokens)
            ticket.mark_reserved(self)

    def post(self, ticket, request, timeout):
        # Recheck after any wait for the shared durable budget.
        with self.store.engine.connect() as c:
            self.authorize(c)
        request.add_header("OpenAI-Project", self.grant.project)
        from activity_pilot_contract import packet, require, validate
        from activity_pilot_exchange import body_for, encoded

        menu = ticket.menu
        if self.trial.pilot_exchange is not ticket.route:
            raise WorkflowError("Pilot exchange changed.")
        actor, target = ticket.binding.actor, ticket.target
        require(request.data == encoded(body_for(menu, actor, target, self.limits)))
        # Native Menu is local. Do not reconstruct it from the outbound projection.
        data = packet(menu, target.campaign, target.scene, actor)
        request.add_header("X-Client-Request-Id", data["decision_key"][:32])
        raw = ticket.route(request, timeout, ticket=ticket)
        return validate(raw, menu, self.grant.model, model_transport._RESPONSE_LIMIT)

    def _binding(self, scene, actor):
        def choose(menu):
            return self.choose(binding, menu)

        binding = PilotBinding(
            self.director.session.context, scene, actor, choose, authorize=self.authorize
        )
        return binding

    def choose(self, binding, menu):
        from activity_pilot_contract import Reply, parse, require
        from activity_pilot_exchange import URL, Route, body_for, encoded

        route = self.trial.pilot_exchange
        if type(route) is not Route:
            raise WorkflowError("Missing decision-bound exchange.")
        ticket = route.begin(self, binding, menu)
        # Build only the unsigned request. The owner process must authenticate it.
        body = encoded(body_for(menu, binding.actor, ticket.target, self.limits))
        require(len(body) <= self.limits.input_bytes)
        unsigned = Request(
            URL, data=body, method="POST", headers={"Content-Type": "application/json"}
        )
        self.reserve(ticket, self.grant.model, self.limits.output_tokens)
        raw = self.post(ticket, unsigned, self.limits.timeout_seconds)
        # post validated the entire document and exactly one final message.
        text = parse(raw)["output"][-1]["content"][0]["text"]
        return Reply.model_validate_json(text).native(menu)

    def __call__(self, runtime):
        LOG.debug("pilot_binding_tick")
        if runtime is not self.runtime or not self.ready():
            return ()
        scenes = tables.m2["m2_scenes"]
        with self.store.engine.connect() as c:
            actors = native_ai_portrayals(c, self.store)
            return tuple(
                self._binding(scene, actor)
                for scene in c.scalars(
                    sa.select(scenes.c.id).where(
                        scenes.c.campaign_id == self.trial.campaign, scenes.c.open.is_(True)
                    )
                )
                for actor in actors
            )
