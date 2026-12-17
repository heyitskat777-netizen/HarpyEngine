"""Run the actual Activity HTTP ingress with two synthetic campaigns and Discord clients."""

import json
from http import HTTPStatus
from time import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

import mission_lab
import pytest
from activity_launch_admission import ActivityAdmissions
from activity_maintenance import DISCORD_HEADER, HEADER, Gate, WaitingForActivity
from activity_updater import wait_for
from campaign_registry import CampaignRegistry
from discord_session import SignInError
from discord_test_host import CONFIG
from test_artwork_activity import offline_activity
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

BASE, NEXT = "a" * 40, "b" * 40
GUILD_VIEW = "fixture-guild-launch"
DM_VIEW = "fixture-dm-launch"
USER = CONFIG.other_user_id
OPTIONS = (
    "--bound-roster",
    "--managed-campaigns",
    "--empty-managed",
    "--multi-managed",
    "--maintenance-fixture",
)


def test_native_authenticated_launch_fence_across_generations(tmp_path, monkeypatch):
    monkeypatch.setattr(mission_lab, "RUNTIME", tmp_path)
    clock = tmp_path / "offline-gate-clock"
    clock.write_text("0")
    gate = Gate(
        tmp_path / "offline-maintenance.sqlite3", clock=lambda: time() + int(clock.read_text())
    )
    registry = CampaignRegistry(tmp_path / "activity-campaigns.sqlite3")
    roster = tmp_path / "offline-multi-roster.json"
    roster.write_text(
        json.dumps(
            {
                str(GUILD): {USER: {"roles": [ROLE_A], "nick": "North Pilot"}},
                str(GUILD_B): {USER: {"roles": [ROLE_B], "nick": "South Pilot"}},
            }
        )
    )
    participants = tmp_path / "offline-launch-participants.json"
    participants.write_text(json.dumps({GUILD_VIEW: [USER], DM_VIEW: [USER]}))

    def register(name, guild, role, channel, interaction):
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

    def request(
        host, path, *, status=200, bearer=None, document=None, instance=None, body=None, key=None
    ):
        headers = {"Origin": host["discord_activity_origin"]}
        if bearer:
            headers["Authorization"] = f"Bearer {bearer}"
        if document:
            headers[HEADER] = document
        if instance:
            headers[DISCORD_HEADER] = instance
        if body is not None:
            headers["Content-Type"] = "application/json"
            headers["Idempotency-Key"] = key or uuid4().hex
        req = Request(
            host["origin"] + path,
            headers=headers,
            data=json.dumps(body).encode() if body is not None else None,
        )
        try:
            reply = urlopen(req, timeout=10)
        except HTTPError as error:
            reply = error
        with reply:
            raw = reply.read()
            assert reply.status == status, (path, reply.status, raw[:200])
            return (
                json.loads(raw)
                if raw and "application/json" in reply.headers["Content-Type"]
                else raw
            )

    def sign_in(host, document, instance, *, status=200, guild=None):
        nonce = request(
            host, "/api/discord/challenge", body={}, document=document, instance=instance
        )["nonce"]
        result = request(
            host,
            "/api/discord/session",
            status=status,
            document=document,
            instance=instance,
            body={"nonce": nonce, "code": "other", "guild_id": guild},
        )
        return (
            {"bearer": result["session"], "document": document, "instance": instance}
            if status == 200
            else result
        )

    def change(host, campaign, client, revision, name, status=200):
        return request(
            host,
            "/api/player-setup/profile?campaign=" + campaign.id,
            status=status,
            body={"revision": revision, "callsign": name},
            **client,
        )

    with offline_activity(tmp_path, *OPTIONS, "legacy") as old:
        wait_for(lambda: gate.status()["fresh"], timeout=8)
        north = register("North Fixture", GUILD, ROLE_A, CHANNEL_A, 700000000000000001)
        south = register("South Fixture", GUILD_B, ROLE_B, CHANNEL_B, 700000000000000002)
        old_guild = sign_in(old, str(uuid4()), GUILD_VIEW, guild=str(GUILD))
        old_dm = sign_in(old, str(uuid4()), DM_VIEW)
        north_path, south_path = (
            "/api/player-setup?campaign=" + item.id for item in (north, south)
        )
        old_north = request(old, north_path, **old_guild)
        old_south = request(old, south_path, **old_dm)
        with pytest.raises(WaitingForActivity, match="activity-occupied"):
            gate.reserve(NEXT, 1, current=BASE)

        for client in (old_guild, old_dm):
            request(old, "/api/activity/presence", body={"action": "leave"}, **client)
        wait_for(lambda: gate.status()["discord_active"] == 2, timeout=8)
        assert gate.status()["active"] == 0
        with pytest.raises(WaitingForActivity, match="activity-occupied"):
            gate.reserve(NEXT, 1, current=BASE)
        participants.write_text(json.dumps({GUILD_VIEW: [], DM_VIEW: []}))
        wait_for(
            lambda: not (gate.status()["discord_active"] or gate.status()["discord_unknown"]),
            timeout=8,
        )
        gate.confirm_empty()
        with gate.work():
            with pytest.raises(WaitingForActivity, match="work-in-flight"):
                gate.reserve(NEXT, 1, current=BASE)
        wait_for(lambda: gate.waiting_reason(gate.status(), 1) is None, timeout=8)
        hold = gate.reserve(NEXT, 1, current=BASE)
        blocked = change(old, south, old_dm, old_south["revision"], "CLOSED", status=503)
        assert "maintenance" in blocked["error"]

    with offline_activity(tmp_path, *OPTIONS, "leases") as new:
        wait_for(lambda: gate.status()["fresh"], timeout=8)
        assert gate.status()["epoch"] != hold.epoch
        request(new, "/", status=HTTPStatus.SERVICE_UNAVAILABLE)
        change(new, north, old_guild, old_north["revision"], "CLOSED", status=503)
        epoch = gate.status()["epoch"]
        gate.reopen(hold.key, sha=NEXT, epoch=epoch)
        assert b"X-Harpy-Discord-Instance" in request(new, "/")
        request(new, "/discord-sdk.js")
        expired = change(new, south, old_dm, old_south["revision"], "STALE", status=401)
        assert expired["reauthenticate"]
        retired = sign_in(new, old_dm["document"], DM_VIEW, status=409)
        assert "reopen" in retired["error"]

        unseen = sign_in(new, str(uuid4()), "fixture-unknown-dm", status=503)
        assert "verify" in unseen["error"]
        participants.write_text(json.dumps({GUILD_VIEW: [USER], DM_VIEW: [USER]}))
        guild = sign_in(new, str(uuid4()), GUILD_VIEW, guild=str(GUILD))
        dm = sign_in(new, str(uuid4()), DM_VIEW)
        assert request(new, north_path, **guild)["revision"] == old_north["revision"]
        assert request(new, south_path, **dm)["revision"] == old_south["revision"]
        change(new, south, dm, old_south["revision"], "TALON")
        updated = request(new, south_path, **dm)
        assert updated["callsign"] == "TALON"
        assert request(new, north_path, **guild).get("callsign") != "TALON"
        with gate.transaction() as db:
            assert db.execute("SELECT count(*) FROM player_post_accepted").fetchone()[0] == 0
        messages = (
            (north, guild, "synthetic-message-north"),
            (south, dm, "synthetic-message-south"),
        )
        for binding, client, key in messages:
            request(
                new,
                f"/api/communications/handler-{OWNER}?campaign={binding.id}",
                body={"text": "Synthetic player transmission"},
                key=key,
                **client,
            )
        with gate.transaction() as db:
            assert db.execute("SELECT count(*) FROM player_post_accepted").fetchone()[0] == 2
            assert db.execute("SELECT count(*) FROM player_post_pending").fetchone()[0] == 0
            before_replay = db.execute("SELECT revision FROM player_post_clock").fetchone()[0]
            db.execute("DELETE FROM player_post_accepted")  # Model a pre-bootstrap receipt.
        for binding, client, key in messages:
            request(
                new,
                f"/api/communications/handler-{OWNER}?campaign={binding.id}",
                body={"text": "Synthetic player transmission"},
                key=key,
                **client,
            )
        with gate.transaction() as db:
            assert (
                db.execute("SELECT revision FROM player_post_clock").fetchone()[0] == before_replay
            )

        clock.write_text("27")
        wait_for(lambda: gate.status()["fresh"], timeout=8)
        result = change(new, south, dm, updated["revision"], "LATE", status=401)
        assert result["reauthenticate"]
        dm = sign_in(new, str(uuid4()), DM_VIEW)
        assert request(new, south_path, **dm)["callsign"] == "TALON"


def test_a_still_resolvable_bearer_cannot_enter_another_generation(tmp_path):
    gate = Gate(tmp_path / "generation.sqlite3")
    first = gate.start(BASE, 123, None)
    gate.heartbeat(first)
    admission = ActivityAdmissions(gate, lambda instance, user: True)
    view = (str(uuid4()), "synthetic-principal", DM_VIEW, USER, "synthetic-bearer")
    with gate.work():
        admission.admit(*view, sign_in=True)

    # Model an independently retained OAuth bearer so this denial is proven by
    # the fence, even if an auth adapter ever preserves its sessions on restart.
    gate.stop(first)
    second = gate.start(BASE, 124, None)
    gate.heartbeat(second)
    with gate.work():
        with pytest.raises(SignInError, match="Sign in again"):
            admission.admit(*view)
        admission.admit(*view, sign_in=True)
        admission.admit(*view)
