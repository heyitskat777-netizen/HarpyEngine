"""Campaign intake controls backed by the existing HarpyEngine setup services."""

from girlframe.engine.creation_review import CreationRulings
from girlframe.engine.handler_setup import PilotRef
from girlframe.engine.m3_janus_state import CoreFacts
from girlframe.engine.m3_void_state import HarpyAsset, HarpyIdentity
from girlframe.services.activity_timing import _snowflake
from girlframe.services.handler_setup import princess_needs_ace
from girlframe.services.m2_state import load_state
from girlframe.services.m3_janus import JanusService
from girlframe.services.onboarding import WorkflowError


class IntakeWork:
    def __init__(self, setup, viewer, may_manage):
        self.setup, self.viewer, self.may_manage = setup, viewer, may_manage
        self.store, self.game = setup.store, setup.game
        self.handler, self.janus = setup.handler_setup, JanusService(setup.game)

    def _reviewer(self, connection):
        self.game.authorize(connection, self.viewer, game=False)
        assigned = self.handler.current(connection)[1].handler_id
        if assigned == self.viewer.user_id:
            return self.viewer
        bot = self.setup.handler
        if assigned == bot.user_id == self.store.policy.application_id and self.may_manage(
            connection
        ):
            return bot
        return None

    def rulings(self):
        with self.store.engine.connect() as connection:
            reviewer = self._reviewer(connection)
            if reviewer is None:
                return {"editable": False}
            revision, setup = self.handler.current(connection)
            state = load_state(connection, self.store.campaign_id)
            roster = self.handler._roster(connection)
            princesses = [
                (owner, profile)
                for owner, profile in roster.items()
                if princess_needs_ace(setup, owner, profile)
                and profile["callsign"].casefold() != "recruit"
            ]
            effective = self.handler.effective_rulings(connection)
            return {
                "editable": True,
                "revision": revision,
                "mode": effective.requisition_mode if effective else None,
                "mode_locked": bool(state.order or state.career_archives),
                "princesses": [
                    {
                        "id": str(owner),
                        "callsign": profile["callsign"],
                        "revision": profile["revision"],
                    }
                    for owner, profile in princesses
                    if str(owner) not in state.sheets
                    and (state.order[0] != owner if state.order else len(princesses) > 1)
                ],
            }

    def file_ruling(self, key, data):
        revision = data.get("revision")
        if type(revision) is not int:
            raise ValueError("Use the current intake revision.")
        with self.store.engine.connect() as connection:
            reviewer = self._reviewer(connection)
            effective = self.handler.effective_rulings(connection) or CreationRulings()
        if reviewer is None:
            raise WorkflowError(
                "Only the authorized Handler or campaign organizer can file a ruling."
            )

        def guard(connection):
            if self._reviewer(connection) != reviewer:
                raise WorkflowError("Your intake authority changed. Reopen Campaign Setup.")
            if data["operation"] == "requisition-mode":
                if self.handler.current(connection)[0] == revision:
                    state = load_state(connection, self.store.campaign_id)
                    if state.order or state.career_archives:
                        raise WorkflowError(
                            "The campaign's starting Requisitions are already filed."
                        )

        with self.store.source_guard(guard):
            intent = "intake:" + str(self.viewer.user_id) + ":" + key
            if data.keys() == {"operation", "revision", "mode"} and (
                data["operation"] == "requisition-mode"
                and data["mode"] in ("long_game", "short_game")
            ):
                rulings = effective.model_copy(
                    update={
                        "requisition_mode": data["mode"],
                        "provenance": "handler_confirmed_campaign_ruling",
                    }
                )
                return self.handler.rulings(reviewer, intent, revision, rulings)
            if data.keys() == {
                "operation",
                "revision",
                "pilot",
                "character_revision",
                "reason",
            } and (data["operation"] == "princess-status" and isinstance(data["reason"], str)):
                pilot = PilotRef(
                    user_id=_snowflake(data["pilot"]),
                    character_revision=data["character_revision"],
                )
                return self.handler.rule_princess_status(
                    reviewer,
                    intent,
                    revision,
                    pilot,
                    data["reason"],
                )
        raise ValueError("Choose a current intake ruling.")

    def _bot_review_tasks(self):
        with self.store.engine.connect() as connection:
            reviewer = self._reviewer(connection)
            if reviewer is None or reviewer == self.viewer:
                return []
            return [
                task
                for task in self.janus._tasks(connection, reviewer)
                if task["phase"] == "review" and task["actionable"]
            ]

    def core_menu(self):
        menu = self.janus.menu(self.viewer)
        tasks = {task["id"]: task for task in menu["tasks"]}
        tasks.update({task["id"]: task for task in self._bot_review_tasks()})
        candidates = []
        if menu["can_request"]:
            names = {row["id"]: row["name"] for row in self.setup.campaign_members(self.viewer)}
            candidates = [
                (uid, names.get(uid, label))
                for uid, label in self.janus.candidates(self.viewer)
                if uid != str(self.store.policy.application_id)
            ]
        return menu | {"tasks": list(tasks.values()), "candidates": candidates}

    def core_record(self, identity):
        delegated = any(task["id"] == identity for task in self._bot_review_tasks())
        return self.janus.get(self.setup.handler if delegated else self.viewer, identity)

    def file_core(self, key, data):
        operation = data.get("operation")
        if operation == "request" and data.keys() == {"operation", "controller"}:
            controller = _snowflake(data["controller"])
            if controller == self.store.policy.application_id:
                raise WorkflowError("Choose a person to control the original Core.")
            return self.janus.request(self.viewer, key, controller)
        if not isinstance(data.get("id"), str) or type(data.get("revision")) is not int:
            raise ValueError("Open the current Core setup.")
        args = (key, data["id"], data["revision"])
        if operation == "withdraw" and data.keys() == {"operation", "id", "revision"}:
            return self.janus.withdraw(self.viewer, *args)
        if type(data.get("game_revision")) is not int:
            raise ValueError("Open the current Core setup.")
        fields = {"operation", "id", "revision", "game_revision"}
        if operation == "facts" and data.keys() == fields | {"facts"}:
            raw = data["facts"]
            required = {
                "appearance",
                "heat",
                "identities",
                "girl_assets",
                "exposed",
                "account",
                "facts_confirmed",
            }
            if (
                not isinstance(raw, dict)
                or not required <= raw.keys() <= required | {"recovered_profile"}
                or not isinstance(raw["identities"], list)
                or not isinstance(raw["girl_assets"], list)
            ):
                raise ValueError("File the original Core's actual facts.")
            facts = CoreFacts.model_validate(
                raw
                | {
                    "identities": tuple(
                        HarpyIdentity(id=f"identity:{i}", name=value)
                        for i, value in enumerate(raw["identities"])
                    ),
                    "girl_assets": tuple(
                        self._core_asset(i, value) for i, value in enumerate(raw["girl_assets"])
                    ),
                }
            )
            return self.janus.change(self.viewer, *args, data["game_revision"], facts=facts)
        if (
            operation == "review"
            and data.keys() == fields | {"approve", "account"}
            and (
                type(data["approve"]) is bool
                and isinstance(data["account"], str)
                and 0 < len(data["account"].strip()) <= 1200
            )
        ):
            with self.store.engine.connect() as connection:
                reviewer = self._reviewer(connection)
            if reviewer is None:
                raise WorkflowError("Only the assigned Foundation judge can file this review.")

            def guard(connection):
                if self._reviewer(connection) != reviewer:
                    raise WorkflowError("Your source review authority changed.")

            with self.store.source_guard(guard):
                return self.janus.change(
                    reviewer,
                    "core-review:" + str(self.viewer.user_id) + ":" + key,
                    data["id"],
                    data["revision"],
                    data["game_revision"],
                    approve=data["approve"],
                    account=data["account"],
                )
        raise ValueError("Use the current authorized Core setup form.")

    @staticmethod
    def _core_asset(index, asset):
        if not isinstance(asset, dict) or asset.keys() != {"name", "description", "damaged"}:
            raise ValueError("File the original Core's actual Girl Assets.")
        return HarpyAsset(id=f"girl:{index}", family="girl", void=True, **asset)
