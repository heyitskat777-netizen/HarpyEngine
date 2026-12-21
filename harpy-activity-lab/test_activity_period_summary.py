"""The optional Off-Duty decline and a real Observation scene have different contracts."""

from types import SimpleNamespace

import pytest
from activity_pilot_forms import project
from activity_pilot_period import period_answer, period_offer

from girlframe.services.onboarding import WorkflowError


def scene_offer(*, optional):
    pilot = SimpleNamespace(user_id=17)
    author = SimpleNamespace(kind="pilot", entity="23")
    action = {"id": "observation", "data": {"m3": {"period_id": "cycle"}}}
    view = {
        "period": "cycle",
        "revision": 6,
        "game_revision": 8,
        "recovered": False,
        "refresh_rewards": False,
        "work": [],
        "scene": {
            "participants": [("23", "Partner")],
            "required": {},
            "options": [("medical_bay", "Medical bay")],
            "can_decline": optional,
        },
    }
    progress = SimpleNamespace(action_id=action["id"], roll=SimpleNamespace(stage="choices"))
    period = SimpleNamespace(progress={"17": progress}, revision=6)
    periods = SimpleNamespace(
        _get=lambda c, identity: period,
        store=SimpleNamespace(campaign_id="synthetic"),
        game=SimpleNamespace(pending_actions=lambda c: False),
    )
    adapter = SimpleNamespace(view=lambda viewer: view, periods=periods)
    return period_offer(adapter, SimpleNamespace(scalar=lambda query: None), action, pilot, author)


@pytest.mark.parametrize("optional", [False, True])
def test_described_scene_keeps_original_partner_and_revision(optional):
    tag, body, form = scene_offer(optional=optional)
    assert tag == "choose_scene"
    summary = project(form)[1]
    assert summary[0] == "summary"
    assert summary[2:] == (int(not optional), 1, True, ())
    assert ("decline" in summary[1].lower()) is optional
    result = period_answer(tag, body, form, {"scene": ("1",), "summary": "  I report in. "})
    assert result == {
        "period": "cycle",
        "revision": 6,
        "game_revision": 8,
        "action": "choose_scene",
        "answer": {
            "kind": "medical_bay",
            "participants": ["23"],
            "summary": "I report in.",
            "investor": None,
        },
    }


@pytest.mark.parametrize("optional", [False, True])
@pytest.mark.parametrize("extra", [{}, {"summary": " \t "}, {"summary": "x" * 1201}])
def test_no_blank_or_oversize_scene_reaches_native_writer(optional, extra):
    tag, body, form = scene_offer(optional=optional)
    with pytest.raises(WorkflowError, match="INITIATIVE_PLAY_CHOICES"):
        period_answer(tag, body, form, {"scene": ("1",), **extra})


def test_only_original_optional_decline_can_omit_scene_text():
    tag, body, form = scene_offer(optional=True)
    assert period_answer(tag, body, form, {"scene": ("2",)})["answer"] == {
        "kind": None,
        "participants": [],
        "summary": "",
        "investor": None,
    }
    tag, body, form = scene_offer(optional=False)
    with pytest.raises(WorkflowError):
        period_answer(tag, body, form, {"scene": ("2",), "summary": "A forged decline."})
