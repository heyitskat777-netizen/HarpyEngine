"""Activity controls over the native Harpy invitation, setup and Leviathan Assets."""

from girlframe.discord_adapter import m3_harpy_defeat as facts
from girlframe.engine import m3_harpy_creation as creation
from girlframe.engine.creation import AssetChoice
from girlframe.engine.m3_gorgon_combat import Exposure
from girlframe.services.m3_gorgon import GorgonService
from girlframe.services.m3_harpy_creation import HarpyCreationService
from girlframe.services.m3_leviathan import LeviathanService
from girlframe.services.m3_missions import MissionService
from girlframe.services.m3_world import WorldService
from girlframe.services.native_form_fields import Field
from girlframe.services.onboarding import WorkflowError

KINDS = {"harpy_invite", "harpy_creation", "harpy_facts", "leviathan_layers", "gorgon_core"}
FAMILIES = (("girl", 3, creation.GIRL_ASSETS), ("frame", 4, creation.FRAME_ASSETS))


def loadout_fields():
    yield Field("name", "Harpy name")
    for family, count, names in FAMILIES:
        options = tuple((name, name) for name in names)
        for index in range(1, count + 1):
            key = f"{family}_{index}"
            label = f"{family.title()} Asset {index}"
            yield Field(key, label, options)
            yield Field(key + "_description", "Describe " + label, paragraph=True)


def loadout(values):
    resources = {}
    for family, count, _ in FAMILIES:
        slots = [f"{family}_{index}" for index in range(1, count + 1)]
        if len({values[key][0] for key in slots}) != count:
            raise WorkflowError(f"Choose {count} different {family.title()} Assets.")
        resources[family] = tuple(
            AssetChoice(name=values[key][0], description=values[key + "_description"])
            for key in slots
        )
    return creation.Draft(name=values["name"], **resources)


class AlternateResources:
    def __init__(self, game, rooms, defeat):
        self.creation = HarpyCreationService(game)
        self.gorgons = GorgonService(WorldService(MissionService(game.store)))
        self.layers = LeviathanService(game.store, game)
        self.rooms, self.defeat = rooms, defeat

    def tasks(self, connection, state, viewer):
        if state.world is None:
            return
        if viewer.user_id == state.handler:
            try:
                menu = self.creation.menu(viewer)
            except WorkflowError:
                pass
            else:
                if menu["members"]:
                    yield "harpy_invite", "new", "Invite a Harpy controller"
            try:
                cores = self.gorgons.cores(viewer)
            except WorkflowError:
                pass
            else:
                for row in cores["gorgons"]:
                    yield "gorgon_core", row["token"], "Review Core exposure · " + row["label"]
            for row in self.layers._tasks(connection, viewer):
                if row["channel"] in self.rooms:
                    room = self.rooms[row["channel"]][1]
                    yield "leviathan_layers", row["id"], f"Protect {row['label']} · {room}"
        for offer in self.creation.tasks(connection, state, viewer):
            yield "harpy_creation", offer.actor.entity, "Harpy invitation · choose starting Assets"
        for offer in creation.offers(state):
            if offer.controller != viewer.user_id or offer.phase != "accepted":
                continue
            if any(
                x.facts.actor == offer.actor and x.state == "proposed" for x in state.harpy_setups
            ):
                continue
            if any(x.id == offer.actor.entity for x in state.native_harpies):
                continue
            try:
                data = self.facts_preview(viewer, offer.actor.entity)
            except WorkflowError:
                continue
            yield "harpy_facts", offer.actor.entity, "File Harpy facts · " + data["name"]

    def facts_preview(self, viewer, identity):
        invitation = self.creation.get(viewer, identity)
        offer = invitation["offer"]
        if offer.phase != "accepted":
            raise WorkflowError("Accept the Harpy invitation before filing facts.")
        preview = self.defeat.setup_preview_actor(viewer, offer.actor)
        return preview | {"revision": preview["game_revision"], "ref": offer.actor}

    def detail(self, viewer, kind, identity):
        if kind == "harpy_invite" and identity == "new":
            data = self.creation.menu(viewer)
            return (
                data,
                "Invite a Harpy controller",
                "The invited member chooses the Assets.",
                [
                    (
                        "invite",
                        "Send invitation",
                        Field("controller", "Controller", data["members"]),
                        Field("cell", "Starting square (x,y)"),
                    )
                ],
            )
        if kind == "harpy_creation":
            data = self.creation.get(viewer, identity)
            offer = data["offer"]
            if offer.phase != "offered":
                raise WorkflowError("This invitation was already answered.")
            return (
                data,
                "Harpy invitation",
                (
                    f"Starting square {offer.cell}. Choose three different Girl Assets and four "
                    "different Frame Assets. Describe each in up to 700 characters."
                ),
                [
                    ("accept", "Accept and save Assets", *loadout_fields()),
                    (
                        "decline",
                        "Decline invitation",
                        Field("confirm", "Decision", (("yes", "Decline"),)),
                    ),
                ],
            )
        if kind == "harpy_facts":
            data = self.facts_preview(viewer, identity)
            return (
                data,
                data["name"],
                (f"Frame square {data['frame_cell']}. Submit current facts for GM review."),
                [("propose", "Submit for review", *facts.setup_fields(data))],
            )
        if kind == "gorgon_core":
            cores = self.gorgons.cores(viewer)
            for row in cores["gorgons"]:
                if row["token"] == identity:
                    return (
                        {"revision": cores["game_revision"], "actor": row},
                        "Expose Core · " + row["label"],
                        "Recorded weakness · " + row["weakness"],
                        [
                            (
                                "expose",
                                "Expose Core",
                                Field(
                                    "confirmed",
                                    "Has the recorded weakness occurred?",
                                    (("yes", "Yes, I confirm"),),
                                ),
                                Field("account", "Describe what happened", paragraph=True),
                            )
                        ],
                    )
        if kind == "leviathan_layers":
            data = self.layers.get(viewer, identity)
            if data["channel"] in self.rooms:
                return (
                    data,
                    data["label"],
                    "Raise two flesh layers to shield the Core.",
                    [
                        (
                            "protect",
                            "Raise flesh layers",
                            Field("outer", "First layer", paragraph=True),
                            Field("inner", "Second layer", paragraph=True),
                            Field("account", "Describe the action", paragraph=True),
                        )
                    ],
                )
        raise WorkflowError("Reopen an available Harpy or Gorgon record.")

    def write(self, viewer, key, kind, identity, data, operation, values):
        revision = data["revision"]
        if kind == "harpy_invite":
            cell = facts.cell(values["cell"])
            if cell is None:
                raise WorkflowError("Choose a known starting square.")
            return self.creation.invite(viewer, key, revision, int(values["controller"][0]), cell)
        if kind == "harpy_creation":
            draft = None if operation == "decline" else loadout(values)
            return self.creation.respond(viewer, key, identity, revision, draft)
        if kind == "harpy_facts":
            proposal = facts.setup_facts(data, data["ref"], values)
            return self.defeat.propose_runtime(viewer, key, revision, proposal)
        if kind == "gorgon_core":
            row = data["actor"]
            choice = Exposure.model_validate(
                {
                    "actor": row["ref"],
                    "source_sha256": row["source_sha256"],
                    "account": values["account"],
                    "weakness_confirmed": values["confirmed"] == ("yes",),
                }
            )
            return self.gorgons.expose(viewer, key, revision, choice)
        if kind == "leviathan_layers":
            return self.layers.protect(
                viewer,
                key,
                identity,
                revision,
                data["source_sha256"],
                (values["outer"], values["inner"]),
                values["account"],
            )
        raise WorkflowError("Choose a current Harpy or Gorgon record.")
