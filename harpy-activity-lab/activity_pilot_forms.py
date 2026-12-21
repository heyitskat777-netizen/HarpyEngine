"""Bounded projections of the Activity's existing owned Pilot response forms."""

from defeat_play import defeat_choice
from dive_play import dive_choice
from mockingbird_play import PERSON, person_choice
from oldgen_play import OLDGEN_ADVICE, OLDGEN_CHOICES, advice_choice
from rulebook_text import FLIRT_QUESTION_TEXT
from scene_plays import FOLLOW_THROUGH
from snoop_play import LABELS as SNOOP_LABELS
from snoop_play import SNOOP

from girlframe.discord_adapter.m2_ui import answer_values, choice_fields
from girlframe.engine.ai_pilot_intake import is_ai_pilot_id
from girlframe.engine.m2 import FLIRT_QUESTIONS
from girlframe.services.native_form_fields import Field, selected_fields

OWNED_FORMS = {
    "actor_keep": "keep_your_head",
    "actor_engage": "engage",
    "actor_flirt": "flirt",
    "target_flirt": "flirt",
    "actor_flirt_answer": "flirt",
    "order_response": "receive_orders",
    "actor_disobey": "disobey_orders",
    "beneath_select": "put_someone_beneath_you",
    "dive_select": "dive_deep",
    "dive_effect": "dive_deep",
    "dive_table_answer": "dive_deep",
    "defeat_select": "defeat",
    "mockingbird_person_capabilities": PERSON,
    "mockingbird_person_tag": PERSON,
    "followthrough_confirm": FOLLOW_THROUGH,
    **dict.fromkeys(OLDGEN_CHOICES, OLDGEN_ADVICE),
    "snoop_select": SNOOP,
}
ACTIVITY_FORMS = {
    "dive_select": lambda decision: dive_choice(decision).get("fields", ()),
    "dive_effect": lambda decision: dive_choice(decision).get("fields", ()),
    "dive_table_answer": lambda decision: dive_choice(decision).get("fields", ()),
    "defeat_select": lambda decision: defeat_choice(decision)["schema"],
    "mockingbird_person_capabilities": lambda decision: person_choice(decision)["fields"],
    "mockingbird_person_tag": lambda decision: person_choice(decision)["fields"],
    **dict.fromkeys(OLDGEN_CHOICES, lambda decision: advice_choice(decision)["fields"]),
}
ORDINARY_QUESTIONS = frozenset(FLIRT_QUESTIONS) - {"intimacy"}


def only_tag_pass(game, viewer, card):
    """Require the native owned form to rule out every effectful Tag response."""
    decision = game.decision(viewer, card["id"])
    if (
        decision.get("kind") != "tag_window"
        or decision.get("actor") != viewer.user_id
        or not decision.get("own")
        or any(decision.get(key) != [] for key in ("tags", "gender_man_tags"))
        or decision.get("consume_starvation") is not False
    ):
        return False
    form = {field.key: field for field in choice_fields(decision)}
    options = form.get("options")
    return (
        options is not None
        and {value for value, _ in options.options} == {"pass", "tag"}
        and form.keys() <= {"options", "denied", "number", "text"}
        and not (form.get("denied") and form["denied"].options)
    )


def flirt_prompt(action, kind, actor, participants):
    """Only the original pair's printed question may reach the assigned Pilot."""
    data = action["data"]
    prepared, result = data["prepared"], data["result"]
    target = prepared.get("target")
    initiator = int(action["actor_id"])
    identities = data.get("character_ids", {})
    answering = kind == "target_flirt"
    owner, other = (target, initiator) if answering else (initiator, target)
    if (
        action["parent_id"]
        or data["play"] != "flirt"
        or any(data.get(key) for key in ("npc_flirt", "harpy_flirt", "clone_flirt"))
        or prepared.get("kicked_puppy_basis")
        or prepared.get("target_actor")
        or result.get("question_text")
        or owner != int(actor.entity)
        or other is None
        or is_ai_pilot_id(other)
        or {owner, other} - set(participants)
        or identities.get(actor.entity) != actor.incarnation
        or not identities.get(str(other))
    ):
        return None
    question = result.get("question")
    if result.get("tier") == "low" and question is None:
        question = "rejection"
    elif question not in ORDINARY_QUESTIONS or result.get("tier") not in ("mid", "high"):
        return None
    if answering:
        if result.get("return_question") is not None:
            return None
    else:
        question = result.get("return_question")
        if kind != "actor_flirt_answer" or question not in ORDINARY_QUESTIONS:
            return None
    return FLIRT_QUESTION_TEXT[question]


def mid_engage_form(fields):
    """Pair two distinct maneuvers with two explicit slots from the same native Asset list."""
    maneuvers, *assets = fields
    options = tuple(value for value, _ in maneuvers.options)
    if (
        maneuvers.key != "options"
        or (maneuvers.minimum, maneuvers.maximum) != (2, 2)
        or len(options) < 2
        or [field.key for field in assets] != ["fields." + name for name in options]
        or not assets[0].options
        or any(field.options != assets[0].options for field in assets)
    ):
        return ()
    native = tuple(value for value, _ in assets[0].options)
    aliases = tuple(f"asset_{index}" for index in range(1, len(native) + 1))
    return (
        ("options", "Choose two distinct maneuvers in order", 2, 2, False, options, options),
        ("first_asset", "Asset for the first maneuver in options", 1, 1, False, aliases, native),
        ("second_asset", "Asset for the second maneuver in options", 1, 1, False, aliases, native),
    )


def owned_form(game, viewer, card, play):
    kind = card["kind"]
    if kind == "order_disobey" and play == "receive_orders":
        return (("text", "Describe the refusal", 1, 1, True, (), ()),)
    if OWNED_FORMS.get(kind) != play:
        return ()
    decision = game.decision(viewer, card["id"])
    if kind == "snoop_select":
        detail = decision["snoop"]
        options = tuple(row["id"] for row in detail["questions"])
        label = "Choose printed questions " + " ".join(
            f"{option} = {SNOOP_LABELS[option]}" for option in options
        )
        return (("options", label, 1, detail["maximum"], False, options, options),)
    if kind == "actor_engage" and decision["result"].get("tier") == "mid":
        return mid_engage_form(choice_fields(decision))
    form = []
    projection = ACTIVITY_FORMS.get(kind)
    fields = (
        [Field(**field) for field in projection(decision)]
        if projection
        else choice_fields(decision)
    )
    bounded = play in ("put_someone_beneath_you", "dive_deep", "defeat")
    for field in fields:
        key = field.key
        if kind == "oldgen_low_maxim" and key == "denied":
            continue
        # Leave consent, personal identity changes and variant-only powers to their owners.
        if kind == "actor_disobey" and key in ("denied", "member"):
            continue
        if (key == "flag" and kind not in ("actor_disobey", "followthrough_confirm")) or (
            key == "denied" and play == "flirt"
        ):
            if field.required:
                return ()
            continue
        if key not in (
            "options",
            "denied",
            "text",
            "fields.extra",
            "fields.cute_uniform",
            "flag",
            "number",
        ):
            if not (
                (kind == "actor_engage" or bounded)
                and key.startswith("fields.")
                or kind == "beneath_select"
                and key == "beneath_extra"
            ):
                if field.required:
                    return ()
                continue
        native = tuple(
            value
            for value, _ in field.options
            if not (play == "flirt" and key == "options" and value not in ORDINARY_QUESTIONS)
            and not (kind == "order_response" and key == "options" and value == "consume_follow")
            and not (kind == "actor_disobey" and key == "options" and value != "tag_heat")
            and not (kind == "actor_disobey" and key == "flag" and value != "yes")
        )
        if not field.paragraph and len(native) < field.minimum and field.required:
            return ()
        alias = (kind == "actor_engage" and key != "options") or (
            bounded and (key.startswith("fields.") or key == "denied")
        )
        selectors = (
            tuple(f"asset_{index}" for index in range(1, len(native) + 1)) if alias else native
        )
        if not native and not field.paragraph:
            continue
        label = field.label
        if play == "flirt" and key == "options":
            label += " " + " ".join(f"{item} = {FLIRT_QUESTION_TEXT[item]}" for item in native)
        if kind in ("dive_select", "beneath_select") and key in ("options", "beneath_extra"):
            label += " " + " ".join(f"{item} = {text}" for item, text in field.options)
        form.append(
            (
                key,
                label,
                field.minimum if field.required else 0,
                field.maximum,
                field.paragraph,
                selectors,
                native,
            )
        )
    return tuple(form)


def battlefield_owned_form(game, viewer, card):
    kind = card["kind"]
    if kind not in ("battle_low_damage", "battle_actor_damage", "battle_target_damage"):
        return ()
    assets = game.decision(viewer, card["id"])["battle"]["assets"]
    tokens = tuple(str(index + 1) for index in range(len(assets)))
    label = "Select the original eligible Asset " + ", ".join(
        f"{token}. {item['name']}" for token, item in zip(tokens, assets, strict=True)
    )
    return (
        (("fields.asset", label, 1, 1, False, tokens, tuple(x["id"] for x in assets)),)
        if assets
        else ()
    )


def project(form):
    return tuple(
        (key, label, minimum, maximum, narrative, selectors)
        for key, label, minimum, maximum, narrative, selectors, _ in form
    )


def response(form, values):
    fields = [
        Field(
            key,
            label,
            tuple((token, token) for token in selectors),
            minimum,
            maximum,
            paragraph=narrative,
            required=bool(minimum),
        )
        for key, label, minimum, maximum, narrative, selectors, _ in form
    ]
    # The same projector validates human submissions. Decode local asset aliases only afterwards.
    picked = selected_fields(
        fields,
        {key: list(value) if isinstance(value, tuple) else value for key, value in values.items()},
    )
    translated = {
        key: (
            picked[key]
            if narrative
            else tuple(native[selectors.index(item)] for item in picked[key])
        )
        for key, _, _, _, narrative, selectors, native in form
        if key in picked
    }
    if "first_asset" in translated:
        first, second = translated["options"]
        translated["fields." + first] = translated.pop("first_asset")
        translated["fields." + second] = translated.pop("second_asset")
    return answer_values(translated)
