"""Role-scoped scene starts and saved choices through the same human Activity adapter."""

import mission_lab  # noqa: F401
import pytest
from scene_archetypes import SceneArchetypes, archetype_inventory
from test_handler_creation import agree, complete, ready, save
from test_ledger import ADMIN, OTHER, PLAYER
from test_ledger import ledger as ledger
from test_m2_game import Dice, Gateway, answer, state, tick
from test_trainer_phrases import create_trainer

from girlframe.delivery.m2_worker import GameWorker
from girlframe.engine.m3_handler_character import BOOK_RULES
from girlframe.services.onboarding import WorkflowError

ROOM = ("synthetic", "Practice")


def setup_book(ledger, book):
    creation, game = ready(ledger)
    approval = ledger.policy.m3_approval
    ledger.policy = ledger.policy.model_copy(
        update=dict(
            m3_approval=approval.model_copy(update=dict(subsystems=approval.subsystems | {"plays"}))
        )
    )
    save(creation, complete(creation, book))
    agree(creation)
    preview = creation.view(ADMIN)
    creation.activate(ADMIN, "start-book", preview["revision"], state(game).revision, True)
    return game


def cards(adapter, who):
    return adapter.view(who, ROOM, handler=who == ADMIN)


def payload(card, **values):
    return dict(
        id=card["id"],
        action=card["action"],
        room=card["room"],
        revision=card["revision"],
        answer=dict(operation=card["operations"][0]["id"], values=values),
    )


def choose(card, **answer):
    choice = card["native_signature"]["signatures"]["choices"][0]
    return payload(
        card,
        action="signature-response",
        id=choice["id"],
        revision=choice["revision"],
        answer=answer,
    )


@pytest.mark.parametrize("book", BOOK_RULES)
def test_active_book_is_private_and_complete(ledger, book):
    game = setup_book(ledger, book)
    canon = state(game)
    record = archetype_inventory(game, ADMIN, canon, None)
    assert record["archetype"] == book
    assert {x["title"] for x in record["archetype_plays"]} == {r.title for r in BOOK_RULES[book]}
    assert not archetype_inventory(game, OTHER, canon, None)
    assert not SceneArchetypes(game, 900).view(ADMIN, ROOM, handler=False)


def test_only_original_advocate_pair_sees_the_answer(ledger):
    game = setup_book(ledger, "Advocate")
    adapter = SceneArchetypes(game, 900)
    assert not cards(adapter, ADMIN)
    game.leave_scene(OTHER, "quiet", 900)
    (ask,) = cards(adapter, ADMIN)
    request = payload(ask, question="What did the operator hear?", order="silence")
    with pytest.raises(WorkflowError):
        adapter.perform(PLAYER, "wrong-ask", request)
    result = adapter.perform(ADMIN, "ask", request)
    assert adapter.perform(ADMIN, "ask", request) == result
    assert not cards(adapter, OTHER)
    (reply,) = cards(adapter, PLAYER)
    assert reply["assigned"]
    assert reply == cards(adapter, PLAYER)[0]
    response = payload(
        reply,
        action="advocate-answer",
        text="The west beacon.",
        id=result["id"],
        revision=reply["revision"],
    )
    with pytest.raises(WorkflowError):
        adapter.perform(OTHER, "wrong-reply", response)
    adapter.perform(PLAYER, "reply", response)
    (issue,) = cards(adapter, ADMIN)
    assert "The west beacon." in str(issue)
    assert not cards(adapter, OTHER)
    with pytest.raises(WorkflowError):
        SceneArchetypes(game, 901).perform(ADMIN, "wrong-place", request)
    adapter.perform(
        ADMIN,
        "issue",
        payload(
            issue,
            action="advocate-issue",
            id=result["id"],
            revision=issue["revision"],
            message="",
            tag="Discreet",
        ),
    )


def test_frantic_roll_does_not_repeat_and_only_the_chooser_can_act(ledger):
    game = setup_book(ledger, "Frantic")
    game.dice = Dice((5, 6))
    adapter = SceneArchetypes(game, 900)
    (start,) = cards(adapter, ADMIN)
    request = payload(start, account="The final comms link goes quiet.")
    receipt = adapter.perform(ADMIN, "break-down", request)
    assert adapter.perform(ADMIN, "break-down", request) == receipt
    assert game.dice.calls == 1
    (effect,) = cards(adapter, ADMIN)
    assert effect["native_signature"]["frantic"][0]["total"] == receipt["total"]
    assert not cards(adapter, PLAYER)
    assert not cards(adapter, OTHER)


def test_mistress_reward_follows_immediate_obedience(ledger):
    game = setup_book(ledger, "Mistress")
    adapter = SceneArchetypes(game, 900)
    assert not cards(adapter, ADMIN)
    game.issue_order(ADMIN, "order", 900, 3, "Check the lamp.")
    tick(GameWorker(game), Gateway(), 3)
    answer(game, OTHER, "order_response", options=("immediate",))
    (offer,) = cards(adapter, ADMIN)
    assert offer["instruction"] == "Catch More Flies With Honey"
    assert not cards(adapter, PLAYER)
    with pytest.raises(WorkflowError):
        adapter.perform(OTHER, "wrong", choose(offer, options=["raise_status"]))
    adapter.perform(ADMIN, "reward", choose(offer, options=["raise_status"]))
    (reply,) = cards(adapter, OTHER)
    assert reply == cards(adapter, OTHER)[0]
    assert not cards(adapter, PLAYER)
    adapter.perform(OTHER, "accept", choose(reply, flag=True))


def test_installed_phrase_and_each_response_stay_with_the_speaker(ledger):
    _, game = ready(ledger)
    create_trainer(ledger, start_with_speak=True)
    adapter = SceneArchetypes(game, 900)
    (phrase,) = cards(adapter, ADMIN)
    request = payload(
        phrase,
        action="conditioning-order",
        id=phrase["native_signature"]["original"],
        revision=phrase["revision"],
        target="3",
        phrase="speak",
        text="What did you find?",
        counterpart=None,
        actor=None,
    )
    receipt = adapter.perform(ADMIN, "phrase", request)
    tick(GameWorker(game), Gateway(), 5)
    (order,) = cards(adapter, OTHER)
    adapter.perform(OTHER, "obey", choose(order, options=["immediate"]))
    (speak,) = cards(adapter, OTHER)
    adapter.perform(OTHER, "speak", choose(speak, text="A second signal."))
    (heard,) = cards(adapter, ADMIN)
    assert "A second signal." in str(heard)
    assert not any(x["assigned"] for x in cards(adapter, PLAYER))
    adapter.perform(ADMIN, "heard", choose(heard, flag=True))
    assert game.inspect(OTHER, receipt["action_id"])["state"] == "complete"


def test_crisis_needs_an_original_tag_and_an_unused_slot(ledger):
    from test_frantic_crisis import create_frantic, gain_tag
    from test_strain_effect_service import pending

    from girlframe.services.m3_handler_plays import HandlerPlayService

    _, game, _, _ = pending(ledger, before_period=lambda _: create_frantic(ledger))
    adapter = SceneArchetypes(game, 900)

    def crises(viewer):
        return [
            card
            for card in cards(adapter, viewer)
            if card["instruction"].startswith("Crisis Management")
        ]

    assert not crises(ADMIN)
    event = gain_tag(game, HandlerPlayService(ledger), 1)
    (card,) = crises(ADMIN)
    assert card["assigned"] and card["id"].endswith(event.id)
    assert not crises(PLAYER)
    assert not crises(OTHER)
    request = payload(card, consequence="raise_first:budget")
    with pytest.raises(WorkflowError):
        adapter.perform(OTHER, "foreign", request)
    saved = adapter.perform(ADMIN, "raise", request)
    assert saved == adapter.perform(ADMIN, "raise", request)
    assert not crises(ADMIN)
    assert state(game).strain.levels["budget"] == "high"
    gain_tag(game, HandlerPlayService(ledger), 2)
    (again,) = crises(ADMIN)
    assert "raise_first" not in str(again)
    assert "raise_second:budget" not in str(again)


def test_dogrunner_delegate_requires_original_separate_controller(ledger):
    from girlframe.engine.m3_actor_bonds import current_ref
    from girlframe.services.m3_handler_plays import HandlerPlayService

    game = setup_book(ledger, "Dogrunner")
    service = HandlerPlayService(ledger)
    before = state(game)
    actual = current_ref(before, OTHER.user_id)
    target = current_ref(before, PLAYER.user_id)
    draft = service.start(ADMIN, "one-delegate", before.revision, (target,), dress_scene=900)
    choices = service.get(ADMIN, draft["id"])["executors"]
    assert [candidate["token"] for candidate in choices] == [actual.token]
    game.leave_scene(OTHER, "delegate-leaves", 900)
    assert not service.get(ADMIN, draft["id"])["executors"]
