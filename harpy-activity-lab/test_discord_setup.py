"""Exercise guided Discord setup against an in-process Discord provider."""

import asyncio
from dataclasses import dataclass
from http import HTTPStatus
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
import pytest
from campaign_bot import SetupBot, create_from_interaction
from campaign_registry import CampaignBindingError, CampaignRegistry
from discord_setup import ServerSetup

APP = 111111111111111111
GUILD = 222222222222222222
OWNER = 333333333333333333
PILOT = 444444444444444444
PARTICIPANTS = (OWNER, PILOT)


@dataclass(eq=False)
class Role:
    id: int
    name: str
    guild: object
    permissions: discord.Permissions
    position: int = 1
    managed: bool = False

    def is_default(self):
        return self.id == self.guild.id

    def __lt__(self, other):
        return self.position < other.position


class Member:
    def __init__(self, user_id, *, bot=False, pending=False):
        self.id = user_id
        self.bot = bot
        self.pending = pending
        self.roles = {}

    def get_role(self, role_id):
        return self.roles.get(role_id)

    async def add_roles(self, role, **_kwargs):
        self.roles[role.id] = role


class Guild:
    def __init__(self):
        self.id = GUILD
        self.owner_id = OWNER
        self.default_role = Role(GUILD, "@everyone", self, discord.Permissions.none(), position=0)
        self.bot = Member(APP, bot=True)
        self.bot.guild_permissions = discord.Permissions(manage_roles=True, manage_channels=True)
        self.bot.top_role = Role(APP, "bot", self, discord.Permissions.none(), position=10)
        self.members = {user_id: Member(user_id) for user_id in PARTICIPANTS} | {APP: self.bot}
        self.roles = {GUILD: self.default_role, APP: self.bot.top_role}
        self.channels = {}
        self.writes = []
        self.lose_role_reply = False

    async def fetch_member(self, member_id):
        return self.members[member_id]

    async def fetch_roles(self):
        return list(self.roles.values())

    async def fetch_channels(self):
        return list(self.channels.values())

    async def fetch_channel(self, channel_id):
        return self.channels[channel_id]

    async def create_role(self, *, name, permissions, **_kwargs):
        role_id = 500000000000000000 + len(self.roles)
        role = Role(role_id, name, self, permissions)
        self.roles[role_id] = role
        self.writes.append("role")
        if self.lose_role_reply:
            raise OSError("Discord created the role, but the response was lost.")
        return role

    async def create_text_channel(self, name, *, topic, overwrites, **_kwargs):
        channel_id = 600000000000000000 + len(self.channels)
        channel = Mock(spec=discord.TextChannel)
        channel.id, channel.name, channel.guild = channel_id, name, self
        channel.topic = topic
        channel.overwrites = overwrites.copy()
        channel.overwrites_for.side_effect = lambda target: channel.overwrites.get(
            target, discord.PermissionOverwrite()
        )
        self.channels[channel_id] = channel
        self.writes.append(name)
        return channel

    def interaction(self, user_id=OWNER, guild_id=GUILD):
        client = SimpleNamespace(user=self.bot, fetch_guild=AsyncMock(return_value=self))
        return SimpleNamespace(
            client=client,
            application_id=APP,
            guild_id=guild_id,
            user=self.members[user_id],
            guild=self,
            id=777777777777777777,
            response=SimpleNamespace(defer=AsyncMock()),
            followup=SimpleNamespace(send=AsyncMock()),
        )


def test_owner_provisions_private_rooms_assigns_members_and_binds_through_existing_command(
    tmp_path,
):
    guild = Guild()
    registry = CampaignRegistry(tmp_path / "activity-campaigns.sqlite3")
    bot = SetupBot(APP, GUILD, registry, allow_dm=True)
    interaction = guild.interaction()

    async def run():
        await bot.discord_setup.callback(interaction, "Northern Reach", None)
        welcome, channel = guild.channels.values()
        role = next(role for role in guild.roles.values() if role.id not in (GUILD, APP))
        assert welcome.overwrites_for(guild.default_role).view_channel is True
        assert welcome.overwrites_for(guild.default_role).send_messages is False
        assert channel.overwrites_for(guild.default_role).view_channel is False
        assert channel.overwrites_for(role).view_channel is True
        assert role.permissions.value == 0
        assert guild.writes == ["role", "harpyengine-welcome", "harpyengine-northern-reach"]
        message = interaction.followup.send.call_args
        assert message.kwargs["ephemeral"] is True
        assert message.kwargs["allowed_mentions"].roles is False
        assert "/activity-campaign create" in message.args[0]
        picker = message.kwargs["view"].children[0]
        assert isinstance(picker, discord.ui.UserSelect)
        service = picker.service
        assert await service.grant(interaction, picker.setup, (*PARTICIPANTS, APP, PILOT)) == (
            2,
            0,
            1,
        )
        assert [guild.members[member].get_role(role.id) for member in PARTICIPANTS] == [role, role]
        binding = create_from_interaction(
            registry, interaction, "Northern Reach", role, None, channel=channel
        )
        assert (binding.role_id, binding.channel_id) == (str(role.id), str(channel.id))

        reopened = ServerSetup(CampaignRegistry(registry.path), APP, GUILD)
        assert await reopened.provision(interaction, "northern reach", None) == picker.setup
        assert await reopened.grant(interaction, picker.setup, PARTICIPANTS) == (0, 2, 0)
        next_setup = await reopened.provision(interaction, "Distant Reach", None)
        assert next_setup.welcome == picker.setup.welcome
        assert next_setup.channel != picker.setup.channel
        assert next_setup.role != picker.setup.role

    asyncio.run(run())


def test_resume_recovers_lost_discord_role_reply(tmp_path):
    guild = Guild()
    registry = CampaignRegistry(tmp_path / "db")
    guild.lose_role_reply = True
    with pytest.raises(OSError, match="response was lost"):
        asyncio.run(ServerSetup(registry, APP, GUILD).provision(guild.interaction(), "Retry", None))
    assert guild.writes == ["role"]
    result = asyncio.run(
        ServerSetup(registry, APP, GUILD).provision(guild.interaction(), "retry", None)
    )
    assert result.role in guild.roles and guild.writes.count("role") == 1


def test_existing_role_can_be_reused_but_not_a_privileged_or_already_shared_role(tmp_path):
    guild = Guild()
    service = ServerSetup(CampaignRegistry(tmp_path / "db"), APP, GUILD)
    guild.roles[PILOT] = Role(PILOT, "campaign", guild, discord.Permissions.none())
    guild.roles[OWNER] = Role(OWNER, "admin", guild, discord.Permissions(administrator=True))

    async def run():
        for role in (GUILD, APP, OWNER):
            with pytest.raises(CampaignBindingError, match="access-only role"):
                await service.provision(guild.interaction(), "Invalid", role)
        assert not guild.writes
        result = await service.provision(guild.interaction(), "Use Existing", PILOT)
        assert result.role == PILOT and "role" not in guild.writes
        with pytest.raises(CampaignBindingError, match="another Discord setup"):
            await service.provision(guild.interaction(), "Don't Share", PILOT)

    asyncio.run(run())


def test_wrong_owner_wrong_server_missing_permissions_and_drift_stop_writes(tmp_path):
    guild = Guild()
    service = ServerSetup(CampaignRegistry(tmp_path / "db"), APP, GUILD)

    async def run():
        with pytest.raises(CampaignBindingError, match="owner"):
            await service.provision(guild.interaction(PILOT), "Campaign", None)
        with pytest.raises(CampaignBindingError, match="configured Discord server"):
            await service.provision(guild.interaction(guild_id=OWNER), "Campaign", None)
        guild.bot.guild_permissions.manage_channels = False
        with pytest.raises(CampaignBindingError, match="Manage Channels"):
            await service.provision(guild.interaction(), "Campaign", None)
        assert not guild.writes
        guild.bot.guild_permissions.manage_channels = True
        setup = await service.provision(guild.interaction(), "Campaign", None)
        with pytest.raises(CampaignBindingError, match="owner"):
            await service.grant(guild.interaction(PILOT), setup, (PILOT,))
        guild.channels[setup.channel].overwrites[guild.default_role].view_channel = True
        with pytest.raises(CampaignBindingError, match="no longer role-private"):
            await service.grant(guild.interaction(), setup, (PILOT,))
        assert not guild.members[PILOT].get_role(setup.role)

    asyncio.run(run())


def test_empty_activity_host_can_bind_and_open_its_first_campaign_without_restart(
    tmp_path, monkeypatch
):
    import mission_lab
    from discord_test_host import CONFIG, MANAGED_CHANNELS, MANAGED_ROLES
    from test_artwork_activity import offline_activity, request, sign_in

    monkeypatch.setattr(mission_lab, "RUNTIME", tmp_path)
    for name in ("GIRLFRAME_DATABASE_URL", "GIRLFRAME_RULES_REGISTRY", "GIRLFRAME_ENGINE_SANDBOX"):
        monkeypatch.setenv(name, "")
    registry = CampaignRegistry(tmp_path / "activity-campaigns.sqlite3")

    with offline_activity(
        tmp_path, "--bound-roster", "--managed-campaigns", "--empty-managed"
    ) as host:
        assert request(host, "/api/activity/config")["campaign_role_gate"] is True
        assert not registry.bindings(CONFIG.client_id, CONFIG.guild_id)
        assert not (tmp_path / "playtest-campaigns").exists()
        nonce = request(host, "/api/discord/challenge", data={})["nonce"]
        request(
            host,
            "/api/discord/session",
            data={"nonce": nonce, "code": "invited", "guild_id": CONFIG.guild_id},
            status=HTTPStatus.FORBIDDEN,
        )
        binding = registry.register(
            application_id=CONFIG.client_id,
            guild_id=CONFIG.guild_id,
            owner_id=CONFIG.handler_user_id,
            actor_id=CONFIG.handler_user_id,
            role_id=MANAGED_ROLES[0],
            role_guild_id=CONFIG.guild_id,
            handler_id=CONFIG.handler_user_id,
            interaction_id="777777777777777777",
            name="First Campaign",
            channel_id=MANAGED_CHANNELS[0],
            channel_guild_id=CONFIG.guild_id,
            provision=mission_lab.provision_managed_campaign,
        )
        token = sign_in(host, "invited")
        available = request(host, "/api/campaigns?channel=" + MANAGED_CHANNELS[0], token)
        assert available["campaigns"] == [{"id": binding.id, "name": "First Campaign"}]
        assert available["preferred"] == binding.id
        assert (
            request(host, "/api/player-setup?campaign=" + binding.id, token)["perspective"]
            == "pilot"
        )
