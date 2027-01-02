"""Private, source-bound catch-up checks using invented characters only."""

import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
import sqlalchemy as sa
from activity_records import ActivityRecords
from campaign_inbox import InboxNotices, delivery_state
from scene_notifications import SceneNotifications
from scene_questions import Listener, SceneQuestions, reply_matches, resolve_address

from girlframe.services.onboarding import WorkflowError


def test_play_ui_catch_up_and_action_hints():
    script = Path(__file__).with_name("verify-play-continuity.mjs")
    subprocess.run(
        ["node", "--experimental-vm-modules", str(script)],
        check=True,
        timeout=20,
    )


def test_only_the_addressed_person_can_answer():
    state = NS(
        handler_persona=None,
        sheets={"1": NS(callsign="Opal"), "2": NS(callsign="Lark")},
    )
    assert reply_matches("Opal, yes.", state, 1)
    assert not reply_matches("Lark, yes.", state, 1)
    assert not reply_matches("@Unknown, yes.", state, 1)
    assert not reply_matches("Handler, yes.", state, 1)
    assert not reply_matches("Opal and Lark, which route?", state, 1)
    assert not reply_matches("Opal and Lark which route?", state, 1)
    assert not reply_matches("@Opal @Lark which route?", state, 1)
    assert not reply_matches("@Opal, @Lark, which route?", state, 1)
    assert resolve_address("Lark, what next?", [("Lark", "a"), ("Lark", "b")]) == ""
    assert resolve_address("@Lark what next?", [("Lark", "b")]) == "b"
    assert resolve_address("Lark what next?", [("Lark", "b")]) == "b"
    assert resolve_address("I hear a bird.", [("Lark", "b")]) is None
    people = [("Lark", "b"), ("Handler", "handler")]
    assert resolve_address("Are you sure, Lark?", people) == "b"
    assert resolve_address("Handler, are you sure, Lark?", people) == ""


def test_crossed_reply_and_restart_keep_the_original_author_and_cast(tmp_path, monkeypatch):
    records = ActivityRecords(tmp_path / "scene.db", 1)
    state = NS(
        handler_persona=NS(source_event="handler-original"),
        sheets={
            "1": NS(callsign="Opal", character_id="opal"),
            "2": NS(callsign="Lark", character_id="lark"),
            "3": NS(callsign="Wren", character_id="wren"),
        },
    )
    monkeypatch.setattr("scene_questions.load_state", lambda c, campaign: state)
    author = NS(user_id=1, ai_pilot=False)
    other = NS(user_id=2, ai_pilot=False)
    store = NS(engine=sa.create_engine("sqlite://"), campaign_id="synthetic")
    paused = set()

    def check_pause(c, scene):
        if scene in paused:
            raise WorkflowError("Scene is paused.")

    game = NS(
        authorize=lambda *args, **kw: None, unpaused=lambda c: None, scene_unpaused=check_pause
    )
    monkeypatch.setattr("scene_questions.protected_audience", lambda *args: None)
    policy = NS(
        setup=NS(game=game, records=records, handler=NS(user_id=9)),
        store=store,
        managed_turns=NS(connection="current"),
        withdrawn=lambda c, source: {},
    )
    questions = SceneQuestions(policy)
    monkeypatch.setattr(questions, "_listeners", lambda *args: ({"bot": "Handler"}, None))
    with closing(sqlite3.connect(records.path)) as db, db:
        db.execute("""CREATE TABLE handler_scene_turns
                   (entry INTEGER PRIMARY KEY, room TEXT, status TEXT,
                    connection TEXT, reply INTEGER)""")
        db.execute("CREATE TABLE handler_scene_stops (room TEXT, stopped INTEGER)")
        for room, who in (("one", [1, 2]), ("two", [1, 2]), ("three", [1, 2, 3])):
            db.executemany("INSERT INTO participants VALUES (?,?)", [(room, uid) for uid in who])
            db.execute("INSERT INTO room_handlers (room) VALUES (?)", (room,))
    question = "Handler, can you see the buoy?"
    first = records.post_dialogue(author, "q", "Opal", "one", question, character="opal")["entry"]
    questions.remember(author, "one", first, Listener("handler", "bot", "Handler", "s1"), None)
    second = records.post_dialogue(
        other, "r", "Lark", "one", "Handler, is the dock clear?", character="lark"
    )["entry"]
    with closing(sqlite3.connect(records.path)) as db, db:
        db.executemany(
            "INSERT INTO handler_scene_turns VALUES (?,?,?,?,?)",
            [
                (first, "one", "pending", "old", None),
                (second, "one", "committed", "current", 3),
            ],
        )
    with store.engine.connect() as c:
        (open_item,) = questions.visible(c, author, "two")
        assert open_item["text"] == question and open_item["earlier_scene"]
        assert open_item["status"] == "interrupted"
        assert questions.visible(c, other, "two") == []
        assert questions.visible(c, author, "three") == []
        paused.add("s1")
        assert questions.visible(c, author, "two") == []
        paused.clear()
        state.sheets["2"].character_id = "replacement"
        assert questions.visible(c, author, "two") == []
        state.sheets["2"].character_id = "lark"
    with pytest.raises(WorkflowError):
        questions.check(author, "two", first, question)
    questions.check(author, "two", first, question + " There is a light.")
    with closing(sqlite3.connect(records.path)) as db, db:
        db.execute("UPDATE handler_scene_turns SET status='claimed' WHERE entry=?", (first,))
    with pytest.raises(WorkflowError):
        questions.check(author, "two", first, question + " Try again.")
    with closing(sqlite3.connect(records.path)) as db, db:
        row = records._append_dialogue(
            db, 9, f"scene-handler:{first}", "Handler", "one", "Opal, where is the lamp?"
        )
        db.execute(
            "UPDATE handler_scene_turns SET status='committed', reply=? WHERE entry=?",
            (row["entry"], first),
        )
    with store.engine.connect() as c:
        (question_to_me,) = questions.visible(c, author, "two")
        assert question_to_me["status"] == "incoming"
        assert question_to_me["text"] == "Handler, you asked “Opal, where is the lamp?”"
        assert questions.visible(c, other, "two") == []
    store.engine.dispose()


def test_unread_pages_do_not_advance_over_older_dialogue(tmp_path):
    records = ActivityRecords(tmp_path / "busy.db", 1)
    viewer = NS(user_id=1, ai_pilot=False)
    with closing(sqlite3.connect(records.path)) as db, db:
        db.executemany(
            """INSERT INTO dialogue(room, actor, callsign, body, request_key, created)
               VALUES ('relay',2,'Wren','A line',?,?)""",
            [(str(number), number) for number in range(1, 154)],
        )
        db.execute("INSERT INTO participants VALUES ('other',2)")
    with pytest.raises(WorkflowError):
        records.unread_page(viewer, "other")

    def page():
        return records.handover_dialogue(viewer, ["relay"], relay_joined=True, page_unread=True)[
            "relay"
        ]

    items = page()
    assert [item["id"] for item in items] == [*range(1, 76), 153]
    assert items[74]["more_unread"] == 78
    visible = records.unread_page(viewer, "relay")
    assert [item["id"] for item in visible] == list(range(1, 76))
    assert not any("actor" in item or "legacy_author" in item for item in visible)
    with pytest.raises(WorkflowError):
        records.mark_scene_read(viewer, "relay", 153, next_only=True)
    assert records.scene_read_positions(viewer) == {}
    for entry in (1, 1, *range(2, 76)):
        assert records.mark_scene_read(viewer, "relay", entry, next_only=True) == entry
    assert page()[0]["id"] == 76 and page()[74]["more_unread"] == 3
    assert records.unread_page(viewer, "relay")[0]["id"] == 76
    assert records.scene_read_positions(NS(user_id=2)) == {}


def test_personal_digest_status_is_not_a_read_receipt(tmp_path):
    notices = InboxNotices(tmp_path / "notices.db", clock=lambda: 1200)
    updates = SceneNotifications(notices, relay_channel=1)
    key = "2026-11-20:1200"
    notices.file("camp", "daily_digest", key, ["1"])
    assert updates.recipient_status("camp", NS(user_id=2)) is None
    assert updates.recipient_status("camp", NS(user_id=1)) == "queued"
    notices.finish(("camp", "daily_digest", key, "1"), "sent")
    assert updates.recipient_status("camp", NS(user_id=1)) == "sent"
    assert delivery_state(1200, 900, 930, 0, None) == "unconfirmed"
    assert delivery_state(1200, 900, 930, 1, "skipped") == "skipped"
    assert delivery_state(1200, 900, 930, 1, "unavailable") == "unavailable"


def test_ask_inside_longer_message_keeps_the_question_listener():
    from girlframe.ai.addressee import question_targets, turn_address

    people = [("Opal", "a"), ("Lark", "b"), ("Handler", "h")]
    for text in (
        "Handler, wait. “Right. Opal, will you stay? I could use company.”",
        "I'm coming. Handler, wait.\n\nOpal, can you take this? I'll hold on.",
        "Handler, I can wait. I fold the map, then look at Opal. “Would you stay? It helps.”",
        "Handler, hold. Can you stay, Opal? I have a spare seat.",
    ):
        assert question_targets(text, people) == ("a",)
        assert turn_address(text, people) == "a"
    split = "Opal, can you read it? Lark, what do you hear? Opal, are you sure?"
    assert question_targets(split, people) == ("a", "b")
    assert turn_address(split, people) == ""
    assert turn_address("Opal, can you see, Lark?", people) == ""
    assert turn_address("All set. Opal, will you stay?", people + [("Opal", "other")]) == ""
    assert turn_address("@Missing, wait. Lark, can you see?", people) == ""
    assert question_targets("She asked: “Opal, can you stay?”", people) == ()
    assert question_targets("I remember Opal. Is she coming?", people) == ()
    assert question_targets("I see you look at Lark. “Are you sure?”", people) == ()
    assert question_targets("Opal would you wait?", people) == ("a",)
    state = NS(handler_persona=None, sheets={"1": NS(callsign="Opal"), "2": NS(callsign="Lark")})
    assert not reply_matches("Lark, wait. Opal, do you see?", state, 1)
    assert not reply_matches("Lark, wait. Opal, do you see?", state, 2)
