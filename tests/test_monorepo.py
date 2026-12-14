"""Black-box verification of the offline multi-package demo and conservative fallback."""

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    script = Path(__file__).resolve().parents[1] / "examples/monorepo.py"
    output = tmp_path_factory.mktemp("monorepo") / "demo"
    subprocess.run([sys.executable, script, output], check=True)
    return output


def report(directory):
    return json.loads((directory / "report.json").read_text(encoding="utf-8"))


def test_a21_same_test_name_distinct_scopes(demo):
    result = report(demo / "packages")
    assert result["coverage"] == {"satisfied": 1, "required": 2}
    assert result["impact"]["dependencies"] == {
        "web": ["shared/guide.md"],
        "api": ["shared/guide.md"],
    }
    items = {i["scope"]: i for i in result["items"]}
    web, api = items["web"], items["api"]
    assert web["test"] == api["test"] == "reserve"
    assert web["id"] == api["id"] == "T01"
    assert web["state"] == "satisfied"
    assert api["state"] == "missing_evidence"
    assert api["next"]["action"] == "collect"
    assert not api["accepted"]
    assert api["excluded"][0]["reason"] == "WRONG_SCOPE"
    html = (demo / "packages/report.html").read_text(encoding="utf-8")
    assert all(s in html for s in ("1/2", "対象範囲違い", "範囲 web", "範囲 api"))


def test_a22_node_events_preserve_unknown(demo):
    result = report(demo / "language")
    assert result["coverage"] == {"satisfied": 1, "required": 3}
    items = {i["test"]: i for i in result["items"]}
    assert items["reserve"]["state"] == "satisfied"
    assert items["cancel"]["state"] == "mismatch"
    assert items["cancel"]["reasons"] == ["FAILURE"]
    retry = items["retry"]
    assert retry["state"] == "indeterminate"
    assert retry["reasons"] == ["UNKNOWN_RESULT"]
    assert not retry["accepted"]
    assert retry["excluded"][0]["result"] == "todo"
    assert "未知の結果" in (demo / "language/report.html").read_text(encoding="utf-8")


@pytest.mark.parametrize("stage", ["deleted", "modified", "rules", "unknown"])
def test_a23_same_as_full_inspection(demo, stage):
    candidate, full = report(demo / stage), report(demo / "full" / stage)
    assert full["impact"]["mode"] == "full"
    for field in ("items", "changes", "coverage", "provenance", "approval", "status"):
        assert candidate[field] == full[field]
    web = next(item for item in candidate["items"] if item["scope"] == "web")
    assert web["state"] == "missing_evidence"
    assert web["reasons"] == ["WRONG_TARGET"]


def test_a23_reverse_links_and_plan_revision(demo):
    deleted, modified, rules = (report(demo / stage) for stage in ("deleted", "modified", "rules"))
    assert deleted["impact"]["deleted"] == ["shared/appendix.md"]
    assert modified["impact"]["modified"] == ["shared/guide.md"]
    for result in (deleted, modified):
        impact = result["impact"]
        assert impact["mode"] == "incremental"
        assert {"shared/guide.md", "apps/api/index.md", "apps/web/index.md"} <= set(
            impact["affected"]
        )
        assert impact["packages"] == ["api", "web"]
        assert "POLICY" in impact["reused"]
        appendix = next(i for i in result["items"] if i["id"] == "APPENDIX")
        assert appendix["state"] == "mismatch"
        assert appendix["reasons"] == ["MISSING_FILE"]

    assert modified["target"] == rules["target"]
    assert modified["plan_hash"] != rules["plan_hash"]
    assert rules["impact"]["mode"] == "full"
    assert rules["impact"]["reason"] == "PLAN_CHANGED"
    before, after = [
        next(item for item in r["items"] if item["id"] == "TITLE") for r in (modified, rules)
    ]
    assert before["reasons"] == ["MISSING_HEADING"]
    assert after["state"] == "satisfied"


def test_a25_unknown_file_triggers_full_without_ci_changes(demo):
    result = report(demo / "unknown")
    impact = result["impact"]
    assert impact["added"] == ["unclassified.txt"]
    assert impact["mode"] == "full"
    assert impact["reason"] == "UNKNOWN_DEPENDENCY"
    assert not impact["reused"]
    baseline = report(demo / "baseline")
    for path in (".github/workflows/verify.yml", "merge-policy.json"):
        old, new = [
            next(f["sha256"] for f in r["manifest"]["files"] if f["path"] == path)
            for r in (baseline, result)
        ]
        assert old and old == new
        assert hashlib.sha256((demo / "target" / path).read_bytes()).hexdigest() == old


def test_a23_revised_mapping_invalidates_prior_result(demo, tmp_path):
    """Change only the external binding, retaining the same plan text and target."""
    cli = [sys.executable, "-m", "vicugna_inspector"]
    manifest = json.loads((demo / "language.lock.json").read_text(encoding="utf-8"))
    plan = manifest["plan"]
    plan.update(mapping="mapping.json", requirements=["R01"], checks=plan["checks"][:1])
    target = tmp_path / "target/apps/web"
    target.mkdir(parents=True)
    (target / "index.md").write_text("# Web\n", encoding="utf-8")
    (target / "booking.js").write_text("export const slots = [];\n", encoding="utf-8")
    shared = tmp_path / "target/shared"
    shared.mkdir()
    (shared / "guide.md").write_text("# Guide\n", encoding="utf-8")
    draft = tmp_path / "plan.json"
    draft.write_text(json.dumps(plan), encoding="utf-8")
    metadata = tmp_path / "node.json"
    previous = tmp_path / "D01"
    for design in ("D01", "D02"):
        binding = {
            "id": "R01",
            "design": design,
            "status": "confirmed",
            "source": {"path": "apps/web/index.md", "heading": "Web"},
            "implementation": ["apps/web/booking.js"],
            "tests": ["T01"],
        }
        mapping = {"schema": "vicugna-inspector.mapping/v1", "bindings": [binding]}
        (tmp_path / "mapping.json").write_text(json.dumps(mapping), encoding="utf-8")
        lock = tmp_path / f"{design}.lock.json"
        subprocess.run([*cli, "lock", draft, "--out", lock], check=True)
        check = [*cli, "check", lock, "--results", metadata]
        if design == "D01":
            snapshot = json.loads(lock.read_text(encoding="utf-8"))
            record = {
                "schema": "vicugna-inspector.results/v1",
                "target": snapshot["target"],
                "plan_hash": snapshot["plan_hash"],
                "source": "synthetic",
                "run_id": "mapping-01",
                "attempt": 1,
                "timestamp": "2026-12-15T10:00:00Z",
                "scope": "web",
                "language": "javascript",
                "results": [{"test": "reserve", "result": "success"}],
            }
            metadata.write_text(json.dumps(record), encoding="utf-8")
            subprocess.run([*check, "--out", previous], check=True)
        else:
            for mode, flags in (("full", []), ("fast", ["--incremental"])):
                result = subprocess.run(
                    [
                        *check,
                        "--previous",
                        previous / "report.json",
                        *flags,
                        "--out",
                        tmp_path / mode,
                    ],
                    check=False,
                )
                assert result.returncode == 1

    old, new, full = (report(tmp_path / folder) for folder in ("D01", "fast", "full"))
    assert old["target"] == new["target"]
    assert old["plan_hash"] != new["plan_hash"]
    assert new["impact"]["reason"] == "PLAN_CHANGED"
    assert not new["impact"]["reused"]
    assert old["items"][0]["state"] == "satisfied"
    assert "D01" in old["items"][0]["links"]
    assert "D02" in new["items"][0]["links"]
    assert new["items"][0]["reasons"] == ["WRONG_PLAN"]
    for field in ("items", "changes", "coverage"):
        assert new[field] == full[field]
