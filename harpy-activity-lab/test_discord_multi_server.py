"""Two Discord guilds use one application and retain separate campaign authority."""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from http import HTTPStatus
from threading import Barrier, Event
from time import monotonic, sleep
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.request import Request, urlopen

import campaign_bot
import discord
import discord_session as oauth
import pytest
from campaign_bot import SetupBot
from campaign_registry import CampaignRegistry
from discord_session import DiscordConfig, DiscordSessions
from discord_test_host import CONFIG
from test_artwork_activity import offline_activity, request
from test_discord_setup import APP, GUILD, OWNER, PILOT, Guild

GUILD_B = GUILD + 1
ROLE_A = "999999999999999991"
ROLE_B = "999999999999999992"
CHANNEL_A = "888888888888888891"
CHANNEL_B = "888888888888888892"


def test_active_views_reuse_discord_membership_until_role_recheck(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(oauth, "monotonic", lambda: clock[0])
    roles = {str(GUILD): [ROLE_A], str(GUILD_B): [ROLE_B]}
    checks = []

    def provider(path, **_):
        if path == "/oauth2/token":
            return {
                "access_token": "synthetic",
                "expires_in": 3600,
                "scope": "identify guilds guilds.members.read",
            }
        if path == "/users/@me":
            return {"id": CONFIG.invited_user_id}
        if path == oauth.GUILDS_PATH:
            return [{"id": guild} for guild in roles]
        guild = path.split("/")[-2]
        checks.append(guild)
        return {"roles": roles[guild]}

    sessions = DiscordSessions(replace(CONFIG, allow_dm=True, multi_server=True), provider)
    bindings = (
        SimpleNamespace(guild_id=str(GUILD), role_id=ROLE_A),
        SimpleNamespace(guild_id=str(GUILD), role_id=ROLE_A),
        SimpleNamespace(guild_id=str(GUILD_B), role_id=ROLE_B),
    )
    sessions.managed_bindings = lambda: bindings
    sessions.campaign_roles_only = True

    def launch():
        handle = sessions.exchange("code", sessions.challenge(), None)["session"]
        return "Bearer " + handle

    handle = launch()
    assert checks == [str(GUILD), str(GUILD_B)]
    for _ in range(24):
        current = sessions.resolve(handle, fresh=True)
        assert sessions.guild_session(current, str(GUILD)).role_ids == {ROLE_A}
        assert sessions.campaigns(current, bindings) == list(bindings)
    second = launch()
    assert checks == [str(GUILD), str(GUILD_B)]

    clock[0] += 120
    roles[str(GUILD)] = []
    for auth in (handle, second):
        with pytest.raises(oauth.SignInError) as deferred:
            sessions.guild_session(sessions.resolve(auth), str(GUILD), background=True)
        assert deferred.value.status == HTTPStatus.NO_CONTENT
        assert deferred.value.retry_after == oauth.MEMBERSHIP_CACHE_SECONDS
    assert checks == [str(GUILD), str(GUILD_B)]

    assert sessions.campaigns(sessions.resolve(handle), bindings) == [bindings[-1]]
    assert sessions.campaigns(sessions.resolve(second), bindings, background=True) == [bindings[-1]]
    assert checks == [str(GUILD), str(GUILD_B)] * 2
    launch()
    assert checks == [str(GUILD), str(GUILD_B)] * 2


def test_concurrent_views_share_one_expired_membership_check(monkeypatch):
    monkeypatch.setattr(oauth, "monotonic", lambda: 100.0)
    started = Event()
    release = Event()
    ready = Barrier(2)
    checks = []

    def provider(path, *, token):
        checks.append((path, token))
        started.set()
        assert release.wait(5)
        return {"roles": [ROLE_A]}

    sessions = DiscordSessions(replace(CONFIG, multi_server=True), provider)
    first = oauth.VerifiedSession(
        "campaign_member",
        CONFIG.invited_user_id,
        120.0,
        frozenset(),
        "first",
        eligible_guilds=frozenset({str(GUILD)}),
    )
    second = replace(first, oauth_token="second")

    def check(view):
        ready.wait(timeout=5)
        return sessions.guild_session(view, str(GUILD)).role_ids

    with ThreadPoolExecutor(max_workers=2) as pool:
        first_result, second_result = (pool.submit(check, view) for view in (first, second))
        try:
            assert started.wait(5)
            with pytest.raises(oauth.SignInError) as deferred:
                sessions.guild_session(second, str(GUILD), background=True)
            assert deferred.value.status == HTTPStatus.NO_CONTENT
        finally:
            release.set()
        assert first_result.result() == second_result.result() == {ROLE_A}
    assert len(checks) == 1

    # A current proof still cannot admit an expired session, a different guild or another account.
    for view, guild, status in (
        (replace(first, expires=99), str(GUILD), HTTPStatus.UNAUTHORIZED),
        (first, str(GUILD_B), HTTPStatus.FORBIDDEN),
        (replace(first, discord_id=CONFIG.other_user_id), str(GUILD), HTTPStatus.NO_CONTENT),
    ):
        with pytest.raises(oauth.SignInError) as refused:
            sessions.guild_session(view, guild, background=True)
        assert refused.value.status == status
    assert len(checks) == 1


def test_gateway_role_cache_follows_each_signed_in_session(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(oauth, "monotonic", lambda: clock[0])
    request_log = []
    roles = [ROLE_A]

    def provider(path, *, token):
        request_log.append(path)
        return {"roles": list(roles)}

    sessions = DiscordSessions(replace(CONFIG, multi_server=True), provider)
    guild = str(GUILD)
    sessions.membership_gateway_ready([guild])
    first = oauth.VerifiedSession(
        "campaign_member",
        CONFIG.invited_user_id,
        400.0,
        frozenset(),
        "first",
        eligible_guilds=frozenset({guild}),
    )
    second = replace(first, expires=750.0, oauth_token="second")

    assert sessions.guild_session(first, guild).role_ids == {ROLE_A}
    clock[0] = 300.0
    assert sessions.guild_session(second, guild).role_ids == {ROLE_A}

    clock[0] = 401.0
    with pytest.raises(oauth.SignInError) as expired:
        sessions.guild_session(first, guild)
    assert expired.value.status == HTTPStatus.UNAUTHORIZED
    clock[0] = 749.0
    assert sessions.guild_session(second, guild, background=True).role_ids == {ROLE_A}
    assert len(request_log) == 1

    clock[0] = 750.0
    next_session = replace(second, expires=800.0, oauth_token="third")
    with pytest.raises(oauth.SignInError) as deferred:
        sessions.guild_session(next_session, guild, background=True)
    assert deferred.value.status == HTTPStatus.NO_CONTENT
    assert len(request_log) == 1
    assert sessions.guild_session(next_session, guild).role_ids == {ROLE_A}

    roles.clear()
    assert not sessions.guild_session(next_session, guild, force=True).role_ids
    assert len(request_log) == 3


def test_bot_member_events_invalidate_only_their_account_and_guild(monkeypatch, tmp_path):
    now = [100.0]
    monkeypatch.setattr(oauth, "monotonic", lambda: now[0])
    checks = []
    roles = {str(GUILD): [ROLE_A], str(GUILD_B): [ROLE_B]}

    def provider(path, *, token):
        guild = path.split("/")[-2]
        checks.append((guild, token))
        return {"roles": roles[guild]}

    sessions = DiscordSessions(replace(CONFIG, multi_server=True), provider)
    pilot = oauth.VerifiedSession(
        "campaign_member",
        CONFIG.invited_user_id,
        500.0,
        frozenset(),
        "pilot",
        eligible_guilds=frozenset(roles),
    )
    other = replace(pilot, discord_id=CONFIG.other_user_id, oauth_token="other")
    guilds = [SimpleNamespace(id=guild, unavailable=False) for guild in (GUILD, GUILD_B)]
    bot = SetupBot(
        APP,
        GUILD,
        CampaignRegistry(tmp_path / "registry.sqlite3"),
        multi_server=True,
        membership=sessions,
    )
    assert bot.intents.members and not bot.intents.message_content
    assert bot.get_guild(GUILD) is None  # The test member is absent from the library cache.
    monkeypatch.setattr(SetupBot, "guilds", property(lambda _: guilds))
    monkeypatch.setattr(discord.Client, "dispatch", lambda *_: None)
    bot.dispatch("ready")

    def role_event(kind, guild, user):
        # Roles on event payloads are never used to grant Activity access.
        bot.dispatch(
            "socket_raw_receive",
            json.dumps(
                {
                    "op": 0,
                    "t": kind,
                    "d": {"guild_id": str(guild), "user": {"id": user}, "roles": [ROLE_A]},
                }
            ),
        )

    assert sessions.guild_session(pilot, str(GUILD)).role_ids == {ROLE_A}
    assert sessions.guild_session(other, str(GUILD)).role_ids == {ROLE_A}
    assert sessions.guild_session(pilot, str(GUILD_B)).role_ids == {ROLE_B}
    now[0] += 180
    assert sessions.guild_session(pilot, str(GUILD), background=True).role_ids == {ROLE_A}
    assert len(checks) == 3

    roles[str(GUILD)] = []
    role_event("GUILD_MEMBER_UPDATE", GUILD, pilot.discord_id)
    with pytest.raises(oauth.SignInError) as deferred:
        sessions.guild_session(pilot, str(GUILD), background=True)
    assert deferred.value.status == HTTPStatus.NO_CONTENT
    assert sessions.guild_session(other, str(GUILD), background=True).role_ids == {ROLE_A}
    assert sessions.guild_session(pilot, str(GUILD_B), background=True).role_ids == {ROLE_B}
    assert len(checks) == 3
    assert not sessions.guild_session(pilot, str(GUILD)).role_ids

    role_event("GUILD_MEMBER_REMOVE", GUILD, other.discord_id)
    assert not sessions.guild_session(other, str(GUILD)).role_ids
    bot.dispatch("guild_unavailable", guilds[1])
    with pytest.raises(oauth.SignInError):
        sessions.guild_session(pilot, str(GUILD_B), background=True)
    assert sessions.guild_session(pilot, str(GUILD_B)).role_ids == {ROLE_B}
    now[0] += 21
    with pytest.raises(oauth.SignInError):
        sessions.guild_session(pilot, str(GUILD_B), background=True)

    bot.dispatch("disconnect")
    roles[str(GUILD)] = [ROLE_A]
    assert sessions.guild_session(pilot, str(GUILD)).role_ids == {ROLE_A}
    now[0] += 21
    with pytest.raises(oauth.SignInError) as expired:
        sessions.guild_session(pilot, str(GUILD), background=True)
    assert expired.value.status == HTTPStatus.NO_CONTENT

    # Proof gathered during the gap cannot acquire the longer lifetime after resume.
    assert sessions.guild_session(pilot, str(GUILD)).role_ids == {ROLE_A}
    bot.dispatch("resumed")
    roles[str(GUILD)] = []
    with pytest.raises(oauth.SignInError):
        sessions.guild_session(pilot, str(GUILD), background=True)
    assert not sessions.guild_session(pilot, str(GUILD)).role_ids


def test_member_event_discards_in_flight_membership_response(monkeypatch):
    monkeypatch.setattr(oauth, "monotonic", lambda: 100.0)
    started = Event()
    release = Event()
    calls = []

    def provider(path, *, token):
        calls.append(path)
        if len(calls) == 1:
            started.set()
            assert release.wait(5)
            return {"roles": [ROLE_A]}
        return {"roles": []}

    sessions = DiscordSessions(replace(CONFIG, multi_server=True), provider)
    pilot = oauth.VerifiedSession(
        "campaign_member",
        CONFIG.invited_user_id,
        500.0,
        frozenset(),
        "pilot",
        eligible_guilds=frozenset({str(GUILD)}),
    )
    sessions.membership_gateway_ready([str(GUILD)])
    with ThreadPoolExecutor(max_workers=1) as pool:
        stale = pool.submit(sessions.guild_session, pilot, str(GUILD))
        try:
            assert started.wait(5)
            sessions.invalidate_membership(str(GUILD), pilot.discord_id)
        finally:
            release.set()
        with pytest.raises(oauth.SignInError) as changed:
            stale.result()
    assert changed.value.status == HTTPStatus.SERVICE_UNAVAILABLE
    with pytest.raises(oauth.SignInError) as deferred:
        sessions.guild_session(pilot, str(GUILD), background=True)
    assert deferred.value.status == HTTPStatus.NO_CONTENT
    assert not sessions.guild_session(pilot, str(GUILD)).role_ids
    assert len(calls) == 2


def test_command_listener_falls_back_when_discord_declines_member_intent(monkeypatch):
    restored = Event()
    observers = []
    sessions = SimpleNamespace(membership_gateway_ready=lambda guilds: None)
    config = replace(CONFIG, multi_server=True, member_events=True)

    class OfflineBot:
        def __init__(self, *args, membership=None, **kwargs):
            self.membership = membership
            observers.append(membership)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def start(self, _token):
            if self.membership is not None:
                raise discord.PrivilegedIntentsRequired(None)
            restored.set()
            await asyncio.Event().wait()

    monkeypatch.setattr(campaign_bot, "SetupBot", OfflineBot)
    with campaign_bot.serve_commands(
        config,
        None,
        "synthetic-only",
        None,
        membership=sessions,
    ):
        assert restored.wait(5)
    assert observers == [sessions, None]


@pytest.mark.parametrize("home", (GUILD, None), ids=("existing-home", "new-host"))
def test_one_bot_publishes_global_setup_then_binds_independently_in_two_guilds(
    tmp_path, monkeypatch, home
):
    catalog = CampaignRegistry(tmp_path / "registry.sqlite3")
    bot = SetupBot(APP, home, catalog, allow_dm=True, multi_server=True, retire_legacy=True)
    global_commands = AsyncMock()
    local_commands = AsyncMock()
    fetch_commands = AsyncMock()
    monkeypatch.setattr(bot.http, "upsert_global_command", global_commands)
    monkeypatch.setattr(bot.http, "upsert_guild_command", local_commands)
    monkeypatch.setattr(bot.tree, "fetch_commands", fetch_commands)
    monkeypatch.setattr(
        bot,
        "application_info",
        AsyncMock(return_value=SimpleNamespace(id=APP, user_integration_config=None)),
    )

    async def run():
        await bot.setup_hook()
        published = {
            payload["name"]: payload for (_, payload), _ in global_commands.await_args_list
        }
        assert published.keys() == {"activity-campaign", "discord-setup"}
        assert set(published["activity-campaign"]["contexts"]) == {0, 1}
        assert published["discord-setup"]["integration_types"] == [0]
        assert published["discord-setup"]["contexts"] == [0]
        local_commands.assert_not_awaited()
        fetch_commands.assert_not_awaited()
        for guild in (Guild(), Guild(GUILD_B)):
            other = guild.interaction(PILOT)
            await bot.discord_setup.callback(other, "Same title", None)
            assert "server owner" in other.followup.send.call_args.args[0]
            assert guild.writes == []
            interaction = guild.interaction()
            await bot.discord_setup.callback(interaction, "Same title", None)
            picker = interaction.followup.send.call_args.kwargs["view"].children[0]
            assert await picker.service.grant(interaction, picker.setup, (OWNER, PILOT)) == (
                2,
                0,
                0,
            )
            channel = await guild.fetch_channel(picker.setup.channel)
            role = guild.get_role(picker.setup.role)
            await bot.command.get_command("create").callback(
                interaction, "Same title", role, channel
            )
            assert "Saved **Same title**" in interaction.followup.send.call_args.args[0]
            (row,) = catalog.bindings(str(APP), str(guild.id))
            assert (row.role_id, row.channel_id) == (str(role.id), str(channel.id))
        first, second = catalog.bindings(str(APP))
        assert first.id != second.id and first.guild_id != second.guild_id
        dm = Guild().interaction()
        dm.guild_id = None
        await bot.command.get_command("launch").callback(dm)
        dm.response.launch_activity.assert_awaited_once()

    asyncio.run(run())


def test_multi_server_configuration_does_not_require_one_fixed_guild():
    config = DiscordConfig.load(
        {
            "GIRLFRAME_ACTIVITY_DISCORD_CLIENT_ID": str(APP),
            "GIRLFRAME_ACTIVITY_DISCORD_CLIENT_SECRET": "synthetic-only",
        },
        campaign_roles_only=True,
        multi_server=True,
    )
    assert config.multi_server and not config.guild_id


def test_managed_activity_serves_browser_bootstrap_before_campaign_selection(tmp_path):
    options = ("--bound-roster", "--managed-campaigns", "--empty-managed", "--multi-managed")
    with offline_activity(tmp_path, *options) as host:
        for path, media_type in (
            ("/", "text/html"),
            ("/foundation.css", "text/css"),
            ("/foundation-ova.css", "text/css"),
            ("/foundation-ui.js", "text/javascript"),
            ("/discord-sdk.js", "text/javascript"),
            ("/rulebook-text.json", "application/json"),
        ):
            with urlopen(host["origin"] + path, timeout=5) as response:
                assert response.getheader("Content-Type").split(";")[0] == media_type
                assert response.read()
        request(host, "/missing.js", status=HTTPStatus.NOT_FOUND)
        request(host, "/foundation.css?v=old", status=HTTPStatus.GONE)
        request(host, "/api/player-setup", status=HTTPStatus.UNAUTHORIZED)


def test_two_guild_activity_isolation_and_owned_dm_metadata(tmp_path, monkeypatch):
    import mission_lab

    monkeypatch.setattr(mission_lab, "RUNTIME", tmp_path)
    for name in ("GIRLFRAME_DATABASE_URL", "GIRLFRAME_RULES_REGISTRY", "GIRLFRAME_ENGINE_SANDBOX"):
        monkeypatch.setenv(name, "")
    registry = CampaignRegistry(tmp_path / "activity-campaigns.sqlite3")
    roster_path = tmp_path / "offline-multi-roster.json"
    roster = {
        str(GUILD): {
            CONFIG.invited_user_id: {"roles": [ROLE_A], "nick": "Pilot North"},
            CONFIG.other_user_id: {"roles": [ROLE_A], "nick": "North Alternate"},
            CONFIG.handler_user_id: {"roles": [ROLE_A], "nick": "North Handler"},
        },
        str(GUILD_B): {
            CONFIG.invited_user_id: {"roles": [ROLE_A], "nick": "Unassigned in South"},
            CONFIG.other_user_id: {"roles": [ROLE_B], "nick": "South Alternate"},
            CONFIG.handler_user_id: {"roles": [ROLE_B], "nick": "South Handler"},
        },
    }

    def save_roles():
        staging = roster_path.with_suffix(".pending")
        staging.write_text(json.dumps(roster), encoding="utf-8")
        staging.replace(roster_path)

    def bind(name, guild, role, channel, interaction):
        return registry.register(
            application_id=str(APP),
            guild_id=str(guild),
            owner_id=str(OWNER),
            actor_id=str(OWNER),
            role_id=role,
            role_guild_id=str(guild),
            handler_id=str(OWNER),
            interaction_id=str(interaction),
            name=name,
            channel_id=channel,
            channel_guild_id=str(guild),
            provision=mission_lab.provision_managed_campaign,
        )

    def sign_in(host, user, guild=None, status=HTTPStatus.OK):
        nonce = request(host, "/api/discord/challenge", data={})["nonce"]
        result = request(
            host,
            "/api/discord/session",
            data={"code": user, "nonce": nonce, "guild_id": guild},
            status=status,
        )
        return result.get("session")

    options = ("--bound-roster", "--managed-campaigns", "--empty-managed", "--multi-managed")
    save_roles()
    with offline_activity(tmp_path, *options) as host:
        assert request(host, "/api/activity/config")["multi_server"]
        assert (tmp_path / f"activity-inbox-notices-{APP}-{GUILD}.sqlite3").is_file()
        north = bind("North", GUILD, ROLE_A, CHANNEL_A, 700000000000000001)
        south = bind("TLW", GUILD_B, ROLE_B, CHANNEL_B, 700000000000000002)
        sign_in(host, "invited", south.guild_id, status=HTTPStatus.FORBIDDEN)
        north_only = sign_in(host, "invited")
        dual_in_north = sign_in(host, "other", north.guild_id)
        dual_in_dm = sign_in(host, "other")
        assert [row["id"] for row in request(host, "/api/campaigns", north_only)["campaigns"]] == [
            north.id
        ]
        assert (
            request(host, "/api/campaigns?channel=" + CHANNEL_B, dual_in_north)["preferred"] is None
        )
        picker = request(host, "/api/campaigns", dual_in_dm)["campaigns"]
        assert {row["id"]: row["server"] for row in picker} == {
            north.id: "North Server",
            south.id: "South Server",
        }
        assert (
            request(host, "/api/campaigns?channel=" + CHANNEL_B, dual_in_dm)["preferred"]
            == south.id
        )
        path = "/api/player-setup?campaign="
        request(host, path + south.id, dual_in_north, status=HTTPStatus.FORBIDDEN)
        request(host, path + south.id, north_only, status=HTTPStatus.FORBIDDEN)
        owner = sign_in(host, "handler", south.guild_id)
        request(host, path + south.id, owner)
        request(host, path + north.id, dual_in_dm)
        request(host, path + south.id, dual_in_dm)
        profile = request(host, path + south.id, dual_in_dm)
        request(
            host,
            "/api/player-setup/profile?campaign=" + south.id,
            dual_in_dm,
            {"revision": profile["revision"], "callsign": "SKADI"},
        )
        assert request(host, path + south.id, dual_in_dm)["callsign"] == "SKADI"
        assert request(host, path + north.id, dual_in_dm).get("callsign") != "SKADI"
        message_path = f"/api/communications/handler-{OWNER}?campaign={south.id}"
        body = {"text": "PRIVATE COMMS BODY DO NOT COPY OUT"}
        saved = request(host, message_path, dual_in_dm, body, key="scoped-multi-notice")
        assert request(host, message_path, dual_in_dm, body, key="scoped-multi-notice") == saved

        def wait_delivery(saved, outcome):
            receipt = f"/api/dm-receipts/{saved['dm_receipt']}?campaign={south.id}"
            deadline = monotonic() + 8
            while True:
                delivery = request(host, receipt, dual_in_dm)
                if delivery["recipients"][0]["status"] == outcome:
                    return receipt
                assert monotonic() < deadline, delivery
                sleep(0.1)

        receipt = wait_delivery(saved, "sent")
        request(host, receipt, owner, status=HTTPStatus.NOT_FOUND)
        messages = (tmp_path / "offline-multi-dms.jsonl").read_text().splitlines()
        assert len(messages) == 1
        guild, recipient, _, text = json.loads(messages[0])
        assert (guild, recipient) == (GUILD_B, OWNER)
        assert "**TLW** — SKADI sent you a communication." in text
        assert body["text"] not in text and "North" not in text

        # The recipient retains a role in North, but no notification can use it in South.
        roster[str(GUILD_B)][CONFIG.handler_user_id]["roles"] = [ROLE_A]
        save_roles()
        withheld = request(host, message_path, dual_in_dm, body, key="revoked-recipient-notice")
        wait_delivery(withheld, "unavailable")
        assert (tmp_path / "offline-multi-dms.jsonl").read_text().splitlines() == messages

        # Both draft methods defer with expired membership, including older clients
        # that send no background header. A user action revalidates the original draft.
        drafts = "/api/activity/text-drafts?campaign=" + south.id
        field = '["pilot","scene-portrayal","synthetic-room","transmission"]'
        original = {"fields": {field: {"revision": 0, "value": "First draft"}}}
        saved_draft = request(host, drafts, dual_in_dm, original)
        edit = {"fields": {field: {"revision": 1, "value": "Edited while deferred"}}}
        clock = tmp_path / "offline-multi-clock"
        clock.write_text("121")
        for data in (None, json.dumps(edit).encode()):
            autosave = Request(
                host["origin"] + drafts,
                data=data,
                headers={
                    "Authorization": "Bearer " + dual_in_dm,
                    "Origin": host["discord_activity_origin"],
                    "Content-Type": "application/json",
                },
            )
            with urlopen(autosave, timeout=10) as response:
                assert response.status == HTTPStatus.NO_CONTENT
                assert response.headers["Retry-After"] == str(oauth.MEMBERSHIP_CACHE_SECONDS)
                assert response.read() == b""
        request(host, path + south.id, dual_in_dm)
        assert request(host, drafts, dual_in_dm) == saved_draft
        assert request(host, drafts, dual_in_dm, edit)["fields"][field] == {
            "revision": 2,
            "value": "Edited while deferred",
        }

        roster[str(GUILD_B)][CONFIG.other_user_id]["roles"] = [ROLE_A]
        save_roles()
        clock.write_text("242")
        for background_route in ("/api/player-setup", "/api/presence", "/api/dm-receipts"):
            background = Request(
                host["origin"] + background_route + "?campaign=" + south.id,
                headers={
                    "Authorization": "Bearer " + dual_in_dm,
                    "X-Harpy-Background": "1",
                },
            )
            with urlopen(background, timeout=10) as response:
                assert response.status == HTTPStatus.NO_CONTENT
                assert response.headers["Retry-After"] == str(oauth.MEMBERSHIP_CACHE_SECONDS)
                assert response.read() == b""
        # Interactive posting rechecks Discord now and rejects the revoked role,
        # even while optional background refresh is deferred.
        denied = request(
            host,
            "/api/player-setup/room-post?campaign=" + south.id,
            dual_in_dm,
            {"target": "relay", "text": "This must not be written."},
            status=HTTPStatus.FORBIDDEN,
        )
        assert denied["campaign_role_required"]
        assert "reauthenticate" not in denied
        assert [row["id"] for row in request(host, "/api/campaigns", dual_in_dm)["campaigns"]] == [
            north.id
        ]
        request(host, path + south.id, dual_in_dm, status=HTTPStatus.FORBIDDEN)
        refreshed = sign_in(host, "other")
        assert [row["id"] for row in request(host, "/api/campaigns", refreshed)["campaigns"]] == [
            north.id
        ]
        request(host, path + south.id, refreshed, status=HTTPStatus.FORBIDDEN)

        roster[str(GUILD_B)][CONFIG.other_user_id]["roles"] = [ROLE_B]
        save_roles()
        clock.write_text("363")
        assert {row["id"] for row in request(host, "/api/campaigns", dual_in_dm)["campaigns"]} == {
            north.id,
            south.id,
        }
        assert request(host, drafts, dual_in_dm)["fields"][field] == {
            "revision": 2,
            "value": "Edited while deferred",
        }

    # Reopening the same store and replaying the original command keeps the DM receipt.
    for uid in (CONFIG.other_user_id, CONFIG.handler_user_id):
        roster[str(GUILD_B)][uid]["roles"] = [ROLE_B]
    save_roles()
    with offline_activity(tmp_path, *options) as reopened:
        sender = sign_in(reopened, "other")
        replay = request(reopened, message_path, sender, body, key="scoped-multi-notice")
        assert replay == saved
        assert request(reopened, receipt, sender)["recipients"][0]["status"] == "sent"
        assert (tmp_path / "offline-multi-dms.jsonl").read_text().splitlines() == messages
