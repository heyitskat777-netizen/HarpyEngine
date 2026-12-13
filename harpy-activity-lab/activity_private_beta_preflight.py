"""Owner-only private beta credential and command readback. Never starts a gateway."""

from __future__ import annotations

import argparse
import asyncio
import ctypes as C
import hashlib
import json
import socket
import sys
from ctypes import wintypes as W
from pathlib import Path
from types import SimpleNamespace as NS
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

# Supported wrapper has selected the installed release and its approved venv.
_lab = Path(__file__).resolve().parent
_site = (Path(sys.executable).parent.parent / "Lib" / "site-packages").resolve()
if _site.is_dir():
    sys.path[:0] = [str(_lab), str(_lab.parent / "src"), str(_site)]

# Running with -I -S deliberately requires the verified package/venv path above.
import discord  # noqa: E402
from activity_private_beta_launch import (  # noqa: E402
    GROUP,
    Paths,
    PrivateBetaLaunch,
    Scope,
    ScopeError,
    _json,
    _require,
    _unredirected,
)
from activity_release import verify_install  # noqa: E402

ROOT = "https://discord.com/api/v10"
MAX = 65536


def wipe(value):
    if value is not None:
        for i in range(len(value)):
            value[i] = 0


class _Blob(C.Structure):
    _fields_ = [("size", W.DWORD), ("data", C.POINTER(C.c_ubyte))]


def dpapi(value, app, purpose, *, protect=False):
    """Use the existing distinct CurrentUser beta entropy domains, with no UI."""
    labels = {
        "oauth": f"Harpy.PrivateBeta.OAuth.{app}.boot",
        "bot": f"Harpy.PrivateBeta.DiscordBot.{app}.standing",
    }
    entropy = hashlib.sha256(labels[purpose].encode("ascii")).digest()
    crypt = C.WinDLL("crypt32", use_last_error=True)
    kernel = C.WinDLL("kernel32", use_last_error=True)
    kernel.LocalFree.argtypes = [W.HLOCAL]
    kernel.LocalFree.restype = W.HLOCAL
    fn = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    fn.argtypes = [
        C.POINTER(_Blob),
        C.c_void_p,
        C.POINTER(_Blob),
        C.c_void_p,
        C.c_void_p,
        W.DWORD,
        C.POINTER(_Blob),
    ]
    fn.restype = W.BOOL
    data = (C.c_ubyte * len(value)).from_buffer(value)
    key = (C.c_ubyte * len(entropy)).from_buffer_copy(entropy)
    source, salt, result = _Blob(len(value), data), _Blob(len(entropy), key), _Blob()
    _require(fn(C.byref(source), None, C.byref(salt), None, None, 1, C.byref(result)))
    try:
        return bytearray(result.data[: result.size])
    finally:
        C.memset(result.data, 0, result.size)
        kernel.LocalFree(C.cast(result.data, W.HLOCAL))


def open_sealed(path, scope, purpose):
    _require(purpose in {"oauth", "bot"} and _unredirected(path).is_file())
    _require(16 <= path.stat().st_size <= 4096)
    with path.open("rb") as f:
        ciphertext = bytearray(f.read(4097))
    try:
        _require(16 <= len(ciphertext) <= 4096)
        raw = dpapi(ciphertext, scope.app, purpose)
        if not (1 <= len(raw) <= 512 and all(33 <= item <= 126 for item in raw)):
            wipe(raw)
            raise ScopeError("credential-format")
        if purpose == "bot" and len(raw) < 10:
            wipe(raw)
            raise ScopeError("credential-format")
        return raw
    finally:
        wipe(ciphertext)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        raise ScopeError("readback-redirect")


class ReadOnlyDiscord:
    """A minimal view of the native adopter's read-only metadata dependency."""

    def __init__(self, scope, bot, *, opener=None):
        self.scope, self.bot = scope, bot
        self.opener = opener or build_opener(ProxyHandler({}), NoRedirect())
        self.http = self
        self.guild_path = f"/guilds/{scope.guild}"
        self.allowed = (
            "/oauth2/applications/@me",
            "/users/@me/guilds?limit=2",
            self.guild_path,
            self.guild_path + "/roles",
            self.guild_path + f"/members/{scope.owner}",
            f"/channels/{scope.channel}",
            f"/applications/{scope.app}/guilds/{scope.guild}/commands",
        )

    def request(self, method, path):
        _require(method == "GET" and path in self.allowed)
        request = Request(
            ROOT + path,
            headers={
                "Authorization": "Bot " + self.bot.decode("ascii"),
                "Accept": "application/json",
                "User-Agent": "HarpyEngine-Private-Beta-Readback/1",
            },
            method="GET",
        )
        with self.opener.open(request, timeout=6) as response:
            _require(
                response.geturl() == ROOT + path
                and response.status == 200
                and response.headers.get_content_type() == "application/json"
            )
            data = response.read(MAX + 1)
        _require(0 < len(data) <= MAX)
        return json.loads(data)

    async def _get(self, path):
        # Keep the mutable credential on the owner thread for its whole lifetime.
        # Each network operation has a bounded socket timeout and cannot redirect.
        return self.request("GET", path)

    async def application_info(self):
        data = await self._get("/oauth2/applications/@me")
        integrations = data.get("integration_types_config", {})
        _require(type(integrations) is dict)
        return NS(
            id=data["id"],
            user_integration_config=True if "1" in integrations else None,
            interactions_endpoint_url=data.get("interactions_endpoint_url"),
        )

    async def fetch_guilds(self, *, limit):
        _require(limit == 2)
        rows = await self._get("/users/@me/guilds?limit=2")
        _require(type(rows) is list and len(rows) <= 2)
        for row in rows:
            yield NS(id=row["id"])

    async def fetch_guild(self, guild, *, with_counts):
        _require(str(guild) == self.scope.guild and not with_counts)
        obj = await self._get(self.guild_path)

        async def roles():
            items = await self._get(self.guild_path + "/roles")
            return [NS(id=r["id"], permissions=NS(value=int(r["permissions"]))) for r in items]

        async def member(owner):
            _require(str(owner) == self.scope.owner)
            item = await self._get(self.guild_path + f"/members/{owner}")
            return NS(
                id=item["user"]["id"],
                bot=item["user"].get("bot", False) is True or item.get("pending") is True,
                roles=[NS(id=r) for r in item["roles"]],
            )

        return NS(id=obj["id"], owner_id=obj["owner_id"], fetch_roles=roles, fetch_member=member)

    async def fetch_channel(self, channel):
        _require(str(channel) == self.scope.channel)
        obj = await self._get(f"/channels/{channel}")
        return NS(
            id=obj["id"], guild=NS(id=obj.get("guild_id")), type=discord.ChannelType(obj["type"])
        )

    async def get_guild_commands(self, app, guild):
        _require((str(app), str(guild)) == (self.scope.app, self.scope.guild))
        return await self._get(f"/applications/{app}/guilds/{guild}/commands")


async def preflight(
    scope, oauth_reference, bot_reference, *, open_reference=open_sealed, metadata=ReadOnlyDiscord
):
    """Return only a sanitized fixed result. The OAuth secret is not transmitted."""
    scope.validate()
    oauth = bot = None
    try:
        oauth = open_reference(oauth_reference, scope, "oauth")
        _require(isinstance(oauth, bytearray) and bool(oauth))
    except (OSError, ScopeError, ValueError):
        return "OAUTH_REFERENCE_REFUSED"
    finally:
        wipe(oauth)
    try:
        bot = open_reference(bot_reference, scope, "bot")
        _require(isinstance(bot, bytearray) and bool(bot))
    except (OSError, ScopeError, ValueError):
        wipe(bot)
        return "BOT_REFERENCE_REFUSED"
    try:
        client = metadata(scope, bot)
        await PrivateBetaLaunch.readback(scope, client, await client.application_info())
        return "PASS"
    except (KeyError, OSError, ScopeError, TypeError, ValueError, AttributeError, URLError):
        return "PRIVATE_METADATA_REFUSED"
    finally:
        wipe(bot)


REFERENCE_FIELDS = frozenset(
    (
        "oauth_reference",
        "bot_reference",
        "oauth_owner_receipt",
        "bot_owner_receipt",
        "runtime_receipt",
        "application_receipt",
        "registration_receipt",
    )
)


def staged_paths(root, profile, references):
    root = _unredirected(root)
    _require(root.is_dir())

    def local(path):
        path = _unredirected(path)
        _require(path.is_relative_to(root) and path.is_file())
        return path

    values = _json(local(profile))
    refs = _json(local(references))
    _require(refs.keys() == REFERENCE_FIELDS and all(type(p) is str for p in refs.values()))
    files = {key: local(Path(value)) for key, value in refs.items()}
    _require(len(set(files.values()) | {profile, references}) == len(files) + 2)
    scope = Scope(**{k: values[k] for k in Scope.__dataclass_fields__})
    scope.validate()
    _require(
        values.get("deployment") == "private-beta"
        and values.get("machine") == socket.gethostname().upper()
    )
    paths = Paths.parse(values.get("paths"))
    edge = _unredirected(Path(values["edge"]))
    _require(edge.is_relative_to(root) and edge.is_dir() and edge != profile.parent)
    # The wrapper has checked ACLs and receipt ownership, but no sealed reference
    # may be opened here while the dedicated edge or launch permit is active.
    _require(
        not _unredirected(profile.parent / paths.permit).exists()
        and not _unredirected(edge / paths.edge_lock).exists()
    )
    ready = _json(files["runtime_receipt"])
    app = _json(files["application_receipt"])
    registered = _json(files["registration_receipt"])
    _require(
        (ready.get("app"), ready.get("guild"), ready.get("channel"))
        == (scope.app, scope.guild, scope.channel)
        and (app.get("owner_id"), app.get("role_id")) == (scope.owner, scope.role)
        and registered
        == {"app": scope.app, "guild": scope.guild, "id": scope.command, "name": GROUP}
        and ready.get("model_enabled") is False
    )
    return scope, files["oauth_reference"], files["bot_reference"]


def main():
    # Supported entrypoint is the ACL- and owner-checking PowerShell mode. No stored
    # production credential, raw HTTP body or exception text is ever emitted.
    class SilentParser(argparse.ArgumentParser):
        def error(self, message):
            raise ScopeError("arguments")

    parser = SilentParser(add_help=False, exit_on_error=False)
    parser.add_argument("--approved-readback", action="store_true")
    parser.add_argument("--beta-root", required=True, type=Path)
    parser.add_argument("--profile", required=True, type=Path)
    parser.add_argument("--owner-references", required=True, type=Path)
    try:
        args = parser.parse_args()
        _require(args.approved_readback)
        scope, oauth, bot = staged_paths(args.beta_root, args.profile, args.owner_references)
        verify_install(Path(__file__).resolve().parent.parent, scope.candidate)
        result = asyncio.run(preflight(scope, oauth, bot))
    except (Exception, SystemExit):
        result = "PRIVATE_PREFLIGHT_REFUSED"
    print(result)
    return int(result != "PASS")


if __name__ == "__main__":
    raise SystemExit(main())
