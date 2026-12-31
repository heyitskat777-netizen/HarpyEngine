"""Exercise the adopted command through discord.py's real guild CommandTree."""

import asyncio
import json
import os
import socket
import sqlite3
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import discord
import pytest
from activity_private_beta_launch import (
    DISCORD_EPOCH_MS,
    GROUP,
    GROUP_DESCRIPTION,
    LAUNCH_DESCRIPTION,
    Paths,
    PrivateBetaLaunch,
    Scope,
    ScopeError,
)
from campaign_bot import SetupBot, serve_commands
from discord.webhook.async_ import async_context
from discord_session import DiscordConfig

APP, GUILD, CHANNEL, OWNER, ROLE, COMMAND = [str(100000000000000000 + n) for n in range(1, 7)]
CANDIDATE = "a" * 40
HOST = "test-beta.example.ts.net"
NOW = 1_799_999_999.0
NONCE = "d" * 32
SCOPE = Scope(APP, GUILD, CHANNEL, OWNER, ROLE, COMMAND, HOST, CANDIDATE)
PATHS = Paths(
    "fixture-permit.json",
    "fixture-claims.sqlite3",
    "fixture-edge.lock",
    "fixture-run-",
    "fixture-private.json",
    "fixture-public.json",
    "fixture-closed.json",
    "fixture-stop.txt",
)


@pytest.fixture(autouse=True)
def no_egress(monkeypatch):
    original = socket.socket.connect

    def guarded(s, address):
        # Windows asyncio uses a private loopback socketpair.
        if isinstance(address, tuple) and address[0] in ("127.0.0.1", "::1"):
            return original(s, address)
        raise AssertionError("qualification must not contact external services")

    monkeypatch.setattr(socket.socket, "connect", guarded)

    def denied(*_args, **_kwargs):
        raise AssertionError("qualification must not resolve external services")

    monkeypatch.setattr(socket, "getaddrinfo", denied)


def put(path, value):
    path.write_text(json.dumps(value), encoding="ascii")


def record(data=None):
    base = dict(
        id=COMMAND,
        application_id=APP,
        guild_id=GUILD,
        type=1,
        name=GROUP,
        description=GROUP_DESCRIPTION,
        options=[dict(name="launch", type=1, description=LAUNCH_DESCRIPTION)],
    )
    if data:
        base.update(data)
    return base


def provision(*_args, **_kwargs):
    raise AssertionError("Read-only launch may not provision anything")


def prereq(policy, clock, nonce=NONCE):
    doc = policy.directory / PATHS.permit
    run = policy.edge / (PATHS.run_prefix + str(int(clock[0]) * 100 + int(nonce[0], 16)))
    run.mkdir(exist_ok=True)
    identity = dict(Host=HOST, Candidate=CANDIDATE)
    put(run / PATHS.private_ready, identity | {"RunNonce": nonce})
    put(run / PATHS.public_ready, identity)
    os.utime(run / PATHS.public_ready, ns=(int((clock[0] - 1) * 1e9),) * 2)
    (policy.edge / PATHS.edge_lock).touch()
    put(
        doc,
        SCOPE.policy_identity()
        | dict(
            mode="validation",
            folder=run.name,
            nonce=nonce,
            https_and_scope_verified=True,
            private_app_enabled=True,
        ),
    )
    return run


def fixture(tmp_path, activity_work=None):
    edge = tmp_path / "edge"
    control = tmp_path / "control"
    edge.mkdir(exist_ok=True)
    control.mkdir(exist_ok=True)
    clock = [NOW]
    policy = PrivateBetaLaunch(SCOPE, control, edge, PATHS, clock=lambda: clock[0])
    reg = Mock()
    binding = NS(application_id=APP, guild_id=GUILD, channel_id=CHANNEL, role_id=ROLE)
    reg.bindings.return_value = [binding]
    bot = SetupBot(
        int(APP),
        int(GUILD),
        reg,
        provision=provision,
        private_beta_launch=policy,
        activity_work=activity_work,
    )
    bot.application_info = AsyncMock(return_value=NS(id=int(APP), user_integration_config=None))
    role = NS(id=int(ROLE), permissions=discord.Permissions.none())
    guild = NS(
        id=int(GUILD),
        owner_id=int(OWNER),
        fetch_roles=AsyncMock(return_value=[role]),
        fetch_member=AsyncMock(return_value=NS(id=int(OWNER), bot=False, roles=[role])),
    )
    channel = NS(id=int(CHANNEL), guild=guild, type=discord.ChannelType.text)

    async def guilds(*, limit):
        assert limit == 2
        yield guild

    bot.fetch_guilds = guilds
    bot.fetch_guild = AsyncMock(return_value=guild)
    bot.fetch_channel = AsyncMock(return_value=channel)
    bot._connection._guilds = {int(GUILD): guild}
    bot.http.get_guild_commands = AsyncMock(return_value=[record()])
    bot.http.upsert_guild_command = AsyncMock(side_effect=AssertionError("Discord write"))
    bot.http.upsert_global_command = AsyncMock(side_effect=AssertionError("Discord write"))
    return policy, clock, reg, bot


def member():
    user = Mock(spec=discord.Member)
    user.id = int(OWNER)
    user.bot = False
    user.get_role.side_effect = lambda role: (
        NS(id=role, permissions=discord.Permissions.none()) if role == int(ROLE) else None
    )
    return user


def interaction(bot, clock, *, extra=False, sequence=1, **fields):
    leaf = {"name": "launch", "type": 1}
    if extra:
        leaf["options"] = []
    data = dict(id=COMMAND, guild_id=GUILD, type=1, name=GROUP, options=[leaf])
    evt = NS(
        id=((int(clock[0] * 1000) - DISCORD_EPOCH_MS) << 22) + sequence,
        data=data,
        client=bot,
        application_id=int(APP),
        guild_id=int(GUILD),
        channel_id=int(CHANNEL),
        type=discord.InteractionType.application_command,
        user=member(),
        response=NS(launch_activity=AsyncMock(), send_message=AsyncMock()),
        command_failed=False,
        _state=bot._connection,
        guild=bot.guilds[0],
        token="synthetic-no-token",
        _session=None,
    )
    for key, value in fields.items():
        setattr(evt, key, value)
    return evt


def no_ack(event):
    event.response.launch_activity.assert_not_awaited()
    event.response.send_message.assert_not_awaited()


def reservations(policy):
    with sqlite3.connect(policy.reservations.path) as db:
        return db.execute("SELECT count(*) FROM reservations").fetchone()[0]


@pytest.mark.parametrize("extra", [False, True])
def test_native_decoder_and_callback_once_across_restart(tmp_path, extra):
    async def check():
        policy, clock, registry, bot = fixture(tmp_path)
        await bot.setup_hook()
        await bot.on_ready()
        assert [command.name for command in bot.command.commands] == ["launch"]
        assert bot.tree.get_commands() == []
        assert bot.http.get_guild_commands.await_count == 1
        native_cmd = bot.command.get_command("launch")
        prereq(policy, clock)
        first = interaction(bot, clock, extra=extra)
        sent = []

        class Recorder:
            async def create_interaction_response(self, event_id, opaque, **kwargs):
                assert event_id == first.id and opaque == "synthetic-no-token"
                payload = kwargs["params"].payload
                sent.append(json.loads(payload) if isinstance(payload, str) else payload)
                return {"interaction": {"id": str(event_id)}}

        first.response = discord.InteractionResponse(first)
        tracker = async_context.set(Recorder())
        try:
            await bot.tree._call(first)
        finally:
            async_context.reset(tracker)
        assert first._cs_command is native_cmd
        assert sent == [{"type": 12}]
        assert registry.bindings.call_count == 2
        assert reservations(policy) == 1

        # New SDK client with the same existing registration and journal.
        recovered, clock2, _, bot2 = fixture(tmp_path)
        clock2[0] += 10
        await bot2.setup_hook()
        bot2.dispatch("disconnect")
        assert recovered.client is None
        await bot2.on_resumed()
        assert recovered.client is bot2
        assert bot2.http.get_guild_commands.await_count == 2
        replay = interaction(bot2, clock2, extra=not extra)
        replay.id = first.id
        await bot2.tree._call(replay)
        no_ack(replay)
        retry = interaction(bot2, clock2, sequence=2)
        await bot2.tree._call(retry)
        no_ack(retry)
        assert reservations(recovered) == 1
        for client in (bot, bot2):
            client.http.upsert_guild_command.assert_not_awaited()
            client.http.upsert_global_command.assert_not_awaited()

    asyncio.run(check())


def test_bad_scope_not_reserved_or_acknowledged(tmp_path):
    async def check():
        policy, clock, registry, bot = fixture(tmp_path)
        await bot.setup_hook()
        prereq(policy, clock)
        wrong_role = member()
        wrong_role.get_role.side_effect = None
        wrong_role.get_role.return_value = None
        wrong_owner = member()
        wrong_owner.id += 100
        wrong_role_permissions = member()
        wrong_role_permissions.get_role.side_effect = None
        wrong_role_permissions.get_role.return_value = NS(
            id=int(ROLE), permissions=discord.Permissions.all()
        )
        bad = (
            interaction(bot, clock, application_id=int(APP) + 20),
            interaction(bot, clock, guild_id=int(GUILD) + 20),
            interaction(bot, clock, channel_id=int(CHANNEL) + 20),
            interaction(bot, clock, user=wrong_role),
            interaction(bot, clock, user=wrong_owner),
            interaction(bot, clock, user=wrong_role_permissions),
            interaction(bot, clock, client=object()),
        )
        for evt in bad:
            await bot.tree._call(evt)
            no_ack(evt)
        wrong_command = interaction(bot, clock)
        wrong_command.data["id"] = str(int(COMMAND) + 20)
        await bot.tree._call(wrong_command)
        no_ack(wrong_command)
        bad_parse = interaction(bot, clock)
        bad_parse.data["guild_id"] = str(int(GUILD) + 20)
        with pytest.raises(discord.app_commands.CommandNotFound):
            await bot.tree._call(bad_parse)
        no_ack(bad_parse)
        assert reservations(policy) == 0
        assert registry.bindings.call_count == 0

    asyncio.run(check())


@pytest.mark.parametrize(
    "failure",
    [
        "app",
        "guild",
        "channel",
        "role",
        "owner",
        "command",
        "full_group",
        "user_install",
        "http_endpoint",
    ],
)
def test_metadata_mismatch_stops_before_adoption_or_writes(tmp_path, failure):
    async def check():
        policy, _, _, bot = fixture(tmp_path)
        if failure == "app":
            bot.application_info.return_value.id = int(APP) + 20
        if failure == "guild":

            async def wrong(*, limit):
                yield NS(id=int(GUILD) + 20)

            bot.fetch_guilds = wrong
        if failure == "channel":
            bot.fetch_channel.return_value.id = int(CHANNEL) + 20
        if failure == "role":
            bot.fetch_guild.return_value.fetch_roles.return_value[
                0
            ].permissions = discord.Permissions.all()
        if failure == "owner":
            bot.fetch_guild.return_value.fetch_member.return_value.roles = []
        if failure == "command":
            bot.http.get_guild_commands.return_value = [record({"id": str(int(COMMAND) + 20)})]
        if failure == "full_group":
            bot.http.get_guild_commands.return_value[0]["options"].append(
                dict(name="create", description="not allowed", type=1)
            )
        if failure == "user_install":
            bot.application_info.return_value.user_integration_config = object()
        if failure == "http_endpoint":
            bot.application_info.return_value.interactions_endpoint_url = (
                "https://not-authorized.invalid"
            )
        with pytest.raises(RuntimeError):
            await bot.setup_hook()
        assert policy.client is None
        bot.http.upsert_guild_command.assert_not_awaited()
        bot.http.upsert_global_command.assert_not_awaited()

    asyncio.run(check())


@pytest.mark.parametrize(
    "closed",
    [
        "none",
        "orphan",
        "closed",
        "stop",
        "expired",
        "wrong_pin",
        "wrong_binding",
        "revoked_in_native",
    ],
)
def test_closed_or_stale_route_no_ack(tmp_path, closed):
    async def check():
        policy, clock, registry, bot = fixture(tmp_path)
        await bot.setup_hook()
        if closed != "none":
            run = prereq(policy, clock)
            if closed == "orphan":
                (policy.edge / PATHS.edge_lock).unlink()
            if closed == "closed":
                put(run / PATHS.closed, {"Closed": True})
            if closed == "stop":
                (run / PATHS.stop).write_text(NONCE)
            if closed == "expired":
                clock[0] += 300
            if closed == "wrong_pin":
                put(run / PATHS.public_ready, {"Host": HOST, "Candidate": "b" * 40})
            if closed == "wrong_binding":
                registry.bindings.return_value[0].channel_id = str(int(CHANNEL) + 20)
            if closed == "revoked_in_native":
                previous = registry.bindings.return_value

                def cut(*_):
                    if registry.bindings.call_count == 2:
                        (policy.directory / PATHS.permit).unlink()
                    return previous

                registry.bindings.side_effect = cut
        evt = interaction(bot, clock)
        await bot.tree._call(evt)
        no_ack(evt)
        # A closure during the native lookup may spend, but cannot replay, the reservation.
        assert reservations(policy) == (1 if closed == "revoked_in_native" else 0)

    asyncio.run(check())


def test_uncertain_launch_is_spent_even_if_no_ack_observed(tmp_path):
    async def check():
        policy, clock, _, bot = fixture(tmp_path)
        await bot.setup_hook()
        prereq(policy, clock)
        first = interaction(bot, clock)
        first.response.launch_activity.side_effect = OSError("synthetic disconnect")
        await bot.tree._call(first)
        first.response.launch_activity.assert_awaited_once()
        clock[0] += 10
        second = interaction(bot, clock, extra=True)
        await bot.tree._call(second)
        no_ack(second)
        assert reservations(policy) == 1

    asyncio.run(check())


def test_profile_has_distinct_app_guild_port_and_no_bot_facilities(tmp_path):
    policy, _, reg, _ = fixture(tmp_path)
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    cfg = DiscordConfig(APP, "dummy", GUILD)
    profile = dict(
        vars(SCOPE),
        deployment="private-beta",
        machine=socket.gethostname().upper(),
        runtime=str(runtime),
        edge=str(policy.edge),
        port=20080,
        paths=vars(PATHS),
    )
    doc = policy.directory / "scope.json"
    put(doc, profile)
    assert (
        PrivateBetaLaunch.load(
            doc, runtime=runtime, build=CANDIDATE, config=cfg, port=20080, default_port=8799
        ).scope
        == SCOPE
    )
    for field, value in [
        ("deployment", "live"),
        ("machine", "wrong-host"),
        ("port", 8799),
        ("runtime", str(tmp_path)),
        ("candidate", "e" * 40),
        ("app", str(int(APP) + 20)),
        ("guild", str(int(GUILD) + 20)),
    ]:
        put(doc, profile | {field: value})
        with pytest.raises(ScopeError):
            PrivateBetaLaunch.load(
                doc, runtime=runtime, build=CANDIDATE, config=cfg, port=20080, default_port=8799
            )
    put(doc, profile)
    with pytest.raises(ScopeError):
        PrivateBetaLaunch.load(
            doc,
            runtime=runtime,
            build=CANDIDATE,
            config=DiscordConfig(APP, "dummy", GUILD, allow_dm=True),
            port=20080,
            default_port=8799,
        )
    for flags in (
        {"multi_server": True},
        {"allow_dm": True},
        {"retire_legacy": True},
        {"list_commands": True},
    ):
        with pytest.raises(RuntimeError):
            SetupBot(int(APP), int(GUILD), reg, private_beta_launch=policy, **flags)
    with (
        pytest.raises(RuntimeError),
        serve_commands(
            cfg, reg, "dummy", provision, private_beta_launch=policy, inbox_notices=object()
        ),
    ):
        pass


def test_default_live_command_registration_is_unchanged(tmp_path):
    async def check():
        _, _, reg, _ = fixture(tmp_path)
        bot = SetupBot(int(APP), int(GUILD), reg)
        bot.application_info = AsyncMock(return_value=NS(id=int(APP)))
        bot.http.upsert_guild_command = AsyncMock()
        await bot.setup_hook()
        assert bot.http.upsert_guild_command.await_count == 2
        group = bot.http.upsert_guild_command.await_args_list[0].args[2]
        assert {opt["name"] for opt in group["options"]} == {"create", "help", "launch"}

    asyncio.run(check())
