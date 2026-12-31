"""Set up and launch private Activity campaigns with the HarpyEngine Discord bot."""

import argparse
import asyncio
import json
import logging
import os
import sqlite3
import subprocess
from concurrent.futures import Future
from contextlib import contextmanager, nullcontext
from pathlib import Path
from threading import Thread

import discord
from aiohttp import ClientError
from campaign_registry import (
    RUNTIME,
    SNOWFLAKE,
    CampaignBindingError,
    CampaignRegistry,
    HandlerTransferPrompt,
)
from discord import app_commands
from discord_setup import discord_setup_command

logger = logging.getLogger("harpy_activity.discord")
RETIRE_ENV = "GIRLFRAME_ACTIVITY_RETIRE_LEGACY_COMMANDS"


def add_help(group):
    @group.command(name="help", description="Find campaign setup, play and safety in the Activity")
    async def help_command(interaction: discord.Interaction):
        await interaction.response.send_message(
            "**HarpyEngine Activity**\n"
            "Server owner: use `/discord-setup` to prepare the channels and campaign role, "
            "then `/activity-campaign create` to bind them. Give the role to everyone who "
            "should enter.\n"
            "Use `/activity-campaign launch` in the bound channel, then sign in. Use the "
            "Activity for Session Zero, sheets, Plays and the private Inbox.\n"
            "Use **Safety** in the Activity header to pause without giving a reason. "
            "If the Activity is unavailable, stop play and tell your group out of character.",
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )


def create_from_interaction(
    registry,
    interaction,
    name,
    role,
    handler,
    *,
    guild=None,
    channel=None,
    provision=None,
    facilitator=None,
    update_existing=False,
    review_handler=False,
):
    guild = guild if guild is not None else interaction.guild
    if guild is None or interaction.guild_id != guild.id:
        raise CampaignBindingError("Run this command in the Discord server.")
    if interaction.user.id != guild.owner_id:
        raise CampaignBindingError("Only the Discord server owner can create a campaign.")
    if handler is not None and (handler.guild.id != guild.id or handler.bot):
        raise CampaignBindingError("Choose a human Handler in this Discord server.")
    if facilitator is not None and (
        facilitator.guild.id != guild.id or facilitator.bot or facilitator.get_role(role.id) is None
    ):
        raise CampaignBindingError("Choose a human Facilitator who already has the campaign role.")
    return registry.register(
        application_id=str(interaction.application_id),
        guild_id=str(guild.id),
        owner_id=str(guild.owner_id),
        actor_id=str(interaction.user.id),
        role_id=str(role.id),
        role_guild_id=str(role.guild.id),
        handler_id=str(handler.id if handler else interaction.user.id),
        interaction_id=str(interaction.id),
        name=name,
        channel_id=str(channel.id) if channel else None,
        channel_guild_id=str(channel.guild.id) if channel else None,
        provision=provision,
        facilitator_id=str(facilitator.id) if facilitator else None,
        update_existing=update_existing,
        handler_selected=handler is not None,
        review_handler=review_handler,
    )


async def launch_activity(interaction, activity_work):
    with activity_work() if activity_work else nullcontext(True) as allowed:
        if allowed:
            await interaction.response.launch_activity()
        else:
            await interaction.response.send_message(
                "HarpyEngine is in maintenance. Reopen after it restarts.", ephemeral=True
            )


def handler_transfer_text(prompt):
    review = prompt.review
    previous = f"<@{review.previous}>" if review.previous is not None else "None"
    text = (
        "**Review Handler Transfer**\n"
        f"Current Handler: {previous} · Proposed Handler: <@{review.nominee}>.\n"
        "The campaign, player sheets, committed ranks, and Facilitator stay in place. "
        "Private records and pending decisions do not transfer."
    )
    if review.resets:
        text += "\n**Setup to file again**\n" + "\n".join("- " + item for item in review.resets)
    else:
        text += "\nNo saved setup decisions need to be reset."
    if prompt.blockers or review.blockers:
        text += "\n**Blocked**\n" + "\n".join(
            "- " + item for item in (*review.blockers, *prompt.blockers)
        )
    if prompt.recovering:
        text += (
            "\nAn earlier confirmation was interrupted. Confirm to recover it. "
            "Cancel does not undo an earlier submitted confirmation."
        )
    return text


class HandlerTransferView(discord.ui.View):
    def __init__(self, registry, prompt, owner, activity_work):
        super().__init__(timeout=600)
        self.registry, self.prompt = registry, prompt
        self.owner, self.activity_work = owner, activity_work
        self.cancelled = False
        self.submitted = False
        self.lock = asyncio.Lock()
        self.confirm.disabled = bool(prompt.blockers or prompt.review.blockers)

    async def interaction_check(self, interaction):
        binding = self.prompt.binding
        if (
            interaction.user.id != self.owner
            or str(interaction.guild_id) != binding.guild_id
            or str(interaction.application_id) != binding.application_id
        ):
            await interaction.response.send_message(
                "This transfer belongs to the owner in the original server.", ephemeral=True
            )
            return False
        return True

    @discord.ui.button(label="Confirm", style=discord.ButtonStyle.primary)
    async def confirm(self, interaction, button):
        if not await self.interaction_check(interaction):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        async with self.lock:
            try:
                if self.cancelled:
                    raise CampaignBindingError("This Handler transfer was cancelled.")
                binding = self.prompt.binding
                guild = await interaction.client.fetch_guild(interaction.guild_id)
                if guild.id != int(binding.guild_id) or guild.owner_id != self.owner:
                    raise CampaignBindingError("Only the current Discord server owner can confirm.")
                nominee = await guild.fetch_member(self.prompt.review.nominee)
                if (
                    nominee.id != self.prompt.review.nominee
                    or nominee.guild.id != guild.id
                    or nominee.bot
                    or getattr(nominee, "pending", False)
                    or guild.get_role(int(binding.role_id)) is None
                    or nominee.get_role(int(binding.role_id)) is None
                ):
                    raise CampaignBindingError("The nominee needs the current campaign role.")
                channel = await interaction.client.fetch_channel(int(binding.channel_id))
                if (
                    not isinstance(channel, (discord.TextChannel, discord.VoiceChannel))
                    or channel.id != int(binding.channel_id)
                    or channel.guild.id != guild.id
                ):
                    raise CampaignBindingError("The reviewed campaign channel changed.")
                with self.activity_work() if self.activity_work else nullcontext(True) as allowed:
                    if not allowed:
                        raise CampaignBindingError(
                            "HarpyEngine is in maintenance. Try again later."
                        )
                    self.submitted = True
                    await asyncio.to_thread(
                        self.registry.confirm_handler_transfer, self.prompt, self.owner
                    )
                message = (
                    "Handler transfer saved. Reopen the Activity to see the current setup. "
                    "Only the new Handler receives appointment-based controls."
                )
            except CampaignBindingError as error:
                message = str(error)
            except discord.HTTPException:
                message = "Discord could not verify the reviewed campaign and nominee. Try again."
            except (OSError, RuntimeError, sqlite3.Error, ValueError):
                message = "Transfer could not be verified. Retry this confirmation."
            await interaction.followup.send(
                message, ephemeral=True, allowed_mentions=discord.AllowedMentions.none()
            )

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction, button):
        if not await self.interaction_check(interaction):
            return
        async with self.lock:
            no_undo = self.submitted or self.prompt.recovering
            message = (
                "Closing this prompt does not undo a submitted transfer."
                if no_undo
                else "Handler transfer cancelled. No changes were made."
            )
            self.cancelled = True
            await interaction.response.edit_message(content=message, view=None)
            self.stop()


def setup_command(
    registry, provision, *, global_launch=None, activity_work=None, private_beta_launch=None
):
    contexts = {}
    if global_launch is not None:
        allow_dm, user_installs = global_launch
        contexts = {
            "allowed_contexts": app_commands.AppCommandContext(
                guild=True, dm_channel=allow_dm, private_channel=user_installs
            ),
            "allowed_installs": app_commands.AppInstallationType(guild=True, user=user_installs),
        }
    group = app_commands.Group(
        name="activity-campaign",
        description="Set up or launch a private HarpyEngine Activity campaign",
        **contexts,
    )
    add_help(group)

    @group.command(name="create", description="Create an Activity campaign or update the same name")
    @app_commands.describe(
        name="Campaign name",
        role="Members with this role can enter",
        channel="Launching the Activity here opens this campaign",
        handler="The campaign Handler, defaults to the server owner",
        facilitator="Optional human Facilitator who already has the campaign role",
    )
    async def create(
        interaction: discord.Interaction,
        name: app_commands.Range[str, 1, 80],
        role: discord.Role,
        channel: discord.TextChannel | discord.VoiceChannel,
        handler: discord.Member | None = None,
        facilitator: discord.Member | None = None,
    ):
        if interaction.guild_id is None:
            await interaction.response.send_message(
                "Only the Discord server owner can create a campaign.", ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True)
        try:
            guild = await interaction.client.fetch_guild(interaction.guild_id)
            if guild.owner_id != interaction.user.id:
                raise CampaignBindingError("Only the Discord server owner can create a campaign.")
            current_role = guild.get_role(role.id)
            if current_role is None:
                raise CampaignBindingError("Choose an existing Discord role from this server.")
            if facilitator is not None:
                facilitator = await guild.fetch_member(facilitator.id)
            if handler is not None:
                handler = await guild.fetch_member(handler.id)
                if handler.get_role(current_role.id) is None:
                    raise CampaignBindingError(
                        "Choose a Handler who already has the campaign role."
                    )
            current_channel = await interaction.client.fetch_channel(channel.id)
            if (
                not isinstance(current_channel, (discord.TextChannel, discord.VoiceChannel))
                or current_channel.guild.id != guild.id
            ):
                raise CampaignBindingError("Choose a text or voice channel in this Discord server.")
            with activity_work() if activity_work else nullcontext(True) as allowed:
                if not allowed:
                    raise CampaignBindingError("HarpyEngine is in maintenance. Try again later.")
                saved = await asyncio.to_thread(
                    create_from_interaction,
                    registry,
                    interaction,
                    name,
                    current_role,
                    handler,
                    guild=guild,
                    channel=current_channel,
                    provision=provision,
                    facilitator=facilitator,
                    update_existing=True,
                    review_handler=True,
                )
        except CampaignBindingError as error:
            await interaction.followup.send(str(error), ephemeral=True)
            return
        except discord.HTTPException:
            await interaction.followup.send(
                "Discord could not verify this server. Try again.", ephemeral=True
            )
            return
        except (
            OSError,
            RuntimeError,
            sqlite3.Error,
            subprocess.SubprocessError,
            ValueError,
        ):
            await interaction.followup.send(
                "HarpyEngine could not prepare the campaign store. Try again.",
                ephemeral=True,
            )
            return
        if isinstance(saved, HandlerTransferPrompt):
            await interaction.followup.send(
                handler_transfer_text(saved),
                view=HandlerTransferView(registry, saved, interaction.user.id, activity_work),
                ephemeral=True,
                allowed_mentions=discord.AllowedMentions.none(),
            )
            return
        await interaction.followup.send(
            f"Saved **{discord.utils.escape_markdown(saved.name)}** for role "
            f"**{discord.utils.escape_markdown(role.name)}** "
            f"in **#{discord.utils.escape_markdown(channel.name)}**. "
            + ("Facilitator selected. " if facilitator else "")
            + "Assign that role to the Handler and pilots so they can use "
            "`/activity-campaign launch` in the bound channel.",
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    async def launch_bound(interaction):
        member = interaction.user
        if interaction.guild_id is None and global_launch is not None and global_launch[0]:
            # Private launch has no guild; OAuth verifies each campaign before displaying it.
            await launch_activity(interaction, activity_work)
            return
        if interaction.guild_id is None or not isinstance(member, discord.Member):
            await interaction.response.send_message(
                "Run this command in the campaign's Discord server.", ephemeral=True
            )
            return
        try:
            bindings = await asyncio.wait_for(
                asyncio.to_thread(
                    registry.bindings,
                    str(interaction.application_id),
                    str(interaction.guild_id),
                ),
                timeout=1,
            )
        except (TimeoutError, sqlite3.Error):
            await interaction.response.send_message(
                "HarpyEngine could not read the campaign binding. Try again.",
                ephemeral=True,
            )
            return
        binding = next(
            (item for item in bindings if item.channel_id == str(interaction.channel_id)),
            None,
        )
        if binding is None:
            await interaction.response.send_message(
                "This channel has no Activity campaign. Run the command in the bound channel.",
                ephemeral=True,
            )
            return
        if member.get_role(int(binding.role_id)) is None:
            await interaction.response.send_message(
                "You need the Discord role assigned to this channel's campaign.",
                ephemeral=True,
            )
            return
        await launch_activity(interaction, activity_work)

    @group.command(name="launch", description="Open the campaign bound to this channel")
    async def launch(interaction: discord.Interaction):
        if private_beta_launch is None:
            await launch_bound(interaction)
        else:
            await private_beta_launch.forward(interaction, registry, launch_bound)

    return group


def dm_command(include_user_installs, *, activity_work=None):
    group = app_commands.Group(
        name="activity-campaign",
        description="Open a private HarpyEngine Activity campaign or get help",
        allowed_contexts=app_commands.AppCommandContext(
            guild=False, dm_channel=True, private_channel=include_user_installs
        ),
        allowed_installs=app_commands.AppInstallationType(guild=True, user=include_user_installs),
    )
    add_help(group)

    @group.command(name="launch", description="Open your HarpyEngine campaign")
    async def launch(interaction: discord.Interaction):
        # A DM carries no server roles. Activity sign-in checks the private server.
        await launch_activity(interaction, activity_work)

    return group


class SetupBot(discord.Client):
    def __init__(
        self,
        application_id,
        guild_id,
        registry,
        *,
        allow_dm=False,
        provision=None,
        retire_legacy=False,
        list_commands=False,
        multi_server=False,
        activity_work=None,
        membership=None,
        private_beta_launch=None,
    ):
        if private_beta_launch is not None:
            scope = private_beta_launch.scope
            if (str(application_id), str(guild_id)) != (scope.app, scope.guild) or (
                allow_dm or retire_legacy or list_commands or multi_server or membership
            ):
                raise RuntimeError("Private Activity command scope did not qualify.")
        self.private_beta_launch = private_beta_launch
        super().__init__(
            intents=discord.Intents(guilds=True, members=membership is not None),
            application_id=application_id,
            member_cache_flags=discord.MemberCacheFlags.none(),
            chunk_guilds_at_startup=False,
            enable_debug_events=membership is not None,
        )
        self.membership = membership
        self.member_stream_ready = False
        self.activity_id = application_id
        self.target = discord.Object(id=guild_id) if guild_id is not None else None
        self.registry = registry
        self.provision = provision
        self.activity_work = activity_work
        self.multi_server = multi_server
        self.allow_dm = allow_dm
        self.retire_legacy = retire_legacy
        self.list_commands = list_commands
        self.tree = app_commands.CommandTree(self, fallback_to_global=private_beta_launch is None)
        self.command = setup_command(
            registry,
            provision,
            activity_work=activity_work,
            private_beta_launch=private_beta_launch,
        )
        if private_beta_launch is not None:
            for command in self.command.commands:
                if command.name != "launch":
                    self.command.remove_command(command.name)
            self.tree.add_command(self.command, guild=self.target)
            return
        self.discord_setup = discord_setup_command(
            registry,
            self.activity_id,
            None if multi_server else guild_id,
            activity_work=activity_work,
        )
        if not multi_server:
            self.tree.add_command(self.command, guild=self.target)
        self.tree.add_command(self.discord_setup, guild=None if multi_server else self.target)

    def dispatch(self, event, /, *args, **kwargs):
        if self.private_beta_launch is not None and event in (
            "disconnect",
            "guild_join",
            "guild_remove",
        ):
            self.private_beta_launch.reset(self)
        if self.membership is not None:
            # discord.py's normal member_update event requires a cached member.
            # Use the raw event for invalidation without loading a server roster.
            if event == "socket_raw_receive":
                payload = json.loads(args[0])
                kind = payload.get("t")
                if kind in {"GUILD_MEMBER_ADD", "GUILD_MEMBER_UPDATE", "GUILD_MEMBER_REMOVE"}:
                    data = payload["d"]
                    self.membership.invalidate_membership(data["guild_id"], data["user"]["id"])
                elif kind == "GUILD_ROLE_DELETE":
                    self.membership.invalidate_membership(payload["d"]["guild_id"])
            elif event in {"ready", "resumed"}:
                self.member_stream_ready = True
                self.membership.membership_gateway_ready(
                    str(guild.id) for guild in self.guilds if guild.unavailable is not True
                )
            elif event == "disconnect":
                self.member_stream_ready = False
                self.membership.membership_gateway_ready(())
            elif self.member_stream_ready and event in {
                "guild_available",
                "guild_join",
                "guild_unavailable",
                "guild_remove",
            }:
                self.membership.membership_guild_available(
                    str(args[0].id), event in {"guild_available", "guild_join"}
                )
        super().dispatch(event, *args, **kwargs)

    async def setup_hook(self):
        info = await self.application_info()
        if info.id != self.activity_id:
            raise RuntimeError("The bot token belongs to a different Discord application.")
        if self.private_beta_launch is not None:
            await self.private_beta_launch.adopt(self, info)
            return
        if self.list_commands:
            from girlframe.discord_adapter.command_surface import is_retired_guild_slash

            for scope, guild in (("guild", self.target), ("global", None)):
                for entry in await self.tree.fetch_commands(guild=guild):
                    label = (
                        " (retired HarpyEngine guild command)"
                        if (guild is not None and is_retired_guild_slash(entry))
                        else ""
                    )
                    print(f"{scope} {entry.type.name} {entry.name}{label}", flush=True)
            return
        if self.multi_server:
            # One app-wide install. Existing guild registrations continue to resolve via
            # CommandTree's global fallback without deleting any guild's commands.
            user_installs = self.allow_dm and info.user_integration_config is not None
            self.command = setup_command(
                self.registry,
                self.provision,
                global_launch=(self.allow_dm, user_installs),
                activity_work=self.activity_work,
            )
            self.tree.add_command(self.command)
            await self.http.upsert_global_command(self.activity_id, self.command.to_dict(self.tree))
            try:
                await self.http.upsert_global_command(
                    self.activity_id, self.discord_setup.to_dict(self.tree)
                )
            except (discord.HTTPException, ClientError, OSError, TimeoutError) as error:
                logger.warning(
                    "Global Discord setup could not register (%s).", type(error).__name__
                )
            return
        # Upsert only HarpyEngine's Activity entry points, never bulk-sync the guild.
        await self.http.upsert_guild_command(
            self.activity_id, self.target.id, self.command.to_dict(self.tree)
        )
        setup_ready = True
        try:
            await self.http.upsert_guild_command(
                self.activity_id, self.target.id, self.discord_setup.to_dict(self.tree)
            )
        except (discord.HTTPException, ClientError, OSError, TimeoutError) as error:
            setup_ready = False
            logger.warning(
                "Discord server setup command could not register (%s).", type(error).__name__
            )
        if self.allow_dm:
            command = dm_command(
                info.user_integration_config is not None, activity_work=self.activity_work
            )
            self.tree.add_command(command, override=True)
            await self.http.upsert_global_command(self.activity_id, command.to_dict(self.tree))
        if self.retire_legacy and setup_ready:
            from girlframe.discord_adapter.command_surface import retire_guild_slash_commands

            try:
                removed = await retire_guild_slash_commands(self.tree, self.target)
            except (discord.HTTPException, ClientError, OSError, TimeoutError) as error:
                logger.warning(
                    "Legacy guild command cleanup did not finish (%s).", type(error).__name__
                )
            else:
                if removed:
                    logger.warning("Retired legacy guild commands: %s", ", ".join(removed))

    async def _private_readback_after_reconnect(self):
        if self.private_beta_launch is not None and self.private_beta_launch.client is not self:
            try:
                await self.private_beta_launch.adopt(self, await self.application_info())
            except (discord.DiscordException, ClientError, OSError, RuntimeError, TimeoutError):
                await self.close()

    async def on_resumed(self):
        await self._private_readback_after_reconnect()

    async def on_ready(self):
        await self._private_readback_after_reconnect()
        if self.private_beta_launch is not None:
            if self.private_beta_launch.client is self:
                logger.info("Private Activity command adopted; launches require a verified permit.")
            return
        logger.warning("Private Activity command listener connected.")
        print(
            "Campaign setup is connected. Run /activity-campaign launch in the bound channel.",
            flush=True,
        )


@contextmanager
def serve_commands(
    config,
    registry,
    token,
    provision,
    *,
    retire_legacy=False,
    inbox_notices=None,
    notice_pending=None,
    scan_interactions=None,
    activity_work=None,
    membership=None,
    private_beta_launch=None,
):
    if private_beta_launch is not None and (
        inbox_notices is not None or membership is not None or not token
    ):
        raise RuntimeError("Private Activity command scope did not qualify.")
    stopping = Future()

    async def listen():
        observer = membership
        stopped = asyncio.wrap_future(stopping)
        while not stopped.done():
            try:
                async with SetupBot(
                    int(config.client_id),
                    int(config.guild_id) if config.guild_id else None,
                    registry,
                    allow_dm=config.allow_dm,
                    provision=provision,
                    retire_legacy=retire_legacy,
                    **({"activity_work": activity_work} if activity_work else {}),
                    **({"multi_server": True} if config.multi_server else {}),
                    **({"membership": observer} if observer else {}),
                    **({"private_beta_launch": private_beta_launch} if private_beta_launch else {}),
                ) as bot:
                    gateway = asyncio.create_task(bot.start(token))
                    workers = []
                    if inbox_notices is not None:
                        from campaign_inbox import deliver_notices, scan_notices

                        guard = {"activity_work": activity_work} if activity_work else {}
                        workers.append(
                            asyncio.create_task(
                                deliver_notices(
                                    bot, registry, inbox_notices, notice_pending, **guard
                                )
                            )
                        )
                        workers.append(
                            asyncio.create_task(scan_notices(bot, scan_interactions, **guard))
                        )
                    try:
                        done, _ = await asyncio.wait(
                            (stopped, gateway), return_when=asyncio.FIRST_COMPLETED
                        )
                        if gateway in done:
                            gateway.result()
                    finally:
                        for task in (gateway, *workers):
                            task.cancel()
                        await asyncio.gather(gateway, *workers, return_exceptions=True)
                        if observer is not None:
                            observer.membership_gateway_ready(())
                return
            except discord.PrivilegedIntentsRequired:
                if observer is None:
                    raise
                logger.warning(
                    "Server Members Intent unavailable. Using on-demand membership checks."
                )
                observer = None
            except (discord.LoginFailure, RuntimeError):
                logger.error("Private Activity command credential failed validation.")
                return
            except (discord.DiscordException, OSError, TimeoutError) as error:
                logger.warning(
                    "Private Activity command listener will retry (%s).",
                    type(error).__name__,
                )
                await asyncio.wait((stopped,), timeout=15)

    worker = Thread(
        target=lambda: asyncio.run(listen()),
        name="discord-activity-commands",
        daemon=True,
    )
    worker.start()
    try:
        yield
    finally:
        stopping.set_result(None)
        worker.join(timeout=5)


async def verify_bot_token(token, application_id):
    try:
        async with discord.Client(intents=discord.Intents.none()) as client:
            await asyncio.wait_for(client.login(token), timeout=15)
    except discord.LoginFailure:
        print("Discord rejected the bot token. Paste the current raw HarpyEngine bot token.")
        return 1
    except discord.HTTPException as error:
        print(f"Discord could not verify the bot token (HTTP {error.status}). Try again.")
        return 1
    except (ClientError, OSError, TimeoutError):
        print("The verification request could not reach Discord. Try again.")
        return 1
    if client.application_id != application_id:
        print("Discord verified the token for a different application.")
        return 1
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--application-id", required=True)
    parser.add_argument("--guild-id", required=True)
    parser.add_argument("--registry", type=Path, default=RUNTIME / "activity-campaigns.sqlite3")
    parser.add_argument("--allow-dm", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check-token", action="store_true")
    mode.add_argument(
        "--list-commands", action="store_true", help="Read registrations without changes"
    )
    mode.add_argument(
        "--retire-legacy-commands",
        action="store_true",
        help="Retire old guild slash commands after installing the Activity group",
    )
    args = parser.parse_args()
    if not SNOWFLAKE.fullmatch(args.application_id) or not SNOWFLAKE.fullmatch(args.guild_id):
        parser.error("Provide the installed application and Discord server IDs.")
    token = os.environ.pop("GIRLFRAME_ACTIVITY_SETUP_BOT_TOKEN", None)
    if not token:
        parser.error("Set GIRLFRAME_ACTIVITY_SETUP_BOT_TOKEN in the bot process environment.")
    if args.check_token:
        raise SystemExit(asyncio.run(verify_bot_token(token, int(args.application_id))))
    from mission_lab import provision_managed_campaign

    bot = SetupBot(
        int(args.application_id),
        int(args.guild_id),
        CampaignRegistry(args.registry),
        allow_dm=args.allow_dm,
        provision=provision_managed_campaign,
        retire_legacy=args.retire_legacy_commands or os.environ.get(RETIRE_ENV) == "1",
        list_commands=args.list_commands,
    )
    if args.list_commands:

        async def inspect():
            async with bot:
                await bot.login(token)

        asyncio.run(inspect())
    else:
        bot.run(token)


if __name__ == "__main__":
    main()
