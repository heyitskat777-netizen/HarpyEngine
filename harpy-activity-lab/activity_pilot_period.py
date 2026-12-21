"""Actor-owned continuations projected from the native Off-Duty Activity forms."""

import sqlalchemy as sa

from girlframe.database import tables as t
from girlframe.services.native_form_fields import Field, selected_fields
from girlframe.services.onboarding import WorkflowError


def selector(key, label, options, *, minimum=0, maximum=1):
    native = tuple(value for value, _ in options)
    aliases = tuple(str(index + 1) for index in range(len(native)))
    readable = "; ".join(
        f"{alias}. {name}" for alias, (_, name) in zip(aliases, options, strict=True)
    )
    return (key, f"{label} ({readable})", minimum, maximum, False, aliases, native)


def period_offer(adapter, c, action, viewer, author):
    period_id = (action["data"].get("m3") or {}).get("period_id")
    if not period_id or adapter.periods.game.pending_actions(c):
        return None
    locks = t.m2["m2_locks"]
    if (
        c.scalar(
            sa.select(locks.c.channel_id)
            .where(
                locks.c.campaign_id == adapter.periods.store.campaign_id,
                locks.c.state != "released",
            )
            .limit(1)
        )
        is not None
    ):
        return None
    view = adapter.view(viewer)
    if not view or view["period"] != period_id or view["recovered"] or view["refresh_rewards"]:
        return None
    period = adapter.periods._get(c, period_id)
    progress = period.progress.get(str(viewer.user_id))
    if (
        progress is None
        or progress.action_id != action["id"]
        or progress.roll is None
        or progress.roll.stage != "choices"
        or view["revision"] != period.revision
    ):
        return None
    body = {key: view[key] for key in ("period", "revision", "game_revision")}
    for work in view["work"]:
        if work["kind"] == "janus_reward":
            form = (
                selector(
                    "decision",
                    "Do not claim a Permission without a confirmed offering",
                    (("decline", "Decline this reward"),),
                    minimum=1,
                ),
                ("account", "Explain why you decline", 1, 1, True, (), ()),
            )
            return (
                "review_janus",
                body | {"work": work["id"], "work_revision": work["revision"]},
                form,
            )
        if work["kind"] == "observation_choice" and work["subject_id"] == str(viewer.user_id):
            count = work["count"]
            form = selector(
                "effects", "Your Observation choices", work["options"], minimum=count, maximum=count
            )
            return "choose_observation", body | {"subject": str(viewer.user_id)}, (form,)
        if (
            work["kind"] == "observation_effect"
            and work["subject_id"] == str(viewer.user_id)
            and work["consequence"] in ("remove_girl_void_asset", "remove_frame_void_asset")
            and work.get("assets")
            and not work.get("response_required")
        ):
            form = (
                selector("asset", "Choose your actual Void Asset", work["assets"], minimum=1),
                ("account", "Describe what happens to your selected Asset", 1, 1, True, (), ()),
            )
            return (
                "apply_observation",
                body | {"work": work["id"], "work_revision": work["revision"]},
                form,
            )
    if scene := view["scene"]:
        people = dict(scene["participants"])
        eligible = (
            [
                (value, label)
                for value, label in scene["options"]
                if not scene["required"].get(value)
                or set(scene["required"][value]) <= {author.entity}
            ]
            if author.kind == "pilot" and author.entity in people
            else []
        )
        options = eligible + (
            [("decline", "Decline the optional scene")] if scene["can_decline"] else []
        )
        if options:
            form = (
                selector("scene", "Choose your scene", options, minimum=1),
                (
                    "summary",
                    "Describe the scene without speaking for the other participant."
                    + (" Omit only to decline." if scene["can_decline"] else ""),
                    0 if scene["can_decline"] else 1,
                    1,
                    True,
                    (),
                    (),
                ),
            )
            return "choose_scene", body | {"partner": author.entity}, form
    saved = progress.scene
    if (
        saved
        and viewer.user_id in saved.participants
        and viewer.user_id not in saved.acknowledgements
        and (set(saved.participants) - {viewer.user_id}) <= set(saved.acknowledgements)
    ):
        form = (
            selector(
                "attendance",
                "Confirm your own attendance",
                (("confirm", "Confirm attendance"),),
                minimum=1,
            ),
        )
        return "confirm_scene", body | {"owner": str(viewer.user_id)}, form
    if (recovery := view["recovery"]) is None or view["reason"]:
        return None
    form = [selector("recover", "Accept recovery", (("yes", "Recover"),), minimum=1)]
    if recovery["unmark"]:
        form.append(selector("unmark_identity", "Unmark your Identity", recovery["unmark"]))
    if any(recovery["damaged"].values()):
        form.append(
            selector(
                "repair",
                "Repair owned Assets",
                (("yes", "Repair"), ("no", "Leave damage")),
                minimum=1,
            )
        )
        if recovery["repair_limit"] is not None:
            for family, assets in recovery["damaged"].items():
                if assets:
                    form.append(
                        selector(family, f"{family.title()} Asset under the repair limit", assets)
                    )
    return "recover", body, tuple(form)


def period_answer(operation, body, form, values):
    fields = [
        Field(
            key,
            label,
            tuple((token, token) for token in aliases),
            low,
            high,
            paragraph=text,
            required=bool(low),
        )
        for key, label, low, high, text, aliases, _ in form
    ]
    values = selected_fields(
        fields,
        {key: list(value) if isinstance(value, tuple) else value for key, value in values.items()},
    )
    decoded = {
        key: values[key] if text else tuple(native[aliases.index(token)] for token in values[key])
        for key, _, _, _, text, aliases, native in form
        if key in values
    }
    if operation == "choose_scene":
        [kind] = decoded["scene"]
        if kind != "decline" and not decoded.get("summary"):
            raise WorkflowError("INITIATIVE_PLAY_CHOICES: describe the selected scene.")
        answer = {
            "kind": None if kind == "decline" else kind,
            "participants": [] if kind == "decline" else [body["partner"]],
            "summary": "" if kind == "decline" else decoded["summary"],
            "investor": None,
        }
    elif operation == "confirm_scene":
        answer = {"owner": body["owner"]}
    elif operation == "choose_observation":
        answer = {"subject": body["subject"], "choices": list(decoded["effects"])}
    elif operation == "apply_observation":
        answer = {
            "id": body["work"],
            "work_revision": body["work_revision"],
            "details": {"asset": decoded["asset"][0], "account": decoded["account"]},
        }
    elif operation == "review_janus":
        answer = {
            "id": body["work"],
            "work_revision": body["work_revision"],
            "claim": {"fulfilled": False, "account": decoded["account"]},
        }
    else:
        answer = {"repair_assets": decoded.get("repair") == ("yes",)}
        if "unmark_identity" in decoded:
            answer["unmark_identity"] = decoded["unmark_identity"][0]
        if answer["repair_assets"] and any(f[0] in ("girl", "frame") for f in form):
            answer["repairs"] = {key: list(decoded.get(key, ())) for key in ("girl", "frame")}
    return {key: body[key] for key in ("period", "revision", "game_revision")} | {
        "action": operation,
        "answer": answer,
    }
