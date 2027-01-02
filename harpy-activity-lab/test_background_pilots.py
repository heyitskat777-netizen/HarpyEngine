"""Ordinary browser posts, real native Pilot scheduling and a fake Sol responder."""

import json
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import replace
from http.cookiejar import CookieJar
from queue import Queue
from threading import Event, Thread
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener
from uuid import UUID, uuid4

import mission_lab
import pytest
import sqlalchemy as sa
from activity_live_sol import CAMPAIGN, ENV, LiveSolPilots
from campaign_registry import CampaignBinding
from m3_policy_scenario import configure_m3_fixture
from private_battlefield import PrivateBattlefield
from test_activity_live_sol import reply
from test_activity_pilot_worker import await_effect, enrolled, finished, stored
from test_ledger import ADMIN, OTHER, PLAYER
from test_ledger import ledger as ledger_fixture

from girlframe.ai.observation import ObservationPolicy
from girlframe.database import tables
from girlframe.engine.ai_pilot_intake import ai_pilot_id
from girlframe.engine.m2 import ChoiceAnswer
from girlframe.engine.m3_actor_bonds import current_ref
from girlframe.engine.m3_mockingbird import PERSON as PERSON_RULE
from girlframe.engine.m3_mockingbird_state import PERSON
from girlframe.services.m2_state import load_state
from girlframe.services.m3_missions import MissionService
from girlframe.services.scene_safety import SceneSafety

ledger = ledger_fixture

SETUP = "/api/player-setup/"
TRANSCRIPT = "/api/rooms/relay/transcript"


@contextmanager
def activity_server(
    monkeypatch,
    native,
    live,
    binding,
    *,
    reverse=None,
    battlefield=False,
    bound_roster=False,
    signed_runtime=None,
):
    sessions = Queue()
    servers = []
    counters = []
    runtime_cls, server_cls = mission_lab.ActivityCampaign, mission_lab.ActivityHTTPServer
    runtimes = []
    discord = None

    def runtime(*args, **kwargs):
        current = runtime_cls(*args, **kwargs)
        current.managed = True
        if bound_roster:
            # Use fixture sign-in cookies with the managed native form handlers and actor lookup.
            current.setup.bound_roster = True
            current.setup.scene_plays.handler_proxy = False
            current.setup.scene_plays.gateway.actor_lookup = current.setup.activity_scene_actor
        if battlefield:
            arena = PrivateBattlefield(current.service, current.setup, dice=native.dice)
            arena.channel = 900
            arena.scene = current.setup.scene_plays.for_channel(900)
            current.battlefield = arena
        live.attach(current, binding, 900)
        runtimes.append(current)
        return current

    def listener(*args, **kwargs):
        server = server_cls(*args, **kwargs)
        servers.append(server)
        return server

    def resolve(current):
        bindings = live(current)
        if reverse is not None and reverse.is_set():
            bindings = tuple(reversed(bindings))
        counters.append(tuple(binding.actor.entity for binding in bindings))
        return bindings

    def start():
        try:
            mission_lab.serve(
                MissionService(native.store),
                0,
                False,
                discord=discord,
                scene_dice=native.dice,
                pilot_worker_enabled=True,
                pilot_worker_resolver=resolve,
                live_sol_pilots=live,
            )
        except Exception as error:
            sessions.put(error)

    with monkeypatch.context() as m:
        if signed_runtime is not None:
            from discord_session import DiscordSessions
            from discord_test_host import CONFIG, offline_discord_request
            from test_artwork_activity import sign_in

            sdk = "discord-sdk/embedded-app.js"
            (signed_runtime / sdk).parent.mkdir(parents=True, exist_ok=True)
            (signed_runtime / sdk).write_bytes((mission_lab.RUNTIME / sdk).read_bytes())
            m.setattr(mission_lab, "RUNTIME", signed_runtime)
            discord = DiscordSessions(CONFIG, offline_discord_request)
        m.setattr(mission_lab, "OTHER", OTHER)
        m.setattr(mission_lab, "ActivityCampaign", runtime)
        m.setattr(mission_lab, "ActivityHTTPServer", listener)
        m.setattr(
            mission_lab, "print", lambda value, **_: sessions.put(json.loads(value)), raising=False
        )
        thread = Thread(target=start, daemon=True)
        thread.start()
        try:
            boot = sessions.get(timeout=15)
            if isinstance(boot, Exception):
                raise boot
            browser = build_opener(HTTPCookieProcessor(CookieJar()))
            tokens = {}
            if discord is None:
                with browser.open(boot["pilots"]["Other pilot"], timeout=5):
                    pass

            def request(path, data=None, *, key=None, role="other"):
                headers = {"Origin": boot["origin"]}
                if discord is not None:
                    if role not in tokens:
                        tokens[role] = sign_in(boot, role)
                    headers = {
                        "Origin": boot["discord_activity_origin"],
                        "Authorization": "Bearer " + tokens[role],
                    }
                if data is not None:
                    headers |= {
                        "Content-Type": "application/json",
                        "Idempotency-Key": key or str(uuid4()),
                    }
                req = Request(
                    boot["origin"] + path,
                    headers=headers,
                    data=None if data is None else json.dumps(data).encode(),
                )
                with browser.open(req, timeout=5) as response:
                    return json.load(response)

            def settle():
                target = len(counters) + 2
                await_effect(lambda: len(counters) >= target)

            yield request, settle, counters, runtimes[0]
        finally:
            if thread.is_alive() and servers:
                servers[0].shutdown()
            thread.join(10)


def wake_receipts(scene):
    shadow = tables.director_context["shadow"]
    with scene.store.engine.connect() as c:
        return [
            json.loads(raw)
            for raw in c.scalars(
                sa.select(shadow.c.body_json)
                .where(
                    shadow.c.campaign_id == scene.store.campaign_id,
                    shadow.c.scene_id == scene.scene,
                    sa.func.json_extract(shadow.c.body_json, "$.record_type")
                    == "activity_pilot_wake",
                )
                .order_by(shadow.c.id)
            )
        ]


OPEN_TURNS = (
    ("I can see the ridge from here.", "SAY", "I will watch the ridge."),
    ("The lantern has gone dark.", "WAIT", None),
    ("I hear a scrape on the deck.", "SAY", "I will listen from cover."),
    ("The air has settled.", "WAIT", None),
    ("There is movement near the gate.", "SAY", "I will keep the gate in sight."),
)


def test_ordinary_dialogue_reserves_one_current_pilot_turn(ledger, monkeypatch):
    native = enrolled(ledger, observe=False, activate_extras=("COBALT",))
    campaign = native.store.campaign_id
    other_ai = str(ai_pilot_id(campaign, "COBALT"))
    actors = {native.actor.entity, other_ai}
    with native.store.engine.connect() as c:
        labels = {actor: sheet.callsign for actor, sheet in load_state(c, campaign).sheets.items()}
    calls = []
    delayed, release = Event(), Event()
    stopped_draft, release_stopped_draft = Event(), Event()

    def provider(request, timeout):
        envelope = json.loads(request.data)
        packet = json.loads(envelope["input"][1]["content"])["packet"]
        assert envelope["store"] is False
        calls.append(packet)
        cue = packet["heard"]
        if cue == "Old draft.":
            delayed.set()
            assert release.wait(5)
            return reply(decision={"choice": "SAY", "text": "Stale output must not be visible."})
        if cue == "Stop during the Pilot draft.":
            stopped_draft.set()
            assert release_stopped_draft.wait(5)
            return reply(decision={"choice": "SAY", "text": "Stopped output must not be visible."})
        if cue == "Report the weather.":
            raise TimeoutError("Synthetic ambiguous request")
        if packet["stage"] == "questions":
            return reply(
                decision={"choice": "ASK", "questions": packet["questions"][: packet["count"]]}
            )
        if cue == "Check the ridge.":
            return reply(decision={"choice": "SENSORS"})
        for ordinary, action, line in OPEN_TURNS:
            if cue == ordinary:
                return reply(decision={"choice": action} | ({"text": line} if line else {}))
        return reply(decision={"choice": "SAY", "text": "I can cover the watch."})

    env = {
        ENV + "CAMPAIGN": campaign,
        ENV + "PILOTS": ",".join(sorted(actors)),
        ENV + "PROJECT": "proj_synthetic_background",
        ENV + "API_KEY": "synthetic-background",
    }
    assert LiveSolPilots.from_environment({}) is None
    assert LiveSolPilots.from_environment({ENV + "BACKGROUND": "0"}) is None
    assert not LiveSolPilots.from_environment(env | {ENV + "BACKGROUND": "0"}).background_enabled
    explicit = LiveSolPilots.from_environment(env | {ENV + "BACKGROUND": "1"}, post=provider)
    assert explicit.background_enabled and not explicit.background_default
    for invalid in ({ENV + "API_KEY": ""}, {ENV + "BACKGROUND": ""}):
        with pytest.raises(ValueError):
            LiveSolPilots.from_environment(env | invalid, post=provider)
    live = LiveSolPilots.from_environment(env, post=provider)
    assert live.background_default and live.background_enabled
    binding = CampaignBinding(UUID(campaign).hex, "1", "2", "3", "4", CAMPAIGN, "5")
    foreign = SimpleNamespace(
        setup=SimpleNamespace(store=native.store),
        managed=True,
        pilot_comms=None,
        pilot_background=None,
    )
    live.attach(foreign, replace(binding, id=uuid4().hex), 900)
    assert live(foreign) == () and foreign.pilot_background is None

    def post(request, text, key=None):
        return request(SETUP + "room-post", {"target": "relay", "text": text}, key=key)

    def settings(request, action, revision=1, room="relay"):
        return request(
            SETUP + "pilot-background-settings",
            {"target": room, "action": action, "revision": revision},
        )

    reverse = Event()
    reverse.set()
    with activity_server(monkeypatch, native, live, binding, reverse=reverse) as (
        request,
        settle,
        orders,
        runtime,
    ):
        post(request, "Ordinary dialogue before opt-in.")
        native.idle()
        settle()
        assert not calls
        background = runtime.pilot_background.observer
        reviewer = replace(ADMIN, activity_review=True)
        background.configure_activity(reviewer, "start-background", 0, True)
        background.configure_scene(
            reviewer, "prepare-background", native.scene, 0, ObservationPolicy(mode="shadow")
        )
        for viewer in (ADMIN, PLAYER):
            background.set_consent(
                viewer, f"background-consent-{viewer.user_id}", native.scene, 1, consent=True
            )
        post(request, "Consent is still missing.")
        native.idle()
        settle()
        assert not calls
        settings(request, "consent")
        settle()
        assert not calls, "Ordinary dialogue from before consent must never be replayed."
        intro = runtime.setup.records.file_introduction(
            OTHER, "synthetic-intro", "Deck", [OTHER.user_id], []
        )
        with pytest.raises(HTTPError) as error:
            settings(request, "consent", room=intro)
        with error.value as response:
            assert response.code == 409

        intended = min(actors)
        other = max(actors)
        first = f"{labels[other]}, stay here. {labels[intended]}, can you take watch? I can wait."
        assert post(request, first, "same-ordinary-post") == post(
            request, first, "same-ordinary-post"
        )
        native.idle(119)
        settle()
        assert not calls and (other, intended) in orders
        native.idle(1)
        await_effect(lambda: len(finished(native, "SAY")) == 1)
        settle()
        first_claim = finished(native, "SAY")[0]
        assert first_claim["actor"]["entity"] == intended
        entries = request(TRANSCRIPT)["entries"]
        assert sum(e["body"] == first for e in entries) == 1
        assert sum(e["body"] == "I can cover the watch." for e in entries) == 1
        assert [packet["heard"] for packet in calls] == [first]

        post(request, f"{labels[str(PLAYER.user_id)]}, this is your decision.")
        native.idle()
        settle()
        assert len(calls) == 1

        claims_before = sum(record["state"] == "claimed" for record in wake_receipts(native))
        post(request, "@Unregistered, are you there?")
        native.idle()
        settle()
        assert len(calls) == 1
        assert (
            sum(record["state"] == "claimed" for record in wake_receipts(native)) == claims_before
        )

        own_lines = []
        for index, (cue, action, line) in enumerate(OPEN_TURNS):
            expected = other if index % 2 == 0 else intended
            count_before = len(calls)
            previous_entries = request(TRANSCRIPT)["entries"]
            key = f"open-background-cue-{index}"
            ordinary = post(request, cue, key)
            assert post(request, cue, key) == ordinary
            source = f"activity-dialogue:{ordinary['entry']}"
            native.idle()
            await_effect(
                lambda source=source, action=action: any(
                    outcome["turn"]["source_id"] == source for outcome in finished(native, action)
                )
            )
            settle()
            records = [
                item for item in wake_receipts(native) if item["turn"]["source_id"] == source
            ]
            assert [(item["state"], item["actor"]["entity"]) for item in records] == [
                ("claimed", expected),
                ("done", expected),
            ]
            assert len(calls) == count_before + 1 and calls[-1]["heard"] == cue
            assert {"WAIT", "SAY", "SENSORS", "KEEP", "ENGAGE", "FLIRT"} <= set(
                calls[-1]["choices"]
            )
            native.idle()
            settle()
            assert len(calls) == count_before + 1, "WAIT or AI output must not wake another actor."
            entries = request(TRANSCRIPT)["entries"]
            assert len(entries) == len(previous_entries) + (2 if line else 1)
            assert sum(entry["body"] == cue for entry in entries) == 1
            if line:
                own_lines.append(line)
                assert sum(entry["body"] == line for entry in entries) == 1

        # Actual stored deliveries may displace old rows in a full response.
        # Internal observation copies of the human posts cannot displace them.
        full_window = {
            "entries": [{"id": i, "created": 0, "body": f"History {i}"} for i in range(75)]
        }
        projected = runtime.pilot_background.transcript(OTHER, "relay", full_window)["entries"]
        assert len(projected) == 75
        assert sum(entry["id"] in range(75) for entry in projected) == 74 - len(own_lines)
        for line in own_lines:
            assert sum(entry["body"] == line for entry in projected) == 1

        before_stale = len(finished(native, "SAY"))
        post(request, "Old draft.")
        native.idle()
        assert delayed.wait(8)
        try:
            post(request, "The new human post has the floor.")
        finally:
            release.set()
        settle()
        assert len(finished(native, "SAY")) == before_stale
        native.idle()
        await_effect(lambda: len(finished(native, "SAY")) == before_stale + 1)

        post(request, "Report the weather.", "ambiguous-background")
        native.idle()
        await_effect(lambda: any(packet["heard"] == "Report the weather." for packet in calls))
        settle()
        expected_says = before_stale + 1
        assert len(finished(native, "SAY")) == expected_says
        post(request, "A pending cue before disconnect.")

    cold = native.reopened()
    try:
        with activity_server(monkeypatch, cold, live, binding) as (request, settle, _, runtime):
            cold.idle()
            settle()
            assert not any(
                packet["heard"] == "A pending cue before disconnect." for packet in calls
            )
            post(request, "Report the weather.", "ambiguous-background")
            cold.idle()
            settle()
            assert sum(packet["heard"] == "Report the weather." for packet in calls) == 1
            assert len(finished(cold, "SAY")) == expected_says
            entries = request(TRANSCRIPT)["entries"]
            for line in own_lines:
                assert sum(entry["body"] == line for entry in entries) == 1
            assert all(e["body"] != "Stale output must not be visible." for e in entries)
            assert sum(e["body"] == "I can cover the watch." for e in entries) == 2

            post(request, "This should stop before dispatch.")
            safety = SceneSafety(cold.store)
            safety.change(OTHER, "background-stop", 900, cold.scene, pause=True)
            cold.idle()
            settle()
            safety.change(OTHER, "background-resume", 900, cold.scene, pause=False)
            cold.idle()
            settle()
            assert all(packet["heard"] != "This should stop before dispatch." for packet in calls)

            post(request, "Stop during the Pilot draft.")
            cold.idle()
            assert stopped_draft.wait(8)
            try:
                safety.change(OTHER, "background-stop-in-flight", 900, cold.scene, pause=True)
            finally:
                release_stopped_draft.set()
            settle()
            safety.change(OTHER, "background-resume-after-flight", 900, cold.scene, pause=False)
            settle()
            assert len(finished(cold, "SAY")) == expected_says
            assert all(
                entry["body"] != "Stopped output must not be visible."
                for entry in request(TRANSCRIPT)["entries"]
            )

            post(request, "This opportunity has gone stale.")
            cold.idle(601)
            settle()
            assert all(packet["heard"] != "This opportunity has gone stale." for packet in calls)

            post(request, "This should not be sent after withdrawal.")
            settings(request, "withdraw")
            cold.idle()
            settle()
            assert all(
                packet["heard"] != "This should not be sent after withdrawal." for packet in calls
            )
            settings(request, "consent")
            post(request, "Check the ridge.", "background-native-play")
            cold.idle()
            await_effect(lambda: len(finished(cold, "SENSORS")) == 1)
            await_effect(lambda: cold.dice.calls == 1)
            settle()
            assert post(request, "Check the ridge.", "background-native-play")["entry"]
            cold.idle()
            settle()
            assert cold.dice.calls == 1
            assert len(finished(cold, "SENSORS")) == 1
            assert all(record["background"] for record in stored(cold))
    finally:
        cold.store.engine.dispose()


def test_archived_pilot_reply_remains_scoped(ledger, monkeypatch):
    from campaign_replies import CampaignReplies
    from test_activity_live_sol import settings

    native = enrolled(ledger, observe=False)
    campaign = native.store.campaign_id
    live = settings(campaign, native.actor.entity, lambda *_: reply())
    binding = CampaignBinding(UUID(campaign).hex, "1", "2", "3", "4", CAMPAIGN, "5")
    with activity_server(monkeypatch, native, live, binding) as (_, settle, _, runtime):
        runtime.scene_replies = policy = CampaignReplies(runtime, lambda: True)
        policy.configure(
            ADMIN, "archive-replies", {"enabled": True, "revision": policy.view(ADMIN)["revision"]}
        )
        mode = runtime.pilot_background
        mode.relay_channel = 901
        records = runtime.setup.records
        room = records.create_room(OTHER, "archive-test", {"name": "Watch"})["room"]
        with closing(sqlite3.connect(records.path)) as db, db:
            db.execute("INSERT INTO room_channels VALUES (?, 900)", (room,))
            db.execute("INSERT INTO participants VALUES (?, ?)", (room, PLAYER.user_id))
        with native.store.engine.connect() as c:
            sheet = load_state(c, campaign).sheets[str(OTHER.user_id)]
        line = "TALLY, take the first watch?"
        records.post_dialogue(
            OTHER,
            "archive-post",
            sheet.callsign,
            room,
            line,
            character=sheet.character_id,
            after_post=lambda entry: mode.capture(OTHER, room, line, entry),
        )
        native.idle()
        await_effect(lambda: finished(native, "SAY"))
        settle()

        def read(who):
            return mode.transcript(who, room, records.transcript(who, room))

        assert len(read(OTHER)["entries"]) == 2
        native.game.close_scene(ADMIN, "archive-native", 900)
        records.archive(OTHER, room, lambda *_: ({}, {}))
        assert [e["body"] for e in read(OTHER)["entries"]].count("I will keep watch.") == 1
        assert [e["body"] for e in read(PLAYER)["entries"]] == [line]
        assert len(records.transcript(OTHER, room)["entries"]) == 1
        assert "pilot_background_settings" not in read(OTHER)


def test_background_full_post_and_native_confrontation(ledger, monkeypatch):
    native = enrolled(ledger, observe=False)
    monkeypatch.setenv(
        "GIRLFRAME_RULES_REGISTRY", str(mission_lab.ENGINE / "rules" / "registry.json")
    )
    configure_m3_fixture(native.store)
    approval = native.store.policy.m3_approval
    native.store.policy = native.store.policy.model_copy(
        update={
            "m3_approval": approval.model_copy(
                update={"subsystems": approval.subsystems | {"plays"}}
            ),
            "owner_m3_rulings": native.store.policy.owner_m3_rulings.model_copy(
                update={"beneath_private_choices": "affected_owner"}
            ),
        }
    )
    native.dice.faces = (6, 6)
    calls = []
    confrontation = "Earn your rank against me at the inspection."
    long_post = "The hangar lights flicker. " + "x" * 980 + " This decision belongs to the human."

    def provider(request, timeout):
        envelope = json.loads(request.data)
        packet = json.loads(envelope["input"][1]["content"])["packet"]
        calls.append(packet)
        if packet["stage"] == "cue":
            assert packet["heard"] == confrontation
            assert "BENEATH" in packet["choices"]
            deferred = {"DEFEAT", "FOLLOW_THROUGH", "REJECT_TAG", "OFF_DUTY", "VOID_OBSERVE"}
            assert deferred.isdisjoint(packet["choices"])
            return reply(
                decision={
                    "choice": "BENEATH",
                    "text": "I confront you over our disputed rank.",
                    "heat": 0,
                }
            )
        assert packet["play"] == "put_someone_beneath_you"
        return reply(
            decision={
                "choice": "ANSWER",
                "values": {
                    "options": ["tag"],
                    "beneath_extra": ["pin"],
                    "text": "I confront the challenger and demand an answer.",
                    "fields.tag": "Rank contested",
                },
            }
        )

    live = LiveSolPilots.from_environment(
        {
            ENV + "CAMPAIGN": native.store.campaign_id,
            ENV + "PILOTS": native.actor.entity,
            ENV + "PROJECT": "proj_synthetic_native_confrontation",
            ENV + "API_KEY": "synthetic-confrontation",
            ENV + "BACKGROUND": "1",
        },
        post=provider,
    )
    binding = CampaignBinding(UUID(native.store.campaign_id).hex, "1", "2", "3", "4", CAMPAIGN, "5")
    with activity_server(monkeypatch, native, live, binding) as (request, settle, _, runtime):
        background = runtime.pilot_background.observer
        assert request(TRANSCRIPT)["pilot_background_settings"]["running"] is False
        reviewer = replace(ADMIN, activity_review=True)
        background.configure_activity(reviewer, "enable-confrontation", 0, True)
        background.configure_scene(
            reviewer, "prepare-confrontation", native.scene, 0, ObservationPolicy(mode="shadow")
        )
        for viewer in (ADMIN, PLAYER, OTHER):
            background.set_consent(
                viewer, f"confrontation-consent-{viewer.user_id}", native.scene, 1, consent=True
            )
        request(SETUP + "room-post", {"target": "relay", "text": long_post})
        native.idle()
        settle()
        assert not calls and not wake_receipts(native)
        assert long_post in [entry["body"] for entry in request(TRANSCRIPT)["entries"]]

        body = {"target": "relay", "text": confrontation}
        first = request(SETUP + "room-post", body, key="confrontation-source")
        native.idle()
        await_effect(lambda: len(finished(native, "BENEATH")) == 1)
        await_effect(lambda: any(row["kind"] == "tag_window" for row in native.game.choices(OTHER)))
        for viewer in (ADMIN, PLAYER, OTHER):
            for pending in native.game.choices(viewer):
                if pending["kind"] == "tag_window":
                    native.game.respond(
                        viewer,
                        str(uuid4()),
                        pending["id"],
                        pending["revision"],
                        ChoiceAnswer(options=("pass",)),
                    )
        await_effect(
            lambda: any(row["kind"] == "beneath_pin_response" for row in native.game.choices(OTHER))
        )
        assert not any(row["kind"] == "beneath_pin_response" for row in native.game.choices(PLAYER))
        assert request(SETUP + "room-post", body, key="confrontation-source") == first
        settle()
        assert len(calls) == 2
        assert native.dice.calls == 1


def test_mockingbird_background_uses_actual_speaker_and_hands_off_to_activity(ledger, monkeypatch):
    native = enrolled(ledger, observe=False)
    monkeypatch.setenv(
        "GIRLFRAME_RULES_REGISTRY", str(mission_lab.ENGINE / "rules" / "registry.json")
    )
    configure_m3_fixture(native.store)
    approval = native.store.policy.m3_approval
    native.store.policy = native.store.policy.model_copy(
        update={
            "m3_approval": approval.model_copy(
                update={
                    "reviewer": "isolated conversation fixture",
                    "subsystems": approval.subsystems | {"plays"},
                    "activity_specialist_rules": frozenset({PERSON_RULE}),
                }
            ),
        }
    )
    native.dice.faces = (6, 6)
    conversation = "Can we talk about our watch?"
    calls = []

    def provider(request, timeout):
        envelope = json.loads(request.data)
        packet = json.loads(envelope["input"][1]["content"])["packet"]
        calls.append(packet)
        if packet["stage"] == "cue":
            assert packet["heard"] == conversation
            assert "CONVERSE" in packet["choices"]
            return reply(decision={"choice": "CONVERSE", "text": "I try to talk about our watch."})
        assert packet["play"] == PERSON
        if any(field["narrative"] for field in packet["fields"]):
            return reply(decision={"choice": "ANSWER", "values": {"text": "Watchful gaze"}})
        return reply(
            decision={
                "choice": "ANSWER",
                "values": {"options": ["words", "sentences", "eye_contact", "deception"]},
            }
        )

    live = LiveSolPilots.from_environment(
        {
            ENV + "CAMPAIGN": native.store.campaign_id,
            ENV + "PILOTS": native.actor.entity,
            ENV + "PROJECT": "proj_synthetic_conversation",
            ENV + "API_KEY": "synthetic-conversation",
            ENV + "BACKGROUND": "1",
        },
        post=provider,
    )
    binding = CampaignBinding(UUID(native.store.campaign_id).hex, "1", "2", "3", "4", CAMPAIGN, "5")
    with activity_server(monkeypatch, native, live, binding) as (request, settle, _, runtime):
        observer = runtime.pilot_background.observer
        reviewer = replace(ADMIN, activity_review=True)
        observer.configure_activity(reviewer, "enable-person-background", 0, True)
        observer.configure_scene(
            reviewer, "prepare-person", native.scene, 0, ObservationPolicy(mode="shadow")
        )
        for viewer in (ADMIN, PLAYER, OTHER):
            observer.set_consent(
                viewer, f"person-consent-{viewer.user_id}", native.scene, 1, consent=True
            )

        body = {"target": "relay", "text": conversation}
        first = request(SETUP + "room-post", body, key="person-source")
        native.idle()
        await_effect(lambda: len(finished(native, "CONVERSE")) == 1)
        await_effect(lambda: any(row["kind"] == "tag_window" for row in native.game.choices(OTHER)))
        for viewer in (ADMIN, PLAYER, OTHER):
            for pending in native.game.choices(viewer):
                if pending["kind"] == "tag_window":
                    native.game.respond(
                        viewer,
                        str(uuid4()),
                        pending["id"],
                        pending["revision"],
                        ChoiceAnswer(options=("pass",)),
                    )
        await_effect(
            lambda: any(
                row["kind"] == "mockingbird_person_tag" for row in native.game.choices(OTHER)
            )
        )
        choices = runtime.setup.view(OTHER, scene_id="relay")["active_scene"]["options"][PERSON]
        (tag,) = [card for card in choices["choices"] if card["kind"] == "mockingbird_person_tag"]
        assert not choices["can_start"] and tag["role"] == "pilot"
        assert not native.game.choices(PLAYER)
        payload = {
            "room": "relay",
            "id": tag["id"],
            "revision": tag["revision"],
            "role": "pilot",
            "answer": {"text": "Reserved during watch reports"},
        }
        result = request(SETUP + "scene-choice", payload, key="person-counterpart-tag")
        assert request(SETUP + "scene-choice", payload, key="person-counterpart-tag") == result
        assert request(SETUP + "room-post", body, key="person-source") == first
        settle()
        assert len(calls) == 2
        assert native.dice.calls == 1
        reopened = native.reopened()
        with reopened.store.engine.connect() as c:
            saved = load_state(c, reopened.store.campaign_id)
        (source,) = saved.mockingbird.triggers
        (record,) = saved.mockingbird.conversations
        assert record.actor == native.actor == source.actor
        assert [party.actor for party in source.parties] == [current_ref(saved, OTHER.user_id)]
        (new_tag,) = [
            entry for entry in saved.sheets[native.actor.entity].tags if entry.id == record.tag
        ]
        assert new_tag.giver == OTHER.user_id

        await_effect(
            lambda: not runtime.setup.view(OTHER, scene_id="relay")["active_scene"]["locked"]
        )
        start = runtime.setup.view(OTHER, scene_id="relay")["active_scene"]["options"][PERSON]
        assert native.actor.token in {entry["id"] for entry in start["counterparts"]}
        data = {
            "room": "relay",
            "play": PERSON,
            "confirmed": True,
            "character_revision": start["character_revision"],
            "context": "I reply about our watch.",
        }
        with pytest.raises(HTTPError) as invalid:
            request(SETUP + "scene-start", data | {"target": ["pilot:invented"]})
        invalid.value.close()
        source = request(
            SETUP + "scene-start",
            data | {"target": [native.actor.token]},
            key="person-original-human-source",
        )
        assert source["state"] == "ready"
        action = request(
            SETUP + "scene-start",
            data | {"target": source["id"], "heat": 0},
            key="person-original-human-roll",
        )["action_id"]
        ai = runtime.setup.activity_scene_actor(int(native.actor.entity))
        await_effect(lambda: any(row["kind"] == "tag_window" for row in native.game.choices(OTHER)))
        for viewer in (ADMIN, PLAYER, OTHER, ai):
            for pending in native.game.choices(viewer):
                if pending["kind"] == "tag_window":
                    native.game.respond(
                        viewer,
                        str(uuid4()),
                        pending["id"],
                        pending["revision"],
                        ChoiceAnswer(options=("pass",)),
                    )
        await_effect(
            lambda: any(
                row["kind"] == "mockingbird_person_capabilities"
                for row in native.game.choices(OTHER)
            )
        )
        opts = runtime.setup.view(OTHER, scene_id="relay")["active_scene"]["options"][PERSON]
        (card,) = opts["choices"]
        request(
            SETUP + "scene-choice",
            {
                "room": "relay",
                "id": card["id"],
                "revision": card["revision"],
                "role": "pilot",
                "answer": {"options": ["words", "sentences", "deception", "eye_contact"]},
            },
        )
        await_effect(lambda: native.game.inspect(OTHER, action)["state"] == "complete")
        with reopened.store.engine.connect() as c:
            saved = load_state(c, reopened.store.campaign_id)
        assert saved.sheets[str(OTHER.user_id)].tags[-1].giver_actor == native.actor
        settle()
        assert len(calls) == 3
        assert native.dice.calls == 2
