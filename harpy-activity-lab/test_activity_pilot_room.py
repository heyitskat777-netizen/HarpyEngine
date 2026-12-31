"""The managed Activity's ordinary composer endpoint, with in-memory HTTP and synthetic roles."""

import json
import sqlite3
from contextlib import closing
from io import BytesIO
from time import monotonic
from types import SimpleNamespace
from uuid import UUID, uuid4

import mission_lab
import pytest
from activity_pilot_worker import PilotBinding
from campaign_registry import CampaignBinding
from discord_session import DiscordConfig, DiscordSessions, VerifiedSession
from test_activity_pilot_worker import await_effect, enrolled, reply
from test_ledger import ADMIN, OTHER, PLAYER
from test_ledger import ledger as ledger

from girlframe.engine.m3_actor_bonds import current_ref
from girlframe.services.m2_state import load_state
from girlframe.services.m3_missions import MissionService
from girlframe.services.scene_safety import SceneSafety

POST = "/api/player-setup/room-post"
READ = "/api/rooms/relay/transcript"


def host(monkeypatch, scene, choose, actions, *, enabled=True):
    """Run serve with its real request handler, worker, DiscordSessions and room databases."""
    root = scene.store.policy.sandbox
    sdk = root / "discord-sdk" / "embedded-app.js"
    sdk.parent.mkdir(exist_ok=True)
    sdk.write_text("// offline")
    config = DiscordConfig("100", "synthetic", "200")
    sessions = DiscordSessions(config, lambda *_a, **_kw: pytest.fail("unexpected Discord call"))
    binding = CampaignBinding(UUID(scene.store.campaign_id).hex, "100", "200", "42", "1", "Lab")
    catalog = SimpleNamespace(bindings=lambda app, guild: [binding], owner=lambda *_: 1)
    for name, uid, role in (("pilot", 3, "42"), ("peer", 2, "42"), ("wrong", 3, "43")):
        sessions.sessions[name] = VerifiedSession(
            "campaign_member",
            str(uid),
            monotonic() + 300,
            frozenset({role}),
            membership_checked_at=monotonic(),
        )
    ticks = []

    def resolve(runtime):
        assert runtime.setup.store is scene.store and runtime.managed
        ticks.append(runtime.setup)
        return (PilotBinding(scene.context, scene.scene, scene.actor, choose),)

    class Listener:
        server_port = 12345

        def __init__(self, address, handler):
            self.handler = handler

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def serve_forever(self):
            actions(self.request, ticks)

        def request(self, path, data=None, *, token="pilot", key=None, status=200):
            body = json.dumps(data).encode() if data else b""
            method = "POST" if body else "GET"
            raw = (
                f"{method} {path}?campaign={binding.id} HTTP/1.0\r\n"
                f"Host: {self.origin_host}\r\nOrigin: {config.origin}\r\n"
                f"Authorization: Bearer {token}\r\nIdempotency-Key: {key or uuid4()}\r\n"
                f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n"
            ).encode() + body
            result = bytearray()
            socket = SimpleNamespace(makefile=lambda *_: BytesIO(raw), sendall=result.extend)
            self.handler(socket, ("127.0.0.1", 0), self)
            headers, payload = bytes(result).split(b"\r\n\r\n", 1)
            assert int(headers.split()[1]) == status, (headers, payload)
            return json.loads(payload)

    with monkeypatch.context() as m:
        m.setattr(mission_lab, "ActivityHTTPServer", Listener)
        m.setattr(mission_lab, "RUNTIME", root)
        m.setattr(
            mission_lab.ActivityAIHost, "from_environment", lambda _: mission_lab.ActivityAIHost({})
        )
        mission_lab.serve(
            MissionService(scene.store),
            0,
            False,
            sessions,
            bound_roster=True,
            campaign_roles_only=True,
            campaign_registry=catalog,
            scene_dice=scene.dice,
            pilot_worker_enabled=enabled,
            pilot_worker_resolver=resolve,
        )


def cues(scene):
    with closing(sqlite3.connect(scene.store.policy.sandbox / "activity-records.sqlite3")) as db:
        return db.execute("SELECT state, reply FROM pilot_room_cues ORDER BY rowid").fetchall()


def cycles(ticks):
    end = len(ticks) + 2
    await_effect(lambda: len(ticks) >= end)


def test_ordinary_post_and_reopen(ledger, monkeypatch):
    scene = enrolled(ledger)
    calls = []
    text = "I am keeping the log."
    response = "I can check the time."
    data = {"target": "relay", "text": text}

    def choose(menu):
        calls.append(menu)
        return reply(menu, "SAY", text=response)

    def check(request, ticks):
        request(POST, data, token="wrong", status=403)
        request(READ, token="wrong", status=403)
        assert request(READ)["entries"] == []
        first = request(POST, data, key="ordinary-send")
        assert request(POST, data, key="ordinary-send") == first
        assert cues(scene) == [("pending", None)]
        scene.idle(119)
        cycles(ticks)
        assert not calls
        scene.idle(1)
        await_effect(lambda: cues(scene)[0][0] == "SAY")
        verify(request, ticks)

    def verify(request, ticks):
        entries = request(READ)["entries"]
        assert entries == request(READ, token="peer")["entries"]
        assert [e["body"] for e in entries] == [text, response]
        assert entries[1]["callsign"] == "TALLY"
        assert cues(scene) == [("SAY", entries[1]["id"])]
        assert request(POST, data, key="ordinary-send") == {"entry": entries[0]["id"]}
        cycles(ticks)
        assert len(calls) == 1
        with scene.store.engine.connect() as c:
            author = current_ref(load_state(c, scene.store.campaign_id), OTHER.user_id)
        speech = calls[0].observed_speech
        assert speech.speaker_id == author.token and speech.display == entries[0]["callsign"]
        assert speech.text == calls[0].heard == text
        assert calls[0].choices == ("WAIT", "SAY")

    host(monkeypatch, scene, choose, check)
    cold = scene.reopened()
    try:
        host(monkeypatch, cold, choose, verify)
    finally:
        cold.store.engine.dispose()


@pytest.mark.parametrize(
    "change", ["withdraw", "edit", "stop", "off", "interrupt", "rollback", "newer"]
)
def test_stale_or_interrupted_room_cue(ledger, monkeypatch, change):
    scene = enrolled(ledger)
    calls = []
    path = scene.store.policy.sandbox / "activity-records.sqlite3"

    def choose(menu):
        calls.append(menu)
        obs = scene.context.observations
        if change == "withdraw":
            obs.set_consent(OTHER, "withdraw-room", scene.scene, 1, consent=False)
        elif change == "edit":
            # No ordinary edit endpoint. Simulate a changed source before commit.
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("UPDATE dialogue SET body='Edited.' WHERE request_key='room-source'")
        elif change == "stop":
            SceneSafety(scene.store).change(OTHER, "pause-room", 900, scene.scene, pause=True)
        elif change == "off":
            obs.configure_activity(ADMIN, "off-room", 1, False)
        elif change == "interrupt":
            raise OSError("lost result")
        elif change == "rollback":
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("""CREATE TRIGGER interrupt_reply BEFORE UPDATE ON pilot_room_cues
                              WHEN NEW.state = 'SAY' BEGIN
                              SELECT RAISE(ABORT, 'lost receipt'); END""")
        elif change == "newer" and len(calls) == 1:
            send[0](POST, {"target": "relay", "text": "Hold on."})
        else:
            return reply(menu, "WAIT")
        return reply(menu, "SAY", text="Must never appear.")

    send = []

    def check(request, ticks):
        send.append(request)
        request(POST, {"target": "relay", "text": "Checking in."}, key="room-source")
        scene.idle()
        await_effect(lambda: calls)
        cycles(ticks)
        assert cues(scene)[0] == ("claimed", None)
        assert len(calls) == 1
        with closing(sqlite3.connect(path)) as db:
            assert not db.execute("SELECT 1 FROM dialogue WHERE callsign='TALLY'").fetchone()

    def reopen(request, ticks):
        scene.idle()
        if change == "newer":
            await_effect(lambda: cues(scene)[-1][0] == "WAIT")
            assert calls[-1].heard == "Hold on."
        cycles(ticks)
        assert len(calls) == (2 if change == "newer" else 1)
        with closing(sqlite3.connect(path)) as db:
            assert not db.execute("SELECT 1 FROM dialogue WHERE callsign='TALLY'").fetchone()

    host(monkeypatch, scene, choose, check)
    cold = scene.reopened()
    try:
        host(monkeypatch, cold, choose, reopen)
    finally:
        cold.store.engine.dispose()


def test_ordinary_owners_and_private_room(ledger, monkeypatch):
    scene = enrolled(ledger)
    calls = []
    refusal = "No. I will finish my dispatch."
    note = "Can someone cover the watch?"

    def choose(menu):
        calls.append(menu)
        return reply(menu, "WAIT")

    def check(request, ticks):
        room = request("/api/player-setup/room-create", {"name": "Private watch"})["room"]
        request(POST, {"target": room, "text": "Private room canary."})
        request(f"/api/rooms/{room}/transcript", token="peer", status=403)
        request(POST, {"target": room, "text": "Not invited."}, token="peer", status=409)
        assert not cues(scene)
        request(POST, {"target": "relay", "text": note})
        request(POST, {"target": "relay", "text": refusal}, token="peer")
        scene.idle()
        await_effect(lambda: cues(scene) == [("WAIT", None), ("WAIT", None)])
        entries = request(READ)["entries"]
        assert len(calls) == len(entries) == 2
        with scene.store.engine.connect() as c:
            canon = load_state(c, scene.store.campaign_id)
        for menu, entry, actor, text in zip(
            calls, entries, (OTHER, PLAYER), (note, refusal), strict=True
        ):
            assert menu.observed_speech.model_dump() == {
                "speaker_id": current_ref(canon, actor.user_id).token,
                "display": entry["callsign"],
                "text": text,
            }
            assert "canary" not in menu.model_dump_json()
        request(READ, token="wrong", status=403)

    host(monkeypatch, scene, choose, check)


def test_no_backfill_after_disabled_post(ledger, monkeypatch):
    scene = enrolled(ledger)
    calls = []

    def check(request, ticks):
        request(POST, {"target": "relay", "text": "Off."}, key="disabled-post")
        assert not cues(scene)

    def enabled(request, ticks):
        scene.idle()
        check(request, ticks)
        cycles(ticks)
        assert not calls

    host(monkeypatch, scene, calls.append, check, enabled=False)
    host(monkeypatch, scene, calls.append, enabled)


def test_named_room_is_bound_to_its_own_scene_and_audience(ledger, monkeypatch):
    from girlframe.ai.observation import ObservationPolicy

    scene = enrolled(ledger)
    calls = []

    def choose(menu):
        calls.append(menu)
        return reply(menu, "SAY", text="Checking the side room.")

    def check(request, ticks):
        created = request(
            "/api/player-setup/room-create",
            {"name": "Side room", "recipients": [scene.actor.entity]},
        )
        room = created["room"]
        request(POST, {"target": room, "text": "Before joining."})
        assert not cues(scene)
        await_effect(lambda: ticks)
        setup = ticks[-1]
        pilot = setup.activity_scene_actor(int(scene.actor.entity))
        setup.perform(
            pilot,
            "room-invite",
            "scene-invite-decision",
            {"id": created["invitations"][0]["id"], "decision": "accept"},
        )
        setup.perform(pilot, "room-enter", "enter-scene", {"room": room})
        _, channel = setup.records.play_room(pilot, room)
        with scene.store.engine.connect() as c:
            scene.scene = scene.game.scene(c, channel)["id"]
        obs = scene.context.observations
        obs.configure_scene(ADMIN, "named-policy", scene.scene, 0, ObservationPolicy(mode="shadow"))
        for person in (ADMIN, OTHER, pilot):
            obs.set_consent(person, f"named-{person.user_id}", scene.scene, 1, consent=True)
        request(POST, {"target": "relay", "text": "Unrelated relay."})
        assert not cues(scene)
        request(POST, {"target": room, "text": "Side room only."})
        assert cues(scene) == [("pending", None)]
        scene.idle()
        await_effect(lambda: cues(scene)[0][0] == "SAY")
        assert [m.heard for m in calls] == ["Side room only."]
        transcript = f"/api/rooms/{room}/transcript"
        assert [row["body"] for row in request(transcript)["entries"]] == [
            "Before joining.",
            "Side room only.",
            "Checking the side room.",
        ]
        request(transcript, token="peer", status=403)
        assert [row["body"] for row in request(READ)["entries"]] == ["Unrelated relay."]

    host(monkeypatch, scene, choose, check)


def test_pending_burst_survives_restart_with_one_initiative(ledger, monkeypatch):
    scene = enrolled(ledger)
    calls = []

    def choose(menu):
        calls.append(menu.heard)
        return reply(menu, "SAY", text="I have the time.")

    def queue(request, ticks):
        request(POST, {"target": "relay", "text": "What time is it?"})
        scene.idle(90)
        request(POST, {"target": "relay", "text": "The clock stopped."}, token="peer")
        assert cues(scene) == [("pending", None), ("pending", None)]

    def reopen(request, ticks):
        scene.idle(119)
        cycles(ticks)
        assert not calls
        scene.idle(1)
        await_effect(lambda: cues(scene)[0][0] == "SAY")
        cycles(ticks)
        assert calls == ["What time is it?"]
        assert [state for state, _ in cues(scene)] == ["SAY", "covered"]
        assert [entry["body"] for entry in request(READ)["entries"]] == [
            "What time is it?",
            "The clock stopped.",
            "I have the time.",
        ]

    host(monkeypatch, scene, choose, queue)
    cold = scene.reopened()
    try:
        host(monkeypatch, cold, choose, reopen)
    finally:
        cold.store.engine.dispose()
