"""Native Harpy and Gorgon records through the Activity specialist forms."""

import pytest
from specialist_work import SpecialistWork
from test_cast_service import change
from test_harpy_defeat import ready as ready_defeat
from test_ledger import ADMIN, OTHER, PLAYER
from test_ledger import ledger as ledger
from test_m2_game import state
from test_specialist_work import file

from girlframe.engine.m2 import PlayInput
from girlframe.engine.m3_actor_bonds import current_ref
from girlframe.services.m3_actors import ActorService
from girlframe.services.m3_cast import CastService
from girlframe.services.m3_missions import MissionService
from girlframe.services.onboarding import WorkflowError


def test_standalone_harpy_defeat_leaves_unrelated_play_and_lock_intact(ledger):
    _, game, _, _, _, identity, _ = ready_defeat(ledger)
    cast = CastService(ActorService(MissionService(ledger)))
    change(cast, OTHER, "withdraw", current_ref(state(game), OTHER.user_id))
    game.bind_scene(ADMIN, "other-room", 901)
    for who in (OTHER, ADMIN):
        game.join_scene(who, f"join-other-{who.user_id}", 901)
    active = game.begin(
        OTHER,
        "unrelated-play",
        901,
        state(game).sheets["3"].revision,
        PlayInput(play="keep_your_head", context="Hold steady", trigger_confirmed=True, heat=0),
    )["action_id"]
    work = SpecialistWork(game, {900: ("relay", "Relay ward"), 901: ("east", "East")})
    draft = work.read(PLAYER, "harpy_defeat", identity)
    started = file(work, PLAYER, draft, "begin", confirm="yes")["action_id"]
    ledger.engine.dispose()
    with ledger.engine.connect() as c:
        assert game.lock(c, 901)["action_id"] == active
        assert game.lock(c, 900)["action_id"] == started
        assert game.action(c, started)["scene_id"] == game.scene(c, 900)["id"]
        assert game.action(c, active)["state"] == "acquiring"
    assert game.dice.calls == 0


def start_harpy_keep(game, heat=0):
    from scene_orders import SceneOrders

    orders = SceneOrders(game, 900)
    (scene,) = orders.view(PLAYER, ("relay", "Relay ward"))
    keep = next(x for x in scene["operations"] if x["id"] == "role_keep")
    role = keep["fields"][0]["options"][0][0]
    values = {"role": role, "context": "Hold steady", "heat": str(heat)}
    return orders.perform(
        PLAYER, "own-keep", scene | {"answer": {"operation": "role_keep", "values": values}}
    )["action_id"]


def test_standalone_harpy_defeat_cannot_replace_a_pending_play_in_its_scene(ledger):
    _, game, _, _, _, identity, _ = ready_defeat(ledger)
    active = start_harpy_keep(game, heat=7)
    work = SpecialistWork(game, {900: ("relay", "Relay ward")})
    with pytest.raises(WorkflowError, match="pending scene Play"):
        file(work, PLAYER, work.read(PLAYER, "harpy_defeat", identity), "begin", confirm="yes")
    with ledger.engine.connect() as c:
        assert game.lock(c, 900)["action_id"] == active
    assert game.dice.calls == 0


def approve(ledger, *rules):
    from girlframe.engine.m3_policy import Approval

    values = ledger.policy.m3_approval.model_dump()
    values.update(
        subsystems=values["subsystems"] | {"world", "plays"},
        activity_specialist_rules=frozenset(rules),
    )
    approval = Approval.model_validate(values)
    ledger.policy = ledger.policy.model_copy(update={"m3_approval": approval})


def card(work, viewer, kind):
    item = next(x for x in work.list(viewer)["work"] if x["kind"] == kind)
    return work.read(viewer, kind, item["id"])


def sheets(game, viewer):
    from test_alternate_initiative import activity

    with game.store.engine.connect() as c:
        scene = game.scene(c, 900)["id"]
    rows = activity(game, None).read(viewer, scene, "portrayal-sheets")["sheets"]
    return {x["actor"]["entity"]: x["native_record"] for x in rows if x.get("native_record")}


def test_invited_harpy_loadout_and_factual_review_reopen_on_original_sheet(ledger):
    from test_alternate_cast import cast_change
    from test_m2_game import Gateway, tick
    from test_world_service import ready

    from girlframe.delivery.m2_worker import GameWorker
    from girlframe.engine.m3_actor_state import ActorRef
    from girlframe.engine.m3_harpy_creation import FRAME_ASSETS, GIRL_ASSETS, RULE

    _, game = ready(ledger)
    work = SpecialistWork(game)
    approve(ledger)
    assert not any(x["kind"] == "harpy_invite" for x in work.list(ADMIN)["work"])
    approve(ledger, RULE)
    invite = card(work, ADMIN, "harpy_invite")
    with pytest.raises(WorkflowError):
        file(work, PLAYER, invite, "invite", controller="2", cell="0,0")
    original = state(game).sheets["2"]
    identity = file(work, ADMIN, invite, "invite", controller="2", cell="0,0")["id"]
    with pytest.raises(WorkflowError):
        work.read(OTHER, "harpy_creation", identity)
    draft = card(work, PLAYER, "harpy_creation")
    fields = {f["key"]: f for f in draft["operations"][0]["fields"]}
    values = {"name": "Indigo"}
    for family, entries, count in (("girl", GIRL_ASSETS, 3), ("frame", FRAME_ASSETS, 4)):
        for index, asset in enumerate(entries[:count], 1):
            key = f"{family}_{index}"
            assert [x[0] for x in fields[key]["options"]] == list(entries)
            values[key] = asset
            values[key + "_description"] = "Description of " + asset
    with pytest.raises(WorkflowError, match="different"):
        file(work, PLAYER, draft, "accept", **(values | {"girl_2": values["girl_1"]}))
    file(work, PLAYER, draft, "accept", **values)
    ledger.engine.dispose()
    work = SpecialistWork(game)
    initial = sheets(game, PLAYER)[identity]
    assert len(initial["assets"]) == 7 and "heat" not in initial and initial["setup"]
    proposal = file(
        work,
        PLAYER,
        card(work, PLAYER, "harpy_facts"),
        "propose",
        linked="yes",
        girl_cell="0,0",
        heat="2",
        identities="Free",
        shutdown="no",
        incapacitated="no",
        custody="free",
        account="The original pilot and Frame are linked.",
    )
    assert not state(game).native_harpies
    assert sheets(game, PLAYER)[identity]["setup"] == "Awaiting GM review"
    review = work.read(ADMIN, "harpy_setup", proposal["id"])
    with pytest.raises(WorkflowError):
        file(work, PLAYER, review, "review", allow="yes", account="Self approval")
    file(work, ADMIN, review, "review", allow="yes", account="The factual record matches.")
    ledger.engine.dispose()
    record = sheets(game, PLAYER)[identity]
    assert record["heat"] == 2 and record["piloting"]
    assert [a["name"] for a in record["assets"]] == [*GIRL_ASSETS[:3], *FRAME_ASSETS[:4]]
    assert all(a["description"] == "Description of " + a["name"] for a in record["assets"])
    assert identity not in sheets(game, OTHER)
    actor = ActorRef(kind="external_pilot", entity=identity)
    cast_change(game, PLAYER, actor, "join")
    action = start_harpy_keep(game)
    tick(GameWorker(game), Gateway(), 3)
    with ledger.engine.connect() as connection:
        data = game.action(connection, action)["data"]
    assert data["actor_basic"]["ref"] == actor.model_dump(mode="json")
    assert data["receipt"] and game.dice.calls == 1
    assert state(game).sheets["2"] == original


def test_leviathan_layers_recover_the_core_and_keep_owner_and_scene(ledger):
    from test_gorgon_runtime import gorgon_source

    from girlframe.engine.m3_leviathan import layers_clear
    from girlframe.services.m3_leviathan import RULE

    game, _, _, _, _ = gorgon_source(ledger, types=("leviathan",), exposed=True, begin=False)
    work = SpecialistWork(game, {900: ("relay", "Relay ward")})
    assert not any(x["kind"].startswith("leviathan_") for x in work.list(ADMIN)["work"])
    approve(ledger, RULE)
    influence = card(work, ADMIN, "leviathan_start")
    assert all(
        op["fields"][0]["options"] == [["give", "Give an obsessed Tag"]]
        for op in influence["operations"]
    )
    draft = card(work, ADMIN, "leviathan_layers")
    with pytest.raises(WorkflowError):
        work.read(PLAYER, draft["kind"], draft["id"])
    with pytest.raises(WorkflowError):
        SpecialistWork(game, {}).read(ADMIN, draft["kind"], draft["id"])
    evidence = dict(outer="Outer membrane", inner="Inner membrane", account="Wrap the Core.")
    result = file(work, ADMIN, draft, "protect", **evidence)
    ledger.engine.dispose()
    body = next(x for x in state(game).world.gorgons if x.id == "source-gorgon")
    assert not body.exposed and not layers_clear(body)
    assert list(body.flesh_layers) == result["layers"]
    assert body.flesh_layers_event == result["event"]
    assert [x.description for x in body.assets[-2:]] == ["Outer membrane", "Inner membrane"]
    with pytest.raises(WorkflowError):
        file(work, ADMIN, draft, "protect", **evidence)
    assert game.dice.calls == 0
    record = sheets(game, ADMIN)[body.id]
    assert record["flesh_layers"] == ["Flesh layer 1", "Flesh layer 2"]
    assert record["layers_clear"] is False
    assert body.id not in sheets(game, PLAYER)


def test_gorgon_contest_removes_harpy_weapon_and_leaves_defeat_with_owner(ledger):
    from test_gorgon_runtime import gorgon_source
    from test_m2_game import tick

    from girlframe.engine.m3_harpy_resources import assets
    from girlframe.services.m3_gorgon_play import RULES, GorgonPlayService

    game, worker, gateway, _, declaration = gorgon_source(
        ledger, target="actual-pitted-harpy", harpy=True, begin=False
    )
    approve(ledger, RULES["attack"])
    service = GorgonPlayService(game)
    assert service.preview(ADMIN, 900)["plays"] == ["attack"]
    original = state(game).sheets["2"]
    parent = service.begin(ADMIN, "contest", 900, state(game).revision, declaration)["action_id"]
    tick(worker, gateway, 3)
    work = SpecialistWork(game, {900: ("relay", "Relay ward")})
    defense = card(work, PLAYER, "gorgon_choice")
    file(work, PLAYER, defense, "answer", options=["actual-harpy-frame"], text="Parry with blade.")
    judge = card(work, ADMIN, "gorgon_choice")
    file(
        work,
        ADMIN,
        judge,
        "answer",
        options="attacker",
        text="The blade splinters.",
        **{"fields.asset": "actual-harpy-frame"},
    )
    ledger.engine.dispose()
    canon = state(game)
    assert canon.sheets["2"] == original
    assert [x.id for x in assets(canon, declaration.target)] == ["actual-harpy-girl"]
    record = sheets(game, PLAYER)[declaration.target.entity]
    assert [x["name"] for x in record["assets"] if x.get("destroyed")] == ["Actual Frame blade"]
    defeat = card(work, PLAYER, "harpy_defeat")
    with pytest.raises(WorkflowError):
        work.read(OTHER, "harpy_defeat", defeat["id"])
    child = file(work, PLAYER, defeat, "begin", confirm="yes")["action_id"]
    with ledger.engine.connect() as c:
        assert game.action(c, child)["parent_id"] == parent
        assert game.lock(c, 900)["action_id"] == parent
    assert game.dice.calls == 0


def test_intact_sentinel_shell_blocks_core_review_until_pierced(ledger):
    from test_gorgon_runtime import gorgon_source

    from girlframe.engine.m3_sentinel_shell import close
    from girlframe.engine.m3_world import damage_gorgon

    game, _, _, _, declaration = gorgon_source(
        ledger, types=("sentinel",), damaged=True, begin=False
    )
    actor = declaration.actor
    with ledger.transaction() as c:
        canon = state(game)
        canon.world, shell = close(canon.world, actor, "synthetic-shell")
        game.event(c, ADMIN.user_id, "raise-shell", "synthetic.shell", canon)
    work = SpecialistWork(game)
    assert not any(x["kind"] == "gorgon_core" for x in work.list(ADMIN)["work"])
    assert sheets(game, ADMIN)[actor.entity]["shell_intact"]
    with ledger.transaction() as c:
        canon = state(game)
        canon.world = damage_gorgon(canon.world, actor.entity, shell, indirect=False)
        game.event(c, ADMIN.user_id, "break-shell", "synthetic.damage", canon)
    draft = card(work, ADMIN, "gorgon_core")
    assert draft["id"] == actor.token
    with pytest.raises(WorkflowError):
        work.read(PLAYER, "gorgon_core", actor.token)
    with pytest.raises(WorkflowError):
        file(work, ADMIN, draft, "expose", account="No confirmation.")
    file(work, ADMIN, draft, "expose", confirmed="yes", account="The opening appears.")
    ledger.engine.dispose()
    body = next(x for x in state(game).world.gorgons if x.id == actor.entity)
    assert body.alive and body.exposed
    assert not sheets(game, ADMIN)[body.id]["shell_intact"]
    assert not any(x["kind"] == "gorgon_core" for x in work.list(ADMIN)["work"])
