"""Reproduce the missing approval handoff for an ordinary managed Handler Play."""

from http import HTTPStatus

import pytest
from test_campaign_role_access import CONFIG, request, role_activity
from test_facilitator_handler_sheet import SETUP, ZERO
from test_handler_pilot_view import login
from test_managed_handler_scene import LINE, OPTIONS, consent, prepare
from test_ordinary_handler_reply import POLICY, enable_handler, set_clock, wait_for


def change_control(host, lead, query, controller):
    revision = request(host, ZERO + query, lead)["handler_controller"]["revision"]
    return request(
        host,
        ZERO + "-handler-control" + query,
        lead,
        {"revision": revision, "controller": controller},
    )


@pytest.fixture(scope="module")
def dispatch_boundary(tmp_path_factory):
    root = tmp_path_factory.mktemp("managed-native-dispatch")
    runtime, query, room, _, _, now = prepare(root)
    with role_activity(root, ordinary_handler="say", **OPTIONS) as host:
        lead = enable_handler(host, query)
        pilot = login(host, "invited")
        dialogue = POLICY + "/" + room + query
        original_scope = request(host, dialogue, pilot)["scope"]
        assert consent(host, dialogue, pilot) == {"consent": True}
        handler_query = query + "&perspective=handler"
        write_effect = SETUP + "/handler-play-submit" + handler_query

        def prepare_effect(key):
            book = request(host, SETUP + handler_query, lead)["handler_playbook"]
            (target,) = [
                row["ref"]
                for row in book["targets"]
                if row["ref"]["entity"] == CONFIG.invited_user_id
            ]
            grant = request(
                host,
                SETUP + "/handler-play-start" + handler_query,
                lead,
                {
                    "revision": book["revision"],
                    "targets": [target],
                    "room": room,
                    "play": "escalate",
                },
                key=key,
            )
            return {
                "id": grant["id"],
                "revision": grant["game_revision"],
                "play": "escalate",
                "account": "The grid is failing.",
                "detail": "The inspection gate closes at the next bell.",
                "stakes": "The crew loses its inspection window.",
                "fields": {},
            }

        change_control(host, lead, query, CONFIG.handler_user_id)
        approved = prepare_effect("prepare-approved-effect")
        request(host, write_effect, pilot, approved, HTTPStatus.CONFLICT)
        receipt = request(host, write_effect, lead, approved, key="sign-native-effect")
        assert request(host, write_effect, lead, approved, key="sign-native-effect") == receipt
        pending = prepare_effect("prepare-unconfirmed-effect")
        change_control(host, lead, query, CONFIG.client_id)

        stale = request(host, write_effect, lead, pending, HTTPStatus.CONFLICT)
        assert stale["handler_control_changed"]
        request(host, write_effect, lead, approved, HTTPStatus.CONFLICT, key="sign-native-effect")
        request(
            host, dialogue, pilot, {"scope": original_scope, "consent": True}, HTTPStatus.CONFLICT
        )
        for recipient in (lead, pilot):
            assert consent(host, dialogue, recipient) == {"consent": True}
        set_clock(runtime, now + 120)
        result = wait_for(
            lambda: request(host, dialogue, pilot), lambda response: response["line"] is not None
        )
        assert result["line"]["line"] == LINE
        assert request(host, dialogue, lead)["line"] == result["line"]

        notices = request(host, SETUP + query, pilot)["handler_notices"]
        assert [row["id"] for row in notices] == [approved["id"]]
        assert notices[0]["detail"] == approved["detail"]
        assert request(host, SETUP + query, lead).get("handler_notices", []) == []
        change_control(host, lead, query, CONFIG.handler_user_id)
        (task,) = request(host, SETUP + handler_query, lead)["handler_playbook"]["tasks"]
        assert task["id"] == pending["id"]
        return receipt, task


def test_standalone_preserves_the_signed_handler_and_original_recipient(dispatch_boundary):
    receipt, unsigned = dispatch_boundary
    assert receipt["state"] == "complete"
    assert unsigned["state"] == "pending"


class EffectAppliedDuringApproval(AssertionError):
    """The original Handler's signed effect has no durable pre-execution approval state."""


@pytest.mark.xfail(
    strict=True,
    raises=EffectAppliedDuringApproval,
    reason="Signed approval commits the native effect before a standalone worker can receive it.",
)
def test_signed_approval_can_leave_the_exact_effect_for_standalone_dispatch(dispatch_boundary):
    signed, _ = dispatch_boundary
    if signed["state"] == "complete":
        raise EffectAppliedDuringApproval(
            "The only signed native effect action both authorizes and applies it. "
            "An untouched grant carries no original Handler effect choice."
        )
