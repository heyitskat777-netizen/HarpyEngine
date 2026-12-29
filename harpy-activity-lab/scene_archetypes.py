"""Human scene controls backed by the original Handler book and assigned decisions."""

from play_continuations import field, operation
from signature_fields import signature_fields

from girlframe.engine import m3_advocate_alone, m3_frantic_crisis
from girlframe.engine.m3_handler_borrowed import PLAYS as BORROWED
from girlframe.engine.m3_handler_character import BOOK_RULES
from girlframe.services.activity_handler_followups import ActivityHandlerFollowups
from girlframe.services.director_observation import DirectorObservationService
from girlframe.services.m2_state import load_state
from girlframe.services.m3_frantic_crisis import CrisisService
from girlframe.services.m3_handler_book_orders import active_book, private_handler_scene
from girlframe.services.onboarding import WorkflowError

PERIOD_KINDS = {"head_to_the_lab": "scientist_lab", "conditioning_phrases": "trainer_conditioning"}
RESPONSES = {
    "advocate": {"advocate-answer", "advocate-issue"},
    "orders": {"private-order"},
    "frantic": {"frantic-choose", "frantic-discover"},
    "choices": {"signature-response", "signature-child", "hunt-declare"},
    "hunts": {"hunt-confirm", "hunt-roll"},
    "seated": {"conditioning-leave"},
    "conditioning_phrases": {"conditioning-order"},
}
TITLES = {
    "advocate": "Get Them Alone",
    "orders": "Private Order",
    "frantic": "Break Down",
    "hunts": "Hunt",
    "conditioning_phrases": "Conditioning Phrases",
}


def archetype_inventory(game, viewer, state, off_duty):
    """Only the current Handler sees their own book and acquired rules."""
    persona = state.handler_persona
    if not persona or persona.owner != viewer.user_id or state.handler != viewer.user_id:
        return {}
    off_duty = off_duty or {}
    kinds = (off_duty.get("closing") or {}).get("scene_kinds", ())
    inventory = []
    with game.store.engine.connect() as c:
        for book, rules in BOOK_RULES.items():
            for rule in rules:
                source = f"handler-playbook.{book.lower()}.{rule.suffix}"
                if book != persona.playbook and source not in BORROWED:
                    continue
                active = active_book(game, c, state, book=book, rule=source)
                if not active or active[0].entity != str(viewer.user_id):
                    continue
                identity = rule.suffix.replace("-", "_")
                row = dict(
                    id=identity,
                    book=book,
                    title=rule.title,
                    trigger=rule.trigger,
                    passive=rule.kind != "Signature Play",
                )
                if PERIOD_KINDS.get(identity) in kinds:
                    row["period"] = off_duty["period"]
                inventory.append(row)
    return {"archetype": persona.playbook, "archetype_plays": inventory}


def choice_title(kind):
    if kind.startswith("mistress_"):
        return "Catch More Flies With Honey"
    if kind.startswith("insurgent_"):
        return "Rebel Sympathizers"
    if kind.startswith("trainer_"):
        return "Conditioning Phrases"
    if kind == "order_response":
        return "Receive Orders"
    if kind == "order_disobey":
        return "Disobey Orders"
    return kind.replace("_", " ").capitalize()


class SceneArchetypes:
    def __init__(self, game, channel):
        self.store, self.game, self.channel = game.store, game, channel
        self.binding = DirectorObservationService(self.store)
        # Supply only the existing, participant-scoped scene reader and game services.
        self.observer = self
        self.work = ActivityHandlerFollowups(self)

    def _scene(self, c, identity, viewer):
        row = self.binding._scene(c, identity, viewer, participant_only=True)
        if int(row["channel_id"]) != int(self.channel):
            raise WorkflowError("Return to the scene where this Play began.")
        self.game.unpaused(c)
        self.game.scene_unpaused(c, identity)
        return row

    def view(self, viewer, room, *, handler=False):
        try:
            with self.store.engine.connect() as c:
                state = load_state(c, self.store.campaign_id)
                if not state.handler_persona or handler != (viewer.user_id == state.handler):
                    return []
                scene = self.game.scene(c, self.channel)
                self._scene(c, scene["id"], viewer)
                starts = self.starters(c, state, scene, viewer) if handler else []
                if handler and state.handler_persona.playbook == "Frantic":
                    starts += self.crises(c, state, viewer, scene)
            work = signature_fields(self.game, viewer, self.work.read(viewer, scene["id"]))
            cards = starts + self.replies(viewer, scene["id"], work)
        except WorkflowError:
            # Closed, paused, unbound or no longer present. Never offer an alternate controller.
            return []
        return [card | {"room": room[0], "room_name": room[1]} for card in cards]

    @staticmethod
    def card(scene, action, subject, revision, title, submit, fields, *, native=None):
        card = {
            "id": f"signature:{scene}:{action}:{subject}",
            "revision": revision,
            "action": "specialist_scene",
            "instruction": title,
            "operations": [operation("signature:" + action, submit, fields)],
            "assigned": native is not None and action != "conditioning_phrases",
        }
        if native is not None:
            card["native_signature"] = native
        return card

    def starters(self, c, state, scene, viewer):
        cards = []
        identity = scene["id"]
        lock = self.game.lock(c, self.channel)
        if lock and lock["state"] != "released":
            return []
        advocate = active_book(self.game, c, state, book="Advocate", rule=m3_advocate_alone.RULE)
        if (
            advocate
            and advocate[0].entity == str(viewer.user_id)
            and not any(
                x.scene == identity and x.handler == advocate[0] and x.effect is None
                for x in m3_advocate_alone.records(state)
            )
        ):
            try:
                private_handler_scene(self.game, c, state, self.channel, advocate[0])
            except WorkflowError:
                pass
            else:
                cards.append(
                    self.card(
                        identity,
                        "get_them_alone",
                        identity,
                        state.revision,
                        "Get Them Alone",
                        "Ask privately",
                        [
                            field("question", "What do you ask?"),
                            field(
                                "order",
                                "Which order follows their answer?",
                                [("amuse", "Amuse"), ("silence", "Keep this private")],
                            ),
                        ],
                    )
                )
        try:
            self.work.frantic.roll_scene(c, state, viewer.user_id, self.channel)
        except WorkflowError:
            pass
        else:
            cards.append(
                self.card(
                    identity,
                    "break_down",
                    identity,
                    state.revision,
                    "Break Down",
                    "Roll Break Down",
                    [field("account", "What pushes you past your limit?")],
                )
            )
        return cards

    def crises(self, c, state, viewer, scene):
        """A Crisis belongs to the Handler who gained the Tag. It is never a free roll."""
        service = CrisisService(self.store, self.game)
        cards = []
        for identity in service._tasks(c, viewer):
            source = service.get(viewer, identity)
            if source["slot"] or source["revision"] != state.revision:
                continue
            options = [
                (
                    slot + ":" + track,
                    "Raise " + track.replace("_", " ") + " · " + slot.split("_")[1],
                )
                for slot in source["available"]
                for track in source["low"]
            ]
            if source["immediate"]:
                try:
                    self.work.frantic.roll_scene(c, state, viewer.user_id, self.channel)
                except WorkflowError:
                    pass
                else:
                    options.extend(
                        (slot + ":", "Break Down now · " + slot.split("_")[1])
                        for slot in source["immediate"]
                    )
            if state.strain and not self.game.pending_actions(c):
                options.extend(
                    (slot + ":" + site, "Destroy " + label + " · " + slot.replace("_", " "))
                    for slot, sites in source["ruins"]
                    for site, label in sites
                )
            if options:
                card = self.card(
                    scene["id"],
                    "crisis_management",
                    identity,
                    state.revision,
                    "Crisis Management · " + source["tag"],
                    "Confirm consequence",
                    [
                        field("consequence", "Choose one unused consequence", options),
                        field("account", "What happens?", required=False) | {"paragraph": True},
                    ],
                )
                cards.append(card | {"assigned": True})
        return cards

    def crisis(self, viewer, key, identity, revision, values):
        if not {"consequence"} <= values.keys() <= {"consequence", "account"} or any(
            not isinstance(x, str) for x in values.values()
        ):
            raise ValueError("Choose one unused consequence.")
        slot, sep, subject = values["consequence"].partition(":")
        account = values.get("account", "")
        service = CrisisService(self.store, self.game)
        if sep and slot in m3_frantic_crisis.RAISE_SLOTS and not account:
            return service.raise_track(viewer, key, identity, revision, slot, subject)
        if sep and slot in m3_frantic_crisis.BREAK_SLOTS and not subject:
            return service.break_now(viewer, key, identity, revision, slot, self.channel, account)
        if sep and slot in m3_frantic_crisis.RUIN_SLOTS:
            return service.ruin(viewer, key, identity, revision, slot, subject, account)
        raise ValueError("Choose the consequence and complete its fields.")

    def replies(self, viewer, scene, work):
        sig = work["signatures"]
        revision = sig["game_revision"]
        cards = []

        def reply(action, identity, rev, title, row):
            # Only the selected response crosses the wire. No table or facilitator payload.
            native = dict(
                original=scene, orders=[], advocate=[], frantic=[], dress=[], signatures=None
            )
            if action in ("advocate", "orders", "frantic"):
                native[action] = [row]
            else:
                data = dict(
                    choices=[],
                    targets=[],
                    hunts=[],
                    direct_targets=[],
                    seated=[],
                    game_revision=revision,
                )
                if action == "conditioning_phrases":
                    data.update(targets=sig["targets"], present=sig["present"])
                else:
                    data[action] = [row]
                native["signatures"] = data
            cards.append(self.card(scene, action, identity, rev, title, title, [], native=native))

        for action in ("advocate", "frantic", "orders"):
            for row in work[action]:
                if action == "advocate" and row["handler"] and (not row["answer"] or row["issued"]):
                    continue
                title = (
                    "Conditional Empathy"
                    if row.get("kind") == "advocate_empathy"
                    else TITLES[action]
                )
                reply(action, row["id"], row["revision"], title, row)
        for row in sig["choices"]:
            kind = row["kind"]
            if kind == "trainer_hunt_play":
                if any(hunt["choice"] == row["id"] for hunt in sig["hunts"]):
                    continue
                try:
                    preparation = self.work.signatures.hunt_preview(viewer, scene, row["id"])
                except WorkflowError:
                    continue
                row["preparation"] = {
                    "revision": preparation["revision"],
                    "actors": [
                        {"name": actor["name"], "assets": actor["assets"]}
                        for actor in preparation["actors"]
                    ],
                }
            reply("choices", row["id"], row["revision"], choice_title(kind), row)
        for hunt in sig["hunts"]:
            if hunt["can_confirm"] or hunt["can_roll"]:
                reply("hunts", hunt["id"], revision, TITLES["hunts"], hunt)
        if sig["targets"]:
            reply("conditioning_phrases", scene, revision, TITLES["conditioning_phrases"], None)
        for uid, name in sig["seated"]:
            reply("seated", uid, revision, f"Let {name} stand", (uid, name))
        return cards

    def perform(self, viewer, key, data):
        if data.keys() != {"id", "room", "revision", "answer", "action"} or (
            data["action"] != "specialist_scene"
            or type(data["revision"]) is not int
            or not isinstance(data["id"], str)
            or not isinstance(data["answer"], dict)
            or data["answer"].keys() != {"operation", "values"}
        ):
            raise ValueError("Open your current Play and use its fields.")
        prefix, scene, action, subject = data["id"].split(":", 3)
        values = data["answer"]["values"]
        revision = data["revision"]
        if (
            prefix != "signature"
            or not isinstance(values, dict)
            or (data["answer"]["operation"] != "signature:" + action)
        ):
            raise ValueError("Use the current action for this scene.")

        def guard(c):
            self._scene(c, scene, viewer)

        # Check the same binding again inside the write transaction. Replays are
        # handled by the native idempotency key, never by re-rolling on the client.
        with self.store.engine.connect() as c:
            guard(c)
        with self.store.source_guard(guard):
            if action == "crisis_management":
                return self.crisis(viewer, key, subject, revision, values)
            if action in ("get_them_alone", "break_down"):
                if subject != scene or any(not isinstance(x, str) for x in values.values()):
                    raise ValueError("Use the original scene and printed fields.")
                if action == "get_them_alone" and values.keys() == {"question", "order"}:
                    return self.work.advocate.ask(
                        viewer, key, revision, self.channel, values["question"], values["order"]
                    )
                if action == "break_down" and values.keys() == {"account"}:
                    return self.work.frantic.start(
                        viewer, key, revision, self.channel, values["account"]
                    )
                raise ValueError("Complete the signature Play fields.")
            if action not in RESPONSES or values.get("action") not in RESPONSES[action]:
                raise ValueError("Answer the specific choice assigned to you.")
            if action == "seated" and values.get("target") != subject:
                raise ValueError("Choose the original recipient.")
            if values.get("id") != (scene if action == "seated" else subject) or (
                values.get("action") != "hunt-declare" and values.get("revision") != revision
            ):
                raise ValueError("Refresh this response before you send it.")
            return self.work.write(viewer, key, scene, values)
