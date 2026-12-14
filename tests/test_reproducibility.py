"""A31. Compare each decision to a predeclared oracle, then compare the complete replays."""

import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from vicugna_inspector import cli

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


ORACLE = read(Path(__file__).parent / "fixtures/a31.json")


def invoke(code, *args):
    assert cli.main([str(arg) for arg in args]) == code


@pytest.fixture(scope="module")
def public_inputs(tmp_path_factory):
    # Use only the generated documents, locks and submissions. The programs' reports
    # are never used as either our baseline or the expected result.
    root = tmp_path_factory.mktemp("a31")
    for name, script in [("booking", "demo.py"), ("construction", "construction.py")]:
        subprocess.run([sys.executable, EXAMPLES / script, root / name], check=True)
    return root


def demo_inputs(folder, name, phase):
    if name == "booking":
        options = [("--evidence", folder / "prior.json"), ("--evidence", folder / "current.json")]
        if phase == "final":
            options.append(("--evidence", folder / "additional.json"))
        options.append(("--approval", folder / "approval.json"))
    else:
        versions = folder / "versions"
        folder = versions / ("initial" if phase == "initial" else "corrected")
        options = [
            ("--review", versions / "prior/review.json"),
            ("--approval", folder / "decision.json"),
        ]
        if phase == "final":
            options.append(("--review", folder / "review.json"))
    return folder / "plan.lock.json", options


def packages(tmp, phase):
    """Build a genuine dependency change and an independent three-run submission."""
    root = tmp / "target"
    for path, text in {
        "shared/guide.md": "[Annex](appendix.md)",
        "shared/appendix.md": "# Annex",
        "apps/api/notes.md": "[Rules](../../shared/guide.md)",
        "apps/web/notes.md": "[Rules](../../shared/guide.md)",
        "policy.md": "# Safety",
    }.items():
        file = root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")
    plan = yaml.safe_load((EXAMPLES / "monorepo/packages.yaml").read_text(encoding="utf-8"))
    plan["require_verified"] = phase == "strict"
    for number, test in enumerate(["retry", "refund", "cancel"], 2):
        plan["checks"].append(dict(plan["checks"][0], id=f"T0{number}", test=test))
    docs = yaml.safe_load((EXAMPLES / "monorepo/documents.yaml").read_text(encoding="utf-8"))
    plan["checks"].extend(c for c in docs if c["id"] in {"POLICY", "APPENDIX"})
    draft = write(tmp / "plan.json", plan)
    invoke(0, "lock", draft, "--out", tmp / "before.json")
    invoke(1, "check", tmp / "before.json", "--out", tmp / "previous")
    (root / "shared/appendix.md").unlink()
    lock = tmp / "after.json"
    invoke(0, "lock", draft, "--out", lock)
    fixed = read(lock)
    options = []
    for index, (run_id, results) in enumerate(
        [
            ("alpha", {"reserve": "success", "refund": "failure"}),
            ("other", {"retry": "todo", "cancel": "skipped"}),
            ("retry", {"refund": "success"}),
        ],
        1,
    ):
        run = {
            "schema": "vicugna-inspector.results/v1",
            "target": fixed["target"],
            "plan_hash": fixed["plan_hash"],
            "source": "node:test",
            "language": "javascript",
            "scope": "web",
            "run_id": run_id,
            "attempt": 1,
            "timestamp": f"2026-12-15T09:0{index}:00Z",
            "results": [{"test": test, "result": result} for test, result in results.items()],
        }
        options.append(("--results", write(tmp / f"{run_id}.json", run)))
    return lock, options


def permutations(options):
    assert len(options) >= 3
    return options, options[::-1], options[1:] + options[:1]


def audit(report, name, phase):
    fixture = ORACLE[name]
    expected = fixture[phase]
    decisions = fixture["common"] | expected["items"]
    actual = {}
    for item in report["items"]:
        key = item["id"]
        if item["scope"] != ".":
            key += "/" + item["scope"]
        assert key not in actual and item["required"]
        assert item["next"]["target"] == report["target"]
        actual[key] = [
            item["state"],
            item["reasons"],
            item["next"]["action"],
            item["next"]["role"],
            [r["record"] for r in item["accepted"]],
            sorted([r["record"], r["reason"]] for r in item["excluded"]),
        ]
        if "difference" in expected and key == "C04":
            assert item["difference"] == expected["difference"]
    good = {key for key, item in decisions.items() if item[0] == "satisfied"}
    passed = {key for key, item in actual.items() if item[0] == "satisfied"}
    assert not passed - good, f"false satisfactions: {passed - good}"
    assert not good - passed, f"missed valid items: {good - passed}"
    assert actual == decisions
    assert report["coverage"] == dict(
        zip(("satisfied", "required"), expected["coverage"], strict=True)
    )
    assert report["submitted_successes"] == expected["submitted"]
    assert report["provenance"] == "unverified"
    assert report["approval"] == fixture["approval"]


@pytest.mark.parametrize(
    ("name", "phase"),
    [
        ("booking", "initial"),
        ("booking", "final"),
        ("construction", "initial"),
        ("construction", "corrected"),
        ("construction", "final"),
        ("packages", "mixed"),
        ("packages", "strict"),
    ],
)
def test_a31_frozen_decisions_across_three_orders(public_inputs, tmp_path, name, phase):
    previous = tmp_path / "previous"
    if name == "packages":
        lock, inputs = packages(tmp_path, phase)
    else:
        lock, inputs = demo_inputs(public_inputs / name, name, phase)
        invoke(1, "check", lock, "--out", previous)
    baseline = read(previous / "report.json")
    # No apparent previous success, including a fabricated one, is current evidence.
    for item in baseline["items"]:
        item.update(state="satisfied", reasons=[], accepted=[{"record": "fabricated"}])
    prior = tmp_path / "altered.json"
    inputs.append(("--previous", prior))
    reference = None
    strategies = {}
    item_orders = permutations(baseline["items"])
    for order, submission in enumerate(permutations(inputs)):
        write(prior, dict(baseline, items=item_orders[order]))
        args = [value for option in submission for value in option]
        for mode in ("full", "incremental"):
            out = tmp_path / f"{order}-{mode}"
            flags = ["--incremental"] if mode == "incremental" else []
            invoke(ORACLE[name][phase]["code"], "check", lock, *args, *flags, "--out", out)
            report = read(out / "report.json")
            audit(report, name, phase)
            assert report["target"] == read(lock)["target"]
            impact = report["impact"]
            assert impact["mode"] == mode
            if name == "packages" and mode == "incremental":
                assert impact["reused"] == ["POLICY"]
                assert impact["packages"] == ["api", "web"]
                assert impact["deleted"] == ["shared/appendix.md"]
            # Keep the actual changes and dependency graph in the equality comparison.
            strategy = {k: impact.pop(k) for k in ("mode", "reason", "reused", "rechecked")}
            assert strategy == strategies.setdefault(mode, strategy)
            del report["as_of"]
            if reference is None:
                reference = report
            assert report == reference


def test_a31_xml_hash_mismatch_blocks_even_with_complete_good_records(public_inputs, tmp_path):
    folder = public_inputs / "booking"
    lock, inputs = demo_inputs(folder, "booking", "final")
    (tmp_path / "current.xml").write_bytes((folder / "current.xml").read_bytes() + b"\n")
    inputs.append(("--evidence", write(tmp_path / "mismatch.json", read(folder / "current.json"))))
    for index, submission in enumerate(permutations(inputs)):
        out = tmp_path / str(index)
        invoke(2, "check", lock, *(part for option in submission for part in option), "--out", out)
        assert not (out / "report.json").exists()
        assert not (out / "report.html").exists()
