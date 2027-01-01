"""BETA comparison and private observer checks. No network or real campaigns."""

import json
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import pytest
import rehearse
from rehearsal_rooms import Rooms
from rehearsal_watch import Run, Seat, read_runs


@pytest.fixture
def scenario():
    return json.loads((Path(__file__).with_name("rehearsal-rime.json")).read_bytes())


def record(folder):
    return Run(
        folder,
        "Test",
        "Simulation",
        "offline",
        [
            Seat(name=x, role="test", control="table")
            for x in ("WREN", "EMBER", "Anwen", "Table", "Director")
        ],
    )


def test_runner_schedules_and_settles(tmp_path, scenario, capsys):
    run = record(tmp_path)
    h, d = (rehearse.Replay(scenario["simulated"][key]) for key in ("handler", "director"))
    rehearse.execute(scenario, h, d, run)
    run.finish("Complete", 0, "0")
    assert json.loads(capsys.readouterr().out.splitlines()[-1])["statuses"] == ["fulfilled"] * 2
    snapshot = read_runs(tmp_path)[0]
    assert snapshot["status"] == "Complete"
    assert "private_plan" not in str(snapshot)
    assert "the notebook" not in str(snapshot["seats"])
    assert [r["intensity"] for r in snapshot["timeline"] if r["actor"] == "Table"] == [
        5,
        5,
        3,
        7,
        7,
        5,
        9,
        9,
        2,
    ]
    assert not any(r["actor"] == "Anwen" and r["intensity"] == 2 for r in snapshot["timeline"])


def test_busy_does_not_leak_or_double_book(tmp_path, scenario):
    rows = scenario["simulated"]["handler"]
    other = {"choice": "REPLY", "line": "I'll return your notebook at the next quiet break."}
    seen = []

    class Chooser(rehearse.Replay):
        def generate(self, rules, packet, contract, **kw):
            seen.append((rules, packet))
            return super().generate(rules, packet, contract, **kw)

    rooms = Rooms(scenario["01"]["characters"], "", Chooser([rows[1], other]), record(tmp_path))
    rooms.answer("Intro", "WREN", scenario["01"]["finalized_intro"][1]["statement"])
    with pytest.raises(ValueError, match="Held"):
        rooms.answer("Intro", "EMBER", "Can we do that at the next quiet break?")
    rules, packet = seen[-1]
    assert "negotiate" in rules
    assert "pipes" not in str(packet) and "promises" not in packet
    assert rooms.db.execute("SELECT count(*) FROM handler_promises").fetchone()[0] == 1
    rooms.db.close()


def test_competing_legacy_deadlines_wait_and_recovery(tmp_path, scenario):
    rows = scenario["simulated"]["handler"]
    seen = []

    class Chooser(rehearse.Replay):
        def generate(self, rules, packet, contract, **kw):
            seen.append((rules, packet))
            return super().generate(rules, packet, contract, **kw)

    for k in ("commitment", "line"):
        rows[3][k] = rows[3][k].replace("at a quiet", "at the next quiet")
    provider = Chooser([rows[1], rows[3], {"choice": "WAIT", "line": ""}, rows[5], rows[4]])
    rooms = Rooms(scenario["01"]["characters"], "", provider, record(tmp_path))
    rooms.answer("Intro", "WREN", scenario["01"]["finalized_intro"][1]["statement"])
    # Previously there was no capacity check when accepting the second promise.
    with patch.object(rooms, "_busy", return_value=False):
        rooms.answer("Intro", "EMBER", "Return the notebook at the next quiet break.")
    assert rooms.quiet("one", 3) is None
    count = rooms.db.execute("SELECT count(*) FROM handler_missed_breaks").fetchone()[0]
    assert count == 2
    assert rooms.quiet("two", 4)[0] == "EMBER"
    assert rooms.quiet("three", 4)[0] == "WREN"
    assert "eligible break passed" in seen[-1][0]
    assert "pipes" not in str(seen[-2][1])
    rooms.db.close()


def test_no_repeat_or_false_credit(tmp_path, scenario):
    rows = scenario["simulated"]["handler"]
    provider = rehearse.Replay([rows[3], rows[1], {"choice": "WAIT", "line": ""}, rows[4], rows[5]])
    rooms = Rooms(scenario["01"]["characters"], "", provider, record(tmp_path))
    rooms.answer("Intro", "EMBER", "Return the notebook at a quiet break.")
    rooms.answer("Intro", "WREN", scenario["01"]["finalized_intro"][1]["statement"])
    assert rooms.quiet("one", 3) is None
    assert rooms.quiet("two", 4)[0] == "WREN"
    assert rooms.quiet("three", 4)[0] == "EMBER"
    assert rooms.quiet("four", 2) is None
    assert [
        row[0] for row in rooms.db.execute("SELECT status FROM handler_promises ORDER BY reply")
    ] == ["open", "fulfilled"]
    rooms.db.close()


def test_parallel_runs_have_isolated_live_seats(tmp_path):
    one, two = record(tmp_path), record(tmp_path)
    one.turn("Dock", "WREN", 7)
    two.turn("Gate", "EMBER", 5)
    first = {r["id"]: r for r in read_runs(tmp_path)}
    assert first[one.item.id]["active"] == "WREN"
    assert first[two.item.id]["active"] == "EMBER"
    one.shared("</script>pilot line")
    one.finish("Held", 0, "0")
    assert "</script>pilot line" not in (tmp_path / "Private Rehearsal.html").read_text()
    latest = {r["id"]: r for r in read_runs(tmp_path)}
    assert latest[two.item.id]["timeline"] == []
    assert latest[one.item.id]["timeline"][0]["public"] == "</script>pilot line"
    with pytest.raises(ValueError):
        one.turn("Again", "WREN")


def test_live_rate_breakdown():
    rates = rehearse.rates("8,1,40,10,18")
    usage = dict(
        input_tokens_calls=1,
        output_tokens_calls=1,
        cached_tokens_calls=1,
        cache_write_tokens_calls=1,
        input_tokens=3358,
        cached_tokens=0,
        output_tokens=3199,
        cache_write_tokens=3355,
        ttl_30m_tokens=3355,
        ttl_12h_tokens=0,
    )
    assert Decimal(rehearse.account(usage, rates)) == Decimal("0.161534")
    del usage["ttl_30m_tokens"]
    assert rehearse.account(usage, rates) is None


def test_refuses_stale_beta_before_spending(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    monkeypatch.setattr(rehearse, "ROOT", tmp_path)
    results = iter(["a" * 40, "", "b" * 40 + " refs/heads/beta/releases"])
    monkeypatch.setattr(rehearse.subprocess, "check_output", lambda *a, **kw: next(results))
    with pytest.raises(ValueError, match="Update to the current"):
        rehearse.checkout(True)


def test_archive_idempotent_and_cannot_replace_live_run(tmp_path):
    source = tmp_path / "archived.json"
    original = record(tmp_path)
    archive = original.item.model_dump()
    archive.update(status="Archive", mode="Archive · API")
    source.write_text(json.dumps([archive]))
    with pytest.raises(ValueError, match="Conflicting"):
        rehearse.import_archive(tmp_path, source)
    archive.update(id="a" * 32)
    source.write_text(json.dumps([archive]))
    for _ in range(2):
        rehearse.import_archive(tmp_path, source)
    assert len(read_runs(tmp_path)) == 2


def test_return_to_orr_recalls_only_the_original_speakers_authorized_line(tmp_path, scenario):
    seen = []

    class Chooser(rehearse.Replay):
        def generate(self, rules, packet, contract, **kw):
            seen.append(packet)
            return super().generate(rules, packet, contract, **kw)

    original = "Orr left the lantern under the stairs."
    other = "Orr keeps the lantern key in a boot."
    unrelated = [f"My shift ended at {number}." for number in range(5)]
    decisions = [{"choice": "SAY", "line": text} for text in (original, other, *unrelated)]
    provider = Chooser(decisions + [{"choice": "WAIT", "line": ""}] * 2)
    rooms = Rooms(scenario["01"]["characters"], "", provider, record(tmp_path))
    rooms.answer("Clinic", "WREN", "I found a light.")
    rooms.answer("Clinic", "EMBER", "I found a key.")
    for number in range(5):
        rooms.answer("Mess", "WREN", f"Shift {number} is over.")
    cue = "Where did Orr leave the lantern?"
    assert rooms.answer("Yard", "WREN", cue) == ""
    assert seen[-1]["earlier_replies"] == (original,)
    assert other not in str(seen[-1]) and "shift" not in str(seen[-1])
    rooms.policy.withdrawn = lambda c, scene: scene == "Clinic"
    assert rooms.answer("Yard", "WREN", cue) == ""
    assert "earlier_replies" not in seen[-1]
    assert rooms.quiet("Empty room", 2) is None
    assert len(seen) == 9
    rooms.db.close()
