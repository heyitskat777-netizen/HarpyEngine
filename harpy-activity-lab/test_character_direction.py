"""The authenticated profile owns the current direction and subsequent sharing."""

from http import HTTPStatus

from test_artwork_activity import activate_recruit, offline_activity, request, sign_in

SETUP = "/api/player-setup"
DIRECTION = SETUP + "/character-direction"


def test_pilot_direction_is_private_and_the_latest_shared_update_recovers(tmp_path):
    with offline_activity(tmp_path) as host:
        pilot = sign_in(host, "invited")
        peer = sign_in(host, "other")
        activate_recruit(host, peer, pilot)

        def current(token):
            return request(host, SETUP, token)["profile"]["character_direction"]

        initial = current(pilot)
        edit = {
            "character": initial["character"],
            "revision": initial["revision"],
            "notes": {"goal": "静" * 4_000, "relationships": "Check in with the section."},
            "draft_update": "Initial shared update",
            "sharing": "share",
        }
        request(host, DIRECTION, peer, edit, status=HTTPStatus.CONFLICT)
        request(host, DIRECTION, pilot, edit, key="profile-first-update")
        request(host, DIRECTION, pilot, edit, key="profile-first-update")
        latest = current(pilot)
        assert latest["shared_update"]["text"] == edit["draft_update"]
        assert latest["notes"]["goal"] == edit["notes"]["goal"]
        request(host, DIRECTION, pilot, edit, status=HTTPStatus.CONFLICT)
        edit["revision"] = latest["revision"]
        edit["draft_update"] = "New private draft"
        edit["sharing"] = "keep"
        request(host, DIRECTION, pilot, edit)
        assert current(pilot)["shared_update"] == latest["shared_update"]
        assert "Initial shared update" not in str(request(host, SETUP, peer))
        edit["revision"] = current(pilot)["revision"]
        edit["draft_update"] = "Most recent shared update"
        edit["sharing"] = "share"
        request(host, DIRECTION, pilot, edit)

    with offline_activity(tmp_path) as host:
        pilot = sign_in(host, "invited")
        reopened = current(pilot)
        assert reopened["shared_update"]["text"] == "Most recent shared update"
        assert "Initial shared update" not in str(reopened)
        request(
            host,
            DIRECTION,
            pilot,
            edit | {"revision": reopened["revision"], "sharing": "clear"},
        )
        cleared = current(pilot)
        assert cleared["shared_update"] is None
        assert cleared["notes"]["goal"] == edit["notes"]["goal"]
