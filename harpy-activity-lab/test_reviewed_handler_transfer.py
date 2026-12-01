"""Offline slash command confirmation and managed Activity access after reopening."""

import asyncio
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from functools import wraps
from http import HTTPStatus
from queue import Queue
from shutil import copyfile
from threading import Thread
from unittest.mock import AsyncMock

import campaign_bot
import mission_lab
import pytest
from activity_paths import RUNTIME as SDK_RUNTIME
from campaign_bot import SetupBot
from campaign_registry import CampaignRegistry
from discord_session import DiscordSessions
from discord_test_host import CONFIG, offline_discord_request
from test_artwork_activity import request
from test_discord_multi_server import GUILD_B
from test_discord_setup import APP, GUILD, OWNER, PILOT, REVIEWER, UNASSIGNED, Guild
from test_handler_pilot_view import login

from girlframe.database import tables
from girlframe.engine.campaign_opening import Opening
from girlframe.engine.creation_review import CreationRulings
from girlframe.engine.drafts import DraftInput
from girlframe.engine.handler_setup import PilotRef
from girlframe.engine.session_zero import HandlerProfile
from girlframe.services import campaign_difficulty
from girlframe.services.activity_handler_transfer import TRANSFER
from girlframe.services.handler_setup import HandlerService
from girlframe.services.read_only_bot import GuildViewer
from girlframe.services.session_zero import SessionZeroService

NAME = "Synthetic Cost of Victory"
ZERO = "/api/campaign-opening/session-zero"
PRIVATE = "Only the original Handler is cleared to read this operations note."


def viewer(uid):
    return GuildViewer(uid, GUILD, True, uid == OWNER)


@pytest.fixture
def fixture(tmp_path, monkeypatch):
    monkeypatch.setattr(mission_lab, "RUNTIME", tmp_path)
    for name in (
        "GIRLFRAME_DATABASE_URL",
        "GIRLFRAME_RULES_REGISTRY",
        "GIRLFRAME_ENGINE_SANDBOX",
        "GIRLFRAME_ACTIVITY_AI_CAMPAIGN",
        "GIRLFRAME_ACTIVITY_AI_CAMPAIGNS",
        "OPENAI_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)
    registry = CampaignRegistry(
        tmp_path / "activity-campaigns.sqlite3",
        rebind=mission_lab.rebind_managed_campaign,
        review_handler=mission_lab.review_managed_handler,
    )
    return registry, tmp_path


async def set_up(registry):
    import discord

    guild = Guild()
    role = await guild.create_role(name="Synthetic team", permissions=discord.Permissions.none())
    channel = await guild.create_text_channel("briefing", topic="", overwrites={})
    for member in guild.members.values():
        member.guild = guild
        member.roles[role.id] = role
    bot = SetupBot(APP, GUILD, registry, provision=mission_lab.provision_managed_campaign)
    create = bot.command.get_command("create").callback
    await create(
        guild.interaction(),
        NAME,
        role,
        channel,
        handler=guild.members[PILOT],
        facilitator=guild.members[OWNER],
    )
    (binding,) = registry.bindings(str(APP), str(GUILD))
    return guild, role, channel, binding, create


def component(guild, account=OWNER):
    click = guild.interaction(account)
    click.response.edit_message = AsyncMock()
    return click


async def review(guild, role, channel, create, *, nominee=OWNER, ticket=1, facilitator=None):
    interaction = guild.interaction()
    interaction.id += ticket
    await create(
        interaction,
        NAME,
        role,
        channel,
        handler=guild.members[nominee],
        facilitator=facilitator,
    )
    args = interaction.followup.send.call_args
    assert args.kwargs["ephemeral"]
    return args.args[0], args.kwargs["view"]


def file_setup(binding):
    store = mission_lab.open_managed_campaign(binding, initialize=False).store
    old = viewer(PILOT)
    for uid, name, girl in ((REVIEWER, "Nell", "NEWGIRL"), (OWNER, "Reeve", "MOCKINGBIRD")):
        store.join(viewer(uid), f"join-{uid}")
        store.save_draft(
            viewer(uid),
            f"draft-{uid}",
            0,
            DraftInput(callsign=name, girl_playbook=girl, frame_playbook="JANUS", notes=PRIVATE),
        )
    handlers = HandlerService(store)
    revision = handlers.roster(old)["revision"]
    order = tuple(PilotRef(user_id=uid, character_revision=1) for uid in (REVIEWER, OWNER))
    handlers.mentor(old, "setup-mentor", revision, *order)
    handlers.rank(old, "setup-rank", revision + 1, order)
    handlers.rulings(old, "setup-rulings", revision + 2, CreationRulings())
    zero = SessionZeroService(store, group_owner=PILOT)
    zero.set_group(old, "setup-group", 0, (PILOT, OWNER, REVIEWER))
    zero.propose(
        old,
        "setup-profile",
        1,
        HandlerProfile(
            member=PILOT,
            name="Synthetic Handler",
            archetype="Advocate",
            appearance="Dark coat",
            personality="Patient",
        ),
    )
    view = zero.view(viewer(OWNER))
    zero.decide(
        viewer(OWNER),
        "setup-vote",
        view["proposal"],
        approve=True,
        appointment=view["handler_review"]["appointment"],
    )
    zero.goals(
        old, "setup-plan", zero.view(old)["revision"], "File the inspection.", facilitator=OWNER
    )
    zero.decide_plan(viewer(OWNER), "approve-plan", zero.view(old)["plan_proposal"], approve=True)
    return store


@contextmanager
def running_activity(registry, runtime, role, monkeypatch):
    """Run the real managed Activity; only Discord traffic and listener are simulated."""
    sdk = runtime / "discord-sdk" / "embedded-app.js"
    sdk.parent.mkdir()
    copyfile(SDK_RUNTIME / "discord-sdk" / sdk.name, sdk)
    ready = Queue()
    original = mission_lab.ActivityHTTPServer

    class Host(original):
        def serve_forever(self):
            ready.put(self)
            super().serve_forever()

    def discord_request(path, **options):
        result = offline_discord_request(path, **options)
        if path.endswith("/member") and not result.get("pending"):
            result["roles"] = [str(role.id)]
        return result

    monkeypatch.setattr(mission_lab, "ActivityHTTPServer", Host)
    monkeypatch.setattr(campaign_bot, "serve_commands", lambda *_a, **_kw: nullcontext())
    thread = Thread(
        target=mission_lab.serve,
        args=(None, 0, False, DiscordSessions(CONFIG, discord_request)),
        kwargs={
            "bound_roster": True,
            "campaign_roles_only": True,
            "campaign_registry": registry,
            "campaign_bot_token": "synthetic-listener-only",
            "inbox_dms": False,
        },
        daemon=True,
    )
    thread.start()
    server = ready.get(timeout=15)
    try:
        yield {"origin": server.origin, "discord_activity_origin": CONFIG.origin}
    finally:
        server.shutdown()
        thread.join(timeout=10)
        assert not thread.is_alive()


def run_async(function):
    @wraps(function)
    def run(*args, **kwargs):
        return asyncio.run(function(*args, **kwargs))

    return run


@run_async
async def test_cost_of_victory_transfer_preserves_campaign_and_changes_activity_authority(
    fixture, monkeypatch
):
    registry, runtime = fixture
    guild, role, channel, binding, create = await set_up(registry)
    store = file_setup(binding)
    suffix = "?campaign=" + binding.id
    former_thread = f"/api/communications/handler-{PILOT}" + suffix
    with running_activity(registry, runtime, role, monkeypatch) as host:
        owner, old, peer = (login(host, code) for code in ("handler", "invited", "other"))
        assert request(host, ZERO + suffix, old)["can_set_group"]
        assert not request(host, ZERO + suffix, owner)["can_set_group"]
        request(host, former_thread, peer, {"text": PRIVATE})
        assert request(host, former_thread, peer)["entries"][0]["body"] == PRIVATE

        text, prompt = await review(guild, role, channel, create)
        assert registry.bindings(str(APP)) == [binding]
        assert not prompt.confirm.disabled
        assert all(
            piece in text
            for piece in (
                "Review Handler Transfer",
                str(PILOT),
                str(OWNER),
                "Mentor nominations",
                "Status assignments",
                "creation rulings",
                "plan approval",
            )
        )
        assert PRIVATE not in text
        assert {item.label for item in prompt.children} == {"Confirm", "Cancel"}
        first = component(guild)
        await prompt.confirm.callback(first)
        assert "transfer saved" in first.followup.send.call_args.args[0]
        duplicate = component(guild)
        duplicate.id += 10
        await prompt.confirm.callback(duplicate)
        assert duplicate.followup.send.call_args.args == first.followup.send.call_args.args
        (final,) = registry.bindings(str(APP))
        assert final == replace(binding, handler_id=str(OWNER))

        store.engine.dispose()
        store = mission_lab.open_managed_campaign(final, initialize=False).store
        try:
            with store.engine.connect() as connection:
                current = HandlerService(store).current(connection)[1]
                assert current.handler_id == OWNER
                assert not current.mentors and not current.status_order
                assert current.creation_rulings is None and not current.creation_rulings_explicit
                assert campaign_difficulty.review_facilitator(connection, store) == OWNER
                (_, prior_profile, _) = connection.exec_driver_sql(
                    "SELECT kind,payload_json,seq FROM events "
                    "WHERE command_key='setup-profile' AND kind='campaign.session_zero_saved'"
                ).one()
                assert "Synthetic Handler" in prior_profile
                assert (
                    connection.exec_driver_sql(
                        "SELECT COUNT(*) FROM events WHERE kind=?", (TRANSFER,)
                    ).scalar_one()
                    == 1
                )
            assert store.draft(viewer(REVIEWER))["notes"] == PRIVATE
            zero_service = SessionZeroService(store)
            with store.engine.connect() as connection:
                assert zero_service._latest(connection).handler_approval is None
            zero = zero_service.view(viewer(REVIEWER))
            assert not zero["approved"] and not zero["plan_approved"] and not zero["profile"]
            assert zero["facilitator"] == OWNER and zero["goals"] == "File the inspection."
        finally:
            store.engine.dispose()

        assert request(host, "/api/player-setup" + suffix, owner)["handler_account"]
        assert not request(host, "/api/player-setup" + suffix, old)["handler_account"]
        assert request(host, ZERO + suffix, owner)["can_set_group"]
        old_zero = request(host, ZERO + suffix, old)
        assert not old_zero["can_set_group"]
        request(
            host,
            ZERO + "-group" + suffix,
            old,
            {
                "revision": old_zero["revision"],
                "members": [str(OWNER), str(REVIEWER)],
            },
            status=HTTPStatus.CONFLICT,
        )
        request(host, former_thread, owner, status=HTTPStatus.FORBIDDEN)
        current_thread = request(host, f"/api/communications/handler-{OWNER}" + suffix, peer)
        assert PRIVATE not in str(current_thread)
        original_thread = request(host, f"/api/communications/pilot-account-{PILOT}" + suffix, peer)
        assert original_thread["entries"][0]["body"] == PRIVATE


@run_async
async def test_cancel_scope_and_live_role_rechecks_leave_campaign_unchanged(fixture):
    registry, _ = fixture
    guild, role, channel, binding, create = await set_up(registry)
    unauthorised = guild.interaction(PILOT)
    await create(unauthorised, NAME, role, channel, handler=guild.members[OWNER])
    assert "server owner" in unauthorised.followup.send.call_args.args[0]
    _, prompt = await review(guild, role, channel, create)
    for bad in (component(guild, PILOT), component(Guild(GUILD_B))):
        await prompt.confirm.callback(bad)
        assert "original server" in bad.response.send_message.call_args.args[0]
    click = component(guild)
    await prompt.cancel.callback(click)
    assert "No changes" in click.response.edit_message.call_args.kwargs["content"]
    await prompt.confirm.callback(click)
    assert "cancelled" in click.followup.send.call_args.args[0]

    _, prompt = await review(guild, role, channel, create, ticket=2)
    guild.owner_id = REVIEWER
    click = component(guild)
    await prompt.confirm.callback(click)
    assert "current Discord server owner" in click.followup.send.call_args.args[0]
    guild.owner_id = OWNER
    guild.members[OWNER].roles.clear()
    await prompt.confirm.callback(click)
    assert "current campaign role" in click.followup.send.call_args.args[0]
    assert registry.bindings(str(APP)) == [binding]


@run_async
async def test_ineligible_combined_request_stale_and_opened_previews_are_denied(fixture):
    import discord

    registry, _ = fixture
    guild, role, channel, binding, create = await set_up(registry)
    text, prompt = await review(guild, role, channel, create, nominee=UNASSIGNED)
    assert prompt.confirm.disabled and "active human enrolled" in text
    other_role = await guild.create_role(name="Other", permissions=discord.Permissions.none())
    guild.members[OWNER].roles[other_role.id] = other_role
    text, prompt = await review(guild, other_role, channel, create, ticket=2)
    assert prompt.confirm.disabled and "current access role" in text
    text, prompt = await review(
        guild,
        role,
        channel,
        create,
        ticket=3,
        facilitator=guild.members[REVIEWER],
    )
    assert prompt.confirm.disabled and "Facilitator unchanged" in text

    _, prompt = await review(guild, role, channel, create, ticket=4)
    store = file_setup(binding)
    click = component(guild)
    await prompt.confirm.callback(click)
    assert "reopen setup" in click.followup.send.call_args.args[0]
    assert registry.bindings(str(APP)) == [binding]

    _, prompt = await review(guild, role, channel, create, ticket=5)
    assert not prompt.confirm.disabled
    opening = Opening(
        scene="synthetic-opening",
        channel=mission_lab.SCENE,
        handler=PILOT,
        audience=tuple(sorted((PILOT, OWNER, REVIEWER))),
        plan="synthetic-approved-plan",
        goals="Run an inspection.",
        difficulty="normal",
        introduction="Wait at the door.",
        first_mission_day=4,
        facilitator=OWNER,
    )
    with store.transaction() as connection:
        store._audit(
            connection,
            PILOT,
            "opened-after-review",
            campaign_difficulty.EVENT,
            opening.model_dump(mode="json"),
        )
    await prompt.confirm.callback(click)
    assert "Review the current setup" in click.followup.send.call_args.args[0]
    text, blocked = await review(guild, role, channel, create, ticket=6)
    assert blocked.confirm.disabled and "Session Zero has opened" in text
    assert registry.bindings(str(APP)) == [binding]
    with store.engine.connect() as connection:
        assert connection.execute(tables.setup_revisions.select()).all()
        assert HandlerService(store).current(connection)[1].handler_id == PILOT
    store.engine.dispose()


@run_async
async def test_reissued_command_recovers_committed_appointment_without_duplicate(fixture):
    registry, _ = fixture
    guild, role, channel, binding, create = await set_up(registry)

    def lost_reply(*args, **kwargs):
        mission_lab.rebind_managed_campaign(*args, **kwargs)
        raise OSError("synthetic crash after engine commit, before binding publication")

    registry.rebind = lost_reply
    _, prompt = await review(guild, role, channel, create)
    click = component(guild)
    await prompt.confirm.callback(click)
    assert "Retry this confirmation" in click.followup.send.call_args.args[0]
    assert not registry.bindings(str(APP))
    registry.rebind = mission_lab.rebind_managed_campaign

    text, recovered = await review(guild, role, channel, create, ticket=2)
    assert "earlier confirmation was interrupted" in text
    assert recovered.prompt.ticket == prompt.prompt.ticket
    await recovered.confirm.callback(click)
    (final,) = registry.bindings(str(APP))
    assert final == replace(binding, handler_id=str(OWNER))
    store = mission_lab.open_managed_campaign(final, initialize=False).store
    try:
        with store.engine.connect() as connection:
            assert (
                connection.exec_driver_sql(
                    "SELECT COUNT(*) FROM events WHERE kind=?", (TRANSFER,)
                ).scalar_one()
                == 1
            )
    finally:
        store.engine.dispose()
