"""A signed-in, synthetic watch handover with two Pilots and a separate Handler."""

from http import HTTPStatus

from test_artwork_activity import activate_recruit, offline_activity, request, setup_action, sign_in
from test_handler_scene_choices import wait_for

FOLLOW = "flirt_followthrough"
SETUP = "/api/player-setup"
ROOM = "/api/rooms/relay/transcript"
HOST = ("--bound-roster", "--scene-tier", "mid")


def test_target_can_recover_their_own_followthrough_receipts_after_restart(tmp_path):
    with offline_activity(tmp_path, *HOST) as host:
        actor, target, handler = (sign_in(host, role) for role in ("invited", "other", "handler"))
        setup_action(host, target, "profile", {"revision": 0, "callsign": "PEER"})
        activate_recruit(host, actor, target)
        activate_recruit(host, target, actor, keep_callsign=True)
        for token in (actor, target):
            setup_action(host, token, "enter-scene", {"room": "relay"})

        def options(token, play):
            return request(host, SETUP, token)["active_scene"]["options"][play]

        def begin(play, context):
            current = wait_for(lambda: [options(actor, play)], lambda row: row["can_start"])
            (peer,) = current["targets"]
            return setup_action(
                host,
                actor,
                "scene-start",
                dict(
                    room="relay",
                    play=play,
                    target=peer["id"],
                    confirmed=True,
                    character_revision=current["character_revision"],
                    context=context,
                ),
            )["action_id"]

        def answer(token, play, kind, **values):
            def pending():
                if token == handler:
                    return [row["choice"] for row in request(host, SETUP, token)["handler_choices"]]
                return options(token, play)["choices"]

            choice = wait_for(pending, lambda row: row["kind"] == kind)
            body = {k: choice[k] for k in ("role", "id", "revision")}
            body.update(room="relay", answer=values)
            key = "watch-" + choice["id"]
            saved = request(host, SETUP + "/scene-choice", token, body, key=key)
            assert request(host, SETUP + "/scene-choice", token, body, key=key) == saved

        begin("flirt", "I ask what to call my relief on watch.")
        for token in (actor, target, handler):
            answer(token, "flirt", "tag_window", options=["pass"])
        answer(actor, "flirt", "actor_flirt", options=["name"])
        answer(target, "flirt", "target_flirt", text="Call me Ash on watch.")

        decisions = {}
        for accepted, response in ((False, "I still need the bell check."), (True, "I heard it.")):
            action = begin(FOLLOW, "Ash, the north rail is yours.")
            decisions[action] = response
            answer(target, FOLLOW, "followthrough_confirm", flag=accepted, text=response)
            assert options(actor, FOLLOW)["current"]["result"]["confirmed"] is accepted
            current = options(target, FOLLOW)["current"]
            assert current["state"] == "complete"
            assert current["result"] == {"confirmed": accepted, "response": response}

    with offline_activity(tmp_path, *HOST) as reopened:
        for role in ("handler", "invited", "other"):
            token = sign_in(reopened, role)
            profile = request(reopened, SETUP, token)
            if role == "handler":
                request(reopened, ROOM, token, status=HTTPStatus.FORBIDDEN)
                assert all(response not in str(profile) for response in decisions.values())
                continue
            transcript = request(reopened, ROOM, token)

            def completed(rows):
                found = [entry for entry in rows if entry["id"] in decisions]
                assert all(entry["state"] == "complete" and not entry["pending"] for entry in found)
                return [(entry["id"], entry["result"]["response"]) for entry in found]

            room = completed(transcript["receipts"])
            mail = completed(profile["scene_mail"])
            assert (len(room), len(mail)) == (2, 2), role
            assert dict(room) == dict(mail) == decisions
