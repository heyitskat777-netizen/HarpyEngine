"""Verify the post counter on the existing authenticated Activity entry."""

import json
import subprocess
import sys
from pathlib import Path
from threading import Timer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import mission_lab
from activity_maintenance import Gate
from campaign_registry import CampaignRegistry
from discord_test_host import CONFIG
from test_discord_multi_server import (
    APP,
    CHANNEL_A,
    CHANNEL_B,
    GUILD,
    GUILD_B,
    OWNER,
    ROLE_A,
    ROLE_B,
)

HOST = """
from pathlib import Path
import os
import runpy
import sys
import mission_lab
from activity_maintenance import Gate

runtime = Path(sys.argv[1])
sdk = mission_lab.RUNTIME / 'discord-sdk' / 'embedded-app.js'
read = Path.read_bytes

def fixture_bytes(path):
    return read(sdk) if path == mission_lab.HERE / 'release-sdk.js' else read(path)

Path.read_bytes = fixture_bytes
mission_lab.RUNTIME = runtime
os.environ['HARPY_ACTIVITY_BUILD_SHA'] = 'a' * 40
native = mission_lab.serve

def with_gate(*args, **kwargs):
    return native(*args, **kwargs, maintenance=Gate(runtime / 'maintenance.sqlite3'))

mission_lab.serve = with_gate
sys.argv[:] = ['discord_test_host.py', '--campaign', 'discord-offline-post-policy',
               '--bound-roster', '--managed-campaigns', '--empty-managed', '--multi-managed']
runpy.run_path('discord_test_host.py', run_name='__main__')
"""


def test_existing_discord_auth_and_campaign_post_receipts(tmp_path, monkeypatch):
    monkeypatch.setattr(mission_lab, "RUNTIME", tmp_path)
    registry = CampaignRegistry(tmp_path / "activity-campaigns.sqlite3")
    user = CONFIG.other_user_id
    (tmp_path / "offline-multi-roster.json").write_text(
        json.dumps(
            {
                str(GUILD): {user: {"roles": [ROLE_A], "nick": "North Pilot"}},
                str(GUILD_B): {user: {"roles": [ROLE_B], "nick": "South Pilot"}},
            }
        ),
        encoding="utf-8",
    )
    gate = Gate(tmp_path / "maintenance.sqlite3")
    with subprocess.Popen(
        [sys.executable, "-B", "-c", HOST, str(tmp_path)],
        cwd=Path(__file__).resolve().parent,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as process:
        startup_timer = Timer(35, process.kill)
        startup_timer.start()
        try:
            line = process.stdout.readline()
            startup_timer.cancel()
            if not line:
                _, stderr = process.communicate(timeout=8)
                raise AssertionError(stderr.decode(errors="replace"))
            host = json.loads(line)

            def request(path, *, token=None, body=None, key=None, status=200):
                headers = {"Origin": host["discord_activity_origin"]}
                if token:
                    headers["Authorization"] = f"Bearer {token}"
                if body is not None:
                    headers["Content-Type"] = "application/json"
                if key:
                    headers["Idempotency-Key"] = key
                req = Request(
                    host["origin"] + path,
                    headers=headers,
                    data=None if body is None else json.dumps(body).encode(),
                )
                try:
                    reply = urlopen(req, timeout=8)
                except HTTPError as error:
                    reply = error
                with reply:
                    data = json.loads(reply.read())
                    assert reply.status == status, (path, reply.status, data)
                    return data

            def campaign(name, guild, role, channel, interaction):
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

            def sign_in(guild):
                nonce = request("/api/discord/challenge", body={})["nonce"]
                return request(
                    "/api/discord/session",
                    body={"nonce": nonce, "code": "other", "guild_id": guild},
                )["session"]

            north = campaign("North Fixture", GUILD, ROLE_A, CHANNEL_A, 700000000000000001)
            south = campaign("South Fixture", GUILD_B, ROLE_B, CHANNEL_B, 700000000000000002)
            north_token, south_token = sign_in(str(GUILD)), sign_in(None)
            for binding, token in ((north, north_token), (south, south_token)):
                setup = f"/api/player-setup?campaign={binding.id}"
                request(setup, status=401)
                request(setup, token=token)
            assert gate.status()["legacy"] == 1  # Requests intentionally send no launch headers.
            with gate.transaction() as db:
                initial = db.execute("SELECT revision FROM player_post_clock").fetchone()[0]
            for binding, token in ((north, north_token), (south, south_token)):
                path = f"/api/communications/handler-{OWNER}?campaign={binding.id}"
                content = {"text": "Synthetic transmission"}
                # The same key is valid in independently authorized campaign stores.
                request(path, token=token, body=content, key="synthetic-shared-id")
                request(path, token=token, body=content, key="synthetic-shared-id")
            with gate.transaction() as db:
                # Reproduce a durable reservation already committed by the host controller.
                db.execute("UPDATE host SET reservation=?", ("f" * 32,))
            request(
                f"/api/communications/handler-{OWNER}?campaign={south.id}",
                token=south_token,
                body={"text": "Synthetic blocked transmission"},
                key="synthetic-held-id",
                status=503,
            )
            with gate.transaction() as db:
                assert db.execute("SELECT count(*) FROM player_post_accepted").fetchone()[0] == 2
                assert db.execute("SELECT count(*) FROM player_post_pending").fetchone()[0] == 0
                assert (
                    db.execute("SELECT revision FROM player_post_clock").fetchone()[0]
                    == initial + 2
                )
        finally:
            startup_timer.cancel()
            try:
                process.communicate(timeout=8)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate(timeout=8)


def test_share_intel_renews_the_quiet_clock_and_respects_either_side_of_the_fence(tmp_path):
    from time import monotonic

    from activity_player_posts import snapshot
    from activity_updater import wait_for
    from test_campaign_role_access import request, role_activity
    from test_scene_notifications import LEAD, SETUP, open_room, setup_campaign

    with role_activity(
        tmp_path, bot_handler=True, session_zero_setup=True, maintenance_posts=True
    ) as host:
        lead, pilot, _, query = setup_campaign(host)
        room = open_room(host, query, pilot, "Synthetic scene", second=(lead, LEAD))
        recipient = request(host, SETUP + query, lead)["sheet_reset"]["character"]
        path = SETUP + "/share-intel" + query
        payload = {"room": room, "recipients": [recipient], "text": "Synthetic discovery"}
        gate = Gate(tmp_path / "role-runtime" / "maintenance.sqlite3")

        # Observe an eligible revision. A newly accepted post makes it obsolete.
        gate.post_clock = lambda: monotonic() + 120
        with gate.transaction() as db:
            reason, original = snapshot(gate, db, gate._status(db), inspect_writers=False)
            assert reason is None
        gate.post_clock = monotonic
        key = "synthetic-share-intel"
        first = request(host, path, pilot, payload, key=key)
        assert request(host, path, pilot, payload, key=key) == first
        wait_for(lambda: not gate.status()["inflight"], timeout=8)
        with gate.transaction() as db:
            reason, _ = snapshot(gate, db, gate._status(db), inspect_writers=False)
            assert reason == "recent-player-post"
            assert (
                db.execute("SELECT revision FROM player_post_clock").fetchone()[0]
                == original[-1] + 1
            )
            assert db.execute("SELECT count(*) FROM player_post_accepted").fetchone()[0] == 1
            assert db.execute("SELECT count(*) FROM player_post_pending").fetchone()[0] == 0
            # Model a durable reservation which wins before the next request reaches admission.
            db.execute("UPDATE host SET reservation=?", ("e" * 32,))
        request(host, path, pilot, payload, status=503, key="synthetic-intel-blocked")
        import sqlite3
        from contextlib import closing
        from uuid import UUID

        campaign = UUID(query.removeprefix("?campaign=")).hex
        records = (
            tmp_path
            / "role-runtime"
            / "playtest-campaigns"
            / ("activity-" + campaign)
            / "activity-records.sqlite3"
        )

        with closing(sqlite3.connect(records.as_uri() + "?mode=ro", uri=True)) as db:
            assert db.execute("SELECT count(*) FROM scene_intel").fetchone()[0] == 1
