"""Native presence ownership and the private owner-credential preflight."""

import asyncio
import io
import json
import socket
import sqlite3
import sys
from contextlib import closing
from email.message import Message

import pytest
from activity_maintenance import Gate, MaintenanceError
from activity_private_beta_launch import PrivateBetaViews, ScopeError
from activity_private_beta_preflight import (
    ROOT,
    ReadOnlyDiscord,
    dpapi,
    open_sealed,
    preflight,
    staged_paths,
)
from test_private_beta_launch import (
    APP,
    CHANNEL,
    COMMAND,
    GROUP,
    GUILD,
    OWNER,
    PATHS,
    ROLE,
    SCOPE,
    put,
    record,
)

VIEW = "12345678-1234-4123-8123-123456789abc"
OTHER = "92345678-1234-4123-8123-123456789abc"
INSTANCE = "synthetic-sdk-instance"


def test_private_presence_requires_admitted_owner_and_instance(tmp_path):
    now = [100.0]
    gate = Gate(tmp_path / "gate.sqlite3", clock=lambda: now[0])
    gate.start(SCOPE.candidate, 1, None)
    joins = PrivateBetaViews()

    def get():
        with closing(sqlite3.connect(gate.path)) as db:
            views = db.execute(
                "select id,principal,heard,retired from views order by id"
            ).fetchall()
            instances = db.execute("select id from discord_instances").fetchall()
        return views, instances

    with pytest.raises(ScopeError):
        joins.refresh(gate, VIEW, INSTANCE, "wrong")
    assert get() == ([], [])
    joins.admit(gate, VIEW, INSTANCE, "test-owner")
    joins.admit(gate, OTHER, INSTANCE, "test-owner")
    now[0] += 8
    # Hidden-frame heartbeat is a refresh, not an authority to create a view.
    joins.refresh(gate, VIEW, INSTANCE, "test-owner")
    views, instances = get()
    assert views == [(VIEW, "test-owner", 108.0, 0), (OTHER, "test-owner", 100.0, 0)]
    assert instances == [(INSTANCE,)]
    for member, platform in (("other-user", INSTANCE), ("test-owner", "other-instance")):
        with pytest.raises(ScopeError):
            joins.refresh(gate, VIEW, platform, member, depart=True)
        with pytest.raises(ScopeError):
            joins.admit(gate, VIEW, platform, member)
    assert get() == (views, instances)
    # Passive close issues no leave mutation. Explicit authenticated departure can
    # retire only its document, not another tab's admitted view.
    joins.refresh(gate, VIEW, INSTANCE, "test-owner", depart=True)
    assert get()[0][0][-1] == 1 and get()[0][1][-1] == 0
    with pytest.raises(ScopeError):
        joins.refresh(gate, VIEW, INSTANCE, "test-owner")
    with pytest.raises(MaintenanceError):
        joins.admit(gate, VIEW, INSTANCE, "test-owner")
    joins.refresh(gate, OTHER, INSTANCE, "test-owner")
    assert get()[0][1][-1] == 0


class MetadataFixture:
    def __init__(self):
        self.calls = []
        self.data = {
            "/oauth2/applications/@me": {"id": APP, "integration_types_config": {"0": {}}},
            "/users/@me/guilds?limit=2": [{"id": GUILD}],
            "/guilds/" + GUILD: {"id": GUILD, "owner_id": OWNER},
            "/guilds/" + GUILD + "/roles": [{"id": ROLE, "permissions": "0"}],
            "/guilds/" + GUILD + "/members/" + OWNER: {
                "user": {"id": OWNER, "bot": False},
                "roles": [ROLE],
            },
            "/channels/" + CHANNEL: {"id": CHANNEL, "guild_id": GUILD, "type": 0},
            "/applications/" + APP + "/guilds/" + GUILD + "/commands": [record()],
        }
        self.redirect = False
        self.expected_bot = "disposable-bot-value"

    def open(self, request, timeout):
        assert request.get_method() == "GET" and request.full_url.startswith(ROOT + "/")
        assert request.get_header("Authorization") == "Bot " + self.expected_bot
        assert timeout == 6
        path = request.full_url.removeprefix(ROOT)
        assert path in self.data
        self.calls.append(path)
        stream = io.BytesIO(json.dumps(self.data[path]).encode())
        stream.geturl = lambda: "https://unexpected.invalid/" if self.redirect else request.full_url
        headers = Message()
        headers["Content-Type"] = "application/json"
        stream.headers = headers
        stream.status = 200
        return stream


@pytest.mark.skipif(sys.platform != "win32", reason="requires Windows CurrentUser DPAPI")
def test_both_disposable_dpapi_refs_checked_together_without_discord(tmp_path, capsys):
    oauth = tmp_path / "fixture-oauth.sealed"
    bot = tmp_path / "fixture-bot.sealed"
    oauth.write_bytes(dpapi(bytearray(b"disposable-oauth-value"), APP, "oauth", protect=True))
    bot.write_bytes(dpapi(bytearray(b"disposable-bot-value"), APP, "bot", protect=True))
    fixture = MetadataFixture()
    opened = []

    def open_local(path, scope, purpose):
        value = open_sealed(path, scope, purpose)
        opened.append(value)
        return value

    def metadata(scope, token):
        assert opened[0] == bytearray(len(opened[0]))
        return ReadOnlyDiscord(scope, token, opener=fixture)

    assert (
        asyncio.run(preflight(SCOPE, oauth, bot, open_reference=open_local, metadata=metadata))
        == "PASS"
    )
    assert len(fixture.calls) == 7 and set(fixture.calls) == set(fixture.data)
    assert len(opened) == 2 and all(not any(buf) for buf in opened)
    fixture.calls.clear()
    bot.write_bytes(oauth.read_bytes())
    assert asyncio.run(preflight(SCOPE, oauth, bot, metadata=metadata)) == "BOT_REFERENCE_REFUSED"
    assert fixture.calls == [] and capsys.readouterr().out == ""


@pytest.mark.parametrize(
    "wrong", ["other_app", "other_guild", "other_role", "user_context", "redirect"]
)
def test_only_exact_readonly_metadata_and_rejection_codes(wrong):
    fixture = MetadataFixture()
    if wrong == "other_app":
        fixture.data["/oauth2/applications/@me"]["id"] = str(int(APP) + 99)
    if wrong == "other_guild":
        fixture.data["/users/@me/guilds?limit=2"] = [{"id": str(int(GUILD) + 99)}]
    if wrong == "other_role":
        fixture.data["/guilds/" + GUILD + "/members/" + OWNER]["roles"] = []
    if wrong == "user_context":
        fixture.data["/applications/" + APP + "/guilds/" + GUILD + "/commands"][0]["contexts"] = [1]
    if wrong == "redirect":
        fixture.redirect = True
    gateway = ReadOnlyDiscord(SCOPE, bytearray(b"disposable-bot-value"), opener=fixture)
    for method, path in (
        ("POST", "/applications/" + APP + "/guilds/" + GUILD + "/commands"),
        ("GET", "/guilds/" + str(int(GUILD) + 99)),
        ("GET", "/users/@me/guilds?limit=99"),
        ("GET", "/gateway"),
        ("GET", "https://discord.com/api/v10/users/@me"),
    ):
        with pytest.raises(ScopeError):
            gateway.request(method, path)
    assert fixture.calls == []

    def opened(_path, _scope, purpose):
        return bytearray(b"disposable-bot-value" if purpose == "bot" else b"disposable-oauth-value")

    assert (
        asyncio.run(
            preflight(
                SCOPE,
                None,
                None,
                open_reference=opened,
                metadata=lambda scope, token: ReadOnlyDiscord(scope, token, opener=fixture),
            )
        )
        == "PRIVATE_METADATA_REFUSED"
    )


@pytest.mark.parametrize(
    "failure",
    [
        None,
        "outside",
        "alias",
        "lock",
        "permit",
        "wrong_host",
        "missing_key",
        "traversal",
        "model_on",
    ],
)
def test_owner_reference_map_is_explicit_and_scope_closed(tmp_path, failure):
    root = tmp_path / "private"
    root.mkdir()
    edge = root / "edge"
    edge.mkdir()
    profile = root / "profile.json"
    refs_file = root / "references.json"
    paths = vars(PATHS).copy()
    for leaf, value in {
        "runtime.json": dict(
            app=APP, guild=GUILD, channel=CHANNEL, model_enabled=failure == "model_on"
        ),
        "app.json": dict(owner_id=OWNER, role_id=ROLE),
        "registration.json": dict(app=APP, guild=GUILD, id=COMMAND, name=GROUP),
    }.items():
        put(root / leaf, value)
    for leaf in ("test-oauth.sealed", "test-bot.sealed", "oauth-owner.txt", "bot-owner.txt"):
        (root / leaf).write_text("synthetic, not opened by staged_paths")
    keys = (
        "oauth_reference",
        "bot_reference",
        "oauth_owner_receipt",
        "bot_owner_receipt",
        "runtime_receipt",
        "application_receipt",
        "registration_receipt",
    )
    refs = {
        key: str(root / file)
        for key, file in zip(
            keys,
            (
                "test-oauth.sealed",
                "test-bot.sealed",
                "oauth-owner.txt",
                "bot-owner.txt",
                "runtime.json",
                "app.json",
                "registration.json",
            ),
            strict=True,
        )
    }
    machine = socket.gethostname().upper()
    if failure == "outside":
        outside = tmp_path / "outside.sealed"
        outside.touch()
        refs["oauth_reference"] = str(outside)
    elif failure == "alias":
        refs["bot_reference"] = refs["oauth_reference"]
    elif failure == "lock":
        (edge / PATHS.edge_lock).touch()
    elif failure == "permit":
        (root / PATHS.permit).touch()
    elif failure == "wrong_host":
        machine += "X"
    elif failure == "missing_key":
        refs.pop("oauth_reference")
    elif failure == "traversal":
        paths["permit"] = "../test.json"
    put(
        profile,
        vars(SCOPE) | dict(deployment="private-beta", machine=machine, edge=str(edge), paths=paths),
    )
    put(refs_file, refs)
    if failure:
        with pytest.raises(ScopeError):
            staged_paths(root, profile, refs_file)
    else:
        assert staged_paths(root, profile, refs_file) == (
            SCOPE,
            root / "test-oauth.sealed",
            root / "test-bot.sealed",
        )
