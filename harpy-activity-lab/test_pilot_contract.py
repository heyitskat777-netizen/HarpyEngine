"""Offline accepted and rejected whole Responses documents for the Pilot-only seam."""

import json
from types import SimpleNamespace

import pytest
from activity_pilot_contract import Reply, packet, schema, validate
from activity_pilot_worker import Menu, ObservedSpeech
from pydantic import ValidationError

from girlframe.ai.model_transport import ModelInvalidResponse


def response(body, choice, change=None):
    p = json.loads(body["input"][1]["content"])["packet"]
    answer = {"scope_key": p["scope_key"], "selection": choice}
    if change == "wrong_scope":
        answer["scope_key"] = "activity-pilot-room:foreign"
    text = json.dumps(answer)
    if change == "duplicate":
        text = '{"scope_key":"foreign",' + text[1:]
    part = {"type": "output_text", "text": text, "annotations": []}
    item = {
        "id": "msg_unit",
        "type": "message",
        "status": "completed",
        "role": "assistant",
        "content": [part],
    }
    doc = {
        "object": "response",
        "id": "resp_unit",
        "status": "completed",
        "model": body["model"],
        "service_tier": "default",
        "error": None,
        "incomplete_details": None,
        "output": [item],
        "usage": {"input_tokens": 90, "output_tokens": 42, "total_tokens": 132},
    }
    if change == "reasoning":
        doc["output"].insert(0, {"type": "reasoning", "id": "rs_unit", "summary": []})
        item["phase"] = "final_answer"
    elif change in ("failed", "incomplete", "cancelled", "in_progress"):
        doc["status"] = change
    elif change == "error":
        doc["error"] = {"code": "synthetic"}
    elif change == "partial":
        doc["incomplete_details"] = {"reason": "max_output_tokens"}
    elif change == "tier":
        doc["service_tier"] = "priority"
    elif change == "model":
        doc["model"] = "other"
    elif change == "usage":
        doc["usage"]["total_tokens"] = 900
    elif change == "missing":
        del doc["usage"]
    elif change == "other":
        item["role"] = "user"
    elif change == "unfinished":
        item["status"] = "in_progress"
    elif change == "refusal":
        item["content"] = [{"type": "refusal", "refusal": "No."}]
    elif change == "tool":
        doc["output"].insert(0, {"type": "function_call", "id": "fc_1"})
    elif change == "commentary":
        item["phase"] = "commentary"
    elif change == "two":
        doc["output"].append(item | {"id": "msg_unit2"})
    elif change == "parts":
        item["content"].append(dict(part))
    elif change == "flat":
        part["text"] = json.dumps({"scope_key": p["scope_key"]} | choice)
    elif change == "no_text":
        part.pop("text")
    elif change == "bad_json":
        part["text"] = "{"
    elif change == "truncated":
        return json.dumps(doc).encode()[:-3]
    elif change == "timeout":
        raise TimeoutError
    return json.dumps(doc).encode()


def fixture():
    speech = ObservedSpeech(speaker_id="original", display="RIN", text="My answer is no.")
    menu = Menu(
        scope_key="unit",
        stage="cue",
        heard=speech.text,
        observed_speech=speech,
        choices=("WAIT", "SAY"),
    )
    return menu, {
        "model": "pilot-unit",
        "input": [{}, {"content": json.dumps({"packet": menu.model_dump(mode="json")})}],
    }


@pytest.mark.parametrize(
    "change",
    [
        "failed",
        "incomplete",
        "cancelled",
        "in_progress",
        "error",
        "partial",
        "tier",
        "model",
        "usage",
        "missing",
        "other",
        "unfinished",
        "refusal",
        "tool",
        "commentary",
        "two",
        "parts",
        "flat",
        "wrong_scope",
        "duplicate",
        "no_text",
        "bad_json",
        "truncated",
    ],
)
def test_invalid_doc(change):
    menu, body = fixture()
    with pytest.raises((ModelInvalidResponse, ValueError, ValidationError)):
        validate(response(body, {"choice": "WAIT"}, change), menu, body["model"], 65536)


@pytest.mark.parametrize(
    "choice",
    [
        {"choice": "ASK", "questions": ["A"]},
        {"choice": "SAY"},
        {"choice": "SAY", "text": "   "},
        {"choice": "WAIT", "text": ""},
        {"choice": "WAIT", "questions": []},
        {"choice": "SENSORS"},
        {"choice": "OPEN"},
        {"choice": "SAY", "text": "Mine.", "answer": "refuse"},
    ],
)
def test_exact_menu(choice):
    menu, body = fixture()
    with pytest.raises((ModelInvalidResponse, ValidationError)):
        validate(response(body, choice), menu, body["model"], 65536)


def test_positive_and_binding():
    m, b = fixture()
    for choice in ({"choice": "SAY", "text": "I can take a note."}, {"choice": "WAIT"}):
        raw = response(b, choice, "reasoning")
        assert validate(raw, m, b["model"], len(raw)) == raw
        with pytest.raises(ModelInvalidResponse):
            validate(raw, m, b["model"], len(raw) - 1)
    actor = SimpleNamespace(token="self")
    p = packet(m, "A", "room", actor)
    assert p == packet(m, "A", "room", actor)
    changed = m.model_copy(
        update={"observed_speech": m.observed_speech.model_copy(update={"speaker_id": "other"})}
    )
    assert packet(changed, "A", "room", actor)["observed_speech"] != p["observed_speech"]
    assert (
        len(
            {
                p["decision_key"],
                packet(m, "B", "room", actor)["decision_key"],
                packet(m, "A", "other", actor)["decision_key"],
                packet(m, "A", "room", SimpleNamespace(token="peer"))["decision_key"],
                packet(changed, "A", "room", actor)["decision_key"],
            }
        )
        == 5
    )
    with pytest.raises(ModelInvalidResponse):
        packet(m.model_copy(update={"observed_speech": None}), "A", "room", actor)
    ask = Menu(
        scope_key="owned",
        stage="questions",
        heard="cue",
        choices=("WAIT", "ASK"),
        questions=("north", "south"),
        count=2,
    )
    assert schema(ask)["properties"]["selection"]["anyOf"][1]["required"] == ["choice", "questions"]
    for questions in [["north", "north"], ["east", "south"], ["south"]]:
        with pytest.raises(ModelInvalidResponse):
            Reply.model_validate_json(
                json.dumps(
                    {"scope_key": "owned", "selection": {"choice": "ASK", "questions": questions}}
                )
            ).native(ask)
    assert (
        Reply.model_validate_json(
            json.dumps(
                {
                    "scope_key": "owned",
                    "selection": {"choice": "ASK", "questions": ["north", "south"]},
                }
            )
        )
        .native(ask)
        .choice
        == "ASK"
    )
