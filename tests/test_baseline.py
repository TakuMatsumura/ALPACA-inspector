"""A30. Compact indexes preserve comparison history and cannot grant evidence."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from vicugna_inspector import baseline, cli, plans, results, trials


def run(*args, code=0):
    assert cli.main([str(a) for a in args]) == code


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "target"
    root.mkdir()
    (root / "guide.md").write_bytes(b"# Site\n")
    draft = save(
        tmp_path / "plan.json",
        {
            "id": "doc",
            "schema": plans.PLAN,
            "root": "target",
            "checks": [
                {
                    "id": "S",
                    "rule": "heading.exists",
                    "source": {"path": "guide.md", "heading": "Site"},
                },
                {"id": "T", "rule": "test", "format": "generic", "test": "task"},
                {"id": "U", "rule": "test", "format": "generic", "test": "other"},
            ],
        },
    )
    lock = tmp_path / "fixed.json"
    run("lock", draft, "--out", lock)
    fixed = load(lock)
    record = save(
        tmp_path / "record.json",
        {
            "schema": "vicugna-inspector.results/v1",
            "target": fixed["target"],
            "plan_hash": fixed["plan_hash"],
            "language": "go",
            "source": "sample-runner",
            "run_id": "no-history-transfer",
            "attempt": 1,
            "timestamp": "2026-12-10T00:00:00+00:00",
            "results": [{"test": "task", "result": "success"}],
        },
    )
    run("check", lock, "--out", tmp_path / "first", "--results", record, "--save-baseline", code=1)
    return lock, tmp_path / "first/baseline.json"


def test_index_cannot_supply_prior_success(project, tmp_path):
    lock, index = project
    data = load(index)
    assert data["schema"] == baseline.SCHEMA
    assert "no-history-transfer" not in json.dumps(data)
    assert all(not {"accepted", "excluded", "next"} & item.keys() for item in data["items"])
    for name, source in [("compact", index), ("complete", index.with_name("report.json"))]:
        run("check", lock, "--out", tmp_path / name, "--incremental", "--previous", source, code=1)
    current = load(tmp_path / "compact/report.json")
    assert current == load(tmp_path / "complete/report.json")
    assert current["impact"]["reused"] == ["S"]
    assert current["coverage"] == {"satisfied": 1, "required": 3}
    assert current["changes"]["new"] == ["T"]
    assert current["changes"]["ongoing"] == ["U"]
    assert current["items"][1]["reasons"] == ["NO_RECORD"]


def test_index_retains_removed_obligation_across_rechecks(project, tmp_path):
    _, index = project
    draft = tmp_path / "plan.json"
    plan = load(draft)
    plan["checks"].pop()
    save(draft, plan)
    recent = tmp_path / "new.json"
    run("lock", draft, "--out", recent)
    for stage in ("second", "third"):
        output = tmp_path / stage
        run("check", recent, "--out", output, "--previous", index, "--save-baseline", code=1)
        index = output / "baseline.json"
        assert load(output / "report.json")["changes"]["retired"] == ["U"]
        assert load(index)["changes"]["retired_items"][0]["id"] == "U"


def test_index_must_be_local_and_intact(project, tmp_path):
    lock, index = project
    old = load(index)
    old["items"][0]["state"] = "mismatch"
    save(index, old)
    run("check", lock, "--previous", index, "--incremental", "--out", tmp_path / "bad", code=2)
    assert not (tmp_path / "bad").exists()
    run("check", lock, "--shared", "--save-baseline", "--out", tmp_path / "public", code=2)
    assert not (tmp_path / "public").exists()
    run("check", lock, "--save-baseline", code=2)
    out = tmp_path / "existing"
    out.mkdir()
    save(out / "baseline.json", {"keep": True})
    run("check", lock, "--save-baseline", "--out", out, code=2)
    assert load(out / "baseline.json") == {"keep": True}
    assert not (out / "report.json").exists()


def test_aggregate_expansion_and_trial_pair_limits(project, monkeypatch):
    lock, _ = project
    record = lock.with_name("record.json")
    batch = results.load([record])
    assert len(batch) == 1
    monkeypatch.setattr(results, "_BUDGET", len(json.dumps(batch[0])) + 2)
    assert len(results.load([record])) == 1
    with pytest.raises(ValueError, match="budget"):
        results.load([record, record])
    monkeypatch.setattr(trials, "_MAX_PAIRS", 1)
    with pytest.raises(ValueError, match="comparison limit"):
        trials.evaluate([{"test": "task", "scope": s} for s in ("web", "api")], batch, "", "")


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux resource counters")
def test_quick_benchmark_is_not_accepted_as_a30(tmp_path):
    import os

    if len(os.sched_getaffinity(0)) < 4:
        pytest.skip("Benchmark requires four CPUs")
    script = Path(__file__).resolve().parents[1] / "tools/benchmark.py"
    output = tmp_path / "result.json"
    subprocess.run([sys.executable, script, output, "--quick"], check=True)
    result = load(output)
    assert result["within_check_targets"] is None
    assert (result["files"], result["records"]) == (100, 1000)
    row = result["measurements"][0]
    assert row["full"]["digest"] == row["incremental"]["digest"]
