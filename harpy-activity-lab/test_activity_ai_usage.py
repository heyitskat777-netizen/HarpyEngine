"""Offline accounting, replay and silence in the reviewed Activity paths."""

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from threading import Event
from types import SimpleNamespace

import pytest
from activity_ai_bonds import ActivityAIBonds, StartingProposal
from activity_ai_budget import ActivityAIBudget
from activity_ai_trial import ActivityAITrial, ConnectionCheck
from activity_pilot_worker import Menu, PilotBinding, Selection, select
from test_director_observation import Clock
from test_ledger import ADMIN
from test_ledger import ledger as ledger
from test_m2_game import setup_game

from girlframe.ai.model_transport import ModelBudgetExhausted, ModelTimeout, ModelUnavailable
from girlframe.services.live_bonds import AIBondReply, LiveBondService


def test_shared_model_probe_and_usage_persist_once_per_attempt(tmp_path):
    path = tmp_path / "accounting.db"
    budget = ActivityAIBudget(path, 5)
    trial = ActivityAITrial(
        "north",
        None,
        "fixture",
        "inert",
        pilot_model="fixture",
        budget=budget,
    )
    object.__setattr__(trial, "_allowed", lambda: True)
    selection = {"models": trial.defaults(), "limits": trial.default_limits()}
    roles = trial._select_models(selection)
    client = trial._clients["fixture", 700]
    entered, release = Event(), Event()
    sent = []

    def post(request, timeout):
        sent.append(True)
        entered.set()
        assert release.wait(5)
        if len(sent) == 2:
            raise TimeoutError()
        return json.dumps(
            {
                "status": "completed",
                "output": [
                    {
                        "role": "assistant",
                        "type": "message",
                        "content": [{"type": "output_text", "text": '{"status":"ok"}'}],
                    }
                ],
                "usage": {
                    "input_tokens": 3000,
                    "output_tokens": 100,
                    "input_tokens_details": {
                        "cached_tokens": 1024,
                        "cache_write_tokens": 1200,
                        "cache_write_tokens_details": {"ttl_30m_tokens": 1200, "ttl_12h_tokens": 0},
                    },
                    "output_tokens_details": {"reasoning_tokens": 70},
                },
            }
        ).encode()

    client._post = post
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(trial.check, "handler", "first")
        assert entered.wait(5)
        try:
            assert trial.check("pilot", "joined") == "checking"
            assert trial.status()["tokens_today"]["input_tokens"] is None
        finally:
            release.set()
        assert first.result() == trial.check("pilot", "joined") == "ok"
    assert len(sent) == 1
    with pytest.raises(ModelTimeout):
        roles["pilot"].generate("private", {"heard": "PRIVATE_CANARY"}, ConnectionCheck)
    trial._select_models(selection | {"models": trial.defaults() | {"pilot": None}})
    with pytest.raises(ModelUnavailable, match="settings changed"):
        roles["pilot"].generate("private", {}, ConnectionCheck)
    reopened = ActivityAIBudget(path, 5)
    assert len(sent) == reopened.used("north") == 2
    assert reopened.tokens_today("south")["tracked_attempts"] == 0
    assert reopened.tokens_today("north") == {
        "tracked_attempts": 2,
        "reported_usage_calls": 1,
        "input_tokens": 3000,
        "output_tokens": 100,
        "cached_tokens": 1024,
        "cache_write_tokens": 1200,
        "ttl_30m_tokens": 1200,
        "ttl_12h_tokens": 0,
        "reasoning_tokens": 70,
        "cached_calls": 1,
        "write_calls": 1,
        "split_calls": 1,
        "reasoning_calls": 1,
    }
    with closing(sqlite3.connect(path)) as db:
        assert db.execute(
            "SELECT role, status FROM ai_provider_attempts ORDER BY rowid"
        ).fetchall() == [("handler", "ok"), ("pilot", "timeout")]
        assert "PRIVATE_CANARY" not in str(
            db.execute("SELECT * FROM ai_provider_attempts").fetchall()
        )


def test_only_forced_wait_skips_the_chooser():
    sent = []

    def choose(menu):
        sent.append(menu.scope_key)
        return Selection(scope_key=menu.scope_key, choice="SAY", text="I can take watch.")

    binding = PilotBinding(None, "scene", None, choose)
    menu = Menu(scope_key="one", stage="cue", heard="Anyone?", choices=("WAIT",))
    assert select(binding, menu) == Selection(scope_key="one", choice="WAIT")
    assert not sent
    assert select(binding, menu.model_copy(update={"choices": ("WAIT", "SAY")})).choice == "SAY"
    assert sent == ["one"]

    def sealed(menu):
        raise ModelUnavailable("Owner exchange required")

    with pytest.raises(ModelUnavailable, match="Owner exchange required"):
        select(replace(binding, authorize=lambda _: None, choose=sealed), menu)


def test_enrolled_ledger_keeps_original_schema_and_cap(tmp_path, monkeypatch):
    path = tmp_path / "owner.db"
    with closing(sqlite3.connect(path)) as db:
        db.execute(
            "CREATE TABLE ai_daily_attempts "
            "(day TEXT, campaign TEXT, attempts INTEGER, PRIMARY KEY(day, campaign))"
        )
    monkeypatch.setenv("HARPY_ACTIVITY_ACCOUNTING_ROOT", str(tmp_path))
    budget = ActivityAIBudget(path, 2)
    identity = budget.reserve("north", 1, role="pilot", task="proposal", model="fixture")
    budget.finish(identity, "completed", None)
    assert identity is None and budget.tokens_today("north") is None
    assert budget.used("north") == 1
    with pytest.raises(ModelBudgetExhausted):
        budget.reserve("north", 1)
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall() == [
            ("ai_daily_attempts",)
        ]


def test_automatic_bond_timeout_holds_same_evidence_across_worker_restart(ledger, monkeypatch):
    game, *_ = setup_game(ledger)
    clock = Clock()
    game.store.clock = clock
    sent = []
    packet = {"evidence": 1}

    def timeout(*args):
        sent.append(True)
        raise ModelTimeout("offline", status="timeout")

    live = LiveBondService(game)
    viewer = replace(ADMIN, ai_pilot=True)
    setup = SimpleNamespace(store=game.store, bonds=None, live_bonds=live)
    trial = SimpleNamespace(generate_pilot_bond=timeout)
    # Supply a synthetic scoped packet. Exercise the native journal and claim checks.
    monkeypatch.setattr(live, "_recommendation_context", lambda *_: ("confirmation", packet))
    for i in range(2):
        worker = ActivityAIBonds(setup, trial, None, None, None, None)
        attempted, result = worker._generate(
            viewer, lambda _: None, "proposal", "fixture", packet, StartingProposal
        )
        assert attempted == (i == 0) and result is None
        assert live.recommend(viewer, str(i), "request", timeout)["ai_status"] == "unavailable"
        clock.now += 121
    assert len(sent) == 2
    packet["evidence"] = 2

    def changed(_):
        sent.append(True)
        return AIBondReply(stance="wait", text="I need time.")

    assert live.recommend(viewer, "changed", "request", changed)["ai_status"] == "ready"
    assert live.recommend(viewer, "unchanged", "request", changed)["ai_status"] == "ready"
    assert len(sent) == 3
