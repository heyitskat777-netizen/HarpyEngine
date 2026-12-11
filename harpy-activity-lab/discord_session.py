"""Discord OAuth and private test-guild sessions for the local Activity lab."""

import json
import logging
import math
import os
import re
import secrets
import sqlite3
from concurrent.futures import Future
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from hashlib import sha256
from http import HTTPStatus
from threading import Lock
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

SCOPES = frozenset({"identify", "guilds.members.read"})
GUILDS_PATH = "/users/@me/guilds?limit=200"
MEMBERSHIP_CACHE_SECONDS = 20
logger = logging.getLogger("harpy_activity.discord")
_provider_cooldowns = {}
_provider_lock = Lock()
activity_action = ContextVar("discord_activity_action", default="other")


@dataclass(frozen=True)
class DiscordConfig:
    client_id: str
    client_secret: str = field(repr=False)
    guild_id: str
    invited_user_id: str | None = None
    other_user_id: str | None = None
    allow_dm: bool = False
    handler_user_id: str | None = None
    tester_role_ids: frozenset[str] = frozenset()
    multi_server: bool = False
    member_events: bool = False

    @property
    def origin(self) -> str:
        return f"https://{self.client_id}.discordsays.com"

    @classmethod
    def load(
        cls,
        environ,
        *,
        allow_dm: bool = False,
        campaign_roles_only: bool = False,
        multi_server: bool = False,
    ):
        if multi_server and not campaign_roles_only:
            raise ValueError("Multi-server access requires managed campaign roles.")
        names = {
            "client_id": "CLIENT_ID",
            "client_secret": "CLIENT_SECRET",
            "guild_id": "GUILD_ID",
            "invited_user_id": "INVITED_USER_ID",
            "other_user_id": "OTHER_USER_ID",
            "handler_user_id": "HANDLER_USER_ID",
        }
        values = {
            key: environ.get(f"GIRLFRAME_ACTIVITY_DISCORD_{env_name}", "").strip()
            for key, env_name in names.items()
        }
        if campaign_roles_only:
            for key in ("invited_user_id", "other_user_id", "handler_user_id"):
                values[key] = None
        missing = [
            f"GIRLFRAME_ACTIVITY_DISCORD_{names[key]}"
            for key, value in values.items()
            if not value
            and key
            not in (
                "other_user_id",
                "handler_user_id",
                *(("invited_user_id",) if campaign_roles_only else ()),
                *(("guild_id",) if multi_server else ()),
            )
        ]
        if missing:
            raise ValueError("Missing development Discord configuration: " + ", ".join(missing))
        if any(
            not re.fullmatch(r"[0-9]{17,20}", value)
            for key, value in values.items()
            if value and key != "client_secret"
        ):
            raise ValueError("Use numeric Discord application, server and test account IDs.")
        accounts = [value for key, value in values.items() if key.endswith("_user_id") and value]
        if len(set(accounts)) != len(accounts):
            raise ValueError("Use distinct Discord accounts for pilots and the Handler.")
        for key in ("invited_user_id", "other_user_id", "handler_user_id"):
            values[key] = values[key] or None
        roles = (
            frozenset()
            if campaign_roles_only
            else frozenset(environ.get("GIRLFRAME_ACTIVITY_DISCORD_TESTER_ROLE_IDS", "").split())
        )
        if any(
            role == values["guild_id"] or not re.fullmatch(r"[1-9][0-9]{16,19}", role)
            for role in roles
        ):
            raise ValueError("Use individual Girl or Frame role IDs from the private test server.")
        return cls(
            **values,
            allow_dm=allow_dm,
            tester_role_ids=roles,
            multi_server=multi_server,
            member_events=multi_server
            and environ.get("GIRLFRAME_ACTIVITY_DISCORD_MEMBER_EVENTS") == "1",
        )


class SignInError(Exception):
    def __init__(self, status: HTTPStatus, message: str, *, retry_after=None):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


class CampaignRoleRequired(SignInError):
    def __init__(self, message="Your Discord role does not grant access to this campaign."):
        super().__init__(HTTPStatus.FORBIDDEN, message)


def deferred_membership():
    # Background requests use current proof or wait for a deliberate Activity action.
    return SignInError(HTTPStatus.NO_CONTENT, "", retry_after=MEMBERSHIP_CACHE_SECONDS)


def relay_limited(delay):
    seconds = math.ceil(delay)
    return SignInError(
        HTTPStatus.TOO_MANY_REQUESTS,
        f"The identity relay is rate-limiting this connection. Retry in {seconds} seconds.",
        retry_after=seconds,
    )


def discord_retry_after(body_value, header_value):
    for value in (body_value, header_value):
        try:
            delay = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(delay):
            return max(1, delay)
    return 5.0


def discord_request(path, *, token=None, form=None):
    route = ("route", path)
    credential = sha256(token.encode()).digest() if token else None
    auth_route = ("user", path, credential) if credential else route
    global_scope = ("global", credential) if credential else "*"
    with _provider_lock:
        now = monotonic()
        for key, deadline in tuple(_provider_cooldowns.items()):
            if deadline <= now:
                del _provider_cooldowns[key]
        deadline = max(
            _provider_cooldowns.get(key, 0) for key in ("*", global_scope, route, auth_route)
        )
    operation = {
        "/oauth2/token": "token exchange",
        "/users/@me": "identity",
        GUILDS_PATH: "server directory",
    }.get(path, "membership")
    if deadline > now:
        logger.warning(
            "Discord %s deferred by existing cooldown (action=%s, retry=%ss)",
            operation,
            activity_action.get(),
            math.ceil(deadline - now),
        )
        raise relay_limited(deadline - now)
    headers = {"User-Agent": "GIRLFRAME Activity Lab (Discord OAuth)"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = urlencode(form).encode() if form is not None else None
    if body is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    request = Request(f"https://discord.com/api/v10{path}", data=body, headers=headers)
    # A Discord authorization code is single-use. Retry only provider reads.
    attempts = 1 if form is not None else 3
    for attempt in range(attempts):
        delay = 0.25 * (attempt + 1)
        try:
            with urlopen(request, timeout=8 if form is not None else 3) as response:
                value = json.load(response)
                if not isinstance(value, list if path == GUILDS_PATH else dict):
                    raise TypeError("Unexpected Discord API response.")
                return value
        except HTTPError as error:
            status = error.code
            retry_after = error.headers.get("Retry-After", "")
            rate_scope = error.headers.get("X-RateLimit-Scope", "").lower()
            limited = {}
            if status == 429:
                try:
                    limited = json.load(error)
                    if not isinstance(limited, dict):
                        limited = {}
                except (ValueError, TypeError):
                    pass
            error.close()
            if status != 429:
                logger.warning("Discord %s returned HTTP %s", operation, status)
            if status in (400, 401, 403, 404):
                raise SignInError(
                    HTTPStatus.FORBIDDEN,
                    "Identity or duty-group clearance was denied.",
                ) from None
            if status == 429:
                delay = discord_retry_after(limited.get("retry_after"), retry_after)
                if limited.get("global") is True or rate_scope == "global":
                    rate_scope = "global"
                elif rate_scope not in ("user", "shared"):
                    rate_scope = "unspecified"
                logger.warning(
                    "Discord %s returned HTTP 429 (action=%s, scope=%s, retry=%ss)",
                    operation,
                    activity_action.get(),
                    rate_scope,
                    math.ceil(delay),
                )
                with _provider_lock:
                    scope = (
                        global_scope
                        if rate_scope == "global"
                        else (auth_route if rate_scope == "user" else route)
                    )
                    _provider_cooldowns[scope] = max(
                        _provider_cooldowns.get(scope, 0), monotonic() + delay
                    )
                raise relay_limited(delay) from None
            elif status not in (500, 502, 503, 504):
                break
        except (URLError, TimeoutError, TypeError, ValueError) as error:
            logger.warning("Discord %s failed (%s)", operation, type(error).__name__)
        if attempt + 1 == attempts or delay > 2:
            break
        sleep(delay)
    raise SignInError(
        HTTPStatus.SERVICE_UNAVAILABLE,
        f"The identity relay {operation} is temporarily unavailable.",
    )


@dataclass
class GuildMembership:
    roles: frozenset[str]
    nickname: str | None
    expires: float


@dataclass(frozen=True)
class VerifiedSession:
    role: str
    discord_id: str
    expires: float
    role_ids: frozenset[str]
    oauth_token: str | None = field(default=None, repr=False, compare=False)
    membership_checked_at: float = field(default=float("-inf"), compare=False)
    membership_lock: Lock = field(default_factory=Lock, repr=False, compare=False)
    display_name: str | None = field(default=None, compare=False)
    account_name: str | None = field(default=None, compare=False)
    eligible_guilds: frozenset[str] = frozenset()
    guild_labels: dict[str, str | None] = field(default_factory=dict, repr=False, compare=False)


def _display_name(*candidates):
    for candidate in candidates:
        if isinstance(candidate, str):
            label = " ".join(candidate.split())
            if 1 <= len(label) <= 80 and label.isprintable():
                return label
    return None


class DiscordSessions:
    def __init__(self, config: DiscordConfig, request=discord_request):
        self.config = config
        self.request = request
        self.roles = {config.invited_user_id: "invited"} if config.invited_user_id else {}
        if config.other_user_id:
            self.roles[config.other_user_id] = "other"
        if config.handler_user_id:
            self.roles[config.handler_user_id] = "handler"
        self.challenges: dict[str, float] = {}
        self.sessions: dict[str, VerifiedSession] = {}
        self.lock = Lock()
        self.guild_memberships: dict[tuple[str, str], GuildMembership] = {}
        self.guild_membership_checks: dict[tuple[str, str], Future[GuildMembership | None]] = {}
        self.membership_gateway_guilds: set[str] = set()
        self.managed_roles = lambda: frozenset()
        self.managed_bindings = lambda: ()
        self.campaign_roles_only = False

    def can_use_default(self, session):
        if self.campaign_roles_only or self.config.multi_server:
            return False
        return session.role != "role_tester" or bool(self.config.tester_role_ids & session.role_ids)

    def challenge(self) -> str:
        nonce = secrets.token_urlsafe(32)
        now = monotonic()
        with self.lock:
            self.challenges = {
                key: expiry for key, expiry in self.challenges.items() if expiry > now
            }
            if len(self.challenges) >= 128:
                raise SignInError(
                    HTTPStatus.TOO_MANY_REQUESTS,
                    "Too many pending sign-ins. Try shortly.",
                )
            self.challenges[nonce] = now + 180
        return nonce

    def exchange(self, code: str, nonce: str, guild_id: str | None) -> dict:
        with self.lock:
            expiry = self.challenges.pop(nonce, 0)
        if expiry <= monotonic():
            raise SignInError(HTTPStatus.BAD_REQUEST, "Start a fresh Discord sign-in.")
        multi = self.config.multi_server
        bindings = tuple(self.managed_bindings()) if multi else ()
        bound_guilds = frozenset(binding.guild_id for binding in bindings)
        if guild_id is None:
            permitted = self.config.allow_dm
        else:
            permitted = guild_id in bound_guilds if multi else guild_id == self.config.guild_id
        if not permitted:
            raise SignInError(HTTPStatus.FORBIDDEN, "Launch from a bound campaign server.")
        tokens = self.request(
            "/oauth2/token",
            form={
                "client_id": self.config.client_id,
                "client_secret": self.config.client_secret,
                "grant_type": "authorization_code",
                "code": code,
            },
        )
        access = tokens.get("access_token")
        seconds = tokens.get("expires_in")
        scopes = tokens.get("scope", "")
        if (
            not isinstance(access, str)
            or not access
            or type(seconds) is not int
            or seconds <= 0
            or not isinstance(scopes, str)
            or not (SCOPES | ({"guilds"} if multi and guild_id is None else set())).issubset(
                scopes.split()
            )
        ):
            raise SignInError(
                HTTPStatus.FORBIDDEN,
                "Present identity and campaign membership credentials.",
            )
        expires = monotonic() + min(seconds, 3600)
        user = self.request("/users/@me", token=access)
        discord_id = user.get("id")
        if not isinstance(discord_id, str) or not re.fullmatch(r"[1-9][0-9]{16,19}", discord_id):
            raise SignInError(
                HTTPStatus.FORBIDDEN, "The identity relay did not verify a personnel identifier."
            )
        role = self.roles.get(discord_id)
        if (
            not self.campaign_roles_only
            and role is None
            and not (self.config.tester_role_ids or self.managed_roles())
        ):
            raise SignInError(
                HTTPStatus.FORBIDDEN,
                "This Discord account is outside the private test roster.",
            )
        eligible_guilds = frozenset()
        guild_labels = {}
        if multi:
            if guild_id is not None:
                eligible_guilds = frozenset({guild_id})
            else:
                guild_labels = {
                    item["id"]: _display_name(item.get("name"))
                    for item in self.request(GUILDS_PATH, token=access)
                    if isinstance(item, dict)
                    and isinstance(item.get("id"), str)
                    and item["id"] in bound_guilds
                }
                eligible_guilds = frozenset(guild_labels)
        roles, nickname = (
            (frozenset(), None) if multi else self._discord_membership(discord_id, access)
        )
        account_name = _display_name(user.get("global_name"), user.get("username"))
        session = VerifiedSession(
            "campaign_member" if self.campaign_roles_only else role or "role_tester",
            discord_id,
            expires,
            roles,
            access,
            monotonic(),
            display_name=nickname or account_name,
            account_name=account_name,
            eligible_guilds=eligible_guilds,
            guild_labels=guild_labels,
        )
        admitted = (
            bool(self.campaigns(session, bindings))
            if multi
            else self.can_use_default(session) or bool(self.managed_roles() & session.role_ids)
        )
        if not admitted:
            raise SignInError(
                HTTPStatus.FORBIDDEN,
                "The Discord role assigned to a campaign is required."
                if self.campaign_roles_only
                else "An approved Girl or Frame role or a bound campaign role is required.",
            )
        handle = secrets.token_urlsafe(32)
        with self.lock:
            now = monotonic()
            if session.expires <= now:
                raise SignInError(HTTPStatus.UNAUTHORIZED, "Sign in to the Activity.")
            self.sessions = {
                key: value for key, value in self.sessions.items() if value.expires > now
            }
            if len(self.sessions) >= 256:
                raise SignInError(
                    HTTPStatus.TOO_MANY_REQUESTS, "Too many active Activity sessions."
                )
            self.sessions[handle] = session
        return {
            "access_token": access,
            "session": handle,
            "discord_user_id": discord_id,
        }

    def _discord_membership(
        self, discord_id: str, access: str, guild_id: str | None = None
    ) -> tuple[frozenset[str], str | None]:
        member = self.request(
            f"/users/@me/guilds/{guild_id or self.config.guild_id}/member",
            token=access,
        )
        user = member.get("user")
        if member.get("pending") is True or (
            user is not None and (not isinstance(user, dict) or user.get("id") != discord_id)
        ):
            raise SignInError(
                HTTPStatus.FORBIDDEN,
                "Active membership in the campaign server is required.",
            )
        roles = member.get("roles")
        verified = (
            frozenset(roles)
            if isinstance(roles, list) and all(isinstance(role, str) for role in roles)
            else frozenset()
        )
        return verified, _display_name(member.get("nick"))

    def _discard_membership(self, key):
        self.guild_memberships.pop(key, None)
        check = self.guild_membership_checks.get(key)
        if check is not None and not check.done():
            check.set_result(None)  # Any REST result still in flight predates the invalidation.

    def invalidate_membership(self, guild_id, discord_id=None):
        with self.lock:
            if discord_id is not None:
                self._discard_membership((guild_id, discord_id))
            else:
                for key in self.guild_memberships.keys() | self.guild_membership_checks.keys():
                    if key[0] == guild_id:
                        self._discard_membership(key)

    def membership_gateway_ready(self, guild_ids):
        # Validity never spans a gap, including REST checks started during reconnect.
        with self.lock:
            self.membership_gateway_guilds = set(guild_ids)
            for key in self.guild_memberships.keys() | self.guild_membership_checks.keys():
                self._discard_membership(key)

    def report_member_gateway(self, gate, *, token, nonce, epoch, guarded_guilds):
        """Refresh an armed local receipt from the same state that selects the cache TTL."""
        if not all(re.fullmatch(r"[0-9a-f]{32}", value or "") for value in (token, nonce, epoch)):
            return
        try:
            with gate.transaction() as db:
                if (
                    db.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' "
                        "AND name='operator_member_gateway_v1'"
                    ).fetchone()
                    is None
                ):
                    return  # Unarmed ordinary launch. Never create a diagnostic table here.
                request = db.execute(
                    "SELECT * FROM operator_member_gateway_v1 WHERE token=? AND nonce=?",
                    (token, nonce),
                ).fetchone()
                if request is None:
                    return
                now = gate.clock()
                armed, expires = request["armed_at"], request["expires_at"]
                if not (
                    type(armed) in (int, float)
                    and type(expires) in (int, float)
                    and 0 < expires - armed <= 150
                    and armed <= now < expires
                ):
                    return
                host = db.execute(
                    "SELECT sha,pid,epoch,ready,reservation FROM host WHERE id=1"
                ).fetchone()
                identity = (request["sha"], os.getpid(), epoch)
                op = db.execute(
                    "SELECT phase,backup_digest,target FROM operator_cutover WHERE token=?",
                    (token,),
                ).fetchone()
                if (
                    host is None
                    or tuple(host[:3]) != identity
                    or host["ready"] is None
                    or not 0 <= now - host["ready"] <= 4
                    or op is None
                    or (op["backup_digest"], op["target"]) != (request["seal"], request["sha"])
                ):
                    return
                if request["sample_nonce"] is not None and (
                    request["sample_nonce"],
                    request["sample_pid"],
                    request["sample_epoch"],
                ) != (nonce, os.getpid(), epoch):
                    return
                if host["reservation"] == token and op["phase"] == "sealed":
                    phase = "held"
                elif host["reservation"] is None and op["phase"] in ("applied", "rolled-back"):
                    opened = db.execute(
                        "SELECT sha,pid,epoch,result FROM operator_reopen_check WHERE token=?",
                        (token,),
                    ).fetchone()
                    if (
                        not opened
                        or tuple(opened[:3]) != identity
                        or opened["result"]
                        not in (
                            "pending",
                            "verified",
                        )
                    ):
                        return
                    phase = "open"
                else:
                    return
                with self.lock:
                    configured = self.config.multi_server and self.config.member_events
                    ready = bool(
                        configured
                        and guarded_guilds
                        and guarded_guilds <= self.membership_gateway_guilds
                    )
                    db.execute(
                        "UPDATE operator_member_gateway_v1 SET sample_nonce=?,sample_pid=?,"
                        "sample_epoch=?,sampled_at=?,sample_phase=?,configured=?,ready=? "
                        "WHERE token=? AND nonce=?",
                        (
                            nonce,
                            os.getpid(),
                            epoch,
                            now,
                            phase,
                            int(configured),
                            int(ready),
                            token,
                            nonce,
                        ),
                    )
        except (OSError, TypeError, ValueError, sqlite3.Error):
            # Diagnostic absence fails the operator's check, not ordinary service health.
            return

    def membership_guild_available(self, guild_id, available):
        with self.lock:
            if available:
                self.membership_gateway_guilds.add(guild_id)
            else:
                self.membership_gateway_guilds.discard(guild_id)
            for key in self.guild_memberships.keys() | self.guild_membership_checks.keys():
                if key[0] == guild_id:
                    self._discard_membership(key)

    def guild_session(self, session, guild_id, *, force=False, background=False):
        """Project roles in exactly one verified guild. Never union them for authorization."""
        if not self.config.multi_server:
            return session
        if guild_id not in session.eligible_guilds:
            raise CampaignRoleRequired("This launch does not grant server access.")
        if not session.oauth_token or session.expires <= monotonic():
            raise SignInError(HTTPStatus.UNAUTHORIZED, "Sign in to the Activity.")
        key = guild_id, session.discord_id
        with self.lock:
            now = monotonic()
            saved = self.guild_memberships.get(key)
            if force or saved is None or saved.expires <= now:
                if background and not force:
                    raise deferred_membership()
                saved = None
                check = self.guild_membership_checks.get(key)
                owner = check is None
                if owner:
                    check = self.guild_membership_checks[key] = Future()
                    self.guild_memberships = {
                        subject: proof
                        for subject, proof in self.guild_memberships.items()
                        if proof.expires > now
                    }
        if saved is None:
            if owner:
                try:
                    try:
                        roles, nickname = self._discord_membership(
                            session.discord_id, session.oauth_token, guild_id
                        )
                    except SignInError as error:
                        if error.status != HTTPStatus.FORBIDDEN:
                            raise
                        roles, nickname = frozenset(), None
                    with self.lock:
                        if not check.done():
                            expires = (
                                session.expires
                                if roles and guild_id in self.membership_gateway_guilds
                                else monotonic() + MEMBERSHIP_CACHE_SECONDS
                            )
                            saved = GuildMembership(roles, nickname, expires)
                            self.guild_memberships[key] = saved
                            check.set_result(saved)
                except BaseException as error:
                    with self.lock:
                        if not check.done():
                            check.set_exception(error)
                finally:
                    with self.lock:
                        del self.guild_membership_checks[key]
            saved = check.result()
        with self.lock:
            now = monotonic()
            if session.expires <= now:
                raise SignInError(HTTPStatus.UNAUTHORIZED, "Sign in to the Activity.")
            if (
                saved is None
                or saved.expires <= now
                or self.guild_memberships.get(key) is not saved
            ):
                if background:
                    raise deferred_membership()
                raise SignInError(
                    HTTPStatus.SERVICE_UNAVAILABLE, "Discord membership changed. Retry the action."
                )
            if saved.roles and guild_id in self.membership_gateway_guilds:
                # A later signed-in view can reuse the same proof through its own expiry.
                saved.expires = max(saved.expires, session.expires)
        return replace(
            session, role_ids=saved.roles, display_name=saved.nickname or session.account_name
        )

    def campaigns(self, session, bindings, *, background=False):
        if not self.config.multi_server:
            return [binding for binding in bindings if binding.role_id in session.role_ids]
        guilds = {}
        permitted = []
        for binding in bindings:
            guild_id = binding.guild_id
            if guild_id not in session.eligible_guilds:
                continue
            if guild_id not in guilds:
                guilds[guild_id] = self.guild_session(session, guild_id, background=background)
            if binding.role_id in guilds[guild_id].role_ids:
                permitted.append(binding)
        return permitted

    def resolve(
        self, authorization: str, *, fresh: bool = False, force: bool = False, background=False
    ) -> VerifiedSession:
        scheme, _, handle = authorization.partition(" ")
        with self.lock:
            session = self.sessions.get(handle) if scheme == "Bearer" else None
        if session is None or session.expires <= monotonic():
            raise SignInError(HTTPStatus.UNAUTHORIZED, "Sign in to the Activity.")
        if (fresh or force) and not self.config.multi_server:
            with session.membership_lock:
                with self.lock:
                    session = self.sessions.get(handle)
                now = monotonic()
                if session is None or session.expires <= now:
                    raise SignInError(HTTPStatus.UNAUTHORIZED, "Sign in to the Activity.")
                if not force and now - session.membership_checked_at < MEMBERSHIP_CACHE_SECONDS:
                    return session
                if background and not force:
                    raise deferred_membership()
                if session.oauth_token is None:
                    raise SignInError(
                        HTTPStatus.UNAUTHORIZED, "Sign in to refresh campaign clearance."
                    )
                try:
                    roles, nickname = self._discord_membership(
                        session.discord_id, session.oauth_token
                    )
                except SignInError as error:
                    if error.status in (HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN):
                        with self.lock:
                            self.sessions.pop(handle, None)
                    raise
                now = monotonic()
                with self.lock:
                    if handle not in self.sessions or session.expires <= now:
                        raise SignInError(HTTPStatus.UNAUTHORIZED, "Sign in to the Activity.")
                    session = replace(
                        session,
                        role_ids=roles,
                        membership_checked_at=now,
                        display_name=nickname or session.account_name,
                    )
                    self.sessions[handle] = session
        return session
