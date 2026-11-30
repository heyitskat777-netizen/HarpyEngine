"""Server-owner setup for the Discord resources used by Activity campaigns."""

import asyncio
import re
import sqlite3
from contextlib import closing, nullcontext
from dataclasses import dataclass
from uuid import uuid4
from weakref import WeakValueDictionary

import discord
from campaign_registry import CampaignBindingError
from discord import app_commands

AUDIT_REASON = "HarpyEngine Discord campaign setup"
WELCOME = (
    "Welcome to HarpyEngine. Ask the server owner for the campaign role, then use "
    "/activity-campaign launch in the campaign channel. Play happens in the Activity."
)
PRIVATE = (
    "Use /activity-campaign launch here once the server owner binds this campaign. "
    "Session Zero and play are in the Activity."
)


@dataclass(frozen=True)
class Resource:
    kind: str
    key: str
    marker: str
    id: int | None


@dataclass(frozen=True)
class Setup:
    welcome: int
    channel: int
    role: int


class ServerSetup:
    def __init__(self, registry, application_id, guild_id, *, activity_work=None):
        self.registry = registry
        self.application_id = application_id
        self.guild_id = guild_id
        self.activity_work = activity_work
        self.lock = asyncio.Lock()

    def reserve(self, kind, key):
        # This is Discord routing metadata, not campaign state. Save a marker before
        # making a Discord write so a retry can recover a successful but lost reply.
        path = self.registry.path
        path.parent.mkdir(parents=True, exist_ok=True)
        scope = (str(self.application_id), str(self.guild_id), key, kind)
        with closing(sqlite3.connect(path, timeout=5)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS discord_setup_resources (
                application_id TEXT NOT NULL, guild_id TEXT NOT NULL, name_key TEXT NOT NULL,
                kind TEXT NOT NULL, marker TEXT NOT NULL, resource_id TEXT,
                PRIMARY KEY (application_id, guild_id, name_key, kind))""")
            db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS one_discord_setup_per_role
                ON discord_setup_resources (application_id, guild_id, resource_id)
                WHERE kind='role' AND resource_id IS NOT NULL""")
            db.execute(
                "INSERT OR IGNORE INTO discord_setup_resources VALUES (?, ?, ?, ?, ?, NULL)",
                (*scope, uuid4().hex),
            )
            marker, value = db.execute(
                """SELECT marker, resource_id FROM discord_setup_resources
                   WHERE application_id=? AND guild_id=? AND name_key=? AND kind=?""",
                scope,
            ).fetchone()
        return Resource(kind, key, marker, int(value) if value else None)

    def record(self, resource, resource_id):
        with closing(sqlite3.connect(self.registry.path, timeout=5)) as db, db:
            try:
                saved = db.execute(
                    """UPDATE discord_setup_resources SET resource_id=?
                   WHERE application_id=? AND guild_id=? AND name_key=? AND kind=?
                     AND marker=? AND (resource_id IS NULL OR resource_id=?)""",
                    (
                        str(resource_id),
                        str(self.application_id),
                        str(self.guild_id),
                        resource.key,
                        resource.kind,
                        resource.marker,
                        str(resource_id),
                    ),
                )
            except sqlite3.IntegrityError:
                raise CampaignBindingError("That role belongs to another Discord setup.") from None
            if saved.rowcount != 1:
                raise CampaignBindingError("This setup changed. Run /discord-setup again.")

    async def owner(self, interaction):
        if (
            interaction.application_id != self.application_id
            or interaction.guild_id != self.guild_id
        ):
            raise CampaignBindingError("Run this in this Activity's configured Discord server.")
        guild = await interaction.client.fetch_guild(self.guild_id)
        if interaction.user.id != guild.owner_id:
            raise CampaignBindingError("Only the Discord server owner can set up this campaign.")
        bot = await guild.fetch_member(interaction.client.user.id)
        if not bot.guild_permissions.manage_roles:
            raise CampaignBindingError("Give the HarpyEngine bot Manage Roles to assign access.")
        return guild, bot

    @staticmethod
    def check_role(role, guild, bot):
        if (
            role.guild.id != guild.id
            or role.is_default()
            or role.managed
            or role.permissions.value
            or not role < bot.top_role
        ):
            raise CampaignBindingError(
                "Choose an access-only role with no server permissions, below the bot's top role."
            )

    @staticmethod
    def check_private(channel, guild, role, bot):
        if (
            not isinstance(channel, discord.TextChannel)
            or channel.guild.id != guild.id
            or channel.overwrites_for(guild.default_role).view_channel is not False
            or channel.overwrites_for(role).view_channel is not True
            or any(
                overwrite.view_channel is True and target.id not in (role.id, bot.id)
                for target, overwrite in channel.overwrites.items()
            )
        ):
            raise CampaignBindingError(
                "The setup's campaign channel is no longer role-private. Check its permissions."
            )

    async def channel(self, guild, channels, resource, name, topic, overwrites):
        marker = f"HarpyEngine setup {resource.marker}"
        channel = locate(
            channels, resource, lambda row: getattr(row, "topic", "") == topic + marker
        )
        if channel is None:
            if any(row.name == name for row in channels):
                name = f"{name}-{resource.marker[:8]}"
            channel = await guild.create_text_channel(
                name, topic=topic + marker, overwrites=overwrites, reason=AUDIT_REASON
            )
        await asyncio.to_thread(self.record, resource, channel.id)
        return channel

    async def provision(self, interaction, name, existing_role_id):
        guard = self.activity_work
        with guard() if guard else nullcontext(True) as allowed:
            if not allowed:
                raise CampaignBindingError("HarpyEngine is in maintenance. Try again later.")
            return await self._provision(interaction, name, existing_role_id)

    async def _provision(self, interaction, name, existing_role_id):
        name = name.strip()
        if not 1 <= len(name) <= 80 or not name.isprintable():
            raise CampaignBindingError("Enter a campaign name of 1–80 characters on one line.")
        key = name.casefold()
        async with self.lock:
            guild, bot = await self.owner(interaction)
            if not bot.guild_permissions.manage_channels:
                raise CampaignBindingError(
                    "Give the HarpyEngine bot Manage Channels to set up rooms."
                )
            roles = await guild.fetch_roles()
            channels = await guild.fetch_channels()
            bindings = await asyncio.to_thread(
                self.registry.bindings, str(self.application_id), str(self.guild_id)
            )
            saved_channel = await asyncio.to_thread(self.reserve, "campaign", key)
            if any(
                binding.name.casefold() == key and binding.channel_id != str(saved_channel.id)
                for binding in bindings
            ):
                raise CampaignBindingError(
                    "That campaign is already bound. Use its existing channel."
                )
            saved_role = await asyncio.to_thread(self.reserve, "role", key)
            if existing_role_id is not None and saved_role.id not in (None, existing_role_id):
                raise CampaignBindingError("This setup already uses a different role.")
            role_name = f"HarpyEngine · {name[:70]} · {saved_role.marker[:8]}"
            role = locate(
                roles, saved_role, lambda row: row.name.casefold() == role_name.casefold()
            )
            if existing_role_id is not None:
                selected = next((row for row in roles if row.id == existing_role_id), None)
                if selected is None or (role is not None and role.id != selected.id):
                    raise CampaignBindingError("The selected role is unavailable for this setup.")
                role = selected
            if role is not None:
                self.check_role(role, guild, bot)
                self.check_binding(bindings, role.id, saved_channel.id)
            else:
                role = await guild.create_role(
                    name=role_name, permissions=discord.Permissions.none(), reason=AUDIT_REASON
                )
                self.check_role(role, guild, bot)
            await asyncio.to_thread(self.record, saved_role, role.id)

            # Finish the welcome room before opening the private campaign room. Never
            # edit an existing room or adopt one just because it has the same name.
            saved_welcome = await asyncio.to_thread(self.reserve, "welcome", "")
            welcome = await self.channel(
                guild,
                channels,
                saved_welcome,
                "harpyengine-welcome",
                WELCOME + " ",
                {
                    guild.default_role: discord.PermissionOverwrite(
                        view_channel=True, read_message_history=True, send_messages=False
                    ),
                    bot: discord.PermissionOverwrite(view_channel=True),
                },
            )
            slug = re.sub(r"[^a-z0-9]+", "-", key).strip("-")[:65].rstrip("-")
            access = discord.PermissionOverwrite(
                view_channel=True, read_message_history=True, send_messages=True
            )
            campaign = await self.channel(
                guild,
                channels,
                saved_channel,
                f"harpyengine-{slug or saved_channel.marker[:8]}",
                PRIVATE + " ",
                {
                    guild.default_role: discord.PermissionOverwrite(view_channel=False),
                    role: access,
                    bot: access,
                },
            )
            self.check_private(campaign, guild, role, bot)
            return Setup(welcome.id, campaign.id, role.id)

    @staticmethod
    def check_binding(bindings, role_id, channel_id):
        if any(
            row.role_id == str(role_id) and row.channel_id != str(channel_id) for row in bindings
        ):
            raise CampaignBindingError("That role already grants access to another campaign.")

    async def grant(self, interaction, setup, member_ids):
        guard = self.activity_work
        with guard() if guard else nullcontext(True) as allowed:
            if not allowed:
                raise CampaignBindingError("HarpyEngine is in maintenance. Try again later.")
            return await self._grant(interaction, setup, member_ids)

    async def _grant(self, interaction, setup, member_ids):
        async with self.lock:
            guild, bot = await self.owner(interaction)
            role = next((row for row in await guild.fetch_roles() if row.id == setup.role), None)
            if role is None:
                raise CampaignBindingError("The setup's role is gone. No access was granted.")
            self.check_role(role, guild, bot)
            bindings = await asyncio.to_thread(
                self.registry.bindings, str(self.application_id), str(self.guild_id)
            )
            self.check_binding(bindings, role.id, setup.channel)
            self.check_private(await guild.fetch_channel(setup.channel), guild, role, bot)
            granted = already = skipped = 0
            for member_id in dict.fromkeys(member_ids):
                try:
                    member = await guild.fetch_member(member_id)
                    if member.bot or member.pending:
                        skipped += 1
                    elif member.get_role(role.id):
                        already += 1
                    else:
                        await member.add_roles(role, reason=AUDIT_REASON)
                        granted += 1
                except discord.HTTPException:
                    skipped += 1
            return granted, already, skipped


def locate(items, resource, unfinished):
    matches = [
        row
        for row in items
        if (row.id == resource.id if resource.id is not None else unfinished(row))
    ]
    if len(matches) > 1 or (not matches and resource.id is not None):
        raise CampaignBindingError(
            "A saved Discord setup resource is missing or ambiguous. No replacement was assumed."
        )
    return matches[0] if matches else None


class MemberPicker(discord.ui.UserSelect):
    def __init__(self, service, setup):
        super().__init__(placeholder="Choose members to give the campaign role", max_values=25)
        self.service = service
        self.setup = setup

    async def callback(self, interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            added, already, skipped = await self.service.grant(
                interaction, self.setup, [member.id for member in self.values]
            )
            text = f"Role added to {added}. Already had it: {already}. Not added: {skipped}."
            if skipped:
                text += " Check that they are active server members and try again."
        except CampaignBindingError as error:
            text = str(error)
        except (discord.HTTPException, OSError, sqlite3.Error):
            text = "Discord could not confirm role assignment. Select the members again to retry."
        await private_reply(interaction, text)


async def private_reply(interaction, text, **kwargs):
    await interaction.followup.send(
        text, ephemeral=True, allowed_mentions=discord.AllowedMentions.none(), **kwargs
    )


def discord_setup_command(registry, application_id, guild_id, *, activity_work=None):
    fixed_service = (
        ServerSetup(registry, application_id, guild_id, activity_work=activity_work)
        if guild_id
        else None
    )
    services = WeakValueDictionary()

    @app_commands.command(
        name="discord-setup",
        description="Prepare the Discord channels and access role for a campaign",
    )
    @app_commands.guild_only()
    @app_commands.describe(
        name="Campaign name", role="Reuse an existing access-only role (optional)"
    )
    async def discord_setup(
        interaction: discord.Interaction,
        name: app_commands.Range[str, 1, 80],
        role: discord.Role | None = None,
    ):
        await interaction.response.defer(ephemeral=True)
        try:
            server = interaction.guild_id
            if server is None or interaction.application_id != application_id:
                raise CampaignBindingError("Run this command in a Discord server with HarpyEngine.")
            service = fixed_service or services.get(server)
            if service is None:
                service = ServerSetup(registry, application_id, server, activity_work=activity_work)
                services[server] = service
            setup = await service.provision(interaction, name, role.id if role else None)
        except CampaignBindingError as error:
            await private_reply(interaction, str(error))
            return
        except (discord.HTTPException, OSError, sqlite3.Error):
            await private_reply(
                interaction,
                "Discord setup did not finish. Check the bot's Manage Channels and Manage Roles "
                "permissions, then rerun /discord-setup with the same campaign name.",
            )
            return
        picker = discord.ui.View(timeout=600)
        picker.add_item(MemberPicker(service, setup))
        await private_reply(
            interaction,
            f"Welcome: <#{setup.welcome}>\nCampaign: <#{setup.channel}>\nRole: <@&{setup.role}>\n"
            "Select the members who should get access, including yourself and your Handler. "
            "Then run `/activity-campaign create` with this name, campaign channel and role. "
            "Players can then use `/activity-campaign launch` in the campaign channel.",
            view=picker,
        )

    if fixed_service is None:
        discord_setup.allowed_installs = app_commands.AppInstallationType(guild=True, user=False)
        discord_setup.allowed_contexts = app_commands.AppCommandContext(
            guild=True, dm_channel=False, private_channel=False
        )
    return discord_setup
