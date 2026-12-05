"""The Activity's unsent text belongs to one verified account and campaign."""

from concurrent.futures import ThreadPoolExecutor
from http import HTTPStatus

from test_artwork_activity import offline_activity, request, sign_in


def test_private_text_drafts_reopen_and_reject_stale_writes(tmp_path):
    runtime = tmp_path / "runtime"
    options = ("--bound-roster", "--managed-campaigns")
    route = "/api/activity/text-drafts"
    field = '["pilot","scene-composer","synthetic-scene","transmission"]'
    value = "Line one\nオカミ drafts a report."

    def edit(revision, text):
        return {"fields": {field: {"revision": revision, "value": text}}}

    with offline_activity(runtime, *options) as host:
        owner = sign_in(host, "invited")
        peer = sign_in(host, "role-pilot")
        campaigns = {
            item["name"]: item["id"] for item in request(host, "/api/campaigns", owner)["campaigns"]
        }
        north = f"?campaign={campaigns['Northern Reach']}"
        south = f"?campaign={campaigns['Southern Signal']}"
        record = request(host, "/api/player-setup" + north, owner)
        request(host, route + north, status=HTTPStatus.UNAUTHORIZED)
        request(host, route + south, peer, edit(0, "outside"), status=HTTPStatus.FORBIDDEN)
        request(host, route + north, owner, edit(True, "invalid"), status=HTTPStatus.BAD_REQUEST)
        assert request(host, route + north, owner, edit(0, value)) == edit(1, value)
        assert request(host, route + north, owner, edit(0, value)) == edit(1, value)
        assert request(host, route + north, peer) == {"fields": {}}
        assert request(host, route + south, owner) == {"fields": {}}
        assert request(host, route + north, peer, edit(0, "Peer draft")) == edit(1, "Peer draft")
        assert request(host, route + south, owner, edit(0, "South draft")) == edit(1, "South draft")
        assert request(host, "/api/player-setup" + north, owner)["revision"] == record["revision"]

    with offline_activity(runtime, *options) as reopened:
        owner = sign_in(reopened, "invited")
        peer = sign_in(reopened, "role-pilot")
        path = route + north
        assert request(reopened, path, owner) == edit(1, value)
        assert request(reopened, path, peer) == edit(1, "Peer draft")
        assert request(reopened, route + south, owner) == edit(1, "South draft")

        def update(text):
            return request(reopened, path, owner, edit(1, text))

        with ThreadPoolExecutor(max_workers=2) as workers:
            first, second = workers.map(update, ["Edited from phone", "Edited from PC"])
        assert first == second
        latest = first["fields"][field]
        assert latest["revision"] == 2
        assert latest["value"] in {"Edited from phone", "Edited from PC"}
        assert request(reopened, path, owner, edit(2, None)) == edit(3, None)
        assert request(reopened, path, owner, edit(2, "late retry")) == edit(3, None)
        assert request(reopened, path, peer) == edit(1, "Peer draft")
