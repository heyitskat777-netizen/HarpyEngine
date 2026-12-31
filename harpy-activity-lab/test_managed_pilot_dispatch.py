"""Synthetic managed-campaign fixtures and opaque-selector regression."""

import json
import sqlite3
from contextlib import closing
from threading import enumerate as threads
from uuid import uuid4

import activity_ai_roles as roles
from activity_ai_budget import ActivityAIBudget
from activity_ai_trial import ActivityAITrial
from activity_pilot_dispatch import APPROVAL, PROVIDER, take_providers
from alembic import command
from alembic.config import Config
from test_activity_pilot_worker import enrolled
from test_ledger import ADMIN, ROOT, FixedDice

from girlframe.config import Settings
from girlframe.database.connection import create_database_engine
from girlframe.discord_adapter.config import BotPolicy
from girlframe.services.ledger import CampaignLedger
from girlframe.services.onboarding import OnboardingStore


def prepare(root, name, monkeypatch):
    campaign = uuid4()
    directory = root / "playtest-campaigns" / ("activity-" + campaign.hex)
    directory.mkdir(parents=True)
    url = f"sqlite:///{(directory / 'missions.sqlite3').as_posix()}"
    with monkeypatch.context() as m:
        m.setenv("GIRLFRAME_DATABASE_URL", url)
        command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
    engine = create_database_engine(Settings(database_url=url))
    policy = BotPolicy(
        application_id=100,
        guild_id=200,
        campaign_id=campaign,
        sandbox=directory,
        allow_guild_administrators=True,
        status_audience_approved=True,
    )
    scene = enrolled(CampaignLedger(OnboardingStore(engine, policy), dice=FixedDice()))
    (directory / "synthetic-policy.json").write_text(scene.store.policy.model_dump_json())
    with closing(sqlite3.connect(root / "activity-campaigns.sqlite3")) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS bindings(
            id, application_id, guild_id, role_id, handler_id, name, name_key)""")
        db.execute(
            "INSERT INTO bindings VALUES (?, '100', '200', ?, '1', ?, ?)",
            (campaign.hex, "role-" + name, name, name),
        )
    trial = ActivityAITrial(
        str(campaign),
        None,
        "handler",
        "fake-host",
        budget=ActivityAIBudget(root / "activity-ai-usage.sqlite3", 6),
    )
    adapter = trial.adapter(scene.game, opening_channel=900)
    model = "pilot-" + name
    trial.save_models(
        adapter,
        ADMIN,
        "save-model-1",
        {
            "revision": 0,
            "models": {"pilot": model, "handler": "handler", "director": None},
            "limits": {"attempts": 2, "output_tokens": 512},
        },
    )
    scene.post("synthetic-post", "Report from " + name)
    grant = dict(
        campaign=str(campaign),
        project="proj_" + name,
        role="pilot",
        model=model,
        revision=1,
        policy_revision=1,
        enabled=True,
    )
    digit = {"north": "1", "south": "2", "central": "3"}[name]
    provider = dict(campaign=str(campaign), slot="slot_" + digit * 32)
    return scene, grant, provider


def slots(grant, provider):
    suffix = grant["campaign"].replace("-", "").upper()
    return {APPROVAL + suffix: json.dumps(grant), PROVIDER + suffix: json.dumps(provider)}


def permissions(grant, consumers=("pilot",)):
    suffix = grant["campaign"].replace("-", "").upper()
    doc = {k: grant[k] for k in ("campaign", "model", "project", "revision", "policy_revision")}
    return {roles.ROLES + suffix: json.dumps(dict(doc, version=1, roles=consumers))}


def bonds():
    return [t for t in threads() if t.name == "activity-bonds"]


def test_only_opaque_slot_with_current_pilot_approval_is_eligible():
    campaign = str(uuid4())
    grant = dict(
        campaign=campaign,
        project="proj_synthetic",
        role="pilot",
        model="gpt-6.2-sol",
        revision=1,
        policy_revision=1,
        enabled=True,
    )
    provider = dict(campaign=campaign, slot="slot_" + "1" * 32)
    assert campaign in take_providers(slots(grant, provider))
    for bad in (
        {"role": "handler"},
        {"enabled": False},
        {"revision": 0},
        {"policy_revision": 0},
        {"campaign": str(uuid4())},
    ):
        assert take_providers(slots(grant | bad, provider)) == {}
    assert take_providers(slots(grant, provider | {"key": "synthetic-not-a-secret"})) == {}
