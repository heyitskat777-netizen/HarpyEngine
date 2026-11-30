"""Native sheet notes and a scoped, optional Off-Duty Handler contribution."""

import json
from pathlib import Path

import pytest
from test_ledger import ADMIN, OTHER, PLAYER
from test_ledger import ledger as ledger
from test_m5_activity_batch import WAIT, deliver_handler, handler_batch_line
from test_m5_activity_batch import relay as relay
from test_session_zero import FACILITATOR

from girlframe.ai.handler_initiative import OFF_DUTY_PERSONAL, off_duty_initiative
from girlframe.engine.m3_handler_state import HandlerNotes
from girlframe.scenes.opening import SceneOpening


@pytest.mark.parametrize("relay", ["Mistress"], indirect=True)
def test_scoped_off_duty_hook_uses_own_saved_notes_and_can_be_declined_by_wait(relay):
    assert HandlerNotes.model_validate({"voice": "Quiet."}).model_dump() == {"voice": "Quiet."}
    catalog = Path(__file__).resolve().parents[1] / "harpy-activity-lab" / "handler-profiles.json"
    preset = next(row for row in json.loads(catalog.read_bytes()) if row["name"] == "Mara")
    notes = HandlerNotes.model_validate(preset["notes"])
    sheet = relay.app.read(ADMIN, relay.scene, "persona-setup")["sheet"]
    relay.app.write(
        ADMIN,
        "save-off-duty-notes",
        relay.scene,
        "persona-notes",
        {
            "revision": sheet["revision"],
            "persona_id": sheet["persona_id"],
            "notes": notes.model_dump(),
        },
    )
    relay.store.engine.dispose()
    assert relay.app.read(ADMIN, relay.scene, "persona-setup")["sheet"]["draft"]["notes"] == (
        notes.model_dump()
    )
    assert relay.app.read(PLAYER, relay.scene, "persona-setup")["sheet"] is None

    relay.line("mission-tea", PLAYER, "I saw the tea service in the galley.")
    assert relay.run_batch()["status"] == "wait"
    assert "initiative" not in relay.calls[-1]

    def open_barracks(key, *, off_duty=None, intro="The overflow kettle is off."):
        opening = relay.app.read(FACILITATOR, relay.scene, "scene-opening")["draft"]
        relay.app.write(
            FACILITATOR,
            key,
            relay.scene,
            "scene-opening-publish",
            {
                "revision": opening["revision"],
                "draft": {
                    "location": "Barracks",
                    "intro": intro,
                    "details": [],
                    **({"off_duty": off_duty} if off_duty is not None else {}),
                },
            },
        )

    open_barracks("mark-off-duty", off_duty=True)
    open_barracks("existing-client-update")
    opening = relay.app.read(PLAYER, relay.scene, "scene-opening")["opening"]
    assert opening["off_duty"] is True
    room = SceneOpening.model_validate_json(json.dumps(opening)).model_copy(
        update={"intro": "The tea service is laid out on the table."}
    )
    assert off_duty_initiative(notes, room, "source-from-actual-pilot", "The kettle's off.")

    relay.line("private-tea", OTHER, "I broke the tea service in the pantry.", channel="private")
    relay.line("barracks-banter", PLAYER, "Should we put another kettle on, Kite?")
    assert relay.run_batch()["status"] == "wait"
    assert "initiative" not in relay.calls[-1]

    relay.line("shared-tea", PLAYER, "The tea service is still out.")
    assert relay.run_batch()["status"] == "wait"
    packet = relay.calls[-1]
    assert packet["initiative"]["prompt"] == OFF_DUTY_PERSONAL
    assert packet["character_notes"]["personal_habit"] == notes.personal_habit
    assert packet["character_notes"]["advancement_focus"] == notes.advancement_focus
    assert (
        "Have a Girl say it loves you without being threatened."
        in (packet["playbook_profile"]["advancement"]["playbook_triggers"])
    )
    assert "I broke the tea service" not in str(packet)

    def answer(packet):
        assert packet["initiative"]["prompt"] == OFF_DUTY_PERSONAL
        return handler_batch_line(
            packet,
            "character_cue",
            "The chair beside me is free. Whose work do you want me to remember at review?",
            cue="personal",
            fiction={"own_action": "I set out a second cup."},
        )

    relay.output = answer
    relay.line("shared-tea-again", PLAYER, "There is a place set at the tea service.")
    draft = relay.run_batch()["draft_id"]
    relay.approve(draft)
    deliver_handler(relay, draft, "deliver-personal-hook")
    assert "I set out a second cup." in str(relay.app.timeline(PLAYER, relay.scene))
    assert "I set out a second cup." not in str(relay.app.timeline(OTHER, relay.scene))

    relay.output = WAIT
    relay.line("another-listener", OTHER, "I see the tea service too.")
    assert relay.run_batch()["status"] == "wait"
    assert "initiative" not in relay.calls[-1]
