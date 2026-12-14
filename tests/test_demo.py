"""Black-box acceptance of the public examples against the M0 reference."""

import hashlib
import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
EXPECTED = json.loads((EXAMPLES / "expected.json").read_text(encoding="utf-8"))
BOOKING = EXPECTED["booking"]
CLI = [sys.executable, "-m", "vicugna_inspector"]


def replay(output, *options):
    subprocess.run([sys.executable, EXAMPLES / "demo.py", output, *options], check=True)
    return output


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    return replay(tmp_path_factory.mktemp("vicugna") / "予約 demo")


def report(directory):
    return json.loads((directory / "report.json").read_text(encoding="utf-8"))


def by_id(result):
    return {item["id"]: item for item in result["items"]}


def test_a04_standalone_guide(demo):
    guide = report(demo / "guide")
    assert guide.get("coverage") == EXPECTED["guide"]["coverage"]
    assert not guide["manifest"]["git"]
    reference, placeholder = guide["manifest"]["findings"]
    assert reference["kind"] == "reference"
    assert reference["reference"] == "appendix-1.pdf"
    assert reference["status"] == "out_of_scope"
    assert reference["line"] == EXPECTED["guide"]["reference_line"]
    assert placeholder["kind"] == "placeholder"
    assert placeholder["line"] == EXPECTED["guide"]["placeholder_line"]
    assert "計画なし" in (demo / "guide/report.html").read_text(encoding="utf-8")


def test_a09_trace_to_rejected_evidence(demo):
    result = report(demo / "initial")
    assert result["unmapped"] == ["R03"]
    for item_id in ("T10", "T11"):
        item = by_id(result)[item_id]
        assert item["links"] == ["R02", "D02", "booking/service.py"]
        assert item["excluded"][0]["reason"] == "WRONG_TARGET"
        assert item["excluded"][0]["target"] != result["target"]


@pytest.mark.parametrize("phase", ["initial", "final"])
def test_a10_independent_signals(demo, phase):
    result = report(demo / phase)
    assert result["provenance"] == BOOKING["provenance"]
    assert result["approval"]["state"] == BOOKING["approval"]
    assert result["approval"]["source"] == "demo-workflow"
    expected = BOOKING[phase]
    assert result["submitted_successes"] == expected["submitted_successes"]
    assert result["coverage"] == expected["coverage"]
    html = (demo / phase / "report.html").read_text(encoding="utf-8")
    assert "出所未検証" in html and "正式承認待ち" in html
    assert ("9/12" if phase == "initial" else "12/12") in html
    assert f"提出成功記録 {expected['submitted_successes']}件" in html


def test_a11_exclusions_and_recovery(demo):
    result = report(demo / "initial")
    items = by_id(result)
    assert len(items["T09"]["accepted"]) == 1
    assert items["T09"]["next"]["action"] == "none"
    assert sorted(k for k, v in items.items() if v["state"] != "satisfied") == BOOKING["missing"]
    for item_id in BOOKING["rerun"]:
        assert items[item_id]["next"]["action"] == "rerun"
        assert items[item_id]["next"]["target"] == result["target"]
    for item_id in BOOKING["recover_first"]:
        assert items[item_id]["next"]["action"] == "collect"
        assert "NO_RECORD" in items[item_id]["reasons"]


def test_a12_recheck_retains_history(demo):
    before, after = (report(demo / phase) for phase in ("initial", "final"))
    assert before["target"] == after["target"]
    assert after["changes"]["resolved"] == BOOKING["missing"]
    assert not after["changes"]["ongoing"]
    for item_id, reason in BOOKING["excluded"].items():
        excluded = by_id(before)[item_id]["excluded"]
        assert [record["reason"] for record in excluded] == [reason]
        assert by_id(after)[item_id]["excluded"] == excluded
    assert all(item["state"] == "satisfied" for item in after["items"])


def test_a13_suite_cannot_add_separate_runs(tmp_path):
    demo = replay(tmp_path / "suite", "--suite")
    for phase in ("initial", "final"):
        result = report(demo / phase)
        assert result["coverage"] == BOOKING["initial"]["coverage"]
        missing = [item for item in result["items"] if item["state"] != "satisfied"]
        assert sorted(item["id"] for item in missing) == BOOKING["missing"]
        assert all(item["next"]["action"] == "rerun_suite" for item in missing)


def run_sample(locked, name):
    # The test harness runs only the trusted public example, never user input.
    demo = locked.parent
    lock = json.loads(locked.read_text(encoding="utf-8"))
    xml = demo / f"{name}.xml"
    selected = [check["test"].replace("::", ".py::", 1) for check in lock["plan"]["checks"]]
    start = datetime.now(UTC).isoformat()
    subprocess.run(
        [
            sys.executable,
            "-B",
            "-m",
            "pytest",
            "--rootdir=.",
            "-p",
            "no:cacheprovider",
            "-q",
            "--junitxml",
            xml,
            *selected,
        ],
        cwd=demo / "target",
        env={**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"},
        check=True,
    )
    run = {
        "schema": "vicugna-inspector.run/v1",
        "target": lock["target"],
        "plan_hash": lock["plan_hash"],
        "run_id": name,
        "source": "pytest",
        "attempt": 1,
        "timestamp": start,
        "xml": xml.name,
        "sha256": hashlib.sha256(xml.read_bytes()).hexdigest(),
    }
    metadata = xml.with_suffix(".json")
    metadata.write_text(json.dumps(run), encoding="utf-8")
    return metadata


def test_a10_actual_sample_run_does_not_imply_approval(demo):
    locked = demo / "plan.lock.json"
    metadata = run_sample(locked, "actual")
    output = demo / "actual"
    subprocess.run(
        [
            *CLI,
            "check",
            locked,
            "--evidence",
            metadata,
            "--out",
            output,
        ],
        check=True,
    )
    result = report(output)
    assert result["coverage"] == BOOKING["final"]["coverage"]
    assert result["submitted_successes"] == 12
    assert result["provenance"] == "unverified"
    assert result["approval"]["state"] == "unknown"


def test_a05_smaller_plan_preserves_old_gaps(demo):
    plan = yaml.safe_load((demo / "plan.yaml").read_text(encoding="utf-8"))
    plan["checks"] = plan["checks"][:-3]
    plan["change_reason"] = "検査対象をT01〜T09に限定"
    draft = demo / "reduced.yaml"
    draft.write_text(yaml.safe_dump(plan), encoding="utf-8")
    locked = demo / "reduced.lock.json"
    subprocess.run([*CLI, "lock", draft, "--out", locked], check=True)

    base = [*CLI, "check", locked, "--previous", demo / "initial/report.json"]
    stale = demo / "stale"
    result = subprocess.run(
        [*base, "--evidence", demo / "current.json", "--out", stale], check=False
    )
    assert result.returncode == 1
    prior = report(stale)
    assert prior["coverage"] == {"satisfied": 0, "required": 9}
    assert all(item["reasons"] == ["WRONG_PLAN"] for item in prior["items"])

    # Run the nine remaining tests again under the reduced plan.
    fresh = demo / "fresh"
    metadata = run_sample(locked, "reduced-run")
    subprocess.run([*base, "--evidence", metadata, "--out", fresh], check=True)
    assert report(fresh)["coverage"] == {"satisfied": 9, "required": 9}
    for output in (stale, fresh):
        changes = report(output)["changes"]
        assert changes["removed"] == changes["previous_unresolved"] == BOOKING["missing"]
        assert changes["resolved"] == []
        assert changes["reason"] == plan["change_reason"]
        assert "計画の縮小あり" in (output / "report.html").read_text(encoding="utf-8")
