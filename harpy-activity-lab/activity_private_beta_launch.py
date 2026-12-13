"""Read-only command adoption and bounded admission for a private Activity deployment."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import socket
import sqlite3
import stat
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from types import SimpleNamespace

import discord
from activity_maintenance import DISCORD_INSTANCE, INSTANCE

SNOW = re.compile(r"[1-9][0-9]{16,19}")
SHA = re.compile(r"[0-9a-f]{40}")
NONCE = re.compile(r"[0-9a-f]{32}")
HOST = re.compile(r"[a-z0-9-]+\.[a-z0-9-]+\.ts\.net")
BASENAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,62}(?:\.[a-zA-Z0-9]{1,12})?")
GROUP = "activity-campaign"
GROUP_DESCRIPTION = "HarpyEngine private beta launch rehearsal"
LAUNCH_DESCRIPTION = "Open the campaign bound to this channel"
WINDOW_SECONDS = 300
DISCORD_EPOCH_MS = 1420070400000


class ScopeError(RuntimeError):
    """A private deployment failed an isolation or readback check."""


def _require(ok):
    if not ok:
        raise ScopeError("Private Activity command scope did not qualify.")


def _match(regex, value):
    return isinstance(value, str) and regex.fullmatch(value) is not None


def _unredirected(path: Path):
    _require(path.is_absolute() and path.resolve() == path)
    if path.exists():
        info = path.lstat()
        _require(not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    return path


def _unique_object(fields):
    result = dict(fields)
    _require(len(result) == len(fields))
    return result


def _json(path: Path):
    path = _unredirected(path)
    info = path.stat()
    _require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= 1800)
    with path.open("rb") as handle:
        raw = handle.read(1801)
    _require(0 < len(raw) <= 1800)
    value = json.loads(raw, object_pairs_hook=_unique_object)
    _require(type(value) is dict)
    return value


@dataclass(frozen=True)
class Scope:
    app: str
    guild: str
    channel: str
    owner: str
    role: str
    command: str
    host: str
    candidate: str

    def validate(self):
        _require(
            all(
                _match(SNOW, x)
                for x in (self.app, self.guild, self.channel, self.owner, self.role, self.command)
            )
        )
        _require(
            len({self.app, self.guild, self.channel, self.owner, self.role, self.command}) == 6
        )
        _require(_match(HOST, self.host) and _match(SHA, self.candidate))

    def policy_identity(self):
        return dict(
            app=self.app,
            guild=self.guild,
            channel=self.channel,
            host=self.host,
            candidate=self.candidate,
        )


@dataclass(frozen=True)
class Paths:
    """Names from the owner profile, not from a packaged deployment layout."""

    permit: str
    journal: str
    edge_lock: str
    run_prefix: str
    private_ready: str
    public_ready: str
    closed: str
    stop: str

    @classmethod
    def parse(cls, values):
        _require(type(values) is dict and set(values) == set(cls.__dataclass_fields__))
        _require(all(_match(BASENAME, name) for name in values.values()))
        _require(
            not any(
                re.fullmatch(
                    r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])", name.split(".", 1)[0], re.IGNORECASE
                )
                for name in values.values()
            )
        )
        _require(len({name.casefold() for name in values.values()}) == len(values))
        _require(_match(re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}"), values["run_prefix"]))
        return cls(**values)

    def matches_run(self, name):
        return _match(re.compile(re.escape(self.run_prefix) + r"[0-9]{1,24}"), name)


class Reservations:
    """Use the existing beta journal schema and hashes across a listener restart."""

    def __init__(self, path: Path):
        self.path = _unredirected(path)
        with closing(sqlite3.connect(path, timeout=0.2)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS reservations "
                "(event TEXT PRIMARY KEY, window TEXT UNIQUE, t INTEGER NOT NULL)"
            )

    def claim(self, event, window, now):
        event = str(event)
        if not _match(SNOW, event) or not _match(NONCE, window):
            return False
        epoch = ((int(event) >> 22) + DISCORD_EPOCH_MS) / 1000
        if not -2 <= now - epoch <= 12:
            return False
        digest = hashlib.sha256(("harpy-beta:" + event).encode()).hexdigest()
        try:
            _unredirected(self.path)
            with closing(sqlite3.connect(self.path, timeout=0.2)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                if db.execute(
                    "SELECT 1 FROM reservations WHERE t >= ? LIMIT 1", (int(now) - 8,)
                ).fetchone():
                    return False
                db.execute(
                    "INSERT INTO reservations(event,window,t) VALUES (?,?,?)",
                    (digest, window, int(now)),
                )
        except (OSError, ScopeError, sqlite3.Error):
            return False
        return True


class LaunchOnlyResponse:
    """The existing beta sends only a native type-12 reply, never a text fallback."""

    def __init__(self, response, still_authorized):
        self.response = response
        self.still_authorized = still_authorized
        self.attempted = False

    async def send_message(self, *args, **kwargs):
        # Native callback reports denials with an ephemeral message in normal mode.
        # Here a denied/closed validation must not send anything.
        return None

    async def launch_activity(self):
        if not self.attempted and self.still_authorized():
            self.attempted = True
            await self.response.launch_activity()


class PrivateBetaViews:
    """Bind a document to its authenticated principal and Discord instance.

    Only successful native sign-in may bind a document. Polls and explicit
    departure cannot create one. No request identifiers are logged or returned.
    """

    def __init__(self):
        self.lock = Lock()
        self.bound = {}

    @staticmethod
    def ids(document, instance):
        _require(_match(INSTANCE, document) and _match(DISCORD_INSTANCE, instance))
        return document, instance

    def admit(self, gate, document, instance, principal):
        self.ids(document, instance)
        _require(isinstance(principal, str) and bool(principal))
        with self.lock:
            now = time.monotonic()
            for expired in [key for key, value in self.bound.items() if now - value[2] > 3600]:
                self.bound.pop(expired)
            existing = self.bound.get(document)
            _require(
                (existing is not None and existing[:2] == (principal, instance))
                or (existing is None and len(self.bound) < 256)
            )
            gate.enter(document, principal, instance=instance)
            self.bound[document] = (principal, instance, now)

    def refresh(self, gate, document, instance, principal, *, depart=False):
        self.ids(document, instance)
        with self.lock:
            existing = self.bound.get(document)
            _require(existing is not None and existing[:2] == (principal, instance))
            if depart:
                gate.refresh_view(document, principal, depart=True)
                del self.bound[document]
            else:
                # Gate.enter enforces non-retired ownership and maintains the linked
                # Discord instance. The in-memory binding precludes new views here.
                gate.enter(document, principal, instance=instance)
                self.bound[document] = (principal, instance, time.monotonic())


class PrivateBetaLaunch:
    """Policy only. SetupBot and CommandTree still own connection and dispatch."""

    def __init__(self, scope: Scope, directory: Path, edge: Path, paths: Paths, *, clock=time.time):
        scope.validate()
        self.scope = scope
        self.directory = _unredirected(directory)
        self.edge = _unredirected(edge)
        _require(self.directory.is_dir() and self.edge.is_dir() and self.directory != self.edge)
        self.paths = Paths.parse(vars(paths))
        self.clock = clock
        self.client = None
        self.lock = asyncio.Lock()
        self.reservations = Reservations(self.directory / self.paths.journal)

    @classmethod
    def load(
        cls, document: Path, *, runtime: Path, build: str, config, port: int, default_port: int
    ):
        document = _unredirected(document)
        value = _json(document)
        scope_fields = set(Scope.__dataclass_fields__)
        _require(
            set(value)
            == scope_fields | {"deployment", "machine", "runtime", "edge", "port", "paths"}
        )
        _require(
            value["deployment"] == "private-beta"
            and value["machine"] == socket.gethostname().upper()
            and type(value["port"]) is int
            and value["port"] == port
            and 1024 < port <= 65535
            and port != default_port
            and value["runtime"] == str(_unredirected(runtime))
            and value["candidate"] == build
        )
        _require((config.client_id, config.guild_id) == (value["app"], value["guild"]))
        _require(not (config.multi_server or config.allow_dm or config.member_events))
        scope = Scope(**{key: value[key] for key in scope_fields})
        return cls(scope, document.parent, Path(value["edge"]), Paths.parse(value["paths"]))

    def reset(self, client):
        if self.client is client:
            self.client = None

    @staticmethod
    def _check_registration(s, rows):
        matched = [row for row in rows if row.get("name") == GROUP]
        _require(len(matched) == 1)
        row = matched[0]
        _require(
            str(row.get("id")) == s.command
            and str(row.get("application_id")) == s.app
            and str(row.get("guild_id")) == s.guild
            and row.get("type") == 1
            and row.get("description") == GROUP_DESCRIPTION
            and row.get("integration_types") in (None, [0])
            and row.get("contexts") in (None, [0])
        )
        options = row.get("options")
        _require(isinstance(options, list) and len(options) == 1 and type(options[0]) is dict)
        launch = options[0]
        _require(
            launch.get("name") == "launch"
            and launch.get("type") == 1
            and launch.get("description") == LAUNCH_DESCRIPTION
            and launch.get("options", []) == []
        )

    @staticmethod
    async def readback(s, client, info):
        """Shared boot and credential preflight check; only metadata GETs."""
        _require(
            str(info.id) == s.app
            and info.user_integration_config is None
            and not getattr(info, "interactions_endpoint_url", None)
        )
        async with asyncio.timeout(20):
            guilds = [str(g.id) async for g in client.fetch_guilds(limit=2)]
            _require(guilds == [s.guild])
            guild = await client.fetch_guild(int(s.guild), with_counts=False)
            channel = await client.fetch_channel(int(s.channel))
            _require(
                (str(guild.id), str(guild.owner_id)) == (s.guild, s.owner)
                and (str(channel.id), str(getattr(getattr(channel, "guild", None), "id", None)))
                == (s.channel, s.guild)
                and channel.type is discord.ChannelType.text
            )
            role = [r for r in await guild.fetch_roles() if str(r.id) == s.role]
            _require(len(role) == 1 and role[0].permissions.value == 0)
            owner = await guild.fetch_member(int(s.owner))
            _require(
                str(owner.id) == s.owner
                and not owner.bot
                and any(str(r.id) == s.role for r in owner.roles)
            )
            PrivateBetaLaunch._check_registration(
                s, await client.http.get_guild_commands(int(s.app), int(s.guild))
            )

    async def adopt(self, client, info):
        """Qualify installed metadata with GETs only and do not sync the tree."""
        self.client = None
        await self.readback(self.scope, client, info)
        self.client = client

    def permit(self):
        """Existing five-minute validation receipts, never standing exposure."""
        try:
            s = self.scope
            a = _json(self.directory / self.paths.permit)
            identity = s.policy_identity()
            _require(
                set(a)
                == identity.keys()
                | {"mode", "folder", "nonce", "https_and_scope_verified", "private_app_enabled"}
            )
            _require(
                all(a.get(k) == v for k, v in identity.items())
                and a["mode"] == "validation"
                and self.paths.matches_run(a["folder"])
                and _match(NONCE, a["nonce"])
                and a["https_and_scope_verified"] is True
                and a["private_app_enabled"] is True
            )
            run = _unredirected(self.edge / a["folder"])
            lock = _unredirected(self.edge / self.paths.edge_lock)
            _require(
                lock.is_file()
                and not (run / self.paths.closed).exists()
                and not (run / self.paths.stop).exists()
            )
            private = _json(run / self.paths.private_ready)
            ready = run / self.paths.public_ready
            identity = {"Host": s.host, "Candidate": s.candidate}
            _require(
                private.get("Host") == s.host
                and private.get("Candidate") == s.candidate
                and private.get("RunNonce") == a["nonce"]
                and _json(ready) == identity
            )
            born = ready.stat().st_mtime
            # The bridge begins a monotonic cap before it creates this receipt.
            _require(0 <= self.clock() - born < WINDOW_SECONDS)
            return a["nonce"]
        except (OSError, ScopeError, ValueError, TypeError, OverflowError):
            return None

    def interaction_matches(self, interaction):
        s = self.scope
        member = interaction.user
        data = interaction.data
        role = member.get_role(int(s.role)) if isinstance(member, discord.Member) else None
        return bool(
            self.client is not None
            and interaction.client is self.client
            and [str(g.id) for g in self.client.guilds] == [s.guild]
            and interaction.type is discord.InteractionType.application_command
            and (
                str(interaction.application_id),
                str(interaction.guild_id),
                str(interaction.channel_id),
            )
            == (s.app, s.guild, s.channel)
            and isinstance(member, discord.Member)
            and str(member.id) == s.owner
            and not member.bot
            and role is not None
            and role.permissions.value == 0
            and type(data) is dict
            and str(data.get("id")) == s.command
            and data.get("name") == GROUP
            and data.get("type") == 1
            and data.get("options")
            in (
                [{"name": "launch", "type": 1}],
                [{"name": "launch", "type": 1, "options": []}],
            )
        )

    def binding_matches(self, bindings):
        s = self.scope
        return len(bindings) == 1 and (
            bindings[0].application_id,
            bindings[0].guild_id,
            bindings[0].channel_id,
            bindings[0].role_id,
        ) == (s.app, s.guild, s.channel, s.role)

    async def forward(self, interaction, registry, native_launch):
        # Rejects do not ACK, reserve, or call the native callback.
        if self.lock.locked() or not self.interaction_matches(interaction):
            return
        async with self.lock:
            lease = self.permit()
            if lease is None:
                return
            try:
                bindings = await asyncio.wait_for(
                    asyncio.to_thread(registry.bindings, self.scope.app, self.scope.guild),
                    timeout=1,
                )
            except (TimeoutError, sqlite3.Error, OSError):
                return

            def current():
                return self.interaction_matches(interaction) and self.permit() == lease

            if not self.binding_matches(bindings) or not current():
                return
            if not self.reservations.claim(interaction.id, lease, self.clock()):
                return
            proxy = SimpleNamespace(
                user=interaction.user,
                guild_id=interaction.guild_id,
                channel_id=interaction.channel_id,
                application_id=interaction.application_id,
                response=LaunchOnlyResponse(interaction.response, current),
            )
            # A transport error/uncertain ACK leaves the reservation spent.
            try:
                await native_launch(proxy)
            except (discord.DiscordException, OSError, TimeoutError):
                return
