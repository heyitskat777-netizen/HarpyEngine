"""Signed Activity tests for one exact Tag and one human-prepared Off-Duty link."""

import json
import sqlite3
from contextlib import closing
from http import HTTPStatus

import pytest
from handler_playbook import RULES
from test_campaign_role_access import CONFIG, request, role_activity
from test_deferred_handler_support import native_state, sandbox
from test_facilitator_handler_sheet import SETUP
from test_handler_pilot_view import login
from test_managed_handler_native_dispatch import change_control
from test_ordinary_handler_reply import OPTIONS, enable_handler, prepare, set_clock, wait_for

MESS = {"account": "The inspection tally still needs verification.", "tag": "Tally Unverified"}
OFF_DUTY = {"account": "The Handler will meet the Pilot in the prepared Off-Duty period."}


def approve_rules(runtime, query, *plays):
    path = sandbox(runtime, query) / "synthetic-policy.json"
    policy = json.loads(path.read_bytes())
    approval = policy["m3_approval"]
    assert approval["reviewer"] == "synthetic fixture only"
    assert policy["sandbox"] == str(path.parent)
    approval["reviewer"] = "Exact Play synthetic fixture only"
    approval["reference"] = "Tag and Off-Duty link fixture, no release certification"
    approval["subsystems"] = sorted(set(approval["subsystems"]) | {"plays", "missions"})
    if "punish" in plays:
        approval["subsystems"] = sorted(set(approval["subsystems"]) | {"discipline"})
    approval["activity_specialist_rules"] = [RULES[play] for play in plays]
    path.write_text(json.dumps(policy), encoding="utf-8")


def native_rows(runtime, query, sql, args=()):
    db = sandbox(runtime, query) / "missions.sqlite3"
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as c:
        return c.execute(sql, args).fetchall()


def receipts(runtime, query, play, grant):
    return native_rows(
        runtime,
        query,
        "SELECT actor_id, id FROM events WHERE kind='m3.handler_play_applied' AND command_key=?",
        (f"handler-deferred-{play}:{grant}",),
    )


def verify_audit(runtime, query, play, grant, approval, effect, choice):
    events = native_rows(
        runtime,
        query,
        "SELECT kind, actor_id, id, payload_json FROM events WHERE command_key LIKE ? ORDER BY seq",
        (f"activity.handler_{play}_%:{grant}",),
    )
    assert [(kind.rsplit("_", 1)[-1], actor) for kind, actor, _, _ in events] == [
        ("approved", CONFIG.handler_user_id),
        ("released", CONFIG.invited_user_id),
        ("claimed", CONFIG.client_id),
        ("chosen", CONFIG.client_id),
    ]
    (
        (_, _, approved, approved_body),
        (_, _, released, released_body),
        (_, _, claimed, claimed_body),
        (_, _, _, chosen_body),
    ) = events
    assert approved == approval["approval"] and json.loads(approved_body)["effect"] == effect
    assert json.loads(released_body)["approval"] == approved
    assert json.loads(claimed_body) == {"approval": approved, "release": released}
    assert json.loads(chosen_body) == {"claim": claimed, "choice": choice}


def period_snapshot(runtime, query):
    return native_rows(runtime, query, "SELECT * FROM m3_off_duty ORDER BY id")


def model_calls(runtime, route):
    path = runtime / (route + "-calls")
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def start_play(host, query, room, lead, play):
    desk = query + "&perspective=handler"
    book = request(host, SETUP + desk, lead)["handler_playbook"]
    (target,) = [
        row["ref"] for row in book["targets"] if row["ref"]["entity"] == CONFIG.invited_user_id
    ]
    grant = request(
        host,
        SETUP + "/handler-play-start" + desk,
        lead,
        {"revision": book["revision"], "targets": [target], "room": room, "play": play},
    )
    path = "/api/activity/handler-" + play.replace("_", "-") + "/" + grant["id"] + query
    draft = {"action": "approve", "revision": grant["game_revision"], "room": room}
    return grant["id"], path, draft, target


def prepare_period(host, query, lead, pilot):
    desk = query + "&perspective=handler"
    book = request(host, SETUP + desk, lead)["handler_playbook"]
    path = SETUP + "/handler-play-prepare-off-duty" + desk
    draft = {"revision": book["revision"]}
    request(host, path, pilot, draft, HTTPStatus.CONFLICT)
    prepared = request(host, path, lead, draft)
    assert prepared["revision"] == 1 and prepared["phase"] == "preparing"
    return prepared["id"]


@pytest.mark.parametrize(
    ("play", "mode"),
    [
        ("mess", "filed"),
        ("mess", "review"),
        ("mess", "wait"),
        ("mess", "withdraw"),
        ("mess", "stop"),
        ("mess", "restart"),
        ("off_duty", "filed"),
        ("off_duty", "review"),
        ("off_duty", "withdraw"),
        ("off_duty", "stop"),
        ("off_duty", "restart"),
    ],
)
def test_signed_exact_tag_and_off_duty_link(tmp_path, play, mode):
    runtime, query, _, question, _ = prepare(tmp_path)
    if mode != "review":
        approve_rules(runtime, query, play)
    route = play.replace("_", "-")
    authored = MESS if play == "mess" else OFF_DUTY

    def notices(host, viewer):
        return request(host, SETUP + query, viewer).get("handler_notices", [])

    with role_activity(tmp_path, ordinary_handler=route, **OPTIONS) as host:
        lead = enable_handler(host, query)
        pilot, outsider = (login(host, actor) for actor in ("invited", "other"))
        change_control(host, lead, query, CONFIG.handler_user_id)
        period = prepare_period(host, query, lead, pilot) if play == "off_duty" else None
        grant, path, draft, target = start_play(host, query, question["room"], lead, play)
        draft |= authored if period is None else authored | {"period": period}
        before = native_state(runtime, query)
        periods = period_snapshot(runtime, query)
        assert not model_calls(runtime, route) and not notices(host, pilot)
        if mode == "review":
            denied = request(host, path, lead, draft, HTTPStatus.CONFLICT)
            assert "independent_review=pending" in denied["error"]
            assert native_state(runtime, query) == before
            assert period_snapshot(runtime, query) == periods
            assert receipts(runtime, query, play, grant) == [] and not model_calls(runtime, route)
            return

        request(host, path, pilot, draft, HTTPStatus.CONFLICT)
        request(host, path, lead, draft | {"target": target}, HTTPStatus.BAD_REQUEST)
        if period is None:
            request(host, path, lead, draft | {"asset": "other"}, HTTPStatus.BAD_REQUEST)
            request(host, path, lead, draft | {"status": -1}, HTTPStatus.BAD_REQUEST)
        else:
            request(host, path, lead, draft | {"period": grant}, HTTPStatus.CONFLICT)
        wrong = path.replace(f"handler-{route}/", "handler-expectation/")
        request(
            host,
            wrong,
            lead,
            {key: draft[key] for key in ("action", "revision", "room", "account")}
            | {"detail": "An unrelated detail.", "stakes": "An unrelated stake."},
            HTTPStatus.CONFLICT,
        )
        approval = request(host, path, lead, draft, key="exact-approved")
        assert request(host, path, lead, draft, key="exact-approved") == approval
        request(host, path, lead, draft | {"account": "A different account."}, HTTPStatus.CONFLICT)
        release = {"action": "release", "approval": approval["approval"]}
        request(host, path, pilot, release, HTTPStatus.CONFLICT)
        change_control(host, lead, query, CONFIG.client_id)
        request(host, path, outsider, status=HTTPStatus.FORBIDDEN)
        request(host, path, outsider, release, HTTPStatus.CONFLICT)
        request(host, path, lead, release, HTTPStatus.CONFLICT)
        effect = request(host, path, pilot)["effect"]
        assert effect["account"] == authored["account"]
        if period is None:
            assert (effect["kind"], effect["tag"], effect["target"]) == ("tag", MESS["tag"], target)
        else:
            assert effect["kind"] == "off_duty"
            assert effect["off_duty"] == period and effect["target"] is None
        assert request(host, path, pilot, release, key="exact-release") == {"status": "released"}
        assert request(host, path, pilot, release, key="exact-release") == {"status": "released"}
        if mode == "withdraw":
            withdrawn = request(host, path, pilot, release | {"action": "withdraw"})
            assert withdrawn == {"status": "withdrawn"}

    set_clock(runtime, 1620)
    options = {"stop": "-hold", "wait": "-wait", "restart": "-crash"}
    with role_activity(tmp_path, ordinary_handler=route + options.get(mode, ""), **OPTIONS) as host:
        lead, pilot = (login(host, actor) for actor in ("handler", "invited"))
        if mode == "stop":
            wait_for(lambda: model_calls(runtime, route), bool)
            safety = "/api/activity/safety" + query
            for pause in (True, False):
                revision = request(host, safety, pilot)["revision"]
                request(host, safety, pilot, {"pause": pause, "revision": revision})
            (runtime / "ordinary-release").touch()
        expected = {
            "wait": "waiting",
            "withdraw": "withdrawn",
            "stop": "blocked",
            "restart": "chosen",
        }.get(mode, "filed")
        result = wait_for(
            lambda: request(host, path, lead), lambda data: data["status"] == expected
        )
        if mode != "filed":
            assert native_state(runtime, query) == before
            assert not notices(host, pilot) and receipts(runtime, query, play, grant) == []
            assert period_snapshot(runtime, query) == periods
        if mode not in ("filed", "restart"):
            assert model_calls(runtime, route) == ([] if mode == "withdraw" else [authored])
            return

    with role_activity(tmp_path, ordinary_handler=route, **OPTIONS) as host:
        pilot, outsider = (login(host, actor) for actor in ("invited", "other"))
        filed = wait_for(lambda: request(host, path, pilot), lambda data: data["status"] == "filed")
        state = "complete" if period is None else "awaiting_effect"
        assert (filed["receipt"]["id"], filed["receipt"]["state"]) == (grant, state)
        if mode == "filed":
            assert filed == result
        assert request(host, path, pilot, release, key="exact-release") == {"status": "released"}
        request(host, path, outsider, status=HTTPStatus.FORBIDDEN)
        assert not notices(host, outsider)
        ((actor, event),) = receipts(runtime, query, play, grant)
        assert actor == CONFIG.client_id
        choice = "TAG" if period is None else "LINK_OFF_DUTY"
        verify_audit(runtime, query, play, grant, approval, effect, choice)
        after = native_state(runtime, query)
        original = next(row for row in after["handler_plays"] if row["id"] == grant)
        assert original["state"] == state
        assert original["effect"] == effect and original["effect_event"] == event
        ((snapshot,),) = native_rows(
            runtime, query, "SELECT body_json FROM m2_state_history WHERE event_id=?", (event,)
        )
        if period is None:
            (notice,) = notices(host, pilot)
            assert (notice["id"], notice["play"], notice["tag"]) == (grant, play, MESS["tag"])
            sheets = after["sheets"]
            sheet = sheets[CONFIG.invited_user_id]
            old_sheet = before["sheets"][CONFIG.invited_user_id]
            tags = sheet["tags"]
            assert tags[:-1] == old_sheet["tags"]
            tag = tags[-1]
            assert tag == json.loads(snapshot)["sheets"][CONFIG.invited_user_id]["tags"][-1]
            assert (tag["id"], tag["label"], tag["giver"]) == (
                grant + ":tag",
                MESS["tag"],
                int(CONFIG.client_id),
            )
            assert set(tag["observers"]) == {int(CONFIG.client_id), int(CONFIG.invited_user_id)}
            assert tag["giver_actor"] == original["chooser_actor"]
            assert sheets | {CONFIG.invited_user_id: old_sheet} == before["sheets"]
            unchanged = sheet | {"tags": old_sheet["tags"], "revision": old_sheet["revision"]}
            assert unchanged == old_sheet
        else:
            assert after["sheets"] == before["sheets"]
        assert period_snapshot(runtime, query) == periods
        assert model_calls(runtime, route) == [authored]


def test_signed_punish_cannot_be_dispatched_as_an_approved_tag(tmp_path):
    runtime, query, _, question, _ = prepare(tmp_path)
    approve_rules(runtime, query, "mess", "off_duty")
    with role_activity(tmp_path, ordinary_handler="mess", **OPTIONS) as host:
        lead = enable_handler(host, query)
        pilot = login(host, "invited")
        change_control(host, lead, query, CONFIG.handler_user_id)
        grant, path, draft, _ = start_play(host, query, question["room"], lead, "punish")
        before = native_state(runtime, query)
        request(host, path, lead, draft | MESS, HTTPStatus.BAD_REQUEST)
        disguised = path.replace("handler-punish/", "handler-mess/")
        request(host, disguised, lead, draft | MESS, HTTPStatus.CONFLICT)
        desk = query + "&perspective=handler"
        book = request(host, SETUP + desk, lead)["handler_playbook"]
        (task,) = [item for item in book["tasks"] if item["id"] == grant]
        (affected,) = task["targets"]
        executor = task["executors"][0][0]
        assert executor != affected["token"]
        manual = SETUP + "/handler-play-submit" + desk
        form = {
            "id": grant,
            "revision": draft["revision"],
            "play": "punish",
            "account": "A synthetic case.",
            "detail": "",
            "stakes": "",
            "fields": {"target": affected["token"], "executor": executor},
        }
        request(host, manual, pilot, form, HTTPStatus.CONFLICT)
        invalid = form | {"fields": form["fields"] | {"executor": affected["token"]}}
        request(host, manual, lead, invalid, HTTPStatus.BAD_REQUEST)
        assert native_state(runtime, query) == before
        assert not model_calls(runtime, "mess")
