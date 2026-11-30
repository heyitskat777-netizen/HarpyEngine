import json
from pathlib import Path

import pytest


@pytest.fixture
def regression(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from tools import full_regression

    return full_regression


def write_reports(directory, regression):
    inventory = sorted(f"tests/test_{i}.py::test_value" for i in range(100))
    for shard in range(regression.SHARDS):
        selected = [test for test in inventory if regression.bucket(test) == shard]
        record = {"sha": "a" * 40, "shard": shard, "inventory": inventory, "selected": selected}
        (directory / f"shard-{shard}.json").write_text(json.dumps(record), encoding="utf-8")
        (directory / f"shard-{shard}.xml").write_text(
            f'<testsuites><testsuite tests="{len(selected)}" failures="0" errors="0"/>'
            "</testsuites>",
            encoding="utf-8",
        )


def test_every_test_in_a_file_is_kept_together(regression):
    assert regression.bucket("tests/test_same.py::test_a") == regression.bucket(
        "tests/test_same.py::test_b"
    )


def test_complete_shards_pass(tmp_path, regression):
    write_reports(tmp_path, regression)
    regression.verify(tmp_path, "a" * 40)


@pytest.mark.parametrize("problem", ["missing", "wrong-sha", "short", "failing-report"])
def test_incomplete_or_untrusted_evidence_does_not_pass(tmp_path, problem, regression):
    write_reports(tmp_path, regression)
    record = tmp_path / "shard-0.json"
    report = tmp_path / "shard-0.xml"
    if problem == "missing":
        record.unlink()
    elif problem == "failing-report":
        report.write_text(
            '<testsuites><testsuite tests="0" failures="1" errors="0"/></testsuites>',
            encoding="utf-8",
        )
    else:
        value = json.loads(record.read_text(encoding="utf-8"))
        if problem == "wrong-sha":
            value["sha"] = "b" * 40
        else:
            value["selected"].pop()
        record.write_text(json.dumps(value), encoding="utf-8")
    with pytest.raises((FileNotFoundError, ValueError)):
        regression.verify(tmp_path, "a" * 40)
