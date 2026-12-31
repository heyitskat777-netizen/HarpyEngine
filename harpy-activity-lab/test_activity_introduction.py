"""Run the managed opening through real Activity endpoints with a synthetic Handler model."""

import json
import sqlite3
from contextlib import closing
from http import HTTPStatus
from uuid import UUID, uuid4

import pytest
from p2_scene import FACILITATOR_HANDLER_READ
from test_campaign_role_access import CONFIG, keep_legacy_setup, request, role_activity
from test_facilitator_handler_sheet import ROOT, SETUP, ZERO, prepare_handler_campaign
from test_handler_pilot_view import login


def file_handler(host, owner, query, *, preset_name="Mara", starting_depths=(2, 1)):
    model = request(host, ROOT + FACILITATOR_HANDLER_READ + query, owner)
    sheet = model["sheet"]
    preset = next(row for row in model["presets"] if row["name"] == preset_name)
    starting = [
        {
            "pilot": pilot["ref"],
            "rank": rank,
            "depth": depth,
            "history": "Opened the relay together.",
        }
        for pilot, rank, depth in zip(sheet["pilots"], ("ace", "dog"), starting_depths, strict=True)
    ]
    request(
        host,
        ROOT + "facilitator-persona-save" + query,
        owner,
        {
            "revision": sheet["revision"],
            "generation": sheet["generation"],
            "appointment": sheet["appointment"],
            "draft": preset | {"starting": starting},
        },
    )
    sheet = request(host, ROOT + FACILITATOR_HANDLER_READ + query, owner)["sheet"]
    request(
        host,
        ROOT + "facilitator-persona-activate" + query,
        owner,
        {
            "revision": sheet["revision"],
            "game_revision": sheet["game_revision"],
            "confirmed": True,
        },
    )


def attach_sheets(host, people, query):
    for uid in people:
        state = request(host, ZERO + query, uid)
        request(host, ZERO + "-attach" + query, uid, {"revision": state["revision"]})


def test_setup_progress_follows_sheet_attachments_and_the_manual_introduction(
    tmp_path, monkeypatch
):
    with role_activity(tmp_path, bot_handler=True, session_zero_setup=True) as host:
        facilitator, pilot, outside = (
            login(host, name) for name in ("handler", "invited", "other")
        )
        query = "?campaign=" + request(host, "/api/campaigns", facilitator)["campaigns"][0]["id"]
        route = ZERO + query
        progress = request(host, route, facilitator)["setup_progress"]
        assert not progress["group_filed"] and progress["plan"] == "unfiled"
        prepare_handler_campaign(host, facilitator, pilot, query)
        keep_legacy_setup(tmp_path, monkeypatch, query.removeprefix("?campaign="))
        file_handler(host, facilitator, query)
        state = request(host, route, facilitator)
        progress = state["setup_progress"]
        assert (
            progress["group_filed"] and progress["handler_ready"] and progress["plan"] == "approved"
        )
        assert progress["pilot_sheets"] == {"required": 2, "attached": 0}
        assert progress["ai_sheets"] == {"registered": 0, "active": 0}
        assert progress["can_attach_sheet"] and not state["can_open_introduction"]
        ordinary = request(host, route, outside)
        assert "sheets" not in ordinary
        assert ordinary["setup_progress"] == progress | {"can_attach_sheet": False}
        attach_sheets(host, (pilot,), query)
        state = request(host, route, facilitator)
        assert state["setup_progress"]["pilot_sheets"]["attached"] == 1
        assert not state["can_open_introduction"]
        attach_sheets(host, (facilitator,), query)
        state = request(host, route, facilitator)
        assert state["setup_progress"]["pilot_sheets"]["attached"] == 2
        assert state["can_open_introduction"] and not state.get("intro_ai_available")
        assert not request(host, route, pilot)["can_open_introduction"]
        filed = request(
            host,
            ZERO + "-open" + query,
            facilitator,
            {"revision": state["revision"], "introduction": "Report for inspection.", "days": 2},
        )
        outside_view = request(host, route, outside)
        assert outside_view["setup_progress"]["introduction"] == "open"
        assert not outside_view.get("introduction_room")
        room = filed["room"]
        impersonation = "/api/activity/impersonate"
        picker = impersonation + query + "&room=" + room
        (handler,) = request(host, picker, facilitator)["characters"]
        assert handler["name"] == "Mara" and handler["kind"] == "AI Handler"
        post = {"room": room, "character": handler["id"], "text": "Power down and report in."}
        request(host, picker, pilot, status=HTTPStatus.FORBIDDEN)
        request(host, impersonation + query, pilot, post, HTTPStatus.CONFLICT)
        roster_path = "/api/activity/facilitators" + query
        roster = request(host, roster_path, facilitator)
        request(
            host,
            roster_path,
            facilitator,
            {"revision": roster["revision"], "members": [CONFIG.other_user_id]},
        )
        assert request(host, SETUP + query, outside)["can_impersonate"]
        assert (
            "approved group" in request(host, picker, outside, status=HTTPStatus.FORBIDDEN)["error"]
        )
        request(host, impersonation + query, outside, post, HTTPStatus.CONFLICT)
        # Approved group access alone is insufficient when the scene roster changes.
        campaign = UUID(query.removeprefix("?campaign=")).hex
        path = (
            tmp_path
            / "role-runtime"
            / "playtest-campaigns"
            / f"activity-{campaign}"
            / "activity-records.sqlite3"
        )
        with closing(sqlite3.connect(path)) as db, db:
            db.execute(
                "DELETE FROM participants WHERE room = ? AND actor = ?",
                (room, CONFIG.handler_user_id),
            )
        assert (
            "Enter this room"
            in request(host, picker, facilitator, status=HTTPStatus.FORBIDDEN)["error"]
        )
        request(host, impersonation + query, facilitator, post, HTTPStatus.CONFLICT)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("INSERT INTO participants VALUES (?, ?)", (room, CONFIG.handler_user_id))
        at = str(uuid4())
        filed_speech = request(host, impersonation + query, facilitator, post, key=at)
        assert request(host, impersonation + query, facilitator, post, key=at) == filed_speech
        _, speech = request(host, f"/api/rooms/{room}/transcript" + query, pilot)["entries"]
        assert speech["id"] == filed_speech["entry"] and speech["portrayed_by"] == "BOT ZERO"
        assert speech["callsign"] == "Mara" and speech["body"] == post["text"]
        request(
            host,
            impersonation + "/plays" + query + "&room=" + room + "&character=" + handler["id"],
            facilitator,
            status=HTTPStatus.FORBIDDEN,
        )
        controller = ZERO + "-handler-control" + query
        current = request(host, route, facilitator)["handler_controller"]
        request(
            host,
            controller,
            facilitator,
            {"revision": current["revision"], "controller": CONFIG.handler_user_id},
        )
        human = request(host, picker, facilitator)
        assert human["characters"] == [] and "player Handler" in human["handler_unavailable"]
        request(host, impersonation + query, facilitator, post, HTTPStatus.CONFLICT)
        state = request(host, route, facilitator)
        assert state["intro_advance_blocker"] and state["setup_progress"]["introduction"] == "open"
        request(host, SETUP + "/room-end" + query, facilitator, {"room": filed["room"]})
        for _ in range(2):
            anchor = request(host, route, facilitator)["opening_anchor"]
            request(host, ZERO + "-advance" + query, facilitator, {"anchor": anchor})
        assert request(host, route, outside)["setup_progress"]["introduction"] == "complete"


def test_handler_draft_and_day_approval_with_private_scene_and_no_immediate_dm(
    tmp_path, monkeypatch
):
    options = dict(bot_handler=True, session_zero_setup=True, introduction_ai=True, inbox=True)
    calls = tmp_path / "role-runtime" / "introduction-calls.jsonl"
    with role_activity(tmp_path, **options) as host:
        facilitator, pilot = (login(host, code) for code in ("handler", "invited"))
        query = "?campaign=" + request(host, "/api/campaigns", facilitator)["campaigns"][0]["id"]
        prepare_handler_campaign(host, facilitator, pilot, query)
        keep_legacy_setup(tmp_path, monkeypatch, query.removeprefix("?campaign="))
        file_handler(host, facilitator, query)
        attach_sheets(host, (facilitator, pilot), query)
        state = request(host, ZERO + query, pilot)
        request(
            host,
            ZERO + "-notes" + query,
            pilot,
            {
                "revision": state["revision"],
                "notes": {"goal": "Find the last courier.", "hook": "", "spotlight": ""},
            },
        )
        state = request(host, ZERO + query, facilitator)
        scenario = {"scenario": "disaster_management", "high": ["budget"]}
        request(
            host,
            ZERO + "-plan" + query,
            facilitator,
            {
                **{
                    key: state[key]
                    for key in ("revision", "difficulty", "goals", "seats", "facilitator")
                },
                "starting_scenario": scenario,
            },
        )
        state = request(host, ZERO + query, facilitator)
        request(
            host,
            ZERO + "-plan-vote" + query,
            facilitator,
            {
                "proposal": state["plan_proposal"],
                "approve": True,
            },
        )
        state = request(host, ZERO + query, facilitator)
        assert not state.get("intro_ai_available")
        draft_input = {"revision": state["revision"]}
        request(host, ZERO + "-intro-draft" + query, facilitator, draft_input, HTTPStatus.CONFLICT)
        assert not calls.exists()
        settings = request(host, "/api/activity/ai-setup" + query, facilitator)
        request(
            host,
            "/api/activity/ai-settings" + query,
            facilitator,
            {"revision": settings["policy"]["revision"], "enabled": True},
        )
        assert request(host, ZERO + query, facilitator)["intro_ai_available"]
        request(host, ZERO + "-intro-draft" + query, pilot, draft_input, HTTPStatus.CONFLICT)
        key = str(uuid4())
        draft = request(host, ZERO + "-intro-draft" + query, facilitator, draft_input, key=key)
        assert draft["status"] == "ready"
        assert (
            request(host, ZERO + "-intro-draft" + query, facilitator, draft_input, key=key) == draft
        )
        assert request(host, ZERO + query, pilot)["opening"] is None
        assert "intro_ai_suggestion" not in request(host, ZERO + query, pilot)
        (packet,) = [json.loads(line) for line in calls.read_text().splitlines()]
        assert packet["handler"]["name"] == "Mara"
        assert packet["handler"]["portrayal"]["voice"]
        assert packet["starting_scenario"]["selection"] == scenario
        assert any(
            (person["answers"] or {}).get("goal") == "Find the last courier."
            for person in packet["pilots"]
        )
        assert all("id" not in person for person in packet["pilots"])

    with role_activity(tmp_path, **options) as host:
        facilitator, pilot = (login(host, code) for code in ("handler", "invited"))
        state = request(host, ZERO + query, facilitator)
        assert state["intro_ai_suggestion"]["id"] == draft["id"]
        text = "Report to the briefing office. Bring the courier's record."
        form = {
            "revision": state["revision"],
            "draft": draft["id"],
            "introduction": text,
            "location": "Briefing office",
            "days": 2,
        }
        key = str(uuid4())
        receipts = "/api/dm-receipts" + query
        before = request(host, receipts, facilitator)["receipts"]
        filed = request(host, ZERO + "-open" + query, facilitator, form, key=key)
        assert request(host, ZERO + "-open" + query, facilitator, form, key=key) == filed
        identity = filed["room"]
        path = "/api/rooms/" + identity + "/transcript" + query
        for uid in (facilitator, pilot):
            directory = request(host, SETUP + query, uid)["directory"]
            row = next(room for room in directory["rooms"] if room["id"] == identity)
            assert row["joined"] and row["kind"] == "introduction"
            assert row["name"] == "Cadre introduction" and row["location_name"] == "Briefing office"
            (brief,) = request(host, path, uid)["entries"]
            assert brief["callsign"] == "Mara" and brief["body"] == text
        # The authored brief belongs to the daily digest, including on replay.
        assert "dm_receipt" not in filed
        assert request(host, receipts, facilitator)["receipts"] == before
        request(
            host, SETUP + "/enter-scene" + query, pilot, {"room": identity}, HTTPStatus.CONFLICT
        )
        request(
            host,
            SETUP + "/room-post" + query,
            pilot,
            {
                "target": identity,
                "text": "I place the courier's folder on the desk.",
            },
        )
        assert len(request(host, path, pilot)["entries"]) == 2
        state = request(host, ZERO + query, facilitator)
        advance = {"anchor": state["opening_anchor"]}
        request(host, ZERO + "-day-proposal" + query, facilitator, advance, HTTPStatus.CONFLICT)
        request(host, ZERO + "-advance" + query, facilitator, advance, HTTPStatus.CONFLICT)
        request(host, SETUP + "/room-end" + query, facilitator, {"room": identity})
        assert request(host, path, pilot)["archived_at"] is not None
        proposal = request(host, ZERO + "-day-proposal" + query, facilitator, advance)
        assert proposal["status"] == "ready"
        assert len(calls.read_text().splitlines()) == 2
        assert request(host, ZERO + query, facilitator)["opening_day"] == 1
        review = advance | {"proposal": proposal["id"]}
        request(host, ZERO + "-advance" + query, pilot, review, HTTPStatus.CONFLICT)
        key = str(uuid4())
        moved = request(host, ZERO + "-advance" + query, facilitator, review, key=key)
        assert request(host, ZERO + "-advance" + query, facilitator, review, key=key) == moved
        next_day = request(host, ZERO + query, facilitator)
        assert next_day["opening_day"] == 2 and not next_day.get("intro_ai_suggestion")
        request(
            host, ZERO + "-advance" + query, facilitator, {"anchor": next_day["opening_anchor"]}
        )
        assert request(host, ZERO + query, facilitator)["first_briefing"]["ready"]


def test_existing_introduction_can_be_filed_with_earlier_posts(tmp_path, monkeypatch):
    import mission_lab
    from activity_maintenance import Gate
    from campaign_registry import CampaignRegistry

    from girlframe.services.read_only_bot import GuildViewer
    from girlframe.services.session_zero import SessionZeroService

    with role_activity(
        tmp_path, bot_handler=True, session_zero_setup=True, maintenance_posts=True
    ) as host:
        facilitator, pilot = (login(host, code) for code in ("handler", "invited"))
        campaign = request(host, "/api/campaigns", facilitator)["campaigns"][0]["id"]
        query = "?campaign=" + campaign
        prepare_handler_campaign(host, facilitator, pilot, query)
        keep_legacy_setup(tmp_path, monkeypatch, query.removeprefix("?campaign="))
        attach_sheets(host, (facilitator, pilot), query)
        runtime = tmp_path / "role-runtime"
        catalog = CampaignRegistry(
            runtime
            / "playtest-campaigns"
            / "discord-offline-single-role"
            / "managed-fixture.sqlite3"
        )
        binding = next(
            row for row in catalog.bindings(CONFIG.client_id, CONFIG.guild_id) if row.id == campaign
        )
        monkeypatch.setattr(mission_lab, "RUNTIME", runtime)
        service = mission_lab.open_managed_campaign(binding, initialize=False)
        try:
            native = SessionZeroService(
                service.store,
                group_owner=int(binding.application_id),
                setup_organizer=int(CONFIG.handler_user_id),
            )
            owner = GuildViewer(int(CONFIG.handler_user_id), int(binding.guild_id), True, False)
            state = request(host, ZERO + query, facilitator)
            native.complete(
                owner,
                "legacy-intro",
                state["revision"],
                mission_lab.SCENE,
                "Keep this opening brief.",
                reuse_empty=True,
            )
        finally:
            service.store.engine.dispose()
        state = request(host, ZERO + query, pilot)
        result = request(
            host,
            ZERO + "-post" + query,
            pilot,
            {
                "anchor": state["opening_anchor"],
                "text": "Keep this earlier transmission.",
            },
            key="synthetic-opening-post",
        )
        assert (
            request(
                host,
                ZERO + "-post" + query,
                pilot,
                {
                    "anchor": state["opening_anchor"],
                    "text": "Keep this earlier transmission.",
                },
                key="synthetic-opening-post",
            )
            == result
        )
        with Gate(runtime / "maintenance.sqlite3").transaction() as db:
            assert db.execute("SELECT count(*) FROM player_post_accepted").fetchone()[0] == 1
            assert db.execute("SELECT count(*) FROM player_post_pending").fetchone()[0] == 0
        request(host, ZERO + "-intro-file" + query, pilot, {}, HTTPStatus.CONFLICT)
        filed = request(host, ZERO + "-intro-file" + query, facilitator, {})
        assert request(host, ZERO + "-intro-file" + query, facilitator, {}) == filed
        path = "/api/rooms/" + filed["room"] + "/transcript" + query
        entries = request(host, path, pilot)["entries"]
        assert [entry["body"] for entry in entries] == [
            "Keep this opening brief.",
            "Keep this earlier transmission.",
        ]
        request(
            host,
            ZERO + "-post" + query,
            pilot,
            {
                "anchor": state["opening_anchor"],
                "text": "This belongs in Scenes.",
            },
            HTTPStatus.CONFLICT,
        )
        outsider = GuildViewer(int(CONFIG.other_user_id), int(binding.guild_id), True, False)
        from activity_records import ActivityRecords

        records = ActivityRecords(
            service.store.policy.sandbox / "activity-records.sqlite3", owner.user_id
        )
        assert not any(row["id"] == filed["room"] for row in records.directory(outsider, {}))
        assert not records.introduction_notice_pending(outsider, filed["room"])


def test_single_intro_closes_once_and_gates_native_first_offer(tmp_path):
    runtime = tmp_path / "role-runtime"
    model_calls = runtime / "bible-model-calls.jsonl"
    with role_activity(
        tmp_path, bot_handler=True, session_zero_setup=True, scene_ai="assigned"
    ) as host:
        owner, pilot, outside = (login(host, name) for name in ("handler", "invited", "other"))
        query = "?campaign=" + request(host, "/api/campaigns", owner)["campaigns"][0]["id"]
        prepare_handler_campaign(host, owner, pilot, query)
        file_handler(host, owner, query)
        attach_sheets(host, (owner, pilot), query)
        state = request(host, ZERO + query, owner)
        assert state["single_intro_scene"]
        form = {"revision": state["revision"], "introduction": "The caretaker needs help."}
        key = str(uuid4())
        opened = request(host, ZERO + "-open" + query, owner, form, key=key)
        assert request(host, ZERO + "-open" + query, owner, form, key=key)["room"] == opened["room"]
        state = request(host, ZERO + query, owner)
        assert not state["can_advance_introduction"]
        assert not state["first_briefing"]["ready"]
        start_day = state["opening_day"]
        close_form = {"room": opened["room"]}
        request(host, SETUP + "/room-end" + query, pilot, close_form, HTTPStatus.CONFLICT)
        request(
            host,
            ZERO + "-advance" + query,
            owner,
            {"anchor": state["opening_anchor"]},
            HTTPStatus.CONFLICT,
        )
        grant = {"scene": state["opening"]["scene"], "allow": True}
        for who in (owner, pilot):
            request(host, ZERO + "-bible-consent" + query, who, grant)
        request(
            host,
            SETUP + "/room-post" + query,
            pilot,
            {"target": opened["room"], "text": "I can take the service path."},
        )
        active = request(host, SETUP + query, pilot)
        assert active["active_scene"]["id"] == opened["room"]
        request(host, SETUP + "/enter-scene" + query, pilot, {"room": "relay"}, HTTPStatus.CONFLICT)
        request(host, SETUP + "/enter-scene" + query, outside, close_form, HTTPStatus.CONFLICT)
        assert not model_calls.exists()
        ai_path = "/api/activity/ai-setup" + query
        ai_settings = request(host, ai_path, owner)["policy"]
        assert ai_settings["enabled"]
        ai_write = "/api/activity/ai-settings" + query
        request(host, ai_write, owner, {"revision": ai_settings["revision"], "enabled": False})
        closed = request(host, SETUP + "/room-end" + query, owner, close_form)
        assert not model_calls.exists()
        paused = request(host, ai_path, owner)["policy"]
        assert not paused["enabled"]
        request(host, ai_write, owner, {"revision": paused["revision"], "enabled": True})
        from concurrent.futures import ThreadPoolExecutor

        from test_ordinary_handler_reply import wait_for

        hold = runtime / "hold-bible"
        hold.touch()
        safety = "/api/activity/safety" + query
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(request, host, ZERO + "-bible-retry" + query, owner, {})
            try:
                wait_for(model_calls.exists, bool)
                for pause in (True, False):
                    revision = request(host, safety, pilot)["revision"]
                    result = request(host, safety, pilot, {"revision": revision, "pause": pause})
                    assert result["your_pause"] == pause and not pending.done()
            finally:
                hold.unlink()
            retry = pending.result()
        assert retry["status"] == "unavailable"
        assert closed["archived_at"] and closed["campaign_bible"] == "unavailable"
        assert not request(host, ZERO + query, owner)["first_briefing"]["ready"]
        duplicate = request(host, SETUP + "/room-end" + query, owner, close_form)
        assert duplicate["archived_at"] == closed["archived_at"]
        assert len(model_calls.read_text().splitlines()) == 1
        failure = runtime / "bible-model-failure"
        failure.touch()
        assert request(host, ZERO + "-bible-retry" + query, owner, {})["status"] == "unavailable"
        failure.unlink()
        request(host, ZERO + "-bible-retry" + query, owner, {})
        state = request(host, ZERO + query, owner)
        assert state["opening_day"] == start_day
        assert state["introduction_room"]["id"] == opened["room"]
        assert state["campaign_bible"]["status"] == "draft"
        assert not state["first_briefing"]["ready"]
        assert "draft" not in request(host, ZERO + query, pilot)["campaign_bible"]
        assert "campaign_bible" not in request(host, ZERO + query, outside)
        review = {"draft": state["campaign_bible"]["receipt"]}
        request(host, ZERO + "-bible-approve" + query, pilot, review, HTTPStatus.CONFLICT)
        request(host, ZERO + "-bible-approve" + query, owner, review)
        request(host, ZERO + "-bible-approve" + query, owner, review)
        state = request(host, ZERO + query, owner)
        assert state["first_briefing"]["ready"]
        objective = state["first_briefing"]["proposed_objective"]
        assert objective == "Bring the relay battery to its caretaker."
        pilots = [str(CONFIG.invited_user_id)]
        booking = request(
            host,
            ZERO + "-briefing-review" + query,
            owner,
            {"anchor": state["opening_anchor"], "objective": objective, "pilots": pilots},
        )
        request(
            host,
            ZERO + "-briefing-offer" + query,
            owner,
            {"review": booking["id"], "enable_ai": False},
        )
        offered = request(host, ZERO + query, owner)
        assert offered["first_briefing"]["offered"]
        request(host, ZERO + "-bible-retry" + query, owner, {})
        assert len(model_calls.read_text().splitlines()) == 3
        (offer,) = request(host, "/api/mission-offers" + query, pilot)["offers"]
        assert offer["phase"] == "offered" and offer["response"] is None
        accepted = request(
            host,
            f"/api/mission-offers/{offer['id']}/response" + query,
            pilot,
            {"expected_revision": offer["revision"], "response": "accept"},
        )
        request(
            host,
            ZERO + "-handler-control" + query,
            owner,
            {
                "revision": offered["handler_controller"]["revision"],
                "controller": CONFIG.handler_user_id,
            },
        )
        dispatch = request(
            host,
            "/api/mission-desk" + query + "&perspective=handler",
            owner,
            {"action": "dispatch", "id": offer["id"], "revision": accepted["revision"]},
        )
        assert dispatch["phase"] == "active" and dispatch["scene"] != state["opening"]["scene"]


@pytest.mark.parametrize("legacy", [False, True])
def test_finished_intro_upgrades_in_place_and_awaits_host(tmp_path, monkeypatch, legacy):
    import activity_updater as updater

    options = dict(bot_handler=True, session_zero_setup=True)
    with role_activity(tmp_path, **options) as host:
        owner, pilot = (login(host, who) for who in ("handler", "invited"))
        campaign = request(host, "/api/campaigns", owner)["campaigns"][0]["id"]
        query = "?campaign=" + campaign
        prepare_handler_campaign(host, owner, pilot, query)
        if legacy:
            keep_legacy_setup(tmp_path, monkeypatch, campaign)
        file_handler(host, owner, query)
        attach_sheets(host, (owner, pilot), query)
        state = request(host, ZERO + query, owner)
        room = request(
            host,
            ZERO + "-open" + query,
            owner,
            {
                "revision": state["revision"],
                "introduction": "Final assembly.",
                **({"days": 2} if legacy else {}),
            },
        )["room"]
    runtime = tmp_path / "role-runtime" / "playtest-campaigns" / f"activity-{UUID(campaign).hex}"
    activity = runtime / "activity-records.sqlite3"
    # Recreate the previous release's saved shape in this disposable offline fixture.
    import mission_lab
    from campaign_registry import CampaignRegistry

    from girlframe.services import campaign_time_history as calendar

    root = tmp_path / "role-runtime"
    catalog = CampaignRegistry(
        root / "playtest-campaigns" / "discord-offline-single-role" / "managed-fixture.sqlite3"
    )
    binding = next(
        row for row in catalog.bindings(CONFIG.client_id, CONFIG.guild_id) if row.id == campaign
    )
    monkeypatch.setattr(mission_lab, "RUNTIME", root)
    store = mission_lab.open_managed_campaign(binding, initialize=False).store
    try:
        if not legacy:
            with store.transaction() as c:
                _, booking = next(calendar.history(c, store.campaign_id, calendar.SCHEDULED))
                booking["plan"]["narrative_only"] = True
                store._audit(
                    c, int(CONFIG.handler_user_id), "old-plan", calendar.SCHEDULED, booking
                )
    finally:
        store.engine.dispose()
    with closing(sqlite3.connect(activity)) as db, db:
        db.execute("DELETE FROM room_channels WHERE room=?", (room,))
        db.execute(
            "INSERT INTO dialogue(room,actor,callsign,body,request_key,created) "
            "VALUES (?,?,?,?,?,?)",
            (room, int(CONFIG.invited_user_id), "Pilot", "Finished.", "prior", 100),
        )
        old = db.execute("SELECT rowid,* FROM dialogue").fetchall()
    checkpoint = tmp_path / "pair"
    digest = updater.backup(
        runtime,
        checkpoint,
        previous="a" * 40,
        candidate="b" * 40,
        required=("missions.sqlite3", activity.name),
    )
    trial = tmp_path / "trial"
    trial.mkdir()
    updater.restore(trial, checkpoint, tmp_path / "unused", manifest_sha=digest)
    for name in ("missions.sqlite3", activity.name):
        assert updater.db_digest(trial / name) == updater.db_digest(checkpoint / "stores" / name)
        with (
            closing(sqlite3.connect(trial / name)) as restored,
            closing(sqlite3.connect(runtime / name)) as source,
        ):
            assert list(restored.iterdump()) == list(source.iterdump())
    for attempt in range(2):
        with role_activity(tmp_path, **options) as host:
            owner, pilot, outside = (login(host, who) for who in ("handler", "invited", "other"))
            projection = request(host, ZERO + query, owner)
            assert (
                projection["opening"]["single_intro_scene"]
                and not projection["can_advance_introduction"]
            )
            form = {"room": room}
            suggest = SETUP + "/room-suggest-close" + query
            request(host, suggest, outside, form, HTTPStatus.CONFLICT)
            assert request(host, suggest, pilot, form)["closure_requested"]
            row = next(
                r
                for r in request(host, SETUP + query, owner)["directory"]["rooms"]
                if r["id"] == room
            )
            assert row["kind"] == "lobby" and row["can_end"] and row["closure_requested"]
            assert not row["can_invite"] and not row["archived_at"]
            with closing(sqlite3.connect(activity)) as db:
                assert old == db.execute("SELECT rowid,* FROM dialogue").fetchall()
                assert db.execute("SELECT count(*) FROM closure_requests").fetchone() == (1,)
            if attempt:
                assert request(host, SETUP + "/room-end" + query, owner, form)["archived_at"]
                assert (
                    len(request(host, f"/api/rooms/{room}/transcript" + query, pilot)["entries"])
                    == 2
                )
    with closing(sqlite3.connect(runtime / "missions.sqlite3")) as db:
        assert db.execute(
            "SELECT count(*) FROM events WHERE kind='timeline.scene_scheduled'"
        ).fetchone() == (2 if legacy else 3,)
        assert db.execute(
            "SELECT count(*) FROM events WHERE kind='m2.scene_closed'"
        ).fetchone() == (1,)
