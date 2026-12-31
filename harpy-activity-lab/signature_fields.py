"""Build human signature fields from current, owner-scoped engine decisions."""

from dataclasses import asdict

from girlframe.services.onboarding import WorkflowError


def signature_fields(game, viewer, work):
    from girlframe.discord_adapter.m2_forms import Field
    from girlframe.discord_adapter.m2_ui import choice_fields
    from girlframe.discord_adapter.m3_tag_markers import marker_field

    for item in work["signatures"]["choices"]:
        if not item.pop("show_form", False):
            continue
        try:
            decision = game.decision(viewer, item["id"])
        except WorkflowError:
            continue
        kind = item["kind"]
        fields = choice_fields(decision)
        yes_no = (("yes", "Yes"), ("no", "No"))
        if kind == "battle_assault_table":
            fields = [
                Field("flag", "Does the opposing Asset have a vast advantage?", yes_no),
                Field("text", "Your reasoning", paragraph=True),
            ]
        elif kind == "engage_assault_extra":
            detail = decision["engage"]
            maneuvers = tuple((key, key.replace("_", " ")) for key in detail["maneuvers"])
            assets = tuple((x["id"], x["name"]) for x in detail["assets"])
            fields = [
                Field("options", "Choose the earned Engage maneuver", maneuvers),
                Field("text", "What do you do?", paragraph=True, required=False),
            ]
            fields.extend(
                Field("fields." + key, label + " Asset", assets, minimum=0, required=False)
                for key, label in maneuvers
            )
        elif kind in (
            "battle_low_damage",
            "battle_actor_damage",
            "battle_target_damage",
            "battle_trainer_protect",
        ):
            fields = [
                Field(
                    "fields.asset",
                    "Affected Asset",
                    tuple((x["id"], x["name"]) for x in decision["battle"]["assets"]),
                )
            ]
        elif kind == "battle_handler":
            fields = [
                Field(
                    "options",
                    "Choose consequences",
                    tuple((x, x.replace("_", " ")) for x in decision["battle"]["options"]),
                    maximum=2,
                ),
                Field("text", "Actual collateral, if any", required=False),
            ]
        elif kind == "battle_counter":
            fields = [
                Field(
                    "options",
                    "Choose counters or pass",
                    (("pass", "Pass"),)
                    + tuple((x, x.replace("_", " ")) for x in decision["battle"]["options"]),
                    maximum=decision["battle"]["maximum"],
                )
            ]
        if item["kind"] == "tag_window":
            if extra := marker_field(decision):
                fields.append(extra)
            elif len(decision.get("tag_markers", [])) == 1:
                item["tag_marker"] = decision["tag_markers"][0]["token"]
        item["fields"] = [asdict(field) for field in fields]
    return work
