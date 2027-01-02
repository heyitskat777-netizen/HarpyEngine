"""Offline non-streaming Pilot contract. No endpoint, session, credential or fallback."""

import json
from hashlib import sha256
from typing import Literal

from activity_pilot_worker import Menu, Selection

from girlframe.ai.contracts import Contract
from girlframe.ai.model_transport import ModelInvalidResponse


def require(ok):
    if not ok:
        raise ModelInvalidResponse("Unverified Pilot contract.", status="invalid_response")


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs))
    return obj


def parse(data):
    return json.loads(data, object_pairs_hook=unique, parse_constant=lambda _: require(False))


class Pick(Contract):
    choice: Literal["WAIT", "SAY", "SENSORS", "OPEN", "PASS", "ASK"]
    text: str = ""
    questions: tuple[str, ...] = ()


class Reply(Contract):
    scope_key: str
    selection: Pick

    def native(self, menu: Menu):
        require(self.scope_key == menu.scope_key)
        opt = self.selection
        require(opt.choice in menu.choices)
        fields = {"choice"}
        if opt.choice == "SAY":
            fields.add("text")
            require(bool(opt.text.strip()) and len(opt.text) <= 240)
        elif opt.choice == "ASK":
            fields.add("questions")
            require(
                len(opt.questions) == len(set(opt.questions)) == menu.count > 0
                and set(opt.questions) <= set(menu.questions)
            )
        require(opt.model_fields_set == fields)
        return Selection(scope_key=self.scope_key, **opt.model_dump(exclude_unset=True))


def obj(**properties):
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def schema(menu):
    branches = []
    for choice in menu.choices:
        fields = {"choice": {"type": "string", "enum": [choice]}}
        if choice == "SAY":
            fields["text"] = {"type": "string", "minLength": 1, "maxLength": 240}
        if choice == "ASK":
            fields["questions"] = {
                "type": "array",
                "items": {"type": "string", "enum": list(menu.questions)},
                "minItems": menu.count,
                "maxItems": menu.count,
            }
        branches.append(obj(**fields))
    return obj(
        scope_key={"type": "string", "enum": [menu.scope_key]}, selection={"anyOf": branches}
    )


def packet(menu, campaign, scene, actor):
    data = menu.model_dump(mode="json")
    if menu.stage == "cue":
        require(menu.observed_speech is not None and menu.observed_speech.text == menu.heard)
    # The local binding never puts campaign/account IDs into the message.
    digest = sha256(
        json.dumps([campaign, scene, actor.token, data], sort_keys=True).encode()
    ).hexdigest()
    return dict(data, pilot=actor.token, decision_key=digest)


def prepare(request, model, limit):
    body = parse(request.data)
    require(body["model"] == model and body["store"] is False)
    developer, user = body["input"]
    require(developer["role"] == "developer" and user["role"] == "user")
    data = parse(user["content"])["packet"]
    key = data["decision_key"]
    menu = Menu.model_validate_json(
        json.dumps({k: v for k, v in data.items() if k not in ("pilot", "decision_key")})
    )
    shape = schema(menu)
    # Instructions remain constant. Speech (including a visible refusal) stays in user data.
    user["content"] = json.dumps({"packet": data, "contract": shape})
    body.update(
        stream=False,
        background=False,
        tools=[],
        tool_choice="none",
        truncation="disabled",
        service_tier="default",
        text={
            "format": {
                "type": "json_schema",
                "strict": True,
                "name": "pilot_initial_choice",
                "schema": shape,
            }
        },
    )
    request.data = json.dumps(body).encode()
    require(len(request.data) <= limit)
    request.add_header("X-Client-Request-Id", key[:32])
    return menu


def validate(raw, menu, model, limit):
    require(type(raw) is bytes and len(raw) <= limit)
    doc = parse(raw)
    require(
        isinstance(doc, dict)
        and doc.get("object") == "response"
        and isinstance(doc.get("id"), str)
        and doc["id"].startswith("resp_")
        and len(doc["id"]) > 5
        and doc.get("status") == "completed"
        and doc.get("model") == model
        and doc.get("service_tier") == "default"
        and doc.get("error") is None
        and doc.get("incomplete_details") is None
        and not doc.get("tools")
        and not doc.get("background")
        and not doc.get("output_text")
    )
    usage = doc.get("usage")
    require(
        isinstance(usage, dict)
        and all(
            type(usage.get(k)) is int and usage[k] >= 0
            for k in ("input_tokens", "output_tokens", "total_tokens")
        )
        and usage["total_tokens"] == usage["input_tokens"] + usage["output_tokens"]
        and min(usage["input_tokens"], usage["output_tokens"]) > 0
    )
    items = doc.get("output")
    require(isinstance(items, list) and bool(items))
    seen = set()
    for item in items:
        require(
            isinstance(item, dict)
            and isinstance(item.get("id"), str)
            and item["id"]
            and item["id"] not in seen
            and not item.get("refusal")
        )
        seen.add(item["id"])
    for item in items[:-1]:
        require(
            item["type"] == "reasoning"
            and item.get("status", "completed") == "completed"
            and not any(k in item for k in ("role", "text", "content", "arguments", "call_id"))
        )
    final = items[-1]
    require(
        final.get("type") == "message"
        and final.get("status") == "completed"
        and final.get("role") == "assistant"
        and final.get("phase") in (None, "final_answer")
        and not any(k in final for k in ("arguments", "call_id", "text"))
        and isinstance(final.get("content"), list)
        and len(final["content"]) == 1
    )
    part = final["content"][0]
    require(
        isinstance(part, dict)
        and part.get("type") == "output_text"
        and not part.get("refusal")
        and isinstance(part.get("text"), str)
    )
    parse(part["text"])  # reject duplicate object members before the shared typed decoder
    Reply.model_validate_json(part["text"]).native(menu)
    return raw
