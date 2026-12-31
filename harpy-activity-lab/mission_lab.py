"""Loopback-only Activity development harness for the pinned HarpyEngine source."""

# ruff: noqa: E402
# The pinned engine path must be selected before importing any engine-consuming modules.

import argparse
import json
import logging
import os
import re
import secrets
import sqlite3
import subprocess
import sys
from contextlib import closing, contextmanager, nullcontext
from dataclasses import dataclass, field, replace
from functools import partial
from hashlib import sha256
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock, RLock, Thread
from time import monotonic
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

from activity_paths import ACTIVITY_ROOT, RUNTIME, engine_root
from discord_session import (
    CampaignRoleRequired,
    DiscordConfig,
    DiscordSessions,
    SignInError,
    activity_action,
)

HERE = ACTIVITY_ROOT
ENGINE = engine_root(
    trial=any(arg == "--p2-trial" or arg.startswith("--p2-trial=") for arg in sys.argv)
)
sys.path[:0] = [
    str(ENGINE / "src"),
    str(ENGINE / "tests"),
    str(ENGINE / "tests" / "rules"),
    str(ENGINE / "tools"),
]

import girlframe

if Path(girlframe.__file__).resolve().parent != ENGINE / "src" / "girlframe":
    raise RuntimeError("The imported HarpyEngine does not match the selected Activity engine.")

import sqlalchemy as sa
from activity_ai_bonds import ActivityAIBonds
from activity_ai_trial import MODEL_SELECTION, ActivityAIHost, ActivityAITrial, provider_window
from activity_artwork import (
    ARTWORK,
    CATALOG,
    UPLOAD_BODY_LIMIT,
    UPLOAD_ID,
    ArtworkUploadError,
    artwork_bytes,
    current_handler_subject,
    handler_subject,
)
from activity_facilitators import CampaignFacilitators, may_facilitate
from activity_handler_launcher import CONFIG_ENV as HANDLER_CONFIG_ENV
from activity_handler_launcher import KEY_ENV as HANDLER_KEY_ENV
from activity_handler_launcher import load_handler_activity
from activity_introduction import INTRO_WRITES, ActivityIntroduction, upgrade_opening
from activity_maintenance import (
    DISCORD_HEADER,
    HEADER,
    CampaignStorage,
    Gate,
    MaintenanceError,
)
from activity_participants import discord_occupied
from activity_scene_work import HANDLER_ESCALATION_CONSENT, VOICES, WORK_ID
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from basic_handler_actions import BasicHandlerAction
from battlefield import Battlefield, BattlefieldChanged, seed_battlefield
from campaign_inbox import DAILY_DIGEST, RETIRED_SCENE_NOTICES
from campaign_registry import (
    DEFAULT_CAMPAIGN,
    SNOWFLAKE,
    CampaignBinding,
    CampaignBindingError,
    CampaignRegistry,
)
from deferred_handler_play import DeferredHandlerPlay
from facilitator_dossiers import may_review, review_dossiers
from handler_control import HandlerControl
from handler_discovery import HandlerDiscoveries
from handler_observation import HandlerObservations
from handler_playbook import HANDLER_PLAY_STEPS
from intake_work import IntakeWork
from managed_flirt_brief import ManagedFlirtBriefs
from managed_handler_scene import ManagedHandlerScenes
from managed_punish_rulings import ManagedPunishRulings
from mission_desk import MissionDesk
from ordinary_handler_reply import (
    CONSENT_FIELD as ORDINARY_HANDLER_CONSENT,
)
from ordinary_handler_reply import (
    HandlerActivityEnrollment,
    OrdinaryHandlerReplies,
    start_handler_activity_worker,
)
from p2_scene import (
    FACILITATOR_HANDLER_READ,
    FACILITATOR_HANDLER_WRITES,
    SESSION_ZERO_READS,
    SESSION_ZERO_WRITES,
    P2Scene,
    ReviewedActivityObservation,
    activity_facilitator,
    activity_review_viewer,
    local_fixture_director,
    manual_campaign_setup,
    may_file_handler_sheet,
)
from player_setup import SCENE, EnrollmentInputError, PlayerSetup, seed_players, seed_roster
from private_battlefield import PRIVATE_BATTLEFIELD_CHANNEL, PrivateBattlefield
from scene_notifications import SceneNotifications, digest_slot
from scene_portrayal import ScenePortrayal
from specialist_work import SpecialistWork

from girlframe.config import Settings
from girlframe.database import tables
from girlframe.database.connection import create_database_engine
from girlframe.discord_adapter.config import BotPolicy
from girlframe.engine.rules_registry import Registry
from girlframe.engine.session_zero import CHARACTER_NOTES_LIMIT, CharacterNotes
from girlframe.services.ai_pilot_intake import AIPilotIntake
from girlframe.services.character_direction import DIRECTION_EDIT_LIMIT
from girlframe.services.handler_setup import HandlerService
from girlframe.services.ledger import CampaignLedger
from girlframe.services.live_bonds import AIBondReply
from girlframe.services.m2_state import load_state
from girlframe.services.m3_access import digest, load_registry
from girlframe.services.m3_handler_creation import HandlerCreationService
from girlframe.services.m3_missions import MissionService
from girlframe.services.onboarding import OnboardingStore, WorkflowError
from girlframe.services.p1_facilitator import UNLISTED_ACTION, FacilitatorService
from girlframe.services.read_only_bot import GuildViewer
from girlframe.services.session_zero import SessionZeroService

GUILD = 200
HANDLER = GuildViewer(1, GUILD, True, True)
OFFERED = GuildViewer(2, GUILD, True, False)
OTHER = GuildViewer(4, GUILD, True, False)
DRILL_OPPONENT = GuildViewer(3, GUILD, True, False)
COOKIE = "harpy_lab_session"
PRESENCE_SECONDS = 90
MISSION_ROUTE = re.compile(r"/api/mission-offers/([0-9a-f-]{36})/response")
DM_RECEIPT_ROUTE = re.compile(r"/api/dm-receipts/([0-9a-f]{32})")
AI_PILOT_ENROLLMENT = re.compile(r"/api/ai-pilot-enrollment/(9[0-9]{18})")
AI_PILOT_DOSSIER = re.compile(r"/api/ai-pilot-dossiers/(9[0-9]{18})")
AI_PILOT_BOND_STEPS = frozenset({"bond", "bond-decision", "select-bond"})
AI_PILOT_STEPS = frozenset(
    {
        "build",
        "bot-enrollment",
        "creation-choice",
        "review",
        "activate",
    }
)
DIRECTOR_ROUTE = re.compile(
    r"/api/director/([0-9a-f-]{36})/([a-z-]{1,35})(?:/([A-Za-z0-9:-]{1,100}))?"
)
SETUP_ROUTE = re.compile(r"/api/campaign-opening/([a-z-]{1,35})(?:/([A-Za-z0-9:-]{1,100}))?")
SETUP_READ = {
    "opening",
    "opening-brief",
    "persona-setup",
    "persona-agreement",
    FACILITATOR_HANDLER_READ,
    "fictional-time",
    "portrayal-sheets",
} | SESSION_ZERO_READS
SETUP_WRITE = (
    {
        "opening-save",
        "opening-launch",
        "persona-save",
        "persona-notes",
        "persona-activate",
        "persona-propose",
        "persona-answer",
        "portrayal-draft",
        "portrayal-confirm",
    }
    | SESSION_ZERO_WRITES.keys()
    | FACILITATOR_HANDLER_WRITES.keys()
    | INTRO_WRITES
)
SETUP_WRITE_LIMITS = {
    "opening-save": 96_000,
    "session-zero-plan": 256_000,
    "persona-save": 192_000,
    "persona-notes": 48_000,
    "facilitator-persona-save": 192_000,
    "facilitator-persona-notes": 48_000,
    # A supplementary character can use twelve bytes when escaped in JSON.
    "session-zero-notes": len(CharacterNotes.model_fields) * CHARACTER_NOTES_LIMIT * 12 + 1024,
}
TRANSCRIPT_ROUTE = re.compile(r"/api/rooms/(relay|[0-9a-f]{16})/transcript")
SCENE_READ_ROUTE = re.compile(r"/api/rooms/(relay|[0-9a-f]{16})/read")
SCENE_UPDATE_SETTINGS = "/api/activity/scene-updates"
FACILITATORS_PATH = "/api/activity/facilitators"
IMPERSONATE_PATH = "/api/activity/impersonate"
IMPERSONATE_PLAY_PATH = IMPERSONATE_PATH + "/plays"
SCENE_ROOM = re.compile(r"relay|[0-9a-f]{16}")
COMMUNICATION_ROUTE = re.compile(r"/api/communications/((?:pilot|handler)-[0-9a-z-]{1,80})")
BATTLEFIELD_ROUTE = re.compile(
    r"/api/battlefield/(open|join|place|review-placement|create-enemy|add-enemy|start-turns|end-turn|close-turns|move|engage|check_sensors|keep_your_head|flirt|put_someone_beneath_you|living_battery|disobey_orders|issue-order|choice|fulfill|core-expose|frame-work|pilot-(?:settings|cue)|(?:assault|core)-(?:declare|review|roll))"
)
KEY = re.compile(r"[A-Za-z0-9._-]{8,100}")
SESSION_ZERO_PATH = "/api/campaign-opening/session-zero"
INITIAL_HANDLER_PATH = SESSION_ZERO_PATH + "-handler-select"
INITIAL_HANDLER_KEY = "activity-initial-handler:"
HANDLER_CONTROL_PATH = SESSION_ZERO_PATH + "-handler-control"
HANDLER_SPEECH_PATH = "/api/activity/handler-speech"
SCENE_WORK_PATH = "/api/activity/scene-work"
HANDLER_ACTIVITY_POLICY = "/api/activity/handler-activity"
HANDLER_ACTIVITY_ROOM = re.compile(r"/api/activity/handler-activity/([0-9a-f]{16})")
HANDLER_SELECTION = re.compile(
    r"/api/activity/handler-(discovery|observation|flirt-brief)/([0-9a-f-]{36})"
)
INTAKE_RULINGS_PATH = "/api/campaign-opening/intake-rulings"
CORE_SETUP_PATH = "/api/campaign-opening/core-setup"
CORE_REPLY_PATH = "/api/battlefield/core-reply"
CAMPAIGN_SAFETY_PATH = "/api/activity/safety"
HANDLER_DEFERRED_ROUTE = re.compile(
    r"/api/activity/handler-(expectation|support|mess|off-duty|punish|order|sensors)/([0-9a-f-]{36})"
)
HANDLER_PUNISH_RULINGS = "/api/activity/handler-punish"
DOSSIER_PATH = "/api/facilitator-dossiers"
SPECIALIST_WORK_PATH = "/api/specialist-work"
FACILITATOR_ROUTE = re.compile(r"/api/facilitator-reviews(?:/([0-9a-f-]{36}))?")
HANDLER_DESK_STEPS = frozenset(HANDLER_PLAY_STEPS) | {
    "off-duty-followup",
    "scene-cancel",
    "keep-choice",
    "scene-choice",
    "scene-beneath-work",
    "scene-specialist",
    "scene-orders",
    "career-status",
    "creation-choice",
    "handler-punishment",
}
START_FRESH_PATH = "/api/activity/start-fresh"
TEXT_DRAFT_PATH = "/api/activity/text-drafts"
FRESH_JOB_ROUTE = re.compile(r"/api/activity/start-fresh/([0-9a-f]{32})")
UI_FILES = (
    "foundation.css",
    "foundation-ova.css",
    "shift-handover.css",
    "shift-handover.js",
    "popup-ui.js",
    "text-drafts.js",
    "rulebook-text.json",
    "foundation-ui.js",
    "scene-menu.js",
    "signature-forms.js",
    "intake-ui.js",
    "facilitator-dossiers.js",
    "facility-plans.json",
    "mail-spool.js",
    "artwork-ui.js",
    "artwork.css",
    "player-setup.js",
    "mission-desk.js",
    "battlefield-ui.js",
    "communications-ui.js",
    "director-trial.js",
    "p2-desk.js",
    "campaign-setup-progress.js",
    "ai-pilot-profiles.js",
    "character-sheet-ui.js",
    "character-draft-ui.js",
    "character-sheets/harpyengine-sheets.mjs",
    "character-sheets/validators.mjs",
    "character-sheets/creation-catalog-v1.json",
)


def activity_assets(sdk):
    """Serve the HTML and all its imports from one release."""
    files = {name: (HERE / name).read_bytes() for name in ("index.html", *UI_FILES)}
    if sdk is not None:
        files["discord-sdk.js"] = sdk
    digest = sha256()
    for name, payload in files.items():
        digest.update(name.encode())
        digest.update(sha256(payload).digest())
    version = digest.hexdigest()[:16]
    for name in ("index.html", *UI_FILES):
        payload = files[name]
        for dependency in (*UI_FILES, "discord-sdk.js"):
            payload = payload.replace(
                f'"/{dependency}"'.encode(), f'"/{dependency}?v={version}"'.encode()
            )
        files[name] = payload
    return version, files


def roster_viewers(config: DiscordConfig):
    if not config.other_user_id or not config.handler_user_id:
        raise ValueError("Configure two pilots and a Handler for the private roster.")
    guild = int(config.guild_id)
    return {
        "invited": GuildViewer(int(config.invited_user_id), guild, True, False),
        "other": GuildViewer(int(config.other_user_id), guild, True, False),
        "handler": GuildViewer(int(config.handler_user_id), guild, True, False),
    }


def open_campaign(
    name: str, *, tactical: bool = False, roster: DiscordConfig | None = None
) -> MissionService:
    if not re.fullmatch(r"[a-z0-9-]{1,64}", name):
        raise ValueError("Use a lowercase alphanumeric test campaign name.")
    os.environ["GIRLFRAME_RULES_REGISTRY"] = str(ENGINE / "rules" / "registry.json")
    registry = load_registry()
    campaigns = RUNTIME / "playtest-campaigns"
    sandbox = (campaigns / name).resolve()
    if sandbox.parent != campaigns.resolve():
        raise ValueError("Campaign storage must stay inside the local lab.")
    sandbox.mkdir(parents=True, exist_ok=True)
    database = sandbox / "missions.sqlite3"
    policy_file = sandbox / "synthetic-policy.json"
    roster_file = sandbox / "discord-roster.json"
    viewers = roster_viewers(roster) if roster else None
    membership = (
        {role: str(viewer.user_id) for role, viewer in viewers.items()} if viewers else None
    )
    guild_id = int(roster.guild_id) if roster else GUILD
    application_id = int(roster.client_id) if roster else 100
    if database.exists() != policy_file.exists():
        raise RuntimeError("Incomplete lab data. Choose a new test campaign name.")
    if database.exists() and (
        (roster_file.exists() != bool(roster))
        or (roster and json.loads(roster_file.read_bytes()) != membership)
    ):
        raise RuntimeError("This private campaign is bound to a different Discord roster.")
    url = f"sqlite:///{database.as_posix()}"
    engine = create_database_engine(Settings(database_url=url))
    if policy_file.exists():
        policy = BotPolicy.model_validate_json(policy_file.read_bytes())
        if (
            policy.sandbox != sandbox
            or policy.guild_id != guild_id
            or policy.application_id != application_id
        ):
            raise RuntimeError("Only the lab's synthetic policy can be opened here.")
        return MissionService(OnboardingStore(engine, policy), registry)

    # Alembic reads only this fixed lab DB URL. No bot configuration is loaded.
    os.environ["GIRLFRAME_DATABASE_URL"] = url
    os.environ.pop("GIRLFRAME_ENGINE_SANDBOX", None)
    command.upgrade(Config(str(ENGINE / "alembic.ini")), "head")
    policy = BotPolicy(
        application_id=application_id,
        guild_id=guild_id,
        campaign_id=uuid4(),
        sandbox=sandbox,
        allow_guild_administrators=True,
        status_audience_approved=True,
    )
    store = OnboardingStore(engine, policy)
    # Reuse upstream's synthetic character/approval setup. The offer and its
    # responses run through the actual engine service and database.
    from m3_policy_scenario import configure_m3_fixture

    if viewers:
        seed_roster(store, viewers["handler"], viewers["invited"], viewers["other"])
        service = MissionService(store, configure_m3_fixture(store))
        roster_file.write_text(json.dumps(membership), encoding="utf-8")
    elif tactical:
        from test_m2_game import setup_game

        setup_game(store)
        service = MissionService(store, configure_m3_fixture(store))
        seed_battlefield(service, HANDLER, OFFERED, DRILL_OPPONENT)
    else:
        seed_players(store, HANDLER, OFFERED, OTHER)
        service = MissionService(store, configure_m3_fixture(store))
        service.offer(
            HANDLER,
            "lab-offer-001",
            "Check the relay beacon and report its signal pattern.",
            (OFFERED.user_id,),
        )
    policy_file.write_text(store.policy.model_dump_json(indent=2), encoding="utf-8")
    return service


def restore_windows_fixture_approval(policy, registry, registry_bytes):
    approval = policy.m3_approval
    canonical = digest(registry)
    if (
        approval is None
        or approval.reviewer != "synthetic fixture only"
        or approval.reference != "Not independent certification"
        or approval.registry_sha256 == canonical
    ):
        return policy
    try:
        legacy = Registry.model_validate_json(registry_bytes.decode("cp1252"))
    except ValueError:
        return policy
    if approval.registry_sha256 != digest(legacy):
        return policy
    # Older Windows fixtures fingerprinted the same bundled bytes as CP1252.
    # Recheck that exact source, then keep the filed subsystem scope.
    return policy.model_copy(
        update={
            "m3_approval": approval.model_copy(update={"registry_sha256": canonical}),
        }
    )


def verify_activity_schemas(databases):
    expected = set(ScriptDirectory.from_config(Config(str(ENGINE / "alembic.ini"))).get_heads())
    for database in databases:
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as connection:
            revisions = {
                row[0] for row in connection.execute("SELECT version_num FROM alembic_version")
            }
            if revisions != expected or connection.execute("PRAGMA quick_check").fetchall() != [
                ("ok",)
            ]:
                raise MaintenanceError(
                    "The installed Activity campaign schema or integrity is wrong."
                )


def verify_restored_runtime(source: Path) -> None:
    from activity_campaign_archive import REGISTRY, _bindings

    if (
        not source.is_absolute()
        or RUNTIME.is_relative_to(source)
        or source.is_relative_to(RUNTIME)
        or RUNTIME.is_relative_to(ENGINE)
    ):
        raise MaintenanceError("Backup verification requires a separate local restore.")
    registry = RUNTIME / REGISTRY
    rows = _bindings(registry) if registry.exists() else []
    bindings = {f"activity-{UUID(row['id']).hex}": row for row in rows}
    campaigns = {
        folder.name: folder
        for folder in (RUNTIME / "playtest-campaigns").iterdir()
        if folder.is_dir() and any(folder.iterdir())
    }
    if not campaigns or len(bindings) != len(rows) or not bindings.keys() <= campaigns.keys():
        raise MaintenanceError("The restored registry refers to an unaccounted campaign store.")
    databases = []
    for name, sandbox in campaigns.items():
        database = sandbox / "missions.sqlite3"
        policy = BotPolicy.model_validate_json((sandbox / "synthetic-policy.json").read_bytes())
        if not database.is_file() or policy.sandbox != source / sandbox.relative_to(RUNTIME):
            raise MaintenanceError("The restored campaign policy does not match its store.")
        binding = bindings.get(name)
        if (re.fullmatch(r"activity-[a-f0-9]{32}", name) and binding is None) or (
            binding is not None
            and (
                UUID(binding["id"]) != policy.campaign_id
                or binding["guild_id"] != str(policy.guild_id)
                or binding["application_id"] != str(policy.application_id)
            )
        ):
            raise MaintenanceError("The restored campaign policy does not match its registry.")

        engine = sa.create_engine(
            "sqlite://",
            creator=partial(sqlite3.connect, database.as_uri() + "?mode=ro&immutable=1", uri=True),
        )
        try:
            # Exercise the currently installed engine's table and identity checks
            # with a read-only database. The original policy file remains unchanged.
            OnboardingStore(engine, policy.model_copy(update={"sandbox": sandbox}))
            with engine.connect() as connection:
                saved = connection.execute(
                    sa.select(tables.campaigns.c.id, tables.campaigns.c.guild_id)
                ).all()
                if saved != [(str(policy.campaign_id), str(policy.guild_id))]:
                    raise MaintenanceError("The restored engine campaign identity does not match.")
        finally:
            engine.dispose()
        databases.append(database)
    verify_activity_schemas(databases)


def managed_handler_creation_policy(policy: BotPolicy) -> BotPolicy:
    rulings = policy.owner_m3_rulings
    if rulings is None or rulings.handler_creation not in (
        "owned_shared_choices_preserve_existing",
        "pilot_bonds_at_activation",
    ):
        return policy
    return policy.model_copy(
        update={
            "owner_m3_rulings": rulings.model_copy(
                update={"handler_creation": "starting_bonds_at_activation"}
            )
        }
    )


def managed_campaign_sandbox(binding: CampaignBinding) -> Path:
    return (RUNTIME / "playtest-campaigns" / ("activity-" + UUID(binding.id).hex)).resolve()


def open_managed_campaign(binding: CampaignBinding, *, initialize=True) -> MissionService:
    sandbox = managed_campaign_sandbox(binding)
    if initialize:
        sandbox.mkdir(parents=True, exist_ok=True)
    database = sandbox / "missions.sqlite3"
    policy_file = sandbox / "synthetic-policy.json"
    url = f"sqlite:///{database.as_posix()}"
    registry_path = ENGINE / "rules" / "registry.json"
    os.environ["GIRLFRAME_RULES_REGISTRY"] = str(registry_path)
    registry_bytes = registry_path.read_bytes()
    registry = Registry.model_validate_json(registry_bytes)
    if policy_file.is_file():
        policy = BotPolicy.model_validate_json(policy_file.read_bytes())
        if (
            policy.sandbox != sandbox
            or policy.campaign_id != UUID(binding.id)
            or policy.guild_id != int(binding.guild_id)
            or policy.application_id != int(binding.application_id)
            or not database.is_file()
        ):
            raise RuntimeError("The registered campaign’s storage binding is invalid.")
        policy = restore_windows_fixture_approval(policy, registry, registry_bytes)
        return MissionService(
            OnboardingStore(
                create_database_engine(Settings(database_url=url)),
                managed_handler_creation_policy(policy),
                managed_activity=True,
            ),
            registry,
        )
    if not initialize:
        raise RuntimeError("The bot must finish setting up this campaign store.")

    # Keep the migration's database settings out of the running server environment.
    env = os.environ | {
        "GIRLFRAME_DATABASE_URL": url,
        "PYTHONPATH": str(ENGINE / "src"),
    }
    env.pop("GIRLFRAME_ENGINE_SANDBOX", None)
    env.pop("GIRLFRAME_ACTIVITY_SETUP_BOT_TOKEN", None)
    env.pop("GIRLFRAME_ACTIVITY_DISCORD_CLIENT_SECRET", None)
    env.pop("OPENAI_API_KEY", None)
    subprocess.run(
        [
            sys.executable,
            "-B",
            "-m",
            "alembic",
            "-c",
            str(ENGINE / "alembic.ini"),
            "upgrade",
            "head",
        ],
        cwd=ENGINE,
        env=env,
        check=True,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=90,
    )
    policy = BotPolicy(
        application_id=int(binding.application_id),
        guild_id=int(binding.guild_id),
        campaign_id=UUID(binding.id),
        sandbox=sandbox,
        allow_guild_administrators=True,
        status_audience_approved=True,
    )
    store = OnboardingStore(
        create_database_engine(Settings(database_url=url)), policy, managed_activity=True
    )
    # Match the existing private Activity's isolated campaign rule approvals.
    from m3_policy_scenario import configure_m3_fixture

    handler = GuildViewer(int(binding.handler_id), policy.guild_id, True, False)
    seed_roster(store, handler)
    service = MissionService(store, configure_m3_fixture(store))
    # Provision the same trusted creation approval for newly bound campaigns.
    rulings = store.policy.owner_m3_rulings
    store.policy = store.policy.model_copy(
        update={
            "owner_m3_rulings": rulings.model_copy(
                update={"handler_creation": "owned_shared_choices_preserve_existing"}
            )
        }
    )
    ledger = CampaignLedger(store)
    organizer = GuildViewer(int(binding.handler_id), policy.guild_id, True, True)
    status = ledger.status(organizer)
    if not status["initialized"]:
        ledger.create_campaign(
            organizer, "activity-campaign-created", status["revision"], binding.name
        )
    pending = policy_file.with_suffix(".pending")
    pending.write_text(store.policy.model_dump_json(indent=2), encoding="utf-8")
    pending.replace(policy_file)
    store.policy = managed_handler_creation_policy(store.policy)
    return service


def provision_managed_campaign(binding):
    store = open_managed_campaign(binding).store
    try:
        from girlframe.services.campaign_difficulty import BOUND_FACILITATOR

        identity = int(binding.facilitator_id) if binding.facilitator_id is not None else None
        bot = GuildViewer(store.policy.application_id, store.policy.guild_id, True, False)

        def bind(connection):
            if identity is not None:
                store._join_member(connection, identity)
            return {"facilitator": identity}

        # A receipt also pins an omitted choice if registry publication must be retried.
        store._write(
            bot,
            "activity-bind-facilitator",
            BOUND_FACILITATOR,
            {"facilitator": identity},
            bind,
            auto_audit=identity is not None,
        )
    finally:
        store.engine.dispose()


def review_managed_handler(previous, owner, nominee):
    from girlframe.services.activity_handler_transfer import ActivityHandlerTransfer

    store = open_managed_campaign(previous, initialize=False).store
    try:
        return ActivityHandlerTransfer(store).preview(
            GuildViewer(owner, store.policy.guild_id, True, True), nominee
        )
    except WorkflowError as error:
        raise CampaignBindingError(str(error)) from None
    finally:
        store.engine.dispose()


def rebind_managed_campaign(
    previous, updated, owner, ticket, *, handler_selected, facilitator_selected, transfer=None
):
    """File setup changes in one ledger transaction before exposing the new binding."""
    from girlframe.services.campaign_difficulty import BOUND_FACILITATOR, opening
    from girlframe.services.m2_game import GameService
    from girlframe.services.p1_facilitator import pending

    store = open_managed_campaign(previous, initialize=False).store
    zero = SessionZeroService(store)
    viewer = GuildViewer(owner, store.policy.guild_id, True, True)
    key = INITIAL_HANDLER_KEY + "binding:" + ticket

    if transfer is not None:
        from girlframe.services.activity_handler_transfer import ActivityHandlerTransfer

        try:
            ActivityHandlerTransfer(store).confirm(viewer, key, transfer)
        except WorkflowError as error:
            raise CampaignBindingError(str(error)) from None
        finally:
            store.engine.dispose()
        return

    def operation(connection):
        def enroll(chosen):
            active = connection.scalar(
                sa.select(tables.members.c.active).where(
                    tables.members.c.campaign_id == store.campaign_id,
                    tables.members.c.user_id == str(chosen),
                )
            )
            if active is False:
                raise CampaignBindingError("The nominated member is inactive in this campaign.")
            if active is None:
                store._join_member(connection, chosen)

        revision, current = zero.handler.current(connection)
        change_handler = handler_selected and updated.handler_id != str(current.handler_id)
        change_facilitator = facilitator_selected and updated.facilitator_id != str(
            activity_facilitator(connection, store)
        )
        if change_handler:
            chosen = int(updated.handler_id)
            enroll(chosen)
            choices = zero._initial_handler_choices(connection, owner)
            if choices is None or str(chosen) not in choices["options"]:
                raise CampaignBindingError(
                    "The Handler requires a reviewed appointment after setup or play has begun."
                )
            if chosen != current.handler_id:
                event = store._audit(
                    connection,
                    owner,
                    key,
                    "campaign.handler_appointed",
                    {"revision": revision + 1, "operation": "campaign.handler_appointed"},
                )
                connection.execute(
                    tables.setup_revisions.insert().values(
                        campaign_id=store.campaign_id,
                        revision=revision + 1,
                        event_id=event,
                        body_json=current.model_copy(
                            update={"handler_id": chosen}
                        ).model_dump_json(),
                    )
                )
        if change_facilitator:
            plan = zero._latest(connection)
            if (
                opening(connection, store.campaign_id) is not None
                or plan.plan_approved
                or pending(GameService(store), connection)
                or connection.scalar(
                    sa.select(tables.events.c.id)
                    .where(
                        tables.events.c.campaign_id == store.campaign_id,
                        tables.events.c.kind == "p1.facilitator_configured",
                    )
                    .limit(1)
                )
            ):
                raise CampaignBindingError(
                    "Use the reviewed Facilitator workflow after an approved "
                    "appointment or opening."
                )
            chosen = int(updated.facilitator_id)
            enroll(chosen)
            store._audit(
                connection,
                owner,
                key,
                BOUND_FACILITATOR,
                {"facilitator": chosen},
                event_index=1,
            )
        return {"updated": True}

    try:
        store._write(
            viewer,
            key,
            "activity.binding_update",
            {
                "role": updated.role_id,
                "handler": updated.handler_id,
                "facilitator": updated.facilitator_id,
            },
            operation,
            auto_audit=False,
        )
    finally:
        store.engine.dispose()


def load_owner_setup_preview(path):
    try:
        record = json.loads(path.read_bytes())
        identity, owner = record["campaign_id"], record["owner_id"]
        if not SNOWFLAKE.fullmatch(owner):
            raise ValueError
        return UUID(identity).hex, owner
    except FileNotFoundError:
        return None
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        print("Owner setup preview is disabled. Check its local grant.", file=sys.stderr)
        return None


@dataclass
class ActivityCampaign:
    service: MissionService
    setup: PlayerSetup
    battlefield: Battlefield | None
    training: object | None = None
    enrollment_lock: Lock = field(default_factory=Lock)
    presence_lock: Lock = field(default_factory=Lock)
    presence: dict[str, float] = field(default_factory=dict)
    discord_names: dict[str, str] = field(default_factory=dict)
    reviewed_director: P2Scene | None = None
    pilot_comms: object | None = None
    pilot_background: object | None = None
    scene_replies: object | None = None
    ordinary_handler: OrdinaryHandlerReplies | None = None
    shared_handler: ManagedHandlerScenes | None = None
    deferred_plays: dict[str, DeferredHandlerPlay] = field(default_factory=dict)
    handler_discovery: HandlerDiscoveries | None = None
    handler_observation: HandlerObservations | None = None
    handler_flirt_brief: ManagedFlirtBriefs | None = None
    ai_trial: ActivityAITrial | None = None
    managed: bool = False
    work_lock: RLock = field(default_factory=RLock)
    worker: tuple | None = None
    retired: str | None = None
    resetting: bool = False

    @contextmanager
    def provider_exchange(self):
        """Only the transport waits outside the managed POST lock."""
        from girlframe.ai.model_transport import ModelUnavailable
        from girlframe.services.scene_safety import EVENT as scene_safety

        store = self.service.store
        events = tables.events

        def epoch():
            with store.engine.connect() as c:
                return c.scalar(
                    sa.select(sa.func.max(events.c.seq)).where(
                        events.c.campaign_id == store.campaign_id,
                        events.c.kind.in_(
                            (
                                "safety.changed",
                                scene_safety,
                                MODEL_SELECTION,
                                "director.reviewed_activity_policy",
                            )
                        ),
                    )
                )

        before = epoch()
        self.work_lock.release()
        try:
            yield
        finally:
            self.work_lock.acquire()
            if self.retired or self.resetting:
                raise WorkflowError("The campaign changed during the request.")
        if epoch() != before:
            raise ModelUnavailable("Safety or model settings changed during the request.")

    def handler_selection(self, kind):
        return {
            "discovery": self.handler_discovery,
            "observation": self.handler_observation,
            "flirt-brief": self.handler_flirt_brief,
        }[kind]


class ActivityHTTPServer(ThreadingHTTPServer):
    request_queue_size = 32


# Reviewed for the private Activity against official printed pp. 79–81 and 86–89.
# This scope cannot certify the canonical registry or enable either entire Frame.
ACTIVITY_SPECIALIST_RULES = frozenset(
    {
        "frame.changeling.blank-slate",
        "frame.changeling.psych-strings",
        "frame.changeling.body-of-clay",
        "frame.red-queen.queens-court",
        "frame.red-queen.memory-extraction",
        "frame.red-queen.am-transfer",
    }
)


def enable_private_subsystems(service):
    from girlframe.engine.m3_policy import Rulings

    policy = service.store.policy
    approval = policy.m3_approval
    if approval and approval.reviewer == "synthetic fixture only":
        # Expand synthetic drills only. Explicit campaign releases retain their filed scope.
        rulings = policy.owner_m3_rulings or Rulings()
        service.store.policy = policy.model_copy(
            update={
                "m3_approval": approval.model_copy(
                    update={
                        "subsystems": approval.subsystems
                        | {"world", "plays", "strain", "playbooks"},
                        "activity_specialist_rules": ACTIVITY_SPECIALIST_RULES,
                    }
                ),
                "owner_m3_rulings": rulings.model_copy(
                    update={"beneath_private_choices": "affected_owner"}
                ),
            }
        )


def audit(service: MissionService) -> dict:
    offers = service.list(OFFERED)
    table = tables.events
    with service.store.engine.connect() as connection:
        response_events = connection.execute(
            sa.select(table.c.actor_id, table.c.command_key).where(
                table.c.campaign_id == service.store.campaign_id,
                table.c.kind == "m3.mission_response",
            )
        ).all()
        receipts = dict(
            connection.execute(
                sa.select(tables.commands.c.interaction_key, tables.commands.c.outcome_json).where(
                    tables.commands.c.campaign_id == service.store.campaign_id,
                    tables.commands.c.interaction_key.in_([key for _, key in response_events]),
                )
            ).all()
        )
    return {
        "offers": offers,
        "responses": service.get(OFFERED, offers[0]["id"])["mission"]["responses"],
        "response_events": [{"actor": actor, "key": key} for actor, key in response_events],
        "stored_receipts": {key: json.loads(value) for key, value in receipts.items()},
    }


def serve(
    service: MissionService | None,
    port: int,
    stop_on_input_close: bool,
    discord: DiscordSessions | None = None,
    *,
    tactical_dice=None,
    scene_dice=None,
    prepare_test_battlefield=None,
    bound_roster=False,
    campaign_registry=None,
    campaign_bot_token=None,
    retire_legacy_commands=False,
    director=None,
    rehearsal_origin=None,
    inbox_dms=True,
    campaign_roles_only=False,
    p2_fixture=False,
    p2_shadow_readiness=False,
    maintenance: Gate | None = None,
    participant_lookup=None,
    pilot_worker_enabled=False,
    pilot_worker_resolver=None,
    pilot_slots=None,
    private_beta_launch=None,
    live_sol_pilots=None,
    handler_activity: HandlerActivityEnrollment | None = None,
) -> None:
    from activity_player_posts import arm as arm_player_posts
    from activity_player_posts import human_post, native_post_committed

    posts_gate = maintenance if discord and bound_roster and campaign_registry else None
    rejected_post = (TypeError, ValueError, UnicodeError, WorkflowError)

    if private_beta_launch is not None and (
        not (
            discord
            and bound_roster
            and campaign_roles_only
            and campaign_registry
            and campaign_bot_token
            and maintenance
        )
        or inbox_dms
        or pilot_worker_enabled
        or pilot_worker_resolver
        or pilot_slots
        or live_sol_pilots is not None
        or handler_activity is not None
        or retire_legacy_commands
        or director
        or rehearsal_origin
        or p2_fixture
        or p2_shadow_readiness
        or discord.config.allow_dm
        or discord.config.multi_server
        or discord.config.member_events
        or (discord.config.client_id, discord.config.guild_id)
        != (private_beta_launch.scope.app, private_beta_launch.scope.guild)
    ):
        raise ValueError(
            "Private beta launch requires a held single-guild Activity with inference off."
        )

    private_views = None
    if private_beta_launch is not None:
        from activity_private_beta_launch import PrivateBetaViews, ScopeError

        private_views = PrivateBetaViews()

    def guarded_work():
        return maintenance.work(defer=True) if maintenance else nullcontext(True)

    if service is None and not (
        discord and bound_roster and campaign_roles_only and campaign_bot_token
    ):
        raise ValueError("An unbound Activity requires the managed Discord setup bot.")
    if handler_activity is not None and (
        discord is None
        or not bound_roster
        or not campaign_roles_only
        or campaign_registry is None
        or director is not None
        or p2_fixture
    ):
        raise ValueError("Handler activity requires its registered managed Activity.")
    if director is not None:
        from director_trial import discord_trial_binding

        binding = discord_trial_binding(discord.config) if discord else None
        if (
            director.discord_binding != binding
            or bound_roster
            or campaign_registry
            or campaign_bot_token
            or campaign_roles_only
        ):
            raise ValueError(
                "The assisted trial requires its original isolated campaign and roster."
            )
    if rehearsal_origin is not None:
        target = urlsplit(rehearsal_origin)
        if (
            director is None
            or discord is None
            or target.scheme != "https"
            or not target.hostname
            or target.username is not None
            or rehearsal_origin != f"https://{target.netloc}"
        ):
            raise ValueError(
                "A direct Activity origin requires an isolated Discord rehearsal "
                "and an HTTPS origin."
            )
    if p2_shadow_readiness and not p2_fixture:
        raise ValueError("Shadow readiness requires the disposable P2 fixture.")
    if p2_fixture and (discord or bound_roster or campaign_registry):
        raise ValueError("P2 fixture routes require a disposable offline Activity lab.")
    if bound_roster and not discord:
        raise ValueError("The private roster requires Discord sign-in.")
    if discord and discord.config.multi_server and not (bound_roster and campaign_roles_only):
        raise ValueError("Multi-server hosting requires managed campaign roles.")
    if discord and discord.config.tester_role_ids and not bound_roster:
        raise ValueError("Girl and Frame roles require the private roster campaign.")
    if campaign_roles_only:
        viewers = {}
        if service is not None:
            with service.store.engine.connect() as connection:
                appointed = HandlerService(service.store).current(connection)[1].handler_id
            if appointed is None:
                raise ValueError("The campaign requires its appointed Handler.")
            actual_handler = GuildViewer(int(appointed), service.store.policy.guild_id, True, False)
            viewers = dict.fromkeys(("invited", "other", "handler"), actual_handler)
    else:
        viewers = (
            director.viewers
            if director
            else (
                roster_viewers(discord.config)
                if bound_roster
                else {
                    "invited": OFFERED,
                    "other": OTHER,
                    "handler": HANDLER,
                }
            )
        )
    if bound_roster and service is not None:
        enable_private_subsystems(service)
    elif director and (approval := service.store.policy.m3_approval):
        service.store.policy = service.store.policy.model_copy(
            update={
                "m3_approval": approval.model_copy(
                    update={"subsystems": approval.subsystems | {"world"}}
                )
            }
        )
    battlefield = None
    setup = None
    discord_log = logging.getLogger("harpy_activity.discord")
    diagnostics = None
    if discord and service is not None:
        diagnostics = logging.FileHandler(
            service.store.policy.sandbox / "activity-gateway.log", encoding="utf-8"
        )
        diagnostics.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
        discord_log.addHandler(diagnostics)
    if service is not None:
        first, second, handler = (viewers[role] for role in ("invited", "other", "handler"))
        setup = PlayerSetup(service.store, handler, first, second, bound_roster=bound_roster)
        setup.enable_activity_records()
        if campaign_roles_only and service.store.managed_activity:
            upgrade_opening(setup)
        setup.enable_scene_plays(
            scene_dice,
            extra_channels=(PRIVATE_BATTLEFIELD_CHANNEL,) if bound_roster or director else (),
        )
        if director:
            setup.scene_plays.handler_proxy = False
    if setup is not None and (bound_roster or director):
        battlefield = PrivateBattlefield(
            service, setup, dice=tactical_dice or scene_dice, facilities=director is not None
        )
    elif (
        not director
        and discord
        and not bound_roster
        and (discord.config.allow_dm or discord.config.other_user_id)
    ):
        identity = sha256(str(service.store.campaign_id).encode()).hexdigest()[:24]
        shared = bool(discord.config.other_user_id)
        tactical = open_campaign(
            ("tactical-shared-" if shared else "tactical-") + identity, tactical=True
        )
        if shared:
            # Only the isolated synthetic drill uses this local adjudication preset.
            rulings = tactical.store.policy.owner_m3_rulings
            if rulings is not None:
                tactical.store.policy = tactical.store.policy.model_copy(
                    update={
                        "owner_m3_rulings": rulings.model_copy(
                            update={"beneath_private_choices": "affected_owner"}
                        )
                    }
                )
        battlefield = Battlefield(
            tactical,
            HANDLER,
            OFFERED,
            DRILL_OPPONENT,
            dice=tactical_dice,
            shared=shared,
        )
        if prepare_test_battlefield is not None:
            prepare_test_battlefield(battlefield)
    fixture_director = (
        local_fixture_director(setup.game, activity_shadow=p2_shadow_readiness)
        if p2_fixture
        else None
    )
    director_scene = None
    if fixture_director:
        with service.store.engine.connect() as connection:
            director_scene = setup.game.scene(connection, 900)["id"]

    def director_room(room):
        if not fixture_director or room != "relay":
            return False
        with service.store.engine.connect() as connection:
            observer = fixture_director.session.observer
            state = observer._state(connection, director_scene)
            return state.policy.mode == "shadow" and (
                not p2_shadow_readiness
                or observer._consented(
                    connection,
                    observer._scene(connection, director_scene, allow_closed=True),
                    state,
                )
            )

    def campaign_opening(campaign, route):
        setup = campaign.setup
        organizer = bot_setup_organizer(campaign)
        if organizer is None and setup.handler.user_id == setup.store.policy.application_id:
            with setup.store.engine.connect() as c:
                if activity_handler_appointment(c, setup.store):
                    organizer = campaign_owner(campaign)
        opening = manual_campaign_setup(
            setup.game,
            setup.handler.user_id,
            opening_channel=SCENE,
            setup_organizer=organizer,
        )
        if not route.startswith("opening"):
            return opening, ""
        with setup.game.store.engine.connect() as connection:
            return opening, setup.game.scene(connection, SCENE)["id"]

    def paired_ai_ready(campaign):
        store = campaign.setup.game.store
        ai_trial = campaign.ai_trial
        if ai_trial is None or campaign.reviewed_director is None:
            return False
        with store.engine.connect() as connection:
            models = ai_trial.model_selection(connection)["models"]
        return bool(models["handler"] and models["director"])

    def after_scene_close(campaign, viewer, receipt):
        if campaign.setup.records.introduction_source(receipt["room"]):
            adapter, _ = campaign_opening(campaign, "session-zero-bible")
            flow = introduction_flow(campaign, adapter)
            flow.bible.after_close(viewer, receipt)

    def introduction_flow(campaign, adapter):
        store = campaign.setup.store
        ai_trial = campaign.ai_trial
        provider = None
        if ai_trial is not None and campaign.reviewed_director.ai_enabled():

            def provider(instructions, packet, result_type):
                return ai_trial.generate_introduction(store, instructions, packet, result_type)

        bible_provider = None
        if ai_trial is not None:

            def bible_provider(instructions, packet, result_type):
                return ai_trial.generate_scene_text(store, "gm", instructions, packet, result_type)

        return ActivityIntroduction(adapter.session_zero, campaign.setup, provider, bible_provider)

    participants = {
        secrets.token_urlsafe(32): (label, viewers[role])
        for role, label in (("invited", "Invited pilot"), ("other", "Other pilot"))
        if role in viewers
    }
    if director:
        participants[secrets.token_urlsafe(32)] = ("GM and Handler", handler)
    sessions: dict[str, tuple[str, GuildViewer]] = {}
    sdk = (
        (
            HERE / "release-sdk.js" if maintenance else RUNTIME / "discord-sdk" / "embedded-app.js"
        ).read_bytes()
        if discord
        else None
    )
    asset_version, assets = activity_assets(sdk)
    default = ActivityCampaign(service, setup, battlefield) if setup is not None else None
    if bound_roster and setup is not None:
        setup.bot_enrollment.reconcile()
    if campaign_roles_only and default is not None:
        from director_trial import campaign_training

        default.training = campaign_training(service, handler)
    catalog = campaign_registry or (
        CampaignRegistry(RUNTIME / "activity-campaigns.sqlite3") if bound_roster else None
    )
    owner_setup_grant = (
        load_owner_setup_preview(RUNTIME / "activity-owner-setup-preview.json") if catalog else None
    )
    inbox_notices = None
    if inbox_dms and bound_roster and catalog and campaign_bot_token:
        from campaign_inbox import InboxNotices

        # Keep the existing home's outbox if the same Activity is upgraded in place.
        namespace = f"{discord.config.client_id}-{discord.config.guild_id or 'multi-server'}"
        inbox_notices = InboxNotices(RUNTIME / f"activity-inbox-notices-{namespace}.sqlite3")
    scene_updates = (
        SceneNotifications(inbox_notices, relay_channel=SCENE) if inbox_notices else None
    )
    ai_host = ActivityAIHost({})
    ai_provider_parsed = False
    if discord and catalog and private_beta_launch is None:
        try:
            from activity_paths import usage_ledger

            if pilot_slots is not None:
                from activity_ai_roles import managed_host

                ai_host = managed_host(
                    usage_ledger(),
                    pilot_slots if pilot_worker_enabled and campaign_roles_only else {},
                )
            else:
                ai_host = ActivityAIHost.from_environment(usage_ledger())
            ai_provider_parsed = True
        except ValueError:
            print(
                "Reviewed AI is disabled. Check the Activity AI environment settings.",
                file=sys.stderr,
            )

    def bind_ai(campaign, binding):
        if handler_activity is not None and handler_activity.matches(binding):

            def handler_current():
                return (
                    not campaign.retired
                    and not campaign.resetting
                    and any(
                        handler_activity.matches(candidate)
                        for candidate in catalog.bindings(binding.application_id, binding.guild_id)
                    )
                )

            campaign.ordinary_handler = OrdinaryHandlerReplies(
                campaign.setup, handler_activity, handler_current
            )
            campaign.shared_handler = ManagedHandlerScenes(campaign.ordinary_handler)
            campaign.deferred_plays = {
                play.replace("_", "-"): DeferredHandlerPlay(campaign.ordinary_handler, play)
                for play in ("expectation", "support", "mess", "off_duty")
            }
            campaign.deferred_plays["punish"] = ManagedPunishRulings(campaign.ordinary_handler)
            campaign.deferred_plays.update(
                (play, BasicHandlerAction(campaign.ordinary_handler, play))
                for play in ("order", "sensors")
            )
            campaign.handler_discovery = HandlerDiscoveries(campaign.ordinary_handler)
            campaign.handler_observation = HandlerObservations(campaign.ordinary_handler)
        if live_sol_pilots is not None:
            live_sol_pilots.attach(campaign, binding, SCENE)
        campaign.ai_trial = ai_host.for_campaign(campaign.service.store.campaign_id)
        if campaign.ai_trial:
            campaign.reviewed_director = campaign.ai_trial.adapter(
                campaign.setup.game,
                opening_channel=SCENE,
                setup=campaign.setup,
                battlefield=campaign.battlefield,
            )
        if campaign.ordinary_handler is not None:

            def observers():
                if campaign.reviewed_director is not None:
                    yield campaign.reviewed_director.session.observer
                if campaign.pilot_comms is not None:
                    yield campaign.pilot_comms.observer

            campaign.handler_flirt_brief = ManagedFlirtBriefs(campaign.ordinary_handler, observers)
        if campaign.pilot_background is not None or campaign.ordinary_handler is not None:
            from campaign_replies import CampaignReplies

            campaign.scene_replies = CampaignReplies(
                campaign,
                lambda: bool(
                    pilot_worker_enabled
                    and pilot_worker_resolver is not None
                    and live_sol_pilots is not None
                    and live_sol_pilots.client.ready()
                ),
            )

    def ai_bond_work(stopped):
        while not stopped.wait(2):
            with runtime_lock:
                active = tuple(runtimes.values())
            for runtime in active:
                if (
                    runtime.ai_trial is None
                    or not runtime.ai_trial.bonds_enabled
                    or runtime.reviewed_director is None
                ):
                    continue
                with guarded_work() as allowed:
                    if not allowed or stopped.is_set():
                        break
                    try:
                        ActivityAIBonds(
                            runtime.setup,
                            runtime.ai_trial,
                            runtime.reviewed_director,
                            lambda runtime=runtime: (
                                not stopped.is_set()
                                and not runtime.retired
                                and not runtime.resetting
                            ),
                            lambda kind, actor, record, runtime=runtime: (
                                getattr(inbox_notices, kind)(runtime.setup, actor, record)
                                if inbox_notices
                                else None
                            ),
                            runtime.work_lock,
                        ).tick()
                    except WorkflowError:
                        # An unavailable campaign or changed choice stays pending.
                        continue
                    except (sqlite3.Error, sa.exc.SQLAlchemyError, OSError):
                        discord_log.warning("Could not complete current AI Pilot Bond work.")

    runtime_lock = Lock()
    runtimes = {}
    if campaign_roles_only and catalog and default is not None:
        for binding in catalog.bindings(discord.config.client_id, discord.config.guild_id):
            if str(UUID(binding.id)) == str(service.store.campaign_id):
                default.managed = True
                if scene_updates:
                    scene_updates.attach(default.setup)
                bind_ai(default, binding)
                runtimes[binding.id] = default
    workers = []
    shutting_down = False
    reset_jobs = {}
    reset_jobs_lock = Lock()

    def bindings():
        if not catalog:
            return []
        guild = None if discord.config.multi_server else discord.config.guild_id
        return catalog.bindings(discord.config.client_id, guild)

    def campaign_owner(campaign):
        if not campaign.managed:
            return None
        store = campaign.service.store
        return catalog.owner(
            UUID(store.campaign_id).hex,
            str(store.policy.application_id),
            str(store.policy.guild_id),
        )

    def activity_handler_appointment(c, store):
        key = c.scalar(
            sa.select(tables.events.c.command_key)
            .where(
                tables.events.c.campaign_id == store.campaign_id,
                tables.events.c.kind == "campaign.handler_appointed",
            )
            .order_by(tables.events.c.seq.desc())
            .limit(1)
        )
        return bool(key and key.startswith(INITIAL_HANDLER_KEY))

    def native_handler(service, binding):
        with service.store.engine.connect() as c:
            member = HandlerService(service.store).current(c)[1].handler_id
            if member != int(binding.handler_id) and not activity_handler_appointment(
                c, service.store
            ):
                raise WorkflowError("The campaign Handler change needs a reviewed appointment.")
            if member is None:
                raise WorkflowError("This campaign needs a native Handler appointment.")
        return GuildViewer(member, service.store.policy.guild_id, True, False)

    def bot_setup_organizer(campaign):
        if not campaign.managed or owner_setup_grant is None:
            return None
        origin, owner = owner_setup_grant
        campaign_id = catalog.latest(origin)
        if (
            UUID(campaign.service.store.campaign_id).hex == campaign_id
            and str(campaign.setup.handler.user_id) == discord.config.client_id
            and catalog.owns_bot_managed_campaign(
                campaign_id,
                discord.config.client_id,
                str(campaign.setup.store.policy.guild_id),
                owner,
            )
        ):
            return int(owner)
        return None

    scanned = {}

    @contextmanager
    def scene_notification_source(binding):
        with runtime_lock:
            campaign = runtimes.get(binding.id)
        if campaign:
            with campaign.work_lock:
                if campaign.retired or campaign.resetting:
                    yield None
                else:
                    yield campaign.setup, campaign.service, campaign.battlefield
            return
        source = open_managed_campaign(binding, initialize=False)
        try:
            enable_private_subsystems(source)
            handler = native_handler(source, binding)
            players = PlayerSetup(source.store, handler, handler, handler, bound_roster=True)
            players.enable_activity_records()
            players.enable_scene_plays(extra_channels=(PRIVATE_BATTLEFIELD_CHANNEL,))
            yield players, source, PrivateBattlefield(source, players)
        finally:
            source.store.engine.dispose()

    digest_scans = {}

    def scan_scene_notifications():
        if scene_updates is None:
            return
        now = inbox_notices.clock()
        for binding in bindings():
            identity = str(UUID(binding.id))
            try:
                policy = scene_updates.policy(identity)
                if not policy["enabled"]:
                    continue
                slot = digest_slot(now, policy["timezone"])
                if slot is None:
                    continue
                with runtime_lock:
                    active = runtimes.get(binding.id)
                if (
                    active is None
                    and not (managed_campaign_sandbox(binding) / "missions.sqlite3").is_file()
                ):
                    continue
                if now - digest_scans.get(identity, float("-inf")) < 60:
                    continue
                with scene_notification_source(binding) as source:
                    if source:
                        players, missions, arena = source
                        scene_updates.observe_rolls(players)
                        scene_updates.scan(players, missions, arena, policy, slot)
                        digest_scans[identity] = now
            except (OSError, sqlite3.Error, sa.exc.SQLAlchemyError, RuntimeError, WorkflowError):
                discord_log.warning("Daily notifications could not be checked for a campaign.")

    def ledger_sequence(store):
        with store.engine.connect() as connection:
            return connection.scalar(
                sa.select(sa.func.max(tables.events.c.seq)).where(
                    tables.events.c.campaign_id == store.campaign_id
                )
            )

    def scan_interactions():
        from campaign_inbox import pending_interactions

        with runtime_lock:
            active = tuple(campaign for campaign in runtimes.values() if not campaign.retired)
        for campaign in active:
            store = campaign.service.store
            version = ledger_sequence(store)
            if store.campaign_id in scanned and scanned[store.campaign_id] == version:
                continue
            items = []
            members = campaign.setup.campaign_members(campaign.setup.handler)
            for member in members:
                if member["bot"]:
                    continue
                owner = GuildViewer(int(member["id"]), store.policy.guild_id, True, False)
                items.extend(
                    (kind, identity, member["id"])
                    for kind, identity in pending_interactions(
                        campaign.setup, campaign.service, campaign.battlefield, owner
                    )
                )
            inbox_notices.sync(store.campaign_id, items)
            scanned[store.campaign_id] = version
        scan_scene_notifications()

    def notice_pending(binding, item):
        from campaign_inbox import NoticeReady, communication_notice_cutoff, pending_interactions

        _, kind, identity, recipient = item
        if kind in RETIRED_SCENE_NOTICES:
            return False
        if kind == DAILY_DIGEST:
            if scene_updates is None or binding not in bindings():
                return False
            with scene_notification_source(binding) as source:
                return scene_updates.pending(*source, item) if source else None
        with runtime_lock:
            active = runtimes.get(binding.id)
        owner = GuildViewer(int(recipient), int(binding.guild_id), True, False)
        source = active.service if active else open_managed_campaign(binding, initialize=False)
        try:
            if active:
                players, arena = active.setup, active.battlefield
            else:
                enable_private_subsystems(source)
                handler = native_handler(source, binding)
                players = PlayerSetup(source.store, handler, handler, handler, bound_roster=True)
                players.enable_activity_records()
                players.enable_scene_plays(extra_channels=(PRIVATE_BATTLEFIELD_CHANNEL,))
                arena = PrivateBattlefield(source, players)
            with source.store.engine.connect() as connection:
                players.game.authorize(connection, owner, game=False)
                if kind in ("mission_review", "play_work", "off_duty", "battlefield"):
                    players.game.unpaused(connection)
            original = ledger_sequence(source.store)
            if kind == "communication":
                label = players.communication_notice_sender(
                    owner, identity, since=communication_notice_cutoff()
                )
                if ledger_sequence(source.store) != original:
                    return None
                return NoticeReady(sender=label) if label is not None else False
            key = (kind, identity)
            current = pending_interactions(players, source, arena, owner, lookup=key)
            if ledger_sequence(source.store) != original:
                return None  # A changing projection is not evidence of a completed assignment.
            return key in current
        except WorkflowError:
            return None
        finally:
            if not active:
                source.store.engine.dispose()

    if catalog:
        discord.managed_roles = lambda: frozenset(item.role_id for item in bindings())
        discord.managed_bindings = bindings
        discord.campaign_roles_only = campaign_roles_only or campaign_registry is not None

    def apply_binding_update(previous, updated, owner, ticket, **selections):
        with runtime_lock:
            campaign = runtimes.get(previous.id)
        lock = campaign.work_lock if campaign else nullcontext()
        with lock:
            rebind_managed_campaign(previous, updated, owner, ticket, **selections)
            if campaign:
                with runtime_lock:
                    campaign.retired = "Campaign access or setup changed. Reopen the Activity."
                    if campaign.worker:
                        campaign.worker[0].set()
                    if runtimes.get(previous.id) is campaign:
                        del runtimes[previous.id]

    if catalog:
        catalog.rebind = apply_binding_update
        catalog.review_handler = review_managed_handler

    def managed_runtime(binding):
        with runtime_lock:
            if shutting_down:
                raise SignInError(HTTPStatus.SERVICE_UNAVAILABLE, "The Activity is restarting.")
            if binding not in bindings():
                raise SignInError(
                    HTTPStatus.CONFLICT, "Campaign access changed. Reopen the Activity."
                )
            if binding.id in runtimes:
                return runtimes[binding.id]
            try:
                managed = open_managed_campaign(binding, initialize=False)
                enable_private_subsystems(managed)
                gm = native_handler(managed, binding)
                # In role-bound mode admission is dynamic. Only the configured Handler is pre-bound.
                players = PlayerSetup(managed.store, gm, gm, gm, bound_roster=True)
                players.enable_activity_records()
                upgrade_opening(players)
                if scene_updates:
                    scene_updates.attach(players)
                players.enable_scene_plays(extra_channels=(PRIVATE_BATTLEFIELD_CHANNEL,))
                players.bot_enrollment.reconcile()
                arena = PrivateBattlefield(managed, players)
                runtime = ActivityCampaign(managed, players, arena, managed=True)
                if discord.campaign_roles_only:
                    from director_trial import campaign_training

                    runtime.training = campaign_training(managed, gm)
                bind_ai(runtime, binding)
                runtime.worker = players.scene_plays.start_worker(
                    work_lock=runtime.work_lock, activity_work=guarded_work
                )
                workers.append(runtime.worker)
                runtimes[binding.id] = runtime
                return runtime
            except (
                OSError,
                RuntimeError,
                ValueError,
                subprocess.SubprocessError,
                WorkflowError,
            ):
                raise SignInError(
                    HTTPStatus.SERVICE_UNAVAILABLE,
                    "This campaign could not be opened. Contact the server owner.",
                ) from None

    def replace_campaign(campaign, binding, owner, data, key):
        def checkpoint():
            from activity_campaign_archive import export_campaign, import_campaign

            directory = RUNTIME / "campaign-checkpoints" / binding.id
            directory.mkdir(parents=True, exist_ok=True)
            archive = directory / (uuid4().hex + ".zip")
            export_campaign(RUNTIME, binding.id, archive, registry=catalog.path)
            with TemporaryDirectory(prefix="restore-check-", dir=directory) as temporary:
                import_campaign(archive, Path(temporary) / "verified-restore")

        replacement = catalog.replace_campaign(
            binding.id,
            application_id=binding.application_id,
            guild_id=binding.guild_id,
            owner_id=owner,
            confirmation=data["confirmation"],
            name=data["name"],
            key=key,
            checkpoint=checkpoint,
            provision=provision_managed_campaign,
        )
        campaign.retired = "This campaign was archived. Reopen the Activity."
        if campaign.worker:
            campaign.worker[0].set()
        return replacement.id

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            # Launch capabilities and cookies are deliberately omitted from logs.
            return

        def send_payload(self, status, body, media="application/json", **headers):
            if discord and status >= 500:
                # Record the fixed route family only. Discard request data, IDs and tokens.
                route = urlsplit(self.path).path
                family = (
                    "mission"
                    if route.startswith("/api/mission-offers")
                    else ("scene" if route.startswith("/api/player-setup") else "sign-in")
                )
                discord_log.warning("Activity %s %s returned HTTP %s", self.command, family, status)
            self.send_response(status)
            self.send_header("Content-Type", media)
            if status != HTTPStatus.NO_CONTENT:
                self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            for name, value in headers.items():
                self.send_header(name.replace("_", "-"), value)
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, status, value):
            self.send_payload(status, json.dumps(value).encode("utf-8"))

        def queue_notice(self, kind, source, actor, receipt):
            if inbox_notices is None:
                return receipt
            try:
                campaign, record = source.store.campaign_id, receipt["id"]
                if kind == "introduction":
                    # The authored brief enters the same daily lane as scene dialogue.
                    return receipt
                getattr(inbox_notices, kind)(source, actor, receipt)
                token = inbox_notices.sender_receipt(campaign, actor.user_id, kind, record)
                if token:
                    return receipt | {"dm_receipt": token}
            except (WorkflowError, sa.exc.SQLAlchemyError, sqlite3.Error, OSError):
                discord_log.warning("Could not file an Inbox DM for a saved Activity record.")
            return receipt

        def ai_pilot_intake(self, campaign):
            adapter, _ = campaign_opening(campaign, "session-zero")
            return AIPilotIntake(adapter.session_zero.service)

        def dm_recipient_names(self, campaign, viewer):
            return {
                member["id"]: member["name"] for member in campaign.setup.campaign_members(viewer)
            }

        def read_dm_receipt(self, campaign, viewer, identity, *, names=None):
            if inbox_notices is None:
                return None
            rows = inbox_notices.read_receipt(
                campaign.service.store.campaign_id, viewer.user_id, identity
            )
            if not rows:
                return None
            if names is None:
                names = self.dm_recipient_names(campaign, viewer)
            now = monotonic()
            with campaign.presence_lock:
                return {
                    "recipients": [
                        {
                            "name": names.get(recipient, "Pilot"),
                            "status": outcome,
                            "online": now - campaign.presence.get(recipient, now - PRESENCE_SECONDS)
                            < PRESENCE_SECONDS,
                        }
                        for recipient, outcome in rows
                    ]
                }

        def presence_principal(self, authorization=None):
            if discord:
                auth = (
                    self.headers.get("Authorization", "")
                    if authorization is None
                    else authorization
                )
                identity = (
                    discord.resolve(
                        auth, fresh=True, background=self.headers.get("X-Harpy-Background") == "1"
                    )
                    if private_views
                    else discord.resolve(auth)
                )
                if private_views and (
                    private_beta_launch.scope.role not in identity.role_ids
                    or not private_beta_launch.binding_matches(bindings())
                ):
                    raise SignInError(
                        HTTPStatus.FORBIDDEN,
                        "This Activity view is outside the private beta roster.",
                    )
                # Deployment-wide, not scoped to the selected guild/campaign.
                return sha256(
                    f"{discord.config.client_id}:{identity.discord_id}".encode()
                ).hexdigest()
            return str(self.session()[1].user_id)

        def private_presence_view(self, principal, *, admit=False, depart=False):
            try:
                if admit:
                    private_views.admit(
                        maintenance,
                        self.headers.get(HEADER),
                        self.headers.get(DISCORD_HEADER),
                        principal,
                    )
                else:
                    private_views.refresh(
                        maintenance,
                        self.headers.get(HEADER),
                        self.headers.get(DISCORD_HEADER),
                        principal,
                        depart=depart,
                    )
            except ScopeError:
                raise SignInError(
                    HTTPStatus.FORBIDDEN, "This Activity view is not admitted."
                ) from None

        def track_view(self, *, provisional=False):
            if maintenance is None or (private_views and provisional):
                return
            try:
                principal = self.presence_principal()
            except SignInError:
                if not provisional:
                    return  # The existing route owns its authentication errors.
                principal = None
            if private_views:
                self.private_presence_view(principal)
            else:
                maintenance.enter(
                    self.headers.get(HEADER), principal, instance=self.headers.get(DISCORD_HEADER)
                )

        def presence_action(self):
            try:
                action = self.read_object(64, {"action"})["action"]
                if action not in ("heartbeat", "leave"):
                    raise ValueError
            except ValueError:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid presence action."})
                return
            try:
                principal = self.presence_principal()
                if private_views:
                    self.private_presence_view(principal, depart=action == "leave")
            except SignInError as error:
                self.send_access_error(error)
                return
            assert maintenance is not None
            if not private_views:
                document = self.headers.get(HEADER)
                if action == "heartbeat":
                    maintenance.enter(
                        document, principal, instance=self.headers.get(DISCORD_HEADER)
                    )
                else:
                    maintenance.refresh_view(document, principal, depart=True)
            self.send_json(HTTPStatus.OK, {"active": action == "heartbeat"})

        def session(self):
            if getattr(self, "selected_session", None):
                return self.selected_session
            if discord:
                identity = discord.resolve(self.headers.get("Authorization", ""))
                role = identity.role
                if (
                    director
                    and director.discord_binding["accounts"].get(role) != identity.discord_id
                ):
                    raise SignInError(
                        HTTPStatus.FORBIDDEN, "This account has no seat in the P2 trial."
                    )
                if discord.campaign_roles_only:
                    raise SignInError(
                        HTTPStatus.CONFLICT, "Select a campaign before opening its records."
                    )
                if role == "role_tester":
                    if not discord.can_use_default(identity):
                        raise SignInError(
                            HTTPStatus.FORBIDDEN,
                            "Your role does not grant access to this campaign.",
                        )
                    return "Pilot", GuildViewer(
                        int(identity.discord_id),
                        int(discord.config.guild_id),
                        True,
                        False,
                    )
                viewer = viewers[role]
                if bound_roster and str(viewer.user_id) != identity.discord_id:
                    raise SignInError(HTTPStatus.FORBIDDEN, "Activity roster access was denied.")
                return {
                    "invited": "Pilot" if bound_roster else "Invited pilot",
                    "other": "Pilot" if bound_roster else "Other pilot",
                    "handler": "Handler",
                }[role], viewer
            try:
                cookie = SimpleCookie(self.headers.get("Cookie", ""))
            except CookieError:
                cookie = SimpleCookie()
            token = cookie.get(COOKIE)
            identity = sessions.get(token.value) if token else None
            if not identity:
                raise SignInError(HTTPStatus.UNAUTHORIZED, "Open a test pilot launch link.")
            return identity

        def campaign_context(self, query):
            keys = parse_qs(query, keep_blank_values=True).get("campaign", [DEFAULT_CAMPAIGN])
            if len(keys) != 1:
                raise SignInError(HTTPStatus.BAD_REQUEST, "Specify one campaign.")
            selected = keys[0]
            if not discord:
                if selected != DEFAULT_CAMPAIGN:
                    raise SignInError(HTTPStatus.FORBIDDEN, "Campaign unavailable.")
                return default
            path = urlsplit(self.path).path
            background = path == TEXT_DRAFT_PATH or (
                self.command == "GET"
                and path in ("/api/presence", "/api/player-setup", "/api/dm-receipts")
                and self.headers.get("X-Harpy-Background") == "1"
            )
            identity = discord.resolve(self.headers.get("Authorization", ""))
            if selected == DEFAULT_CAMPAIGN and discord.campaign_roles_only:
                permitted = discord.campaigns(identity, bindings(), background=background)
                if len(permitted) != 1:
                    raise SignInError(
                        HTTPStatus.CONFLICT,
                        "Select a campaign before opening its records.",
                    )
                selected = permitted[0].id
            scene_route = DIRECTOR_ROUTE.fullmatch(path)
            private_review = {
                "timeline",
                "activity-review",
                "handler-draft",
                "handler-need",
                "gm-work",
                "handler-native-work",
                "handler-hunt",
                "scene-initiative-review",
                "npc-owner-review",
                "scene-alternate-actors",
                "scene-alternate-handovers",
                "scene-alternate-choices",
                "scene-alternate-battles",
            }
            trial_access = path in ("/api/activity/review-scenes", "/api/activity/ai-provider") or (
                scene_route and (self.command == "POST" or scene_route[2] in private_review)
            )
            session_zero = (
                path.startswith(SESSION_ZERO_PATH)
                and owner_setup_grant is not None
                and selected == catalog.latest(owner_setup_grant[0])
            )
            if (
                trial_access
                or path
                in (
                    "/api/activity/ai-setup",
                    "/api/activity/ai-settings",
                    "/api/activity/ai-models",
                    CAMPAIGN_SAFETY_PATH,
                    DOSSIER_PATH,
                    FACILITATORS_PATH,
                    IMPERSONATE_PATH,
                    IMPERSONATE_PLAY_PATH,
                    SPECIALIST_WORK_PATH,
                    SCENE_UPDATE_SETTINGS,
                )
                or session_zero
                or path == INITIAL_HANDLER_PATH
                or path.startswith("/api/campaign-opening/facilitator-")
                or path in (HANDLER_CONTROL_PATH, HANDLER_SPEECH_PATH, HANDLER_ACTIVITY_POLICY)
                or HANDLER_ACTIVITY_ROOM.fullmatch(path)
                or path in (SCENE_WORK_PATH + "/draft", SCENE_WORK_PATH + "/resolve")
                or parse_qs(query).get("perspective") == ["handler"]
                or FACILITATOR_ROUTE.fullmatch(path)
            ):
                identity = discord.resolve(
                    self.headers.get("Authorization", ""), fresh=True, background=background
                )
            if selected == DEFAULT_CAMPAIGN:
                self.selected_session = self.session()
                if identity.role == "role_tester":
                    self.admit(default, self.selected_session[1], legacy=True)
                return default
            binding = next((item for item in bindings() if item.id == selected), None)
            if binding is not None:
                identity = discord.guild_session(identity, binding.guild_id, background=background)
            if binding is None or binding.role_id not in identity.role_ids:
                raise CampaignRoleRequired()
            runtime = managed_runtime(binding)
            viewer = GuildViewer(int(identity.discord_id), int(binding.guild_id), True, False)
            if runtime.resetting:
                raise SignInError(HTTPStatus.CONFLICT, "This campaign is being archived.")
            with runtime.work_lock:
                if runtime.retired:
                    raise SignInError(HTTPStatus.GONE, runtime.retired)
                if runtime.resetting:
                    raise SignInError(HTTPStatus.CONFLICT, "This campaign is being archived.")
                self.admit(runtime, viewer)
                if (
                    runtime.setup.records
                    and identity.display_name
                    and runtime.discord_names.get(identity.discord_id) != identity.display_name
                ):
                    runtime.setup.records.remember_discord_name(
                        identity.discord_id, identity.display_name
                    )
                    runtime.discord_names[identity.discord_id] = identity.display_name
            self.selected_session = (
                "Handler" if viewer == runtime.setup.handler else "Pilot",
                viewer,
            )
            return runtime

        def may_preview_setup(self, campaign, viewer):
            return bot_setup_organizer(campaign) == viewer.user_id

        def can_manage_scene_updates(self, setup, viewer):
            if not scene_updates:
                return False
            try:
                with setup.store.engine.connect() as c:
                    setup.game.authorize(c, viewer, game=False)
                    return may_review(c, setup.game, viewer)
            except WorkflowError:
                return False

        def in_pilot_workspace(self, request, setup, viewer):
            return (
                setup.bound_roster
                and viewer == setup.handler
                and self.handler_operator is None
                and parse_qs(request.query, keep_blank_values=True).get("perspective") == ["pilot"]
            )

        def activate_handler_desk(self, request, campaign):
            if not campaign.managed or parse_qs(request.query).get("perspective") != ["handler"]:
                return
            path = request.path
            if self.command == "GET":
                owned = path in (
                    "/api/player-setup",
                    "/api/battlefield",
                    "/api/mission-offers",
                    SPECIALIST_WORK_PATH,
                    INTAKE_RULINGS_PATH,
                )
            else:
                owned = (
                    path in ("/api/mission-desk", SPECIALIST_WORK_PATH, INTAKE_RULINGS_PATH)
                    or BATTLEFIELD_ROUTE.fullmatch(path) is not None
                    or path.removeprefix("/api/player-setup/") in HANDLER_DESK_STEPS
                )
            if not owned:
                return
            _, viewer = self.session()
            store = campaign.setup.store
            with store.engine.connect() as c:
                if not HandlerControl(store).allows(c, viewer):
                    raise WorkflowError("The Handler assignment changed. Return to pilot view.")
            self.handler_operator = viewer
            self.selected_session = "Handler", campaign.setup.handler

        def desk_command_key(self, key):
            if self.handler_operator is None:
                return key
            return f"activity-handler:{self.handler_operator.user_id}:{key}"

        def handler_controller(self, campaign, viewer, names):
            store = campaign.setup.store
            control = HandlerControl(store)
            with store.engine.connect() as c:
                if not control.supported(c):
                    return None
                revision, current = control.current(c)
            people = {item["id"]: item for item in campaign.setup.campaign_members(viewer)}

            def label(user):
                if user == str(control.bot):
                    return "HarpyEngine · Bot"
                person = people.get(user)
                if person and not person["name"].startswith("Recruit · "):
                    return person["name"] + " · Player"
                return (
                    names.get(user) or (person or {}).get("name") or "Unavailable player"
                ) + " · Player"

            return {
                "revision": revision,
                "current": str(current),
                "label": label(str(current)),
                "options": [
                    {"id": user, "label": label(user)}
                    for user in dict.fromkeys((str(control.bot), *people))
                ]
                if viewer.user_id == campaign_owner(campaign)
                else [],
            }

        def handler_speech(
            self, campaign, viewer, key, message, *, room=None, review=None, acting=False
        ):
            setup = campaign.setup
            with setup.store.engine.connect() as c:
                setup.game.authorize(c, viewer, game=False)
                on_duty = viewer == setup.handler or HandlerControl(setup.store).allows(c, viewer)
                if not (on_duty or (not acting and may_review(c, setup.game, viewer))):
                    raise SignInError(
                        HTTPStatus.FORBIDDEN,
                        "Handler voice is restricted to its controller and facilitator.",
                    )
                setup.game.unpaused(c)
                state = load_state(c, setup.store.campaign_id)
                portrait_subject = current_handler_subject(state, setup.handler.user_id)
            reviewed_channel = None
            handler_id = setup.handler.user_id if on_duty else None
            if review is not None:
                record = FacilitatorService(setup.game).view(viewer, review)
                request = record["request"]
                if not record["shared_with_reviewer"] or request["status"] in (
                    "resolved",
                    "declined",
                ):
                    raise WorkflowError("Use an open request shared with the facilitator.")
                channel = reviewed_channel = request["channel"]
                source = setup.handler_rooms().get(channel)
                if source is None:
                    raise WorkflowError("The reviewed scene is unavailable.")
                room = source[0]
            elif room == "relay":
                if not setup.relay_member(viewer):
                    raise WorkflowError("Join the scene to file a Handler transmission.")
                channel = SCENE
            else:
                _, channel = setup.records.play_room(viewer, room, handler_id=handler_id)
            if director_room(room):
                raise WorkflowError(
                    "Use the reviewed Handler dialogue controls in this training scene."
                )
            if channel is not None:
                with setup.store.engine.connect() as c:
                    scene = setup.game.scene(c, channel, check_slot=False)
                    setup.game.scene_unpaused(c, scene["id"])
            return setup.records.post_dialogue(
                viewer,
                f"handler-speech:{viewer.user_id}:{key}",
                "Handler",
                room,
                message,
                character=portrait_subject or "handler",
                reviewed_channel=reviewed_channel,
                handler_id=handler_id,
            )

        def initial_handler_picker(self, campaign, viewer, zero, names):
            owner = campaign_owner(campaign)
            if owner is None:
                return None
            picker = zero.initial_handler_choices(viewer, owner)
            if picker is None:
                return None
            app = str(campaign.setup.store.policy.application_id)
            people = {
                person["id"]: person["name"] for person in campaign.setup.campaign_members(viewer)
            }
            options = []
            for user in picker["options"]:
                if user == app:
                    label = "HarpyEngine · Bot"
                else:
                    name = names.get(user) or people.get(user)
                    if not name and user != picker["current"]:
                        continue
                    label = (name or "Current Handler") + " · Player"
                options.append({"id": user, "label": label})
            return picker | {"options": options} if len(options) > 1 else None

        def file_initial_handler(self, campaign, viewer):
            owner = campaign_owner(campaign)
            if owner != viewer.user_id:
                raise SignInError(
                    HTTPStatus.FORBIDDEN, "Only the campaign owner can set its initial Handler."
                )
            data = self.read_object(1024, {"revision", "handler"})
            key = self.headers.get("Idempotency-Key", "")
            if (
                not KEY.fullmatch(key)
                or type(data["revision"]) is not int
                or data["revision"] < 0
                or not isinstance(data["handler"], str)
                or not SNOWFLAKE.fullmatch(data["handler"])
            ):
                raise ValueError
            adapter, _ = campaign_opening(campaign, "session-zero")
            store = campaign.setup.store
            outcome = adapter.session_zero.service.select_initial_handler(
                viewer,
                INITIAL_HANDLER_KEY + key,
                data["revision"],
                int(data["handler"]),
                owner=owner,
            )
            with store.engine.connect() as c:
                appointed = HandlerService(store).current(c)[1].handler_id
            if appointed != campaign.setup.handler.user_id:
                identity = UUID(store.campaign_id).hex
                with runtime_lock:
                    campaign.retired = "The Handler assignment changed. Refresh Campaign Setup."
                    if campaign.worker:
                        campaign.worker[0].set()
                    if runtimes.get(identity) is campaign:
                        del runtimes[identity]
            return outcome

        def may_manage_enrollment(self, campaign, connection, viewer):
            return self.may_preview_setup(campaign, viewer) or (
                activity_facilitator(connection, campaign.setup.store) == viewer.user_id
            )

        def intake(self, campaign, viewer):
            return IntakeWork(
                campaign.setup,
                viewer,
                lambda connection: self.may_manage_enrollment(campaign, connection, viewer),
            )

        def start_fresh(self, campaign, viewer):
            if not self.may_preview_setup(campaign, viewer):
                raise SignInError(HTTPStatus.FORBIDDEN, "Only the campaign owner can start fresh.")
            key = self.headers.get("Idempotency-Key", "")
            data = self.read_object(1024, {"name", "confirmation"})
            if not KEY.fullmatch(key) or any(not isinstance(value, str) for value in data.values()):
                raise ValueError("Use the current campaign name and a new name.")
            campaign_id = UUID(campaign.service.store.campaign_id).hex
            binding = next((item for item in bindings() if item.id == campaign_id), None)
            if binding is None or data["confirmation"] != binding.name:
                raise ValueError("Type the exact current campaign name.")
            identity = discord.resolve(self.headers.get("Authorization", ""), force=True)
            identity = discord.guild_session(identity, binding.guild_id, force=True)
            if (
                identity.discord_id != str(viewer.user_id)
                or binding.role_id not in identity.role_ids
            ):
                raise CampaignRoleRequired()
            job_id = uuid4().hex
            job = {
                "owner": identity.discord_id,
                "role": binding.role_id,
                "guild": binding.guild_id,
                "state": "pending",
                "expires": monotonic() + 600,
            }
            with reset_jobs_lock:
                for previous, report in tuple(reset_jobs.items()):
                    if report["state"] != "pending" and report["expires"] <= monotonic():
                        del reset_jobs[previous]
                reset_jobs[job_id] = job
            campaign.resetting = True

            work_key = maintenance.begin_work() if maintenance else None

            def reset_campaign():
                with campaign.work_lock:
                    try:
                        next_id = replace_campaign(
                            campaign, binding, identity.discord_id, data, key
                        )
                        outcome = {"state": "complete", "campaign_id": next_id}
                    except CampaignBindingError as error:
                        outcome = {"state": "failed", "error": str(error)}
                    except Exception:
                        discord_log.exception("Private campaign reset failed.")
                        outcome = {
                            "state": "failed",
                            "error": (
                                "Campaign reset could not complete. "
                                "Reopen the Activity to check the current campaign."
                            ),
                        }
                    finally:
                        campaign.resetting = False
                    with reset_jobs_lock:
                        job.update(outcome)

            def run():
                try:
                    reset_campaign()
                finally:
                    if maintenance and work_key:
                        maintenance.finish_work(work_key)

            try:
                Thread(target=run, daemon=True).start()
            except RuntimeError:
                if maintenance and work_key:
                    maintenance.finish_work(work_key)
                campaign.resetting = False
                with reset_jobs_lock:
                    del reset_jobs[job_id]
                raise
            return {"job": job_id, "state": "pending"}

        def fresh_job(self, job_id):
            if not discord:
                raise SignInError(HTTPStatus.NOT_FOUND, "Campaign reset progress is unavailable.")
            identity = discord.resolve(self.headers.get("Authorization", ""))
            with reset_jobs_lock:
                job = dict(reset_jobs.get(job_id, {}))
            unavailable = SignInError(
                HTTPStatus.NOT_FOUND, "Campaign reset progress is unavailable."
            )
            if not job or job["owner"] != identity.discord_id or job["expires"] <= monotonic():
                raise unavailable
            try:
                identity = discord.guild_session(identity, job["guild"])
            except SignInError as error:
                if error.status == HTTPStatus.FORBIDDEN:
                    raise unavailable from None
                raise
            if job["role"] not in identity.role_ids:
                raise unavailable
            return {key: job[key] for key in ("state", "campaign_id", "error") if key in job}

        def session_zero_preview(self, campaign, viewer, adapter):
            game = campaign.setup.game
            with game.store.engine.connect() as connection:
                game.authorize(connection, viewer, game=False)
                zero = adapter.session_zero.service._latest(connection)
                return {
                    "owner_preview": True,
                    "group_configured": bool(zero.members),
                    "plan_status": (
                        "approved"
                        if zero.plan_approved
                        else "pending"
                        if zero.plan_proposal
                        else "not_filed"
                    ),
                    "facilitator_appointed": activity_facilitator(connection, game.store)
                    is not None,
                }

        def ai_setup(self, campaign, viewer):
            if not campaign.managed:
                raise SignInError(HTTPStatus.NOT_FOUND, "AI setup requires a managed campaign.")
            game = campaign.setup.game
            campaign_id = game.store.campaign_id
            ai_trial = campaign.ai_trial
            configured = ai_trial is not None and campaign.reviewed_director is not None
            with game.store.engine.connect() as connection:
                game.authorize(connection, viewer, game=False)
                facilitator = activity_facilitator(
                    connection, game.store, ai_trial.facilitator if configured else None
                )
                model_selection = ai_trial.model_selection(connection) if configured else None
                if viewer.user_id != (facilitator or campaign.setup.handler.user_id):
                    if bot_setup_organizer(campaign) is not None:
                        desk, _ = campaign_opening(campaign, "session-zero")
                        zero = desk.session_zero.service._latest(connection)
                        if desk.session_zero.service._organizes_bot_setup(connection, viewer, zero):
                            preview = {
                                "campaign_id": campaign_id,
                                "setup_preview": True,
                                "configured": configured,
                            }
                            if configured:
                                observer = campaign.reviewed_director.session.observer
                                preview["ai_on"] = (
                                    facilitator is not None
                                    and observer._activity_policy(connection)["enabled"]
                                )
                            return preview
                    raise WorkflowError("AI setup is private to the campaign facilitator.")
            policy = None
            if facilitator is not None:
                if configured:
                    policy = campaign.reviewed_director.read(viewer, "", "activity-policy")
                else:
                    observer, reviewer = self.unconfigured_ai_policy(campaign, viewer)
                    policy = observer.activity_policy(reviewer)
            return {
                "campaign_id": campaign_id,
                "configured": configured,
                "policy": policy,
                "provider": ai_trial.status() if configured and policy is not None else None,
                "model_selection": model_selection if policy is not None else None,
            }

        def unconfigured_ai_policy(self, campaign, viewer):
            if not campaign.managed:
                raise SignInError(HTTPStatus.NOT_FOUND, "AI setup requires a managed campaign.")
            observer = ReviewedActivityObservation(campaign.setup.store, facilitator_id=None)
            with observer.store.engine.connect() as connection:
                reviewer = activity_review_viewer(observer, connection, viewer)
                if not reviewer.activity_review:
                    raise SignInError(
                        HTTPStatus.FORBIDDEN, "AI setup is private to the campaign facilitator."
                    )
            return observer, reviewer

        def ai_provider(self, campaign, viewer):
            ai_trial = campaign.ai_trial
            if ai_trial is None or campaign.reviewed_director is None:
                raise SignInError(HTTPStatus.NOT_FOUND, "AI provider controls are unavailable.")
            try:
                campaign.reviewed_director.authorize_provider(viewer)
            except WorkflowError:
                raise SignInError(
                    HTTPStatus.FORBIDDEN, "AI provider controls are private to the facilitator."
                ) from None
            return ai_trial

        def ai_bond_response(self, campaign, viewer, identity, key):
            trial, director = campaign.ai_trial, campaign.reviewed_director
            if trial is None or director is None or not director.ai_enabled():
                raise WorkflowError("The campaign’s AI Pilot model is unavailable.")
            bonds = campaign.setup.live_bonds
            return bonds.recommend(
                viewer,
                key,
                identity,
                lambda packet: trial.generate_bond_reply(bonds.store, packet, AIBondReply),
                context=director.session.context,
                guard=(lambda c: trial.authorize(c, "bonds"))
                if hasattr(trial, "authorize")
                else None,
            )

        def admit(self, runtime, viewer, *, legacy=False):
            store = runtime.service.store
            with runtime.enrollment_lock:
                with store.engine.connect() as connection:
                    member = connection.scalar(
                        sa.select(tables.members.c.active).where(
                            tables.members.c.campaign_id == store.campaign_id,
                            tables.members.c.user_id == str(viewer.user_id),
                        )
                    )
                if member is False:
                    raise SignInError(HTTPStatus.FORBIDDEN, "Campaign membership is inactive.")
                if member:
                    return
                if legacy:
                    runtime.setup.join_tester(viewer)
                else:
                    store.join(viewer, f"activity-role-admission:{viewer.user_id}")

        def list_campaigns(self, query):
            identity = discord.resolve(self.headers.get("Authorization", ""))
            channel = parse_qs(query).get("channel", [None])[0]
            permitted = discord.campaigns(identity, bindings())
            preferred = next(
                (item.id for item in permitted if channel and item.channel_id == channel),
                None,
            )
            available = [
                {"id": item.id, "name": item.name}
                | (
                    {
                        "server": identity.guild_labels.get(item.guild_id)
                        or f"Server …{item.guild_id[-6:]}"
                    }
                    if discord.config.multi_server and identity.guild_labels
                    else {}
                )
                for item in permitted
            ]
            if discord.can_use_default(identity):
                available.insert(0, {"id": DEFAULT_CAMPAIGN, "name": "The Long Winter"})
            self.send_json(
                HTTPStatus.OK,
                {
                    "campaigns": available,
                    "discord_user_id": identity.discord_id,
                    "preferred": preferred,
                },
            )

        def read_object(self, limit: int, keys: set[str] | None = None) -> dict:
            size = int(self.headers.get("Content-Length", "0"))
            if self.headers.get_content_type() != "application/json" or not 0 < size <= limit:
                raise ValueError
            value = json.loads(self.rfile.read(size))
            if not isinstance(value, dict) or (keys is not None and value.keys() != keys):
                raise ValueError
            return value

        def sign_in(self, path: str) -> None:
            if discord is None:
                self.send_json(HTTPStatus.NOT_FOUND, {"error": "Not found."})
                return
            try:
                if path == "/api/discord/challenge":
                    self.send_json(HTTPStatus.OK, {"nonce": discord.challenge()})
                    return
                request = self.read_object(2048, {"code", "nonce", "guild_id"})
                guild_id = request["guild_id"]
                if any(
                    not isinstance(request[key], str) or not request[key]
                    for key in ("code", "nonce")
                ) or (
                    guild_id is not None
                    and (
                        not isinstance(guild_id, str) or not re.fullmatch(r"[0-9]{17,20}", guild_id)
                    )
                ):
                    raise ValueError
                if private_views:
                    try:
                        private_views.ids(
                            self.headers.get(HEADER), self.headers.get(DISCORD_HEADER)
                        )
                    except ScopeError:
                        raise SignInError(
                            HTTPStatus.FORBIDDEN, "This Activity view is not admitted."
                        ) from None
                result = discord.exchange(**request)
                if private_views:
                    principal = self.presence_principal("Bearer " + result["session"])
                    self.private_presence_view(principal, admit=True)
                elif maintenance:
                    principal = sha256(
                        f"{discord.config.client_id}:{result['discord_user_id']}".encode()
                    ).hexdigest()
                    maintenance.enter(
                        self.headers.get(HEADER),
                        principal,
                        instance=self.headers.get(DISCORD_HEADER),
                    )
                self.send_json(HTTPStatus.OK, result)
            except ValueError:
                self.send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": "Invalid Discord sign-in request."},
                )
            except SignInError as error:
                self.send_access_error(error)
            except WorkflowError as error:
                self.send_json(HTTPStatus.FORBIDDEN, {"error": str(error)})

        def send_access_error(self, error):
            if error.status == HTTPStatus.NO_CONTENT:
                self.send_payload(error.status, b"", Retry_After=str(error.retry_after))
                return
            payload = {"error": str(error)}
            if isinstance(error, CampaignRoleRequired):
                payload["campaign_role_required"] = True
            elif discord is not None and error.status == HTTPStatus.UNAUTHORIZED:
                payload["reauthenticate"] = True
            if error.retry_after is None:
                self.send_json(error.status, payload)
            else:
                self.send_payload(
                    error.status,
                    json.dumps(payload).encode("utf-8"),
                    Retry_After=str(error.retry_after),
                )

        def maintenance_request(self, handler):
            path = urlsplit(self.path).path
            action = {
                "/api/discord/challenge": "sign-in",
                "/api/discord/session": "sign-in",
                "/api/campaigns": "campaign-selection",
                TEXT_DRAFT_PATH: "draft-sync",
                IMPERSONATE_PATH: "file-transmission"
                if self.command == "POST"
                else "scene-impersonation",
                IMPERSONATE_PLAY_PATH: "impersonated-play",
                "/api/player-setup/room-post": "file-transmission",
                "/api/player-setup": "scene-refresh",
                "/api/dm-receipts": "delivery-receipts",
                "/api/presence": "presence-refresh",
            }.get(path, "campaign-request")
            context = activity_action.set(action)
            try:
                with maintenance.work() if maintenance else nullcontext():
                    handler()
            except (MaintenanceError, sqlite3.Error):
                if not maintenance:
                    raise
                self.send_json(
                    HTTPStatus.SERVICE_UNAVAILABLE,
                    {"error": "The Activity is unavailable for maintenance. Reopen later."},
                )
            finally:
                activity_action.reset(context)

        def do_GET(self):
            self.maintenance_request(self.get_request)

        def get_request(self):
            self.selected_session = None
            self.handler_operator = None
            if not discord and self.headers.get("Host") != self.server.origin_host:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid local host."})
                return
            request = urlsplit(self.path)
            path = request.path
            if path.startswith("/api/"):
                self.track_view(provisional=path == "/api/activity/config")
            campaign = default
            try:
                if match := FRESH_JOB_ROUTE.fullmatch(path):
                    self.send_json(HTTPStatus.OK, self.fresh_job(match[1]))
                    return
                if path == "/api/campaigns" and catalog:
                    self.list_campaigns(request.query)
                    return
                if path.startswith("/api/") and path != "/api/activity/config":
                    campaign = self.campaign_context(request.query)
            except SignInError as error:
                self.send_access_error(error)
                return
            except WorkflowError as error:
                self.send_json(HTTPStatus.FORBIDDEN, {"error": str(error)})
                return
            protected = (
                campaign is not None
                and campaign.managed
                and path.startswith("/api/")
                and path != "/api/activity/config"
            )
            with campaign.work_lock if protected else nullcontext():
                if protected and campaign.retired:
                    self.send_json(
                        HTTPStatus.GONE,
                        {"error": campaign.retired},
                    )
                    return
                try:
                    if campaign is not None:
                        self.activate_handler_desk(request, campaign)
                except WorkflowError as error:
                    self.send_json(
                        HTTPStatus.CONFLICT, {"error": str(error), "handler_control_changed": True}
                    )
                    return
                self.get_activity(request, campaign)

        def get_activity(self, request, campaign):
            path = request.path
            service, setup, battlefield = (
                (campaign.service, campaign.setup, campaign.battlefield)
                if campaign is not None
                else (None, None, None)
            )
            handler = setup.handler if setup is not None else None
            if not discord and path.startswith("/launch/"):
                identity = participants.get(path.removeprefix("/launch/"))
                if identity:
                    token = secrets.token_urlsafe(32)
                    sessions[token] = identity
                    self.send_payload(
                        HTTPStatus.SEE_OTHER,
                        b"",
                        Location="/activity",
                        Set_Cookie=f"{COOKIE}={token}; Path=/; HttpOnly; SameSite=Strict",
                    )
                    return
            if path in ("/", "/activity"):
                self.send_payload(
                    HTTPStatus.OK,
                    assets["index.html"],
                    "text/html; charset=utf-8",
                )
            elif path == "/api/activity/config":
                self.send_json(
                    HTTPStatus.OK,
                    {
                        "client_id": discord.config.client_id if discord else None,
                        "allow_dm": discord.config.allow_dm if discord else False,
                        "battlefield": bound_roster or battlefield is not None,
                        "bound_roster": bound_roster,
                        "director_scene": director_scene,
                        "activity_shadow": p2_shadow_readiness,
                        "reviewed_ai_trial": bool(ai_host.campaigns),
                        "campaign_setup": catalog is not None,
                        "campaign_switcher": catalog is not None,
                        "director_trial": director is not None,
                        "tester_role_gate": bool(
                            discord
                            and not discord.campaign_roles_only
                            and discord.config.tester_role_ids
                        ),
                        "campaign_role_gate": bool(discord and discord.campaign_roles_only),
                        "multi_server": bool(discord and discord.config.multi_server),
                        "instance_presence": maintenance is not None,
                    },
                )
            elif path.removeprefix("/") in assets and path != "/index.html":
                version = parse_qs(request.query).get("v")
                if version and version != [asset_version]:
                    self.send_json(
                        HTTPStatus.GONE,
                        {"error": "Reload the Activity to use the current files."},
                    )
                else:
                    self.send_payload(
                        HTTPStatus.OK,
                        assets[path.removeprefix("/")],
                        {
                            ".css": "text/css; charset=utf-8",
                            ".json": "application/json; charset=utf-8",
                        }.get(Path(path).suffix, "text/javascript; charset=utf-8"),
                    )
            elif campaign is None:
                # A managed host has no default campaign. Its public launch page and
                # assets must work before sign-in, without opening campaign state.
                self.send_json(HTTPStatus.NOT_FOUND, {"error": "Not found."})
            elif path == TEXT_DRAFT_PATH and setup.records:
                try:
                    _, viewer = self.session()
                    self.send_json(HTTPStatus.OK, {"fields": setup.records.text_drafts(viewer)})
                except SignInError as error:
                    self.send_access_error(error)
            elif path == CAMPAIGN_SAFETY_PATH:
                try:
                    _, viewer = self.session()
                    state = CampaignLedger(service.store).safety_status(viewer)
                except SignInError as error:
                    self.send_access_error(error)
                except WorkflowError as error:
                    self.send_json(HTTPStatus.FORBIDDEN, {"error": str(error)})
                else:
                    self.send_json(HTTPStatus.OK, state)
            elif path == "/api/director-trial" and (director or campaign.training):
                try:
                    _, viewer = self.session()
                    self.send_json(HTTPStatus.OK, (director or campaign.training).view(viewer))
                except SignInError as error:
                    self.send_json(error.status, {"error": str(error)})
                except WorkflowError as error:
                    self.send_json(HTTPStatus.CONFLICT, {"error": str(error)})
            elif path == "/api/dm-receipts" or (match := DM_RECEIPT_ROUTE.fullmatch(path)):
                try:
                    _, viewer = self.session()
                    if path == "/api/dm-receipts":
                        receipts = (
                            inbox_notices.recent_receipts(service.store.campaign_id, viewer.user_id)
                            if inbox_notices
                            else []
                        )
                        if parse_qs(request.query).get("view") == ["delivery"]:
                            names = self.dm_recipient_names(campaign, viewer) if receipts else {}
                            deliveries = [
                                {"id": identity, "kind": kind, "record": record, **delivery}
                                for identity, kind, record in receipts
                                if (
                                    delivery := self.read_dm_receipt(
                                        campaign, viewer, identity, names=names
                                    )
                                )
                            ]
                            self.send_json(HTTPStatus.OK, {"deliveries": deliveries})
                        else:
                            self.send_json(
                                HTTPStatus.OK,
                                {"receipts": [identity for identity, _, _ in receipts]},
                            )
                        return
                    receipt = self.read_dm_receipt(campaign, viewer, match[1])
                except SignInError as error:
                    self.send_access_error(error)
                    return
                except (WorkflowError, sa.exc.SQLAlchemyError, sqlite3.Error, OSError):
                    self.send_json(
                        HTTPStatus.SERVICE_UNAVAILABLE,
                        {"error": "DM status is temporarily unavailable."},
                    )
                    return
                if receipt is None:
                    self.send_json(HTTPStatus.NOT_FOUND, {"error": "DM receipt unavailable."})
                else:
                    self.send_json(HTTPStatus.OK, receipt)
            elif path == SPECIALIST_WORK_PATH and campaign.managed:
                try:
                    _, viewer = self.session()
                    query = parse_qs(request.query)
                    kind = query.get("kind", [""])[0]
                    identity = query.get("id", [""])[0]
                    work = SpecialistWork(setup.game, setup.handler_rooms())
                    if kind or identity:
                        if not 0 < len(kind) <= 40 or not 0 < len(identity) <= 300:
                            raise ValueError
                        result = work.read(viewer, kind, identity)
                    else:
                        result = work.list(viewer)
                    self.send_json(HTTPStatus.OK, result)
                except SignInError as error:
                    self.send_access_error(error)
                except ValueError:
                    self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Choose a specialist record."})
                except WorkflowError as error:
                    self.send_json(HTTPStatus.FORBIDDEN, {"error": str(error)})
            elif path == DOSSIER_PATH and campaign.managed:
                try:
                    _, viewer = self.session()
                    self.send_json(HTTPStatus.OK, review_dossiers(setup.game, viewer))
                except SignInError as error:
                    self.send_access_error(error)
                except WorkflowError as error:
                    self.send_json(HTTPStatus.FORBIDDEN, {"error": str(error)})
            elif campaign.managed and path in (
                FACILITATORS_PATH,
                IMPERSONATE_PATH,
                IMPERSONATE_PLAY_PATH,
            ):
                try:
                    _, viewer = self.session()
                    if path == FACILITATORS_PATH:
                        result = CampaignFacilitators(setup, campaign_owner(campaign)).view(viewer)
                    else:
                        query = parse_qs(request.query, keep_blank_values=True)
                        choice = query.get("room", [])
                        if choice and (len(choice) != 1 or not SCENE_ROOM.fullmatch(choice[0])):
                            raise ValueError
                        portrayals = ScenePortrayal(
                            setup, SCENE, relay_allowed=not director_room("relay")
                        )
                        if path == IMPERSONATE_PLAY_PATH:
                            actor = query.get("character", [])
                            if not choice or len(actor) != 1 or str(UUID(actor[0])) != actor[0]:
                                raise ValueError
                            result = portrayals.plays(
                                viewer,
                                choice[0],
                                actor[0],
                                handler_mode=query.get("perspective") == ["handler"],
                            )
                        else:
                            result = (
                                portrayals.view(viewer, choice[0])
                                if choice
                                else portrayals.rooms(viewer)
                            )
                    self.send_json(HTTPStatus.OK, result)
                except SignInError as error:
                    self.send_access_error(error)
                except ValueError:
                    message = (
                        "Choose an open scene and an AI Pilot."
                        if path == IMPERSONATE_PLAY_PATH
                        else "Choose an open scene."
                    )
                    self.send_json(HTTPStatus.BAD_REQUEST, {"error": message})
                except WorkflowError as error:
                    self.send_json(HTTPStatus.FORBIDDEN, {"error": str(error)})
            elif campaign.managed and (match := FACILITATOR_ROUTE.fullmatch(path)):
                try:
                    _, viewer = self.session()
                    reviews = FacilitatorService(setup.game)
                    if match[1] is not None:
                        result = reviews.view(viewer, str(UUID(match[1])))
                    elif room := parse_qs(request.query).get("room", [None])[0]:
                        room_plays = setup.room_plays(viewer, room)
                        result = reviews.candidates(viewer, room_plays.channel)
                        result["unlisted_rule"] = UNLISTED_ACTION
                    else:
                        tasks = reviews.tasks(viewer, include_closed=True)
                        rooms = (
                            setup.handler_rooms()
                            if any("channel" in task for task in tasks)
                            else {}
                        )
                        for task in tasks:
                            if channel := task.pop("channel", None):
                                room = rooms.get(int(channel))
                                if room:
                                    task["scene"] = room[1]
                        result = {"reviews": tasks}
                    self.send_json(HTTPStatus.OK, result)
                except (TypeError, ValueError):
                    self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid review or scene."})
                except WorkflowError as error:
                    self.send_json(HTTPStatus.FORBIDDEN, {"error": str(error)})
            elif bound_roster and path in (INTAKE_RULINGS_PATH, CORE_SETUP_PATH):
                try:
                    _, viewer = self.session()
                    intake = self.intake(campaign, viewer)
                    identity = parse_qs(request.query).get("record", [""])[0]
                    if path == INTAKE_RULINGS_PATH:
                        result = intake.rulings()
                    else:
                        result = intake.core_record(identity) if identity else intake.core_menu()
                    self.send_json(HTTPStatus.OK, result)
                except SignInError as error:
                    self.send_json(error.status, {"error": str(error)})
                except (ValueError, WorkflowError) as error:
                    self.send_json(HTTPStatus.FORBIDDEN, {"error": str(error)})
            elif campaign.managed and path == "/api/campaign-opening/mentor-bonds":
                try:
                    _, viewer = self.session()
                    with setup.store.engine.connect() as connection:
                        record = setup.enrollment_choices.mentor_bonds(
                            connection,
                            viewer,
                            may_observe=self.may_manage_enrollment(campaign, connection, viewer),
                        )
                    for row in record["records"]:
                        if row.pop("request_assignment", False):
                            bot = setup.bot_enrollment.view(viewer)
                            if bot and bot["can_request"]:
                                row["request"] = {
                                    "character_revision": bot["character_revision"],
                                    "context": bot["context"],
                                }
                    self.send_json(HTTPStatus.OK, record)
                except SignInError as error:
                    self.send_access_error(error)
                except WorkflowError as error:
                    self.send_json(HTTPStatus.FORBIDDEN, {"error": str(error)})
            elif (
                campaign.managed
                and (match := SETUP_ROUTE.fullmatch(path))
                and match[1] in SETUP_READ
            ):
                try:
                    _, viewer = self.session()
                    adapter, scene = campaign_opening(campaign, match[1])
                    is_zero = match[1] in ("session-zero", "session-zero-worksheet")
                    names = setup.records.discord_names() if is_zero and setup.records else {}
                    picker = (
                        self.initial_handler_picker(
                            campaign, viewer, adapter.session_zero.service, names
                        )
                        if is_zero
                        else None
                    )
                    try:
                        record = adapter.read(viewer, scene, match[1], match[2])
                    except WorkflowError:
                        if path != SESSION_ZERO_PATH or not (
                            picker or self.may_preview_setup(campaign, viewer)
                        ):
                            raise
                        record = self.session_zero_preview(campaign, viewer, adapter)
                    if picker:
                        record["handler_picker"] = picker
                    if (
                        match[1] in ("persona-setup", "facilitator-handler-sheet")
                        and setup.records
                        and (sheet := record.get("sheet"))
                        and (persona := sheet.get("persona_id"))
                    ):
                        subject = handler_subject(persona)
                        sheet["artwork_subject"] = subject
                        sheet["artwork"] = setup.records.artwork().get(("handler", subject))
                    if is_zero:
                        record["campaign_id"] = setup.store.campaign_id
                        record["handler_controller"] = self.handler_controller(
                            campaign, viewer, names
                        )
                        if viewer.user_id == campaign_owner(campaign):
                            # No enrollment identifiers or provider data leave this campaign.
                            controller = record["handler_controller"]
                            record["reply_connections"] = {
                                "handler_ai": bool(
                                    controller
                                    and controller["current"]
                                    == str(setup.store.policy.application_id)
                                ),
                                "pilots": campaign.pilot_background is not None,
                                "handler": campaign.ordinary_handler is not None,
                            }
                    if match[1] == "session-zero" and record.get("shared_campaign_setup"):
                        visible = set(record["members"]) | set(record.get("group_options", ()))
                        people = [
                            person
                            for person in setup.campaign_members(viewer)
                            if person["id"] in visible
                        ]
                        record["member_names"] = {person["id"]: person["name"] for person in people}
                        if record.get("can_set_group") and setup.records:
                            artwork = setup.records.artwork()
                            record["member_portraits"] = {}
                            for person in people:
                                profile = setup.store.draft(viewer, int(person["id"]))
                                if profile and (portrait := artwork.get(("pilot", profile["id"]))):
                                    record["member_portraits"][person["id"]] = portrait
                        if first := record.get("first_briefing"):
                            first["paired_ai_ready"] = paired_ai_ready(campaign)
                            first["ai_on"] = bool(
                                campaign.reviewed_director
                                and campaign.reviewed_director.ai_enabled()
                            )
                    if match[1] == "session-zero":
                        introduction_flow(campaign, adapter).view(viewer, record)
                        if record.get("introduction_room"):
                            record.pop("opening_posts", None)
                    if match[1] == "session-zero-worksheet":
                        for person in record["pilots"]:
                            if not person["callsign"]:
                                person["discord_name"] = names.get(person["id"])
                        if record["handler"] and not record["handler"]["name"]:
                            record["handler"]["name"] = names.get(record["handler"]["id"])
                    self.send_json(HTTPStatus.OK, record)
                except SignInError as error:
                    self.send_json(error.status, {"error": str(error)})
                except WorkflowError as error:
                    self.send_json(HTTPStatus.FORBIDDEN, {"error": str(error)})
                except ValueError:
                    self.send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown setup view."})
            elif path == START_FRESH_PATH:
                _, viewer = self.session()
                if not self.may_preview_setup(campaign, viewer):
                    self.send_json(HTTPStatus.FORBIDDEN, {"error": "Campaign reset is owner-only."})
                else:
                    identity = UUID(campaign.service.store.campaign_id).hex
                    name = next(item.name for item in bindings() if item.id == identity)
                    self.send_json(HTTPStatus.OK, {"current_name": name})
            elif path == "/api/activity/ai-setup":
                try:
                    _, viewer = self.session()
                    self.send_json(HTTPStatus.OK, self.ai_setup(campaign, viewer))
                except SignInError as error:
                    self.send_json(error.status, {"error": str(error)})
                except WorkflowError:
                    self.send_json(HTTPStatus.FORBIDDEN, {"error": "AI setup is unavailable."})
            elif path == "/api/activity/ai-provider":
                try:
                    _, viewer = self.session()
                    self.send_json(HTTPStatus.OK, self.ai_provider(campaign, viewer).status())
                except SignInError as error:
                    self.send_json(error.status, {"error": str(error)})
                except WorkflowError:
                    self.send_json(
                        HTTPStatus.FORBIDDEN, {"error": "AI provider controls are unavailable."}
                    )
            elif campaign.managed and path == SCENE_UPDATE_SETTINGS:
                _, viewer = self.session()
                if self.can_manage_scene_updates(setup, viewer):
                    self.send_json(HTTPStatus.OK, scene_updates.view(setup.store.campaign_id))
                else:
                    self.send_json(
                        HTTPStatus.FORBIDDEN,
                        {"error": "The facilitator can configure scene notifications."},
                    )
            elif campaign is not None and campaign.managed and path == SCENE_WORK_PATH:
                try:
                    _, viewer = self.session()
                    self.send_json(HTTPStatus.OK, setup.scene_work.view(viewer))
                except SignInError as error:
                    self.send_access_error(error)
                except WorkflowError as error:
                    self.send_json(HTTPStatus.FORBIDDEN, {"error": str(error)})
            elif path == HANDLER_PUNISH_RULINGS:
                queue = campaign.deferred_plays.get("punish") if campaign is not None else None
                try:
                    _, viewer = self.session()
                    self.send_json(HTTPStatus.OK, {"rulings": queue.list(viewer) if queue else []})
                except SignInError as error:
                    self.send_access_error(error)
                except WorkflowError as error:
                    self.send_json(HTTPStatus.FORBIDDEN, {"error": str(error)})
            elif deferred := HANDLER_DEFERRED_ROUTE.fullmatch(path):
                queue = campaign.deferred_plays.get(deferred[1]) if campaign is not None else None
                if queue is None:
                    self.send_json(
                        HTTPStatus.NOT_FOUND, {"error": "Handler activity is unavailable."}
                    )
                    return
                try:
                    _, viewer = self.session()
                    result = queue.view(viewer, deferred[2])
                    self.send_json(HTTPStatus.OK, result)
                except SignInError as error:
                    self.send_access_error(error)
                except WorkflowError as error:
                    self.send_json(HTTPStatus.FORBIDDEN, {"error": str(error)})
            elif selection := HANDLER_SELECTION.fullmatch(path):
                queue = campaign.handler_selection(selection[1]) if campaign else None
                if queue is None:
                    self.send_json(
                        HTTPStatus.NOT_FOUND,
                        {"error": f"Handler {selection[1]} is unavailable."},
                    )
                    return
                try:
                    _, viewer = self.session()
                    identity = queue.resource(selection[2], viewer)
                    self.send_json(HTTPStatus.OK, queue.view(viewer, identity))
                except SignInError as error:
                    self.send_access_error(error)
                except WorkflowError:
                    self.send_json(
                        HTTPStatus.FORBIDDEN,
                        {"error": f"This {selection[1]} is unavailable."},
                    )
            elif path == HANDLER_ACTIVITY_POLICY or (
                shared_room := HANDLER_ACTIVITY_ROOM.fullmatch(path)
            ):
                if campaign.ordinary_handler is None:
                    self.send_json(
                        HTTPStatus.NOT_FOUND, {"error": "Handler activity is unavailable."}
                    )
                    return
                try:
                    _, viewer = self.session()
                    value = (
                        campaign.ordinary_handler.policy(viewer)
                        if path == HANDLER_ACTIVITY_POLICY
                        else campaign.shared_handler.view(viewer, shared_room[1])
                    )
                    self.send_json(HTTPStatus.OK, value)
                except SignInError as error:
                    self.send_access_error(error)
                except WorkflowError as error:
                    self.send_json(HTTPStatus.FORBIDDEN, {"error": str(error)})
            elif path == "/api/activity/review-scenes":
                try:
                    _, viewer = self.session()
                    adapter = campaign.reviewed_director
                    self.send_json(
                        HTTPStatus.OK, adapter.trial_scenes(viewer) if adapter else {"scenes": []}
                    )
                except (SignInError, WorkflowError):
                    self.send_json(
                        HTTPStatus.FORBIDDEN, {"error": "Scene discovery is unavailable."}
                    )
            elif (
                adapter := campaign.reviewed_director
                or (fixture_director if campaign is default else None)
            ) and (match := DIRECTOR_ROUTE.fullmatch(path)):
                try:
                    _, viewer = self.session()
                    value = adapter.read(viewer, match[1], match[2], match[3])
                    self.send_json(HTTPStatus.OK, value)
                except SignInError as error:
                    self.send_json(error.status, {"error": str(error)})
                except WorkflowError as error:
                    self.send_json(HTTPStatus.FORBIDDEN, {"error": str(error)})
                except ValueError:
                    self.send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown scene view."})
            elif path == "/api/presence":
                try:
                    _, viewer = self.session()
                    with setup.store.engine.connect() as connection:
                        setup.game.authorize(connection, viewer, game=False)
                        state = load_state(connection, setup.store.campaign_id)
                    people = setup.campaign_members(viewer) if bound_roster else []
                    contacts = (
                        setup.communication_view(viewer, state, members=people)
                        if bound_roster or viewer == handler or str(viewer.user_id) in state.sheets
                        else None
                    )
                    now = monotonic()
                    with campaign.presence_lock:
                        for identity, seen in list(campaign.presence.items()):
                            if now - seen >= PRESENCE_SECONDS:
                                del campaign.presence[identity]
                        campaign.presence[str(viewer.user_id)] = now
                        online = set(campaign.presence)
                    self.send_json(
                        HTTPStatus.OK,
                        {
                            "mailbox": f"{service.store.campaign_id}:{viewer.user_id}",
                            "communications": contacts,
                            "members": [
                                person | {"online": person["id"] in online} for person in people
                            ],
                        },
                    )
                except SignInError as error:
                    self.send_access_error(error)
                except WorkflowError as error:
                    self.send_json(HTTPStatus.FORBIDDEN, {"error": str(error)})
            elif path.startswith("/api/artwork/"):
                try:
                    _, viewer = self.session()
                    if viewer == handler and not bound_roster:
                        raise SignInError(
                            HTTPStatus.FORBIDDEN,
                            "This account uses Communications only.",
                        )
                    art_id = path.removeprefix("/api/artwork/")
                    if art_id == "catalog":
                        self.send_json(HTTPStatus.OK, CATALOG)
                    elif art_id in ARTWORK:
                        self.send_payload(HTTPStatus.OK, artwork_bytes(art_id), "image/webp")
                    elif (
                        UPLOAD_ID.fullmatch(art_id)
                        and setup.records
                        and (
                            image := setup.records.uploaded_artwork(
                                art_id,
                                thumbnail=parse_qs(request.query).get("size") == ["thumbnail"],
                            )
                        )
                        is not None
                    ):
                        self.send_payload(HTTPStatus.OK, image, "image/webp")
                    else:
                        self.send_json(HTTPStatus.NOT_FOUND, {"error": "Artwork unavailable."})
                except SignInError as error:
                    self.send_json(error.status, {"error": str(error)})
            elif campaign.managed and (match := AI_PILOT_DOSSIER.fullmatch(path)):
                try:
                    _, viewer = self.session()
                    record = self.ai_pilot_intake(campaign).dossier(viewer, int(match[1]))
                    self.send_json(HTTPStatus.OK, record)
                except SignInError as error:
                    self.send_access_error(error)
                except WorkflowError as error:
                    self.send_json(HTTPStatus.FORBIDDEN, {"error": str(error)})
            elif campaign.managed and (match := AI_PILOT_ENROLLMENT.fullmatch(path)):
                try:
                    _, viewer = self.session()
                    intake = self.ai_pilot_intake(campaign)
                    with setup.store.engine.connect() as c:
                        actor = intake.actor(c, viewer, int(match[1]))
                    profile = setup.store.draft(actor)
                    if profile and profile.get("canonical"):
                        outcome = {
                            "stage": "active",
                            "callsign": profile["callsign"],
                            "sheet": setup.game.sheet(actor),
                        }
                    else:
                        record = setup.view(actor)
                        fields = (
                            "stage",
                            "callsign",
                            "revision",
                            "character_revision",
                            "draft",
                            "options",
                            "bond_setup",
                            "select_starting_bond",
                            "enrollment",
                            "bonds",
                            "bond_history",
                            "creation_choices",
                            "review",
                        )
                        outcome = {key: record[key] for key in fields if key in record}
                        outcome["bot_enrollment"] = setup.bot_enrollment.view(actor)
                    self.send_json(HTTPStatus.OK, outcome)
                except SignInError as error:
                    self.send_access_error(error)
                except WorkflowError as error:
                    self.send_json(HTTPStatus.FORBIDDEN, {"error": str(error)})
            elif path == "/api/player-setup":
                try:
                    _, viewer = self.session()
                    account = self.handler_operator or viewer
                    query = parse_qs(request.query, keep_blank_values=True)
                    pilot_mode = self.in_pilot_workspace(request, setup, viewer)
                    scene = query.get("scene")
                    if scene is not None and (
                        len(scene) != 1 or not re.fullmatch(r"relay|[0-9a-f]{16}", scene[0])
                    ):
                        raise SignInError(HTTPStatus.BAD_REQUEST, "Select one scene.")
                    record = setup.view(
                        viewer, pilot_mode=pilot_mode, scene_id=scene[0] if scene else None
                    )
                    if record["stage"] == "active" and setup.records:
                        joined = [
                            room["id"]
                            for room in record["directory"]["rooms"]
                            if room["joined"] and room.get("archived_at") is None
                        ]
                        record["handover_dialogue"] = setup.records.handover_dialogue(
                            viewer,
                            joined,
                            relay_joined="relay" in joined,
                            page_unread=campaign.managed,
                        )
                        if campaign.managed:
                            record["scene_read_positions"] = setup.records.scene_read_positions(
                                viewer
                            )
                            if scene_updates is not None and self.handler_operator is None:
                                try:
                                    record["daily_digest_status"] = scene_updates.recipient_status(
                                        setup.store.campaign_id, viewer
                                    )
                                except sqlite3.Error:
                                    record["daily_digest_status"] = "unavailable"
                    if bound_roster:
                        record["bot_enrollment"] = setup.bot_enrollment.view(viewer)
                    if bound_roster and "communications" not in record:
                        with setup.store.engine.connect() as connection:
                            state = load_state(connection, setup.store.campaign_id)
                        record["communications"] = setup.communication_view(viewer, state)
                    if campaign.managed:
                        native_handler = (
                            viewer == handler
                            and self.handler_operator is None
                            and viewer.user_id != setup.store.policy.application_id
                        )
                        with setup.store.engine.connect() as connection:
                            control = HandlerControl(setup.store)
                            can_operate = control.allows(connection, account)
                            can_review = may_review(connection, setup.game, account)
                            can_facilitate = may_facilitate(connection, setup.store, account)
                            can_file = can_review and may_file_handler_sheet(
                                connection, setup.store, account
                            )
                            handler_creation = HandlerCreationService(setup.store)
                            if native_handler and record["stage"] == "handler":
                                record["handler_enrollment"] = handler_creation.enrollment(
                                    connection, viewer
                                )
                            relationships = [
                                item
                                for item in handler_creation._tasks(
                                    connection, account, history=True
                                )
                                if item.get("incoming")
                                and (not item["stale"] or item["state"] != "pending")
                            ]
                            zero = SessionZeroService(setup.store)
                            plan = zero._latest(connection)
                            can_review_plan = (
                                plan.facilitator == account.user_id
                                and plan.plan_proposal is not None
                                and not plan.plan_approved
                                and zero._active_group(connection, plan)
                            )
                            if self.handler_operator or native_handler:
                                state = load_state(connection, setup.store.campaign_id)
                        if campaign.scene_replies is not None:
                            record["campaign_replies"] = campaign.scene_replies.view(account)
                        if campaign.ordinary_handler is not None:
                            record["handler_activity"] = campaign.ordinary_handler.policy(account)
                            punish_rulings = campaign.deferred_plays["punish"]
                            record["handler_punish_rulings"] = punish_rulings.list(account)
                            approvals, preparations = DeferredHandlerPlay.surface(
                                campaign.deferred_plays, account, authoring=can_operate
                            )
                            if (
                                campaign.handler_flirt_brief is not None
                                and self.handler_operator is None
                            ):
                                approvals.extend(campaign.handler_flirt_brief.list(viewer))
                            record["handler_play_approvals"] = approvals
                            if preparations:
                                record["handler_play_preparations"] = preparations
                            if can_operate:
                                record["handler_punish_preparations"] = punish_rulings.preparations(
                                    account
                                )
                        if campaign.handler_discovery is not None and self.handler_operator is None:
                            record["handler_discoveries"] = campaign.handler_discovery.list(viewer)
                        if (
                            campaign.handler_observation is not None
                            and self.handler_operator is None
                        ):
                            record["handler_observations"] = campaign.handler_observation.list(
                                viewer
                            )
                        dual_role = native_handler and str(viewer.user_id) in state.sheets
                        record.update(
                            can_review_dossiers=can_facilitate,
                            can_impersonate=can_facilitate,
                            can_review_ai_scenes=can_review,
                            can_manage_facilitators=account.user_id == campaign_owner(campaign),
                            can_configure_scene_updates=can_review and scene_updates is not None,
                            can_review_plan=can_review_plan,
                            can_operate_handler=can_operate,
                            can_file_handler_sheet=can_file,
                            handler_relationships=relationships,
                        )
                        if self.handler_operator or (dual_role and not pilot_mode):
                            workspace, channels = setup.handler_workspace(account, state)
                            record.update(workspace)
                            record["communications"] = setup.communication_view(account, state)
                            handler_choices = record.get("handler_choices", ())
                        elif can_operate or dual_role:
                            mapped = setup.handler_rooms()
                            handler_choices = setup.handler_scene_choices(
                                handler, mapped, references_only=True
                            )
                            joined = (
                                {
                                    room["id"]
                                    for room in record["directory"]["rooms"]
                                    if room["joined"] and room.get("archived_at") is None
                                }
                                if record["stage"] == "active"
                                else set()
                            )
                            channels = {
                                str(channel)
                                for channel, (room, _) in mapped.items()
                                if room in joined
                            }
                            record["handler_review_links"] = [
                                {
                                    "room": card["room"],
                                    "receipt": card["receipt"],
                                    "choice": card["choice"]["id"],
                                }
                                for card in handler_choices
                                if card["room"] in joined
                                and account.user_id in card["participants"]
                            ]
                        if can_operate or dual_role:
                            record["scene_decision_counts"] = {
                                "pilot": setup.scene_plays.pilot_scene_decision_count(
                                    account, channels
                                ),
                                "handler": len(handler_choices),
                            }
                        if can_review or can_operate or account == handler:
                            rooms = (record.get("directory") or {}).get("rooms")
                            if rooms is None:
                                rooms = setup.records.directory(account, {})
                                if setup.relay_member(account):
                                    rooms.append(
                                        {"id": "relay", "name": "Relay operations", "joined": True}
                                    )
                            record["handler_speech_rooms"] = [
                                {"id": room["id"], "name": room["name"]}
                                for room in rooms
                                if room["joined"] and room.get("archived_at") is None
                            ]
                    self.send_json(
                        HTTPStatus.OK,
                        record
                        | {
                            "mailbox": (
                                f"{setup.store.campaign_id}:{self.handler_operator.user_id}:handler"
                                if self.handler_operator
                                else f"{setup.store.campaign_id}:{viewer.user_id}"
                            ),
                            "workspace": f"{setup.store.campaign_id}:{account.user_id}",
                            "handler_account": bound_roster and viewer == handler,
                            "perspective": "pilot"
                            if pilot_mode
                            else "handler"
                            if viewer == handler
                            else "pilot",
                        },
                    )
                except SignInError as error:
                    self.send_json(error.status, {"error": str(error)})
                except WorkflowError as error:
                    self.send_json(HTTPStatus.CONFLICT, {"error": str(error)})
            elif path == "/api/battlefield" and battlefield:
                try:
                    _, viewer = self.session()
                    native = isinstance(battlefield, PrivateBattlefield)
                    if not native and viewer == handler:
                        raise SignInError(
                            HTTPStatus.FORBIDDEN,
                            "This account uses Communications only.",
                        )
                    view = battlefield.view(
                        DRILL_OPPONENT if not native and viewer == OTHER else viewer,
                        destinations=parse_qs(request.query).get("destinations") == ["1"],
                    )
                    if native and campaign.pilot_comms is not None:
                        view["pilot_comms"] = campaign.pilot_comms.battlefield_settings(viewer)
                    self.send_json(HTTPStatus.OK, view)
                except SignInError as error:
                    self.send_json(error.status, {"error": str(error)})
                except BattlefieldChanged as error:
                    self.send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": str(error)})
                except WorkflowError as error:
                    self.send_json(HTTPStatus.CONFLICT, {"error": str(error)})
            elif match := TRANSCRIPT_ROUTE.fullmatch(path):
                try:
                    _, viewer = self.session()
                    acting_handler = False
                    if director_room(match[1]):
                        timeline = fixture_director.timeline(viewer, director_scene)
                        transcript = (
                            setup.transcript(viewer, match[1])
                            if timeline["open"]
                            else {"receipts": setup.scene_plays.receipts(viewer, {"900": match[1]})}
                        )
                        with service.store.engine.connect() as connection:
                            state = load_state(connection, service.store.campaign_id)
                        transcript["entries"] = []
                        for entry in timeline["entries"]:
                            actor = entry["actor"]
                            sheet = state.sheets.get(actor["entity"])
                            names = (
                                {npc.id: npc.name for npc in state.world.npcs}
                                if state.world
                                else {}
                            )
                            label = (
                                "GM"
                                if actor["kind"] == "gm"
                                else "Handler"
                                if actor["kind"] == "handler"
                                else names.get(actor["entity"], "NPC")
                                if actor["kind"] == "npc"
                                else (
                                    sheet.callsign
                                    if sheet and sheet.character_id == actor["incarnation"]
                                    else "Pilot"
                                )
                            )
                            transcript["entries"].append(
                                {
                                    "id": entry["sequence"] * 1000 + entry["ordinal"],
                                    "callsign": label,
                                    "body": entry["text"],
                                    "created": entry["created"],
                                    "action": entry.get("action"),
                                }
                            )
                        transcript["director"] = {
                            "scene": director_scene,
                            "revision": timeline["revision"],
                            "open": timeline["open"],
                        }
                    else:
                        pilot_mode = self.in_pilot_workspace(request, setup, viewer)
                        acting_handler = viewer == handler and not pilot_mode
                        if (
                            campaign.managed
                            and not acting_handler
                            and parse_qs(request.query).get("perspective") == ["handler"]
                            and setup.records.handler_access(match[1], handler.user_id)
                        ):
                            with setup.store.engine.connect() as c:
                                acting_handler = HandlerControl(setup.store).allows(c, viewer)
                        transcript = setup.transcript(
                            viewer,
                            match[1],
                            pilot_mode=pilot_mode,
                            acting_handler=acting_handler,
                        )
                    if campaign.pilot_comms is not None:
                        transcript = campaign.pilot_comms.transcript(viewer, match[1], transcript)
                    if campaign.pilot_background is not None:
                        transcript = campaign.pilot_background.transcript(
                            viewer, match[1], transcript
                        )
                    if (
                        campaign.managed
                        and "director" not in transcript
                        and not acting_handler
                        and not transcript.get("archived_at")
                        and len(transcript["entries"]) >= 75
                    ):
                        # Keep catch-up separate from the native context used by AI turns.
                        visible = {e["id"] for e in transcript["entries"]}
                        earlier = [
                            e
                            for e in setup.records.unread_page(viewer, match[1])
                            if e["id"] not in visible
                        ]
                        if earlier:
                            transcript["earlier_unread"] = earlier
                    if campaign.scene_replies is not None and not transcript.get("archived_at"):
                        transcript["campaign_replies"] = campaign.scene_replies.view(
                            viewer, match[1]
                        )
                    self.send_json(HTTPStatus.OK, transcript)
                except SignInError as error:
                    self.send_json(error.status, {"error": str(error)})
                except WorkflowError as error:
                    self.send_json(HTTPStatus.FORBIDDEN, {"error": str(error)})
            elif match := COMMUNICATION_ROUTE.fullmatch(path):
                try:
                    _, viewer = self.session()
                    self.send_json(HTTPStatus.OK, setup.communication(viewer, match[1]))
                except SignInError as error:
                    self.send_json(error.status, {"error": str(error)})
                except WorkflowError as error:
                    self.send_json(HTTPStatus.FORBIDDEN, {"error": str(error)})
            elif path == "/api/mission-offers":
                try:
                    label, viewer = self.session()
                    self.send_json(
                        HTTPStatus.OK,
                        MissionDesk(service).view(viewer, label, lifecycle=bound_roster),
                    )
                except SignInError as error:
                    self.send_json(error.status, {"error": str(error)})
                except WorkflowError as error:
                    self.send_json(HTTPStatus.FORBIDDEN, {"error": str(error)})
            else:
                self.send_json(HTTPStatus.NOT_FOUND, {"error": "Not found."})

        def do_POST(self):
            self.maintenance_request(self.post_request)

        def post_request(self):
            self.selected_session = None
            self.handler_operator = None
            expected_origin = discord.config.origin if discord else self.server.origin
            origin = self.headers.get("Origin")
            approved = origin == expected_origin or (
                rehearsal_origin is not None and origin == rehearsal_origin
            )
            if (
                not discord and self.headers.get("Host") != self.server.origin_host
            ) or not approved:
                self.send_json(
                    HTTPStatus.FORBIDDEN,
                    {"error": "Only the configured Activity origin may submit changes."},
                )
                return
            request_path = urlsplit(self.path)
            path = request_path.path
            if path == "/api/activity/presence" and maintenance:
                self.presence_action()
                return
            if path in ("/api/discord/challenge", "/api/discord/session"):
                self.track_view(provisional=True)
                self.sign_in(path)
                return
            self.track_view()
            try:
                campaign = self.campaign_context(request_path.query)
                self.session()
            except SignInError as error:
                self.send_access_error(error)
                return
            except WorkflowError as error:
                self.send_json(HTTPStatus.FORBIDDEN, {"error": str(error)})
                return
            with campaign.work_lock if campaign.managed else nullcontext():
                if campaign.retired:
                    self.send_json(
                        HTTPStatus.GONE,
                        {"error": campaign.retired},
                    )
                    return
                try:
                    self.activate_handler_desk(request_path, campaign)
                except WorkflowError as error:
                    self.send_json(
                        HTTPStatus.CONFLICT, {"error": str(error), "handler_control_changed": True}
                    )
                    return
                guard = nullcontext()
                if self.handler_operator:
                    control = HandlerControl(campaign.setup.store)

                    def require_controller(connection):
                        if not control.allows(connection, self.handler_operator):
                            raise WorkflowError(
                                "The Handler assignment changed. Return to pilot view."
                            )

                    guard = control.store.source_guard(require_controller)
                with guard:
                    # These routes have durable claims and revalidate the source at commit.
                    # Keep other native writes under their existing serialization.
                    action = path.rsplit("/", 1)[-1]
                    if campaign.managed and action in {
                        "room-end",
                        "session-zero-bible-retry",
                        "plan-generate",
                        "activity-review-run",
                    }:
                        token = provider_window.set(campaign.provider_exchange)
                        try:
                            self.post_activity(request_path, campaign, self.session())
                        finally:
                            provider_window.reset(token)
                    else:
                        self.post_activity(request_path, campaign, self.session())

        def post_activity(self, request_path, campaign, session):
            path = request_path.path
            service, setup, battlefield = (
                campaign.service,
                campaign.setup,
                campaign.battlefield,
            )
            handler = setup.handler

            def track_post(channel, key, *, choice_id=None):
                return human_post(
                    posts_gate if campaign.managed else None,
                    setup,
                    session[1],
                    handler_mode=(
                        bool(self.handler_operator)
                        or (
                            session[1] == handler
                            and not self.in_pilot_workspace(request_path, setup, session[1])
                        )
                    ),
                    channel=channel,
                    key=key,
                    rejected=rejected_post,
                    committed=lambda: native_post_committed(
                        setup, channel, key, session[1].user_id, choice_id=choice_id
                    ),
                )

            if path == TEXT_DRAFT_PATH and setup.records:
                try:
                    data = self.read_object(512 * 1024, {"fields"})
                    fields = setup.records.save_text_drafts(session[1], data["fields"])
                    self.send_json(HTTPStatus.OK, {"fields": fields})
                except (TypeError, ValueError):
                    self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid draft text."})
                except WorkflowError as error:
                    self.send_json(HTTPStatus.CONFLICT, {"error": str(error)})
                return
            if campaign.managed and (match := SCENE_READ_ROUTE.fullmatch(path)):
                try:
                    data = self.read_object(128, {"through"})
                    through = data["through"]
                    if type(through) is not int or not 0 < through < 2**53:
                        raise ValueError
                    viewer = session[1]
                    setup.check_room(viewer, match[1])
                    entry = setup.records.mark_scene_read(
                        viewer,
                        match[1],
                        through,
                        next_only=parse_qs(request_path.query).get("next") == ["1"],
                    )
                    self.send_json(HTTPStatus.OK, {"through": entry})
                except WorkflowError:
                    self.send_json(
                        HTTPStatus.FORBIDDEN, {"error": "This scene entry is unavailable."}
                    )
                except (TypeError, ValueError):
                    self.send_json(
                        HTTPStatus.BAD_REQUEST, {"error": "Choose a scene entry to read."}
                    )
                return
            if campaign.managed and path in (
                FACILITATORS_PATH,
                IMPERSONATE_PATH,
                IMPERSONATE_PLAY_PATH,
            ):
                try:
                    viewer = session[1]
                    key = self.headers.get("Idempotency-Key", "")
                    if not KEY.fullmatch(key):
                        raise ValueError("Use the current filing.")
                    if path == FACILITATORS_PATH:
                        data = self.read_object(16384, {"revision", "members"})
                        revision, members = data["revision"], data["members"]
                        if (
                            type(revision) is not int
                            or revision < 0
                            or not isinstance(members, list)
                            or not all(
                                isinstance(member, str) and SNOWFLAKE.fullmatch(member)
                                for member in members
                            )
                        ):
                            raise ValueError("Choose current members for the facilitator roster.")
                        result = CampaignFacilitators(setup, campaign_owner(campaign)).change(
                            viewer, key, revision, members
                        )
                    else:
                        plays = path == IMPERSONATE_PLAY_PATH
                        fields = {"step", "data"} if plays else {"text"}
                        data = self.read_object(
                            32768 if plays else 16384, {"room", "character"} | fields
                        )
                        room, character = data["room"], data["character"]
                        if (
                            not isinstance(room, str)
                            or not SCENE_ROOM.fullmatch(room)
                            or not isinstance(character, str)
                            or str(UUID(character)) != character
                        ):
                            raise ValueError("Choose a scene and an eligible character.")
                        portrayals = ScenePortrayal(
                            setup, SCENE, relay_allowed=not director_room("relay")
                        )
                        if plays:
                            handler_mode = parse_qs(request_path.query).get("perspective") == [
                                "handler"
                            ]
                            result = portrayals.perform_play(
                                viewer,
                                key,
                                room,
                                character,
                                data["step"],
                                data["data"],
                                handler_mode=handler_mode,
                            )
                        else:
                            result = portrayals.post(viewer, key, room, character, data["text"])
                    self.send_json(HTTPStatus.OK, result)
                except (TypeError, ValueError):
                    message = (
                        "Choose current members."
                        if path == FACILITATORS_PATH
                        else "Use the fields from the current AI pilot’s Play form."
                        if path == IMPERSONATE_PLAY_PATH
                        else "Choose a scene and an eligible character."
                    )
                    self.send_json(HTTPStatus.BAD_REQUEST, {"error": message})
                except WorkflowError as error:
                    self.send_json(HTTPStatus.CONFLICT, {"error": str(error)})
                return
            if campaign.managed and path == SCENE_UPDATE_SETTINGS:
                try:
                    if not self.can_manage_scene_updates(setup, session[1]):
                        self.send_json(
                            HTTPStatus.FORBIDDEN,
                            {"error": "The facilitator can configure scene notifications."},
                        )
                        return
                    data = self.read_object(256)
                    result = scene_updates.save(setup.store.campaign_id, data)
                    scene_updates.observe_rolls(setup)
                    self.send_json(HTTPStatus.OK, result)
                except WorkflowError as error:
                    self.send_json(HTTPStatus.CONFLICT, {"error": str(error)})
                except (TypeError, ValueError):
                    self.send_json(
                        HTTPStatus.BAD_REQUEST,
                        {"error": "Use the current settings and a valid IANA time zone."},
                    )
                return
            if deferred := HANDLER_DEFERRED_ROUTE.fullmatch(path):
                queue = campaign.deferred_plays.get(deferred[1])
                if queue is None:
                    self.send_json(
                        HTTPStatus.NOT_FOUND, {"error": "Handler activity is unavailable."}
                    )
                    return
                try:
                    key = self.headers.get("Idempotency-Key", "")
                    if not KEY.fullmatch(key):
                        raise ValueError("Use the current Handler approval.")
                    limit = 32768 if deferred[1] == "sensors" else 8192
                    result = queue.perform(session[1], deferred[2], key, self.read_object(limit))
                    self.send_json(HTTPStatus.OK, result)
                except (TypeError, ValueError):
                    self.send_json(
                        HTTPStatus.BAD_REQUEST, {"error": "Use the current Handler approval."}
                    )
                except WorkflowError as error:
                    self.send_json(HTTPStatus.CONFLICT, {"error": str(error)})
                return
            if selection := HANDLER_SELECTION.fullmatch(path):
                queue = campaign.handler_selection(selection[1])
                if queue is None:
                    self.send_json(
                        HTTPStatus.NOT_FOUND,
                        {"error": f"Handler {selection[1]} is unavailable."},
                    )
                    return
                try:
                    key = self.headers.get("Idempotency-Key", "")
                    if not KEY.fullmatch(key):
                        raise ValueError("Use the current signed disclosure.")
                    viewer = session[1]
                    identity = queue.resource(selection[2], viewer)
                    result = queue.perform(viewer, identity, key, self.read_object(512))
                    self.send_json(HTTPStatus.OK, result)
                except (TypeError, ValueError):
                    self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Use the current disclosure."})
                except WorkflowError as error:
                    self.send_json(HTTPStatus.CONFLICT, {"error": str(error)})
                return
            if path == HANDLER_ACTIVITY_POLICY or (
                shared_room := HANDLER_ACTIVITY_ROOM.fullmatch(path)
            ):
                if campaign.ordinary_handler is None:
                    self.send_json(
                        HTTPStatus.NOT_FOUND, {"error": "Handler activity is unavailable."}
                    )
                    return
                try:
                    data = self.read_object(512)
                    value = (
                        campaign.ordinary_handler.configure(session[1], data)
                        if path == HANDLER_ACTIVITY_POLICY
                        else campaign.shared_handler.consent(session[1], shared_room[1], data)
                    )
                    self.send_json(HTTPStatus.OK, value)
                except (TypeError, ValueError):
                    self.send_json(
                        HTTPStatus.BAD_REQUEST, {"error": "Use the current Handler setting."}
                    )
                except WorkflowError as error:
                    self.send_json(HTTPStatus.CONFLICT, {"error": str(error)})
                return
            if campaign.managed and path in (
                SCENE_WORK_PATH + "/ask",
                SCENE_WORK_PATH + "/draft",
                SCENE_WORK_PATH + "/resolve",
            ):
                try:
                    viewer = session[1]
                    key = self.headers.get("Idempotency-Key", "")
                    if not KEY.fullmatch(key):
                        raise ValueError("Use the current scene filing.")
                    data = self.read_object(16384)
                    operation = path.rsplit("/", 1)[-1]
                    if operation == "ask":
                        handler = None
                        flags = data.keys() & {ORDINARY_HANDLER_CONSENT, HANDLER_ESCALATION_CONSENT}
                        escalation = HANDLER_ESCALATION_CONSENT in flags
                        if flags:
                            if len(flags) != 1 or data.pop(next(iter(flags))) is not True:
                                raise ValueError("Opt in to one exact Handler response.")
                            handler = campaign.ordinary_handler
                            if handler is None:
                                raise WorkflowError("Handler activity is unavailable.")
                        result = setup.scene_work.request_reply(
                            viewer, key, data, private_handler=handler, escalation=escalation
                        )
                    else:
                        identity, revision = data.get("id"), data.get("revision")
                        if (
                            not isinstance(identity, str)
                            or not WORK_ID.fullmatch(identity)
                            or (type(revision) is not int or revision < 0)
                        ):
                            raise ValueError("Choose a current scene filing.")
                        if operation == "draft":
                            if (
                                data.keys() != {"id", "revision", "voice"}
                                or data["voice"] not in VOICES
                            ):
                                raise ValueError("Choose a selected voice.")
                            trial = self.ai_provider(campaign, viewer)
                            if not campaign.reviewed_director.ai_enabled():
                                raise WorkflowError("AI assistance is off for this campaign.")

                            def generate(voice, instructions, packet, result_type):
                                return trial.generate_scene_text(
                                    setup.store,
                                    voice,
                                    instructions,
                                    packet,
                                    result_type,
                                )

                            result = setup.scene_work.draft(
                                viewer, key, identity, revision, data["voice"], generate
                            )
                        else:
                            if data.keys() != {"id", "revision", "action", "texts"} or (
                                data["action"] not in ("file", "close", "withdraw")
                                or not isinstance(data["texts"], dict)
                                or (data["action"] != "file" and data["texts"])
                            ):
                                raise ValueError("Use the current review form.")
                            result = setup.scene_work.resolve(
                                viewer,
                                key,
                                identity,
                                revision,
                                data["action"],
                                data["texts"],
                            )
                            if issuer := result.pop("issuer", None):
                                creator = replace(
                                    viewer, user_id=int(issuer), is_administrator=False
                                )
                                if result.get("invitations"):
                                    result["invitations"] = [
                                        self.queue_notice(
                                            "scene_invite", setup, creator, invitation
                                        )
                                        for invitation in result["invitations"]
                                    ]
                    self.send_json(HTTPStatus.OK, result)
                except SignInError as error:
                    self.send_access_error(error)
                except WorkflowError as error:
                    self.send_json(HTTPStatus.CONFLICT, {"error": str(error)})
                except (TypeError, ValueError, UnicodeError):
                    self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Use the current scene form."})
                return
            if campaign.managed and (match := AI_PILOT_ENROLLMENT.fullmatch(path)):
                try:
                    key = self.headers.get("Idempotency-Key", "")
                    data = self.read_object(32768, {"step", "payload"})
                    if not KEY.fullmatch(key) or not isinstance(data["payload"], dict):
                        raise ValueError
                    intake, owner = self.ai_pilot_intake(campaign), int(match[1])
                    viewer = session[1]
                    step = data["step"]
                    if not isinstance(step, str):
                        raise ValueError
                    with campaign.enrollment_lock:
                        if step == "register" and not data["payload"]:
                            record = intake.register(viewer, "ai-pilot:" + key, owner)
                            setup.bot_enrollment.reconcile(owner=owner)
                        elif step in AI_PILOT_STEPS or step in AI_PILOT_BOND_STEPS:
                            starting_bond = step in AI_PILOT_BOND_STEPS
                            with setup.store.engine.connect() as c:
                                actor = intake.actor(c, viewer, owner, enrolling=starting_bond)
                            with setup.store.source_guard(
                                lambda c: intake.actor(c, viewer, owner, enrolling=starting_bond)
                            ):
                                if step in ("review", "activate"):
                                    setup.bot_enrollment.reconcile(owner=owner)
                                record = setup.perform(
                                    actor, "ai-pilot:" + key, step, data["payload"]
                                )
                            if step == "bond":
                                record = self.queue_notice("bond", setup, actor, record)
                        else:
                            raise ValueError
                    self.send_json(HTTPStatus.OK, record)
                except EnrollmentInputError as error:
                    self.send_json(
                        HTTPStatus.CONFLICT if error.conflict else HTTPStatus.BAD_REQUEST,
                        {"error": str(error), "fields": error.fields},
                    )
                except SignInError as error:
                    self.send_access_error(error)
                except WorkflowError as error:
                    self.send_json(HTTPStatus.CONFLICT, {"error": str(error)})
                except (TypeError, ValueError, UnicodeError):
                    self.send_json(
                        HTTPStatus.BAD_REQUEST,
                        {"error": "Use the current AI Pilot enrollment form."},
                    )
                return
            if campaign.managed and path in (HANDLER_CONTROL_PATH, HANDLER_SPEECH_PATH):
                try:
                    key = self.headers.get("Idempotency-Key", "")
                    if not KEY.fullmatch(key):
                        raise ValueError
                    if path == HANDLER_CONTROL_PATH:
                        owner = campaign_owner(campaign)
                        if session[1].user_id != owner:
                            raise SignInError(
                                HTTPStatus.FORBIDDEN,
                                "Only the campaign owner can change the Handler controller.",
                            )
                        data = self.read_object(1024, {"revision", "controller"})
                        if (
                            type(data["revision"]) is not int
                            or data["revision"] < 0
                            or not isinstance(data["controller"], str)
                            or not SNOWFLAKE.fullmatch(data["controller"])
                        ):
                            raise ValueError
                        result = HandlerControl(setup.store).change(
                            session[1],
                            "activity-handler-control:" + key,
                            data["revision"],
                            int(data["controller"]),
                            owner=owner,
                        )
                    else:
                        data = self.read_object(8192)
                        if (
                            data.keys() == {"room", "text"}
                            and isinstance(data["room"], str)
                            and re.fullmatch(r"relay|[0-9a-f]{16}", data["room"])
                        ):
                            result = self.handler_speech(
                                campaign,
                                session[1],
                                key,
                                data["text"],
                                room=data["room"],
                                acting=parse_qs(request_path.query).get("perspective")
                                == ["handler"],
                            )
                        elif data.keys() == {"review", "text"} and isinstance(data["review"], str):
                            result = self.handler_speech(
                                campaign,
                                session[1],
                                key,
                                data["text"],
                                review=str(UUID(data["review"])),
                            )
                        else:
                            raise ValueError
                    self.send_json(HTTPStatus.OK, result)
                except SignInError as error:
                    self.send_json(error.status, {"error": str(error)})
                except WorkflowError as error:
                    self.send_json(HTTPStatus.CONFLICT, {"error": str(error)})
                except (TypeError, ValueError, UnicodeError):
                    self.send_json(
                        HTTPStatus.BAD_REQUEST, {"error": "Use the current Handler form."}
                    )
                return
            if path == INITIAL_HANDLER_PATH and campaign.managed:
                try:
                    self.send_json(HTTPStatus.OK, self.file_initial_handler(campaign, session[1]))
                except SignInError as error:
                    self.send_access_error(error)
                except WorkflowError as error:
                    self.send_json(HTTPStatus.CONFLICT, {"error": str(error)})
                except (TypeError, ValueError, UnicodeError):
                    self.send_json(
                        HTTPStatus.BAD_REQUEST, {"error": "Use the current Handler picker."}
                    )
                return
            if path == CORE_REPLY_PATH:
                from girlframe.ai.model_transport import ModelUnavailable

                try:
                    core_director = campaign.reviewed_director or fixture_director
                    if (
                        core_director is None
                        or core_director.core_replies is None
                        or core_director.session.store.campaign_id != service.store.campaign_id
                    ):
                        raise WorkflowError("AI Core replies are unavailable in this campaign.")
                    data = self.read_object(1024, {"id", "revision"})
                    if (
                        not isinstance(data["id"], str)
                        or not 0 < len(data["id"]) <= 80
                        or type(data["revision"]) is not int
                        or data["revision"] < 0
                    ):
                        raise ValueError
                    self.send_json(
                        HTTPStatus.OK,
                        core_director.core_replies.draft(session[1], data["id"], data["revision"]),
                    )
                except ModelUnavailable:
                    self.send_json(
                        HTTPStatus.SERVICE_UNAVAILABLE,
                        {"error": "The Core AI is unavailable. You can write the reply yourself."},
                    )
                except WorkflowError as error:
                    self.send_json(HTTPStatus.CONFLICT, {"error": str(error)})
                except (TypeError, ValueError):
                    self.send_json(
                        HTTPStatus.BAD_REQUEST, {"error": "Open the current private neural reply."}
                    )
                return
            if path == CAMPAIGN_SAFETY_PATH:
                try:
                    key = self.headers.get("Idempotency-Key", "")
                    data = self.read_object(256, {"pause", "revision"})
                    if (
                        not KEY.fullmatch(key)
                        or type(data["pause"]) is not bool
                        or type(data["revision"]) is not int
                        or data["revision"] < 0
                    ):
                        raise ValueError
                    self.send_json(
                        HTTPStatus.OK,
                        CampaignLedger(service.store).safety(
                            session[1], key, data["revision"], pause=data["pause"]
                        ),
                    )
                except (TypeError, ValueError, UnicodeError):
                    self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Refresh the safety form."})
                except WorkflowError as error:
                    self.send_json(HTTPStatus.CONFLICT, {"error": str(error)})
                return
            if bound_roster and path in (INTAKE_RULINGS_PATH, CORE_SETUP_PATH):
                try:
                    key = self.headers.get("Idempotency-Key", "")
                    if not KEY.fullmatch(key):
                        raise ValueError("Use the current intake form.")
                    intake = self.intake(campaign, session[1])
                    data = self.read_object(32768)
                    if path == INTAKE_RULINGS_PATH:
                        with campaign.enrollment_lock:
                            result = intake.file_ruling(self.desk_command_key(key), data)
                            setup.bot_enrollment.reconcile()
                    else:
                        result = intake.file_core(key, data)
                    self.send_json(HTTPStatus.OK, result)
                except (TypeError, ValueError) as error:
                    self.send_json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
                except WorkflowError as error:
                    self.send_json(HTTPStatus.CONFLICT, {"error": str(error)})
                return
            if path == START_FRESH_PATH:
                try:
                    self.send_json(HTTPStatus.ACCEPTED, self.start_fresh(campaign, session[1]))
                except SignInError as error:
                    self.send_access_error(error)
                except CampaignBindingError as error:
                    self.send_json(HTTPStatus.CONFLICT, {"error": str(error)})
                except (TypeError, ValueError) as error:
                    self.send_json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
                except (
                    OSError,
                    RuntimeError,
                    WorkflowError,
                    sqlite3.Error,
                    sa.exc.SQLAlchemyError,
                ):
                    self.send_json(
                        HTTPStatus.SERVICE_UNAVAILABLE,
                        {
                            "error": (
                                "Campaign reset could not complete. "
                                "Reopen the Activity to check the current campaign."
                            )
                        },
                    )
                return
            if path == "/api/director-trial" and (director or campaign.training):
                try:
                    key = self.headers.get("Idempotency-Key", "")
                    if not KEY.fullmatch(key):
                        raise ValueError
                    data = self.read_object(32768)
                    self.send_json(
                        HTTPStatus.OK,
                        (director or campaign.training).perform(session[1], key, data),
                    )
                except (TypeError, ValueError, UnicodeError):
                    self.send_json(
                        HTTPStatus.BAD_REQUEST,
                        {"error": "Review the trial form and its required fields."},
                    )
                except WorkflowError as error:
                    self.send_json(HTTPStatus.CONFLICT, {"error": str(error)})
                return
            if campaign.managed and path == SPECIALIST_WORK_PATH:
                try:
                    key = self.headers.get("Idempotency-Key", "")
                    if not KEY.fullmatch(key):
                        raise ValueError
                    result = SpecialistWork(setup.game, setup.handler_rooms()).write(
                        session[1], self.desk_command_key(key), self.read_object(16384)
                    )
                    self.send_json(HTTPStatus.OK, result)
                except (TypeError, ValueError):
                    self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Use the specialist form."})
                except WorkflowError as error:
                    self.send_json(HTTPStatus.CONFLICT, {"error": str(error)})
                return
            if campaign.managed and (match := FACILITATOR_ROUTE.fullmatch(path)):
                try:
                    key = self.headers.get("Idempotency-Key", "")
                    if not KEY.fullmatch(key):
                        raise ValueError
                    viewer = session[1]
                    reviews = FacilitatorService(setup.game)
                    if match[1] is None:
                        data = self.read_object(
                            8192, {"room", "source", "rule", "revision", "reason"}
                        )
                        if (
                            type(data["revision"]) is not int
                            or any(
                                not isinstance(data[field], str)
                                for field in ("room", "source", "rule", "reason")
                            )
                            or not 1 <= len(data["reason"].strip()) <= 1200
                        ):
                            raise ValueError
                        room_plays = setup.room_plays(viewer, data["room"])
                        kind, _, source = data["source"].partition(":")
                        result = reviews.request(
                            viewer,
                            key,
                            room_plays.channel,
                            kind,
                            source,
                            data["rule"],
                            data["revision"],
                            data["reason"].strip(),
                            shared=True,
                        )
                    else:
                        data = self.read_object(
                            8192, {"revision", "game_revision", "operation", "text", "adapter"}
                        )
                        if (
                            any(
                                type(data[field]) is not int
                                for field in ("revision", "game_revision")
                            )
                            or any(
                                not isinstance(data[field], str)
                                for field in ("operation", "text", "adapter")
                            )
                            or len(data["text"]) > 1200
                        ):
                            raise ValueError
                        result = reviews.change(
                            viewer,
                            key,
                            str(UUID(match[1])),
                            data["revision"],
                            data["game_revision"],
                            data["operation"],
                            data["text"],
                            adapter=data["adapter"],
                        )
                    self.send_json(HTTPStatus.OK, result)
                except (TypeError, ValueError, UnicodeError):
                    self.send_json(
                        HTTPStatus.BAD_REQUEST,
                        {"error": "Use the current facilitator review form."},
                    )
                except WorkflowError as error:
                    self.send_json(HTTPStatus.CONFLICT, {"error": str(error)})
                return
            if (
                campaign.managed
                and (match := SETUP_ROUTE.fullmatch(path))
                and (match[1] in SETUP_WRITE or match[1].startswith("time-"))
                and match[2] is None
            ):
                try:
                    key = self.headers.get("Idempotency-Key", "")
                    if not KEY.fullmatch(key):
                        raise ValueError
                    data = self.read_object(SETUP_WRITE_LIMITS.get(match[1], 16384))
                    if (
                        match[1] == "session-zero-briefing-offer"
                        and data.get("enable_ai") is True
                        and not paired_ai_ready(campaign)
                    ):
                        raise WorkflowError(
                            "Configure both the Handler and Director models before enabling them."
                        )
                    route, viewer = match[1], session[1]
                    adapter, scene = campaign_opening(campaign, route)
                    if route in INTRO_WRITES | {
                        "session-zero-open",
                        "session-zero-post",
                        "session-zero-advance",
                    }:
                        lock = (
                            nullcontext()
                            if route
                            in {
                                "session-zero-intro-draft",
                                "session-zero-day-proposal",
                                "session-zero-bible-retry",
                            }
                            else campaign.enrollment_lock
                        )
                        with (
                            lock,
                            (
                                track_post("intro-post", key)
                                if route == "session-zero-post"
                                else nullcontext()
                            ),
                        ):
                            result = introduction_flow(campaign, adapter).perform(
                                viewer,
                                key,
                                route,
                                data,
                                lambda saved: adapter.write(viewer, key, scene, route, saved),
                            )
                        recipients = result.pop("notice_recipients", ())
                        if recipients:
                            notice = self.queue_notice(
                                "introduction",
                                setup,
                                viewer,
                                {"id": result["room"], "recipients": recipients},
                            )
                            if token := notice.get("dm_receipt"):
                                result["dm_receipt"] = token
                    elif route == "session-zero-plan-vote":
                        with campaign.enrollment_lock:
                            result = adapter.write(viewer, key, scene, route, data)
                            if data["approve"]:
                                intake = AIPilotIntake(adapter.session_zero.service)
                                with setup.store.engine.connect() as c:
                                    owners = intake.registered(c).intersection(
                                        intake.seats(intake.zero._latest(c))
                                    )
                                for owner in sorted(owners):
                                    setup.bot_enrollment.reconcile(owner=owner)
                    elif route in {
                        "session-zero-status-order",
                        "session-zero-wing-placement",
                        "session-zero-ai-pilot-remove",
                    }:
                        with campaign.enrollment_lock:
                            result = adapter.write(viewer, key, scene, route, data)
                    else:
                        result = adapter.write(viewer, key, scene, route, data)
                    self.send_json(HTTPStatus.OK, result)
                except (TypeError, ValueError, UnicodeError):
                    self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid setup command."})
                except WorkflowError as error:
                    self.send_json(HTTPStatus.CONFLICT, {"error": str(error)})
                return
            if path in ("/api/activity/ai-settings", "/api/activity/ai-models"):
                try:
                    key = self.headers.get("Idempotency-Key", "")
                    if not KEY.fullmatch(key):
                        raise ValueError
                    if path == "/api/activity/ai-models":
                        provider = self.ai_provider(campaign, session[1])
                        data = self.read_object(1024)
                        if data.keys() not in (
                            {"models", "revision"},
                            {"models", "revision", "limits"},
                        ):
                            raise ValueError
                        provider.save_models(campaign.reviewed_director, session[1], key, data)
                        campaign.reviewed_director = provider.adapter(
                            setup.game,
                            opening_channel=SCENE,
                            setup=setup,
                            battlefield=campaign.battlefield,
                        )
                    else:
                        data = self.read_object(1024, {"enabled", "revision"})
                        if (
                            type(data["enabled"]) is not bool
                            or type(data["revision"]) is not int
                            or data["revision"] < 0
                        ):
                            raise ValueError
                        if not data["enabled"] and (
                            campaign.ai_trial is None or campaign.reviewed_director is None
                        ):
                            observer, reviewer = self.unconfigured_ai_policy(campaign, session[1])
                            observer.configure_activity(reviewer, key, data["revision"], False)
                        else:
                            self.ai_provider(campaign, session[1])
                            campaign.reviewed_director.write(
                                session[1], key, "", "activity-policy-save", data
                            )
                    self.send_json(HTTPStatus.OK, self.ai_setup(campaign, session[1]))
                except SignInError as error:
                    self.send_access_error(error)
                except WorkflowError as error:
                    self.send_json(HTTPStatus.CONFLICT, {"error": str(error)})
                except (TypeError, ValueError, UnicodeError):
                    self.send_json(
                        HTTPStatus.BAD_REQUEST,
                        {"error": "Use a current revision, valid model IDs and bounded limits."},
                    )
                return
            if path == "/api/activity/ai-provider":
                try:
                    provider = self.ai_provider(campaign, session[1])
                    key = self.headers.get("Idempotency-Key", "")
                    data = self.read_object(1024, {"role"})
                    if not KEY.fullmatch(key) or not isinstance(data["role"], str):
                        raise ValueError
                    if not campaign.reviewed_director.ai_enabled():
                        self.send_json(
                            HTTPStatus.CONFLICT,
                            {"error": "Enable AI assistance before checking the connection."},
                        )
                        return
                    outcome = provider.check(data["role"], key)
                    self.send_json(HTTPStatus.OK, {"result": outcome, **provider.status()})
                except SignInError as error:
                    self.send_json(error.status, {"error": str(error)})
                except WorkflowError:
                    self.send_json(
                        HTTPStatus.FORBIDDEN, {"error": "AI provider controls are unavailable."}
                    )
                except (TypeError, ValueError, UnicodeError):
                    self.send_json(
                        HTTPStatus.BAD_REQUEST,
                        {"error": "Select an enabled role and a new check key."},
                    )
                return
            adapter = campaign.reviewed_director or (
                fixture_director if campaign is default else None
            )
            if (match := DIRECTOR_ROUTE.fullmatch(path)) and match[3] is None:
                if adapter is None:
                    self.send_json(HTTPStatus.NOT_FOUND, {"error": "Scene work is unavailable."})
                    return
                try:
                    key = self.headers.get("Idempotency-Key", "")
                    if not KEY.fullmatch(key):
                        raise ValueError
                    data = self.read_object(SETUP_WRITE_LIMITS.get(match[2], 16384))
                    player_input = (
                        match[2] == "input"
                        and data.get("speaker") == "pilot"
                        and data.get("classification") != "ooc"
                    )
                    with track_post("director-input", key) if player_input else nullcontext():
                        value = adapter.write(session[1], key, match[1], match[2], data)
                    self.send_json(HTTPStatus.OK, value)
                except (TypeError, ValueError, UnicodeError):
                    self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid scene command."})
                except WorkflowError as error:
                    self.send_json(HTTPStatus.CONFLICT, {"error": str(error)})
                return
            if match := COMMUNICATION_ROUTE.fullmatch(path):
                try:
                    key = self.headers.get("Idempotency-Key", "")
                    if not KEY.fullmatch(key):
                        raise ValueError
                    request = self.read_object(8192, {"text"})
                    with track_post("communication", key):
                        receipt = setup.communication(
                            session[1], match[1], message=(key, request["text"])
                        )
                    recipient = receipt.pop("notice_recipient", None)
                    if recipient:
                        notice = self.queue_notice(
                            "communication",
                            setup,
                            session[1],
                            {"id": str(receipt["entry"]), "recipient": recipient},
                        )
                        if token := notice.get("dm_receipt"):
                            receipt["dm_receipt"] = token
                    self.send_json(HTTPStatus.OK, receipt)
                except (TypeError, ValueError, UnicodeError):
                    self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid message."})
                except WorkflowError as error:
                    self.send_json(HTTPStatus.CONFLICT, {"error": str(error)})
                return
            if path == "/api/mission-desk" and bound_roster:
                try:
                    key = self.headers.get("Idempotency-Key", "")
                    if not KEY.fullmatch(key):
                        raise ValueError
                    data = self.read_object(16384)
                    receipt = MissionDesk(service).perform(
                        session[1], self.desk_command_key(key), data
                    )
                    if data.get("action") == "offer":
                        receipt = self.queue_notice("mission", service, session[1], receipt)
                    self.send_json(HTTPStatus.OK, receipt)
                except (TypeError, ValueError, UnicodeError):
                    self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid mission fields."})
                except WorkflowError as error:
                    self.send_json(HTTPStatus.CONFLICT, {"error": str(error)})
                return
            handler_steps = {"/api/player-setup/off-duty-followup"}
            handler_steps.add("/api/player-setup/scene-cancel")
            if campaign.managed:
                handler_steps.update(
                    ("/api/player-setup/artwork", "/api/player-setup/artwork-upload")
                )
            if director:
                handler_steps.update(
                    ("/api/player-setup/keep-choice", "/api/player-setup/scene-choice")
                )
            if bound_roster:
                handler_steps.update(
                    (
                        "/api/player-setup/scene-beneath-work",
                        "/api/player-setup/scene-specialist",
                        "/api/player-setup/scene-orders",
                        "/api/player-setup/career-status",
                        "/api/player-setup/creation-choice",
                    )
                )
            if bound_roster:
                handler_steps.update(
                    ("/api/player-setup/keep-choice", "/api/player-setup/scene-choice")
                )
                handler_plays = {"/api/player-setup/" + step for step in HANDLER_PLAY_STEPS}
                if path in handler_plays and session[1] != handler:
                    self.send_json(
                        HTTPStatus.FORBIDDEN,
                        {"error": "This operation is reserved for the Handler."},
                    )
                    return
                handler_steps.update(handler_plays | {"/api/player-setup/handler-punishment"})
            if campaign.managed:
                handler_steps.update(
                    (
                        "/api/player-setup/room-post",
                        "/api/player-setup/room-end",
                        "/api/player-setup/room-suggest-close",
                        "/api/player-setup/pilot-comms-settings",
                        "/api/player-setup/campaign-replies",
                    )
                )
            battle = BATTLEFIELD_ROUTE.fullmatch(path) if battlefield else None
            native = isinstance(battlefield, PrivateBattlefield)
            pilot_mode = self.in_pilot_workspace(request_path, setup, session[1])
            if (
                session[1] == handler
                and not pilot_mode
                and path not in handler_steps
                and not (native and battle)
            ):
                self.send_json(
                    HTTPStatus.FORBIDDEN,
                    {"error": "This operation is reserved for pilots."},
                )
                return
            if battle:
                try:
                    command_key = self.headers.get("Idempotency-Key", "")
                    if not KEY.fullmatch(command_key):
                        raise ValueError
                    command = battle[1]
                    key = self.desk_command_key(command_key)
                    data = self.read_object(8192)
                    if command in ("pilot-settings", "pilot-cue"):
                        comms = campaign.pilot_comms
                        if not native or comms is None:
                            raise WorkflowError("Battlefield AI Pilot comms are unavailable.")
                        if command == "pilot-settings":
                            value = comms.configure(
                                session[1], key, data | {"target": "battlefield"}
                            )
                        else:
                            with track_post("battlefield-cue", key):
                                value = comms.battlefield_cue(session[1], key, data)
                    else:
                        post = nullcontext()
                        answer = data.get("answer")
                        if native and isinstance(answer, dict):
                            if (
                                command == "frame-work"
                                and data.get("action") == "janus_mind"
                                and answer.get("operation") == "send"
                            ):
                                post = track_post("neural-message", key)
                            elif command == "choice" and isinstance(data.get("id"), str):
                                choices = tables.m2["m2_choices"].c
                                with setup.store.engine.connect() as connection:
                                    kind = connection.scalar(
                                        sa.select(choices.kind).where(
                                            choices.campaign_id == setup.store.campaign_id,
                                            choices.id == data["id"],
                                            choices.actor_id == str(session[1].user_id),
                                        )
                                    )
                                options = answer.get("options")
                                if kind == "janus_answer" or (
                                    kind == "janus_select"
                                    and isinstance(options, list)
                                    and "question" in options
                                ):
                                    post = track_post("neural-choice", key, choice_id=data["id"])
                        with post:
                            value = battlefield.perform(
                                DRILL_OPPONENT
                                if not native and session[1] == OTHER
                                else session[1],
                                key,
                                command,
                                data,
                            )
                    self.send_json(HTTPStatus.OK, value)
                except (TypeError, ValueError):
                    self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid battlefield fields."})
                except WorkflowError as error:
                    self.send_json(HTTPStatus.CONFLICT, {"error": str(error)})
                return
            if path.startswith("/api/player-setup/"):
                try:
                    key = self.headers.get("Idempotency-Key", "")
                    if not KEY.fullmatch(key):
                        raise ValueError
                    key = self.desk_command_key(key)
                    step = path.rsplit("/", 1)[1]
                    data = self.read_object(
                        UPLOAD_BODY_LIMIT
                        if step == "artwork-upload"
                        else DIRECTION_EDIT_LIMIT
                        if step == "character-direction"
                        else 32768
                        if step
                        in (
                            "build",
                            "off-duty-followup",
                            "handler-punishment",
                            "scene-beneath-work",
                            "scene-specialist",
                        )
                        else 8192
                    )
                    lock = (
                        campaign.enrollment_lock
                        if bound_roster
                        and step
                        in (
                            "profile",
                            "build",
                            "review",
                            "select-bond",
                            "bond-decision",
                            "bot-enrollment",
                            "activate",
                            "creation-choice",
                            "purge-sheet",
                            "career-status",
                            "share-intel",
                            "room-create",
                            "room-post",
                            "close-question",
                            "campaign-replies",
                            "handler-scene-preference",
                            "pilot-background-settings",
                            "room-suggest-close",
                            "room-end",
                            "scene-invite-decision",
                            "invite-redeem",
                            "artwork",
                            "artwork-upload",
                        )
                        else battlefield.commands
                        if native and step == "enter-scene"
                        else nullcontext()
                    )
                    with lock:
                        if session[1] == handler and step == "room-post" and not pilot_mode:
                            room = data.get("target")
                            if not isinstance(room, str) or not setup.records.introduction_source(
                                room
                            ):
                                raise WorkflowError("Use the scene's Handler controls.")
                        if bound_roster and step in ("review", "activate"):
                            setup.bot_enrollment.reconcile(owner=session[1].user_id)
                        if step == "room-post" and director_room(data.get("target")):
                            if data.keys() != {
                                "target",
                                "text",
                                "fictional_channel",
                                "scene_revision",
                            }:
                                raise ValueError
                            receipt = fixture_director.write(
                                session[1],
                                key,
                                director_scene,
                                "input",
                                {
                                    "expected_scene_revision": data["scene_revision"],
                                    "speaker": "pilot",
                                    "text": data["text"],
                                    "fictional_channel": data["fictional_channel"],
                                },
                            )
                        elif step == "close-question":
                            if campaign.scene_replies is None or self.handler_operator is not None:
                                raise WorkflowError("This question is unavailable.")
                            receipt = campaign.scene_replies.questions.dismiss(
                                session[1], key, data
                            )
                        elif step == "handler-scene-preference":
                            policy = campaign.scene_replies
                            if (
                                policy is None
                                or policy.managed_turns is None
                                or self.handler_operator is not None
                            ):
                                raise WorkflowError("Use your own Pilot seat.")
                            receipt = policy.managed_turns.membership(session[1], data)
                        elif step == "campaign-replies":
                            if campaign.scene_replies is None or self.handler_operator is not None:
                                raise WorkflowError(
                                    "Use the signed facilitator in an enrolled campaign."
                                )
                            receipt = campaign.scene_replies.configure(session[1], key, data)
                        elif step == "pilot-comms-settings" and campaign.pilot_comms is not None:
                            receipt = campaign.pilot_comms.configure(session[1], key, data)
                        elif step == "pilot-background-settings":
                            if campaign.pilot_background is None:
                                raise WorkflowError(
                                    "Background AI Pilots are unavailable in this campaign."
                                )
                            receipt = campaign.pilot_background.configure(session[1], key, data)
                        elif step == "room-post" and data.get("pilot_comms") is True:
                            if (
                                campaign.pilot_comms is None
                                or data.keys()
                                != {"target", "text", "pilot_comms", "scene_revision"}
                                or not isinstance(data["target"], str)
                                or not isinstance(data["text"], str)
                                or type(data["scene_revision"]) is not int
                            ):
                                raise ValueError
                            with track_post("scene-comms", key):
                                receipt = campaign.pilot_comms.post(
                                    session[1],
                                    key,
                                    data["target"],
                                    data["text"].strip(),
                                    data["scene_revision"],
                                ).model_dump(mode="json")
                        elif (
                            step == "room-post"
                            and campaign.scene_replies is not None
                            and (
                                campaign.scene_replies.managed_turns is not None
                                or campaign.pilot_background is not None
                            )
                        ):
                            background = campaign.pilot_background
                            with (
                                track_post("room-post", key),
                                background.floor if background else nullcontext(),
                            ):
                                receipt = campaign.scene_replies.room_post(
                                    session[1], key, data, pilot_mode=pilot_mode
                                )
                        elif step == "room-post" and campaign.pilot_background is not None:
                            with track_post("room-post", key):
                                receipt = campaign.pilot_background.room_post(
                                    session[1], key, data, pilot_mode=pilot_mode
                                )
                        elif (
                            campaign.managed
                            and step == "creation-choice"
                            and data.get("operation") == "mentor"
                        ):
                            viewer = session[1]
                            receipt = setup.enrollment_choices.assign_mentor(
                                viewer,
                                key,
                                data,
                                handler=setup.handler,
                                may_manage=lambda c: self.may_manage_enrollment(
                                    campaign, c, viewer
                                ),
                            )
                        elif campaign.managed and step == "live-bond-ai-response":
                            if data.keys() != {"id"} or not isinstance(data["id"], str):
                                raise ValueError("Open the current AI Pilot Bond record.")
                            identity = str(UUID(data["id"]))
                            receipt = self.ai_bond_response(campaign, session[1], identity, key)
                            receipt["id"] = identity
                        else:
                            room_cue = None
                            if (
                                step == "room-post"
                                and campaign.managed
                                and pilot_worker_enabled
                                and pilot_worker_resolver is not None
                                and live_sol_pilots is None
                                and self.handler_operator is None
                            ):
                                from activity_pilot_room import capture

                                room_cue = partial(capture, campaign, pilot_worker_resolver)
                            with (
                                track_post(step, key)
                                if step in {"room-post", "share-intel"}
                                else nullcontext()
                            ):
                                principal = session[1]
                                if step in ("room-end", "room-suggest-close"):
                                    principal = self.handler_operator or principal
                                receipt = setup.perform(
                                    principal,
                                    key,
                                    step,
                                    data,
                                    pilot_mode=pilot_mode,
                                    room_cue=room_cue,
                                )
                        if bound_roster and step in (
                            "profile",
                            "build",
                            "creation-choice",
                            "select-bond",
                            "bond-decision",
                        ):
                            setup.bot_enrollment.reconcile(owner=session[1].user_id)
                    if step == "room-end":
                        after_scene_close(campaign, self.handler_operator or session[1], receipt)
                    if (
                        step == "live-bond"
                        and receipt.get("ai_target")
                        and not receipt.get("automatic_target")
                    ):
                        try:
                            receipt |= self.ai_bond_response(
                                campaign, session[1], receipt["id"], "initial"
                            )
                        except WorkflowError:
                            # The proposal is already filed; an unavailable model or changed
                            # record leaves the response pending for the authorized party.
                            receipt["ai_status"] = "waiting"
                    if (
                        step == "room-post"
                        and "entry" in receipt
                        and "scene_revision" not in data
                        and len(data["text"].strip()) > 1000
                    ):
                        # Ordinary dialogue accepts 1200. Neither automatic path captures
                        # more than 1000. Retrying this same key returns the same result.
                        receipt = receipt | {"automatic_reply": "too_long"}
                    if step in ("bond", "live-bond", "live-bond-ai-response", "scene-invite"):
                        receipt = self.queue_notice(
                            "live_bond"
                            if step == "live-bond-ai-response"
                            else step.replace("-", "_"),
                            setup,
                            session[1],
                            receipt,
                        )
                    if step == "room-create" and receipt.get("invitations"):
                        receipt["invitations"] = [
                            self.queue_notice("scene_invite", setup, session[1], invite)
                            for invite in receipt["invitations"]
                        ]
                    self.send_json(HTTPStatus.OK, receipt)
                except EnrollmentInputError as error:
                    self.send_json(
                        HTTPStatus.CONFLICT if error.conflict else HTTPStatus.BAD_REQUEST,
                        {"error": str(error), "fields": error.fields},
                    )
                except ArtworkUploadError as error:
                    self.send_json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
                except (TypeError, ValueError, UnicodeError):
                    self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid setup fields."})
                except WorkflowError as error:
                    self.send_json(HTTPStatus.CONFLICT, {"error": str(error)})
                return
            match = MISSION_ROUTE.fullmatch(path)
            if not match:
                self.send_json(HTTPStatus.NOT_FOUND, {"error": "Not found."})
                return
            try:
                identity = str(UUID(match[1]))
                key = self.headers.get("Idempotency-Key", "")
                if not KEY.fullmatch(key):
                    raise ValueError
                request = self.read_object(512, {"expected_revision", "response"})
                revision, response = request["expected_revision"], request["response"]
                if (
                    type(revision) is not int
                    or revision < 1
                    or response not in ("accept", "decline")
                ):
                    raise ValueError
            except (ValueError, UnicodeError):
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid mission response."})
                return

            try:
                receipt = service.respond(session[1], key, identity, revision, response)
            except WorkflowError as error:
                reason = str(error)
                if "visible only" in reason or reason == "Unknown mission.":
                    self.send_json(HTTPStatus.NOT_FOUND, {"error": "Mission offer unavailable."})
                else:
                    self.send_json(
                        HTTPStatus.CONFLICT,
                        {"error": "Response rejected. Refresh the offer."},
                    )
                return
            self.send_json(HTTPStatus.OK, {**receipt, "response": response})

    with ActivityHTTPServer(("127.0.0.1", port), Handler) as server:
        server.origin_host = f"127.0.0.1:{server.server_port}"
        server.origin = f"http://{server.origin_host}"
        epoch = None
        presence_stop = None
        if maintenance:
            reservation = os.environ.get("HARPY_ACTIVITY_RESERVATION")
            epoch = maintenance.start(
                os.environ["HARPY_ACTIVITY_BUILD_SHA"],
                os.getpid(),
                reservation,
                storage=CampaignStorage(
                    RUNTIME,
                    service.store.policy.sandbox / "missions.sqlite3" if service else None,
                    catalog.path if catalog else None,
                ),
            )
            if posts_gate:
                arm_player_posts(posts_gate, epoch)
            # Health is updated by the HTTP serving loop. A stopped or wedged loop
            # cannot sustain readiness. Discord network IO is separate.
            last_heartbeat = 0.0
            ai_startup_checked = False

            def service_actions():
                nonlocal last_heartbeat, ai_startup_checked
                if monotonic() - last_heartbeat >= 2:
                    maintenance.heartbeat(epoch)
                    last_heartbeat = monotonic()
                    if not ai_startup_checked and reservation and discord and catalog:
                        ai_startup_checked = True
                        from activity_held_ai_readiness import report_startup

                        report_startup(
                            maintenance,
                            token=reservation,
                            epoch=epoch,
                            runtime=RUNTIME,
                            catalog=catalog,
                            application=discord.config.client_id,
                            guild=None if discord.config.multi_server else discord.config.guild_id,
                            ai_host=ai_host,
                            provider_parsed=ai_provider_parsed,
                        )

            server.service_actions = service_actions
            # A standalone candidate must not start external workers or serve players
            # until its enrolled supervisor has committed and reopened the gate.
            if reservation and os.environ.get("HARPY_ACTIVITY_ACCOUNTING_ROOT"):
                while True:
                    service_actions()
                    held = maintenance.status()["reservation"]
                    if held is None:
                        break
                    if held != reservation:
                        raise MaintenanceError("Standalone startup reservation changed.")
                    Event().wait(0.25)
            probe = participant_lookup
            if probe is None and discord and campaign_bot_token:
                probe = partial(discord_occupied, discord.config.client_id, campaign_bot_token)
            if probe is not None:
                from activity_participants import start_observer

                presence_stop = start_observer(maintenance, epoch, probe)
        lab_metadata = {"director_scene": director_scene} if fixture_director else {}
        print(
            json.dumps(
                {
                    **lab_metadata,
                    "origin": server.origin,
                    "pilots": {}
                    if discord
                    else {
                        label: f"{server.origin}/launch/{key}"
                        for key, (label, _) in participants.items()
                    },
                    "discord_activity_origin": discord.config.origin if discord else None,
                }
            ),
            flush=True,
        )
        if stop_on_input_close:

            def stop_after_eof():
                sys.stdin.buffer.read()
                server.shutdown()

            Thread(target=stop_after_eof, daemon=True).start()
        if default is not None and default.setup.scene_plays:
            default.worker = default.setup.scene_plays.start_worker(
                work_lock=default.work_lock if default.managed else None, activity_work=guarded_work
            )
            workers.append(default.worker)
        if battlefield and not isinstance(battlefield, PrivateBattlefield):
            workers.append(battlefield.start_worker(activity_work=guarded_work))
        if any(trial.bonds_enabled for trial in ai_host.campaigns.values()):
            # Reopen separately authorized Bonds campaigns even before anyone signs in.
            for binding in bindings():
                trial = ai_host.for_campaign(binding.id)
                if trial and trial.bonds_enabled:
                    try:
                        managed_runtime(binding)
                    except SignInError:
                        discord_log.warning("An approved Bonds campaign could not open.")
            stopped = Event()
            worker = Thread(
                target=ai_bond_work, args=(stopped,), daemon=True, name="activity-bonds"
            )
            worker.start()
            workers.append((stopped, worker))
        commands = nullcontext()
        if campaign_bot_token:
            from campaign_bot import serve_commands

            commands = serve_commands(
                discord.config,
                catalog,
                campaign_bot_token,
                provision_managed_campaign,
                retire_legacy=retire_legacy_commands,
                inbox_notices=inbox_notices,
                notice_pending=notice_pending,
                scan_interactions=scan_interactions,
                **({"activity_work": guarded_work} if maintenance else {}),
                **({"membership": discord} if discord.config.member_events else {}),
                **({"private_beta_launch": private_beta_launch} if private_beta_launch else {}),
            )
        try:
            with commands:
                if handler_activity is not None:

                    def handler_runtime():
                        with runtime_lock:
                            return runtimes.get(handler_activity.binding.id)

                    workers.append(start_handler_activity_worker(handler_runtime, guarded_work))
                if pilot_worker_enabled:
                    if pilot_slots and campaign_roles_only and catalog:
                        from activity_pilot_dispatch import start_managed_pilots

                        pilot_worker_resolver = start_managed_pilots(
                            pilot_slots, ai_host, bindings, managed_runtime, guarded_work, workers
                        )
                    elif pilot_worker_resolver is None:
                        logging.getLogger(__name__).warning(
                            "Activity Pilot worker remains off: no qualified Pilot chooser."
                        )
                    else:
                        from activity_pilot_worker import start_pilot_worker

                        def pilot_runtimes():
                            with runtime_lock:
                                active = {
                                    value.service.store.campaign_id: value
                                    for value in runtimes.values()
                                }
                                if default is not None:
                                    active.setdefault(default.service.store.campaign_id, default)
                                return tuple(active.values())

                        workers.append(
                            start_pilot_worker(
                                pilot_runtimes,
                                pilot_worker_resolver,
                                guarded_work,
                                ordinary_rooms=live_sol_pilots is None,
                            )
                        )
                server.serve_forever()
        finally:
            if presence_stop:
                presence_stop.set()
            if maintenance and epoch:
                maintenance.stop(epoch)
            with runtime_lock:
                shutting_down = True
            for stopped, _ in workers:
                stopped.set()
            for _, thread in workers:
                thread.join(timeout=5)
            if diagnostics:
                discord_log.removeHandler(diagnostics)
                diagnostics.close()


def main():
    from activity_ai_roles import ROLES
    from activity_pilot_dispatch import APPROVAL, PROVIDER, take_providers

    # A malformed scoped grant must never fall back to a general-purpose client.
    scoped = any(key.startswith((APPROVAL, PROVIDER, ROLES)) for key in os.environ)
    pilot_slots = take_providers(os.environ) if scoped else None
    parser = argparse.ArgumentParser()
    parser.add_argument("--campaign")
    parser.add_argument("--discord", action="store_true")
    parser.add_argument("--allow-dm", action="store_true")
    parser.add_argument("--bound-roster", action="store_true")
    parser.add_argument("--multi-server", action="store_true")
    parser.add_argument("--inbox-dms", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--port", type=int, default=8799)
    parser.add_argument(
        "--private-beta-launch",
        type=Path,
        metavar="PRIVATE_PROFILE",
        help="Adopt the existing guild launch command without registering commands.",
    )
    parser.add_argument("--audit", action="store_true")
    parser.add_argument("--p2-trial", metavar="NAME")
    parser.add_argument("--rehearsal-origin", metavar="HTTPS_ORIGIN")
    parser.add_argument("--fork-discord-rehearsal", action="store_true")
    parser.add_argument("--stop-on-input-close", action="store_true")
    parser.add_argument("--p2-fixture", action="store_true")
    parser.add_argument("--p2-shadow-readiness", action="store_true")
    parser.add_argument(
        "--pilot-worker",
        action="store_true",
        help="Enable only with a qualified server-side Activity Pilot chooser",
    )
    parser.add_argument("--verify-restored-runtime", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    pilot_key = os.environ.pop("HARPY_ACTIVITY_LIVE_SOL_API_KEY", "")
    handler_key = os.environ.pop(HANDLER_KEY_ENV, "")
    if args.verify_restored_runtime is not None:
        from activity_release import verify_install

        sha = os.environ.get("HARPY_ACTIVITY_BUILD_SHA", "")
        try:
            verify_install(HERE.parent, sha)
            if ENGINE != HERE.parent:
                raise MaintenanceError("The restore verifier must use the installed engine.")
            verify_restored_runtime(args.verify_restored_runtime)
        except Exception:
            parser.error("The installed release could not open the restored campaign stores.")
        print(json.dumps({"verified_build": sha}))
        raise SystemExit

    gate_path = os.environ.get("HARPY_ACTIVITY_GATE")
    maintenance = Gate(Path(gate_path)) if gate_path else None
    if maintenance:
        from activity_release import verify_install

        if args.p2_trial or args.audit or args.p2_fixture or args.p2_shadow_readiness:
            parser.error("The installed gate requires the ordinary Activity entry point.")
        verify_install(HERE.parent, os.environ["HARPY_ACTIVITY_BUILD_SHA"])
        if ENGINE != HERE.parent or RUNTIME.is_relative_to(HERE.parent):
            parser.error("The verified release must serve its own engine with separate state.")
    if args.fork_discord_rehearsal and (args.p2_trial != "rehearsal" or not args.discord):
        parser.error("--fork-discord-rehearsal requires --p2-trial rehearsal and --discord.")
    if args.rehearsal_origin is not None and (args.p2_trial is None or not args.discord):
        parser.error("--rehearsal-origin requires --p2-trial and --discord.")
    if args.p2_trial is not None:
        if (
            args.bound_roster
            or args.multi_server
            or args.audit
            or args.campaign
            or (args.allow_dm and not args.discord)
        ):
            parser.error("--p2-trial cannot use an ordinary campaign or managed bindings.")
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", args.p2_trial):
            parser.error("Use a lowercase trial name with letters, numbers and hyphens.")
        sys.path.insert(0, str(ENGINE / "tools"))
        from director_trial import fork_discord_rehearsal, open_trial

        try:
            config = (
                DiscordConfig.load(os.environ, allow_dm=args.allow_dm) if args.discord else None
            )
            trial_name = args.p2_trial
            if args.fork_discord_rehearsal:
                trial_name = fork_discord_rehearsal(RUNTIME / "p2-discord-trials", config)
            director = open_trial(
                ENGINE, RUNTIME / "p2-activity-trials", trial_name, discord_config=config
            )
        except (ValueError, WorkflowError, OSError) as error:
            parser.error(str(error))
        serve(
            MissionService(director.session.store),
            args.port,
            args.stop_on_input_close,
            DiscordSessions(config) if config else None,
            director=director,
            rehearsal_origin=args.rehearsal_origin,
        )
        raise SystemExit
    if args.p2_fixture and (args.discord or args.audit):
        parser.error("--p2-fixture only serves a local synthetic lab.")
    if args.allow_dm and not args.discord:
        parser.error("--allow-dm requires --discord.")
    if args.bound_roster and (not args.discord or args.audit):
        parser.error("--bound-roster requires a Discord serving command.")
    if args.multi_server and not args.bound_roster:
        parser.error("--multi-server requires --discord --bound-roster.")
    campaign = args.campaign or ("discord-private" if args.discord else "mission-offer")
    discord = None
    if args.discord:
        if not campaign.startswith("discord-"):
            parser.error("Discord tests require a separate campaign name beginning with discord-.")
        if not args.audit:
            try:
                discord = DiscordSessions(
                    DiscordConfig.load(
                        os.environ,
                        allow_dm=args.allow_dm,
                        campaign_roles_only=args.bound_roster,
                        multi_server=args.multi_server,
                    )
                )
            except ValueError as error:
                parser.error(str(error))
    campaign_registry = None
    registered = []
    bot_token = (
        os.environ.pop("GIRLFRAME_ACTIVITY_SETUP_BOT_TOKEN", None) if args.bound_roster else None
    )
    if args.bound_roster:
        if args.multi_server and not bot_token:
            parser.error("Multi-server hosting needs the Activity setup bot.")
        campaign_registry = CampaignRegistry(RUNTIME / "activity-campaigns.sqlite3")
        if not args.multi_server or discord.config.guild_id:
            registered = campaign_registry.bindings(
                discord.config.client_id, discord.config.guild_id
            )
        if not registered and not bot_token:
            parser.error("Configure the setup bot before binding this server's first campaign.")
    private_beta_launch = None
    if args.private_beta_launch is not None:
        from activity_private_beta_launch import PrivateBetaLaunch, ScopeError

        if not (
            args.discord
            and args.bound_roster
            and not args.inbox_dms
            and maintenance
            and bot_token
            and not args.allow_dm
            and not args.multi_server
            and not args.pilot_worker
            and not pilot_slots
            and not args.audit
            and os.environ.get("GIRLFRAME_ACTIVITY_RETIRE_LEGACY_COMMANDS") != "1"
        ):
            parser.error(
                "Private beta launch requires a verified single-guild release with inference off."
            )
        try:
            private_beta_launch = PrivateBetaLaunch.load(
                args.private_beta_launch.absolute(),
                runtime=RUNTIME,
                build=os.environ["HARPY_ACTIVITY_BUILD_SHA"],
                config=discord.config,
                port=args.port,
                default_port=parser.get_default("port"),
            )
            if not private_beta_launch.binding_matches(registered):
                raise ScopeError("Private Activity command scope did not qualify.")
        except (ScopeError, ValueError, TypeError, OSError, sqlite3.Error):
            parser.error("The private beta launch profile or existing binding did not qualify.")
    service = (
        open_managed_campaign(registered[0], initialize=False)
        if registered
        else None
        if args.bound_roster
        else open_campaign(campaign)
    )
    if maintenance:
        guarded_bindings = (
            campaign_registry.bindings(
                discord.config.client_id, None if args.multi_server else discord.config.guild_id
            )
            if campaign_registry
            else ()
        )
        databases = {
            RUNTIME / "playtest-campaigns" / ("activity-" + UUID(item.id).hex) / "missions.sqlite3"
            for item in guarded_bindings
        }
        if service:
            databases.add(service.store.policy.sandbox / "missions.sqlite3")
        verify_activity_schemas(databases)
    live_sol_pilots = None
    if args.pilot_worker and maintenance and args.bound_roster and not args.audit and not scoped:
        from activity_live_sol import LiveSolPilots

        try:
            live_sol_pilots = LiveSolPilots.from_environment(
                os.environ | {"HARPY_ACTIVITY_LIVE_SOL_API_KEY": pilot_key}
            )
        except (ValueError, OSError, sqlite3.Error):
            logging.getLogger(__name__).warning(
                "Live Activity Pilot Sol enrollment is unavailable."
            )
    handler_activity = None
    handler_config = os.environ.get(HANDLER_CONFIG_ENV)
    if (
        handler_config
        and maintenance
        and campaign_registry
        and discord
        and not args.audit
        and private_beta_launch is None
    ):
        try:
            handler_activity = load_handler_activity(
                Path(handler_config),
                release=HERE.parent,
                registry=campaign_registry,
                discord=discord.config,
                key=handler_key,
                pilot_key=pilot_key,
            )
        except (ValueError, OSError, sqlite3.Error):
            logging.getLogger(__name__).warning("Activity Handler enrollment is unavailable.")
    if args.audit:
        print(json.dumps(audit(service)))
    else:
        serve(
            service,
            args.port,
            args.stop_on_input_close,
            discord,
            bound_roster=args.bound_roster,
            campaign_roles_only=args.bound_roster,
            campaign_registry=campaign_registry,
            inbox_dms=args.inbox_dms,
            p2_fixture=args.p2_fixture,
            p2_shadow_readiness=args.p2_shadow_readiness,
            pilot_worker_enabled=args.pilot_worker,
            pilot_worker_resolver=live_sol_pilots,
            live_sol_pilots=live_sol_pilots,
            handler_activity=handler_activity,
            pilot_slots=pilot_slots,
            campaign_bot_token=bot_token,
            maintenance=maintenance,
            **({"private_beta_launch": private_beta_launch} if private_beta_launch else {}),
            retire_legacy_commands=os.environ.get("GIRLFRAME_ACTIVITY_RETIRE_LEGACY_COMMANDS")
            == "1",
        )


if __name__ == "__main__":
    main()
