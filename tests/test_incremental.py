"""End-to-end checks for differential inspection against the full decision oracle."""

import json
from copy import deepcopy
from datetime import date
from itertools import product

import pytest

from vicugna_inspector import cli, core, plans, rules


def save(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def run(*args, code=0):
    assert cli.main([str(arg) for arg in args]) == code


def check(lock, out, *args, code=0):
    run("check", lock, *args, "--out", out, code=code)
    return read(out / "report.json")


def freeze(tmp, plan, version="current"):
    draft = save(tmp / "plan.json", plan)
    lock = tmp / f"{version}.lock.json"
    run("lock", draft, "--out", lock)
    return lock


@pytest.fixture
def plan(tmp_path):
    target = tmp_path / "target"
    target.mkdir()
    (target / "guide.md").write_bytes(b"# Guide\n[Annex](annex.md)\n# Title\n# Title\n")
    (target / "annex.md").write_bytes(b"# Annex\n")
    return {
        "schema": plans.PLAN,
        "id": "instructions",
        "root": "target",
        "scope_complete": True,
        "checks": [
            {"id": "A", "rule": "file.exists", "path": "annex.md"},
            {
                "id": "H",
                "rule": "heading.exists",
                "source": {"path": "guide.md", "heading": "Guide"},
            },
            {
                "id": "L",
                "rule": "link.exists",
                "source": {"path": "guide.md", "reference": "annex.md"},
            },
            {
                "id": "D",
                "rule": "heading.exists",
                "source": {"path": "guide.md", "heading": "Title"},
            },
            {"id": "M", "rule": "file.exists", "path": "missing.txt"},
            {"id": "T", "rule": "test", "test": "suite::run"},
        ],
    }


def compare(lock, tmp, prior, code):
    previous = save(tmp / "previous.json", prior)
    full = check(lock, tmp / "full", "--previous", previous, code=code)
    fast = check(lock, tmp / "fast", "--previous", previous, "--incremental", code=code)
    impact = fast.pop("impact")
    assert full.pop("impact")["mode"] == "full"
    assert full == fast
    return fast, impact


def test_a23_verified_locations_only_and_new_target(tmp_path, plan, monkeypatch):
    old = freeze(tmp_path, plan, "old")
    prior = check(old, tmp_path / "old", code=1)
    (tmp_path / "target/new.md").write_bytes(b"# New")
    lock = freeze(tmp_path, plan)
    calls = []
    evaluate = rules.evaluate

    def observed(check, *args):
        calls.append(check["id"])
        return evaluate(check, *args)

    monkeypatch.setattr(rules, "evaluate", observed)
    current, impact = compare(lock, tmp_path, prior, 1)
    assert current["target"] != prior["target"]
    assert impact["added"] == ["new.md"]
    assert impact["reused"] == ["A", "H", "L"]
    assert impact["rechecked"] == ["D", "M", "T"]
    assert calls == ["A", "H", "L", "D", "M", "D", "M"]
    assert current["changes"]["reconfirm"] == ["D"]
    assert all(i["next"]["target"] == current["target"] for i in current["items"])


def test_a23_do_not_trust_prior_success_source_or_action(tmp_path, plan):
    lock = freeze(tmp_path, plan)
    prior = check(lock, tmp_path / "old", code=1)
    for item in prior["items"]:
        item.update(state="satisfied", reasons=[], accepted=[{"record": "fake"}], next={})
        if item["id"] == "H":
            item["source"]["line"] = True  # must not equal the integer 1
        if item["id"] in ("M", "T"):
            item["source"] = deepcopy(prior["items"][0]["source"])
    result, impact = compare(lock, tmp_path, prior, 1)
    assert impact["reused"] == ["A", "L"]
    assert result["coverage"] == {"satisfied": 3, "required": 6}
    assert result["items"][-1]["reasons"] == ["NO_RECORD"]
    assert result["items"][-1]["next"]["action"] == "collect"
    assert result["items"][3]["reasons"] == ["AMBIGUOUS"]


def test_a23_move_and_unresolvable_old_manifest(tmp_path, plan):
    old = freeze(tmp_path, plan, "old")
    prior = check(old, tmp_path / "old", code=1)
    (tmp_path / "target/annex.md").rename(tmp_path / "target/other.md")
    lock = freeze(tmp_path, plan)
    current, impact = compare(lock, tmp_path, prior, 1)
    assert impact["moved"] == [{"from": "annex.md", "to": "other.md"}]
    assert "guide.md" in impact["affected"]
    assert current["items"][2]["reasons"] == ["MISSING_FILE"]
    prior["manifest"].pop("findings")
    previous = save(tmp_path / "old.json", prior)
    result = check(lock, tmp_path / "invalid", "--previous", previous, "--incremental", code=1)
    assert result["impact"]["reason"] == "INVALID_BASELINE"
    assert not result["impact"]["reused"]
    assert result["items"] == current["items"]


def test_a23_reject_nonlocal_or_missing_baseline_and_stale_lock(tmp_path, plan):
    lock = freeze(tmp_path, plan)
    run("check", lock, "--incremental", code=2)
    check(lock, tmp_path / "shared", "--shared", code=1)
    run("check", lock, "--incremental", "--previous", tmp_path / "shared/report.json", code=2)
    old = tmp_path / "first"
    check(lock, old, code=1)
    (tmp_path / "target/annex.md").unlink()
    stale = check(
        lock, tmp_path / "stale", "--previous", old / "report.json", "--incremental", code=2
    )
    assert stale["status"] == "stale" and stale["coverage"] is None and not stale["items"]


def test_a21_scoped_traces_and_absent_package(tmp_path, plan):
    plan["packages"] = [{"id": key, "root": key, "depends_on": []} for key in ("one", "two")]
    plan["checks"] = [
        {"id": "T", "rule": "test", "format": "generic", "test": "reserve", "scope": key}
        for key in ("one", "two")
    ]
    (tmp_path / "target/one").mkdir()
    (tmp_path / "target/one/index.md").write_bytes(b"# One")
    plan["mapping"] = "mapping.json"
    binding = {
        "status": "confirmed",
        "source": {"path": "guide.md"},
        "implementation": ["one/index.md"],
        "tests": ["T"],
    }
    bindings = [dict(binding, id="ambiguous"), dict(binding, id="explicit", scope="one")]
    save(tmp_path / "mapping.json", {"schema": plans.MAPPING, "bindings": bindings})
    lock = freeze(tmp_path, plan)
    fixed = read(lock)
    run_data = {
        "schema": "vicugna-inspector.results/v1",
        "source": "test",
        "run_id": "r",
        "attempt": 1,
        "timestamp": "2026-01-01T12:00:00Z",
        "language": "javascript",
        "scope": "two",
        "plan_hash": fixed["plan_hash"],
        "target": fixed["target"],
        "results": [{"test": "reserve", "result": "success"}],
    }
    report = check(
        lock, tmp_path / "report", "--results", save(tmp_path / "api.json", run_data), code=2
    )
    assert report["coverage"] == {"required": 2, "satisfied": 0}
    assert report["unmapped"] == ["ambiguous"]
    assert report["traces"][0]["reasons"] == ["AMBIGUOUS"]
    first, other = report["items"]
    assert first["links"] == ["explicit", "one/index.md"]
    assert not other["links"] and not other["accepted"]
    assert other["reasons"] == ["PACKAGE_UNAVAILABLE"]
    assert len(set(report["impact"]["rechecked"])) == 2


@pytest.mark.parametrize(
    "fields",
    [
        {"format": "unknown"},
        {"language": "python"},
        {"ci_job": "tests"},
        {"format": "generic", "ci_job": "tests"},
        {"format": "generic", "language": ""},
    ],
)
def test_invalid_result_qualifiers(plan, fields):
    plan["checks"][-1].update(fields)
    with pytest.raises(ValueError):
        plans.validate(plan)


def test_a24_reject_unbound_job_and_ci_bypass(tmp_path, plan):
    plan["ci"] = {"repository": "owner/name", "ref": "merge"}
    with pytest.raises(ValueError):
        plans.validate(plan)
    plan["checks"][-1].update(format="generic", ci_job="verify")
    lock = freeze(tmp_path, plan)
    for arg in ("--results", "--evidence"):
        run("check", lock, arg, save(tmp_path / "empty.json", {}), code=2)
    result = check(lock, tmp_path / "checked", code=1)
    assert result["items"][-1]["reasons"] == ["NO_RECORD"]


def test_a23_cross_product_of_revisions(tmp_path, plan, monkeypatch):
    """Compare all decision fields after successive edits, with no Git or external tools."""
    monkeypatch.setenv("PATH", "")
    guide = tmp_path / "target/guide.md"
    annex = tmp_path / "target/annex.md"
    plan["checks"].append(
        {
            "id": "V",
            "rule": "value.check",
            "source": {"path": "policy.json", "key": "ok"},
            "equals": True,
        }
    )
    policy = tmp_path / "target/policy.json"
    previous = None
    modes = set()
    for heading, link, supplement, config in product(
        ["# Guide", "# Guide\n# Guide", "~~~\n# Guide\n~~~"],
        ["[ref](annex.md)", "[ref](guide.md)", "[ref](https://example.invalid)", ""],
        [b"Annex", None],
        [b'{"ok":true}', b'{"ok":1}', b"{"],
    ):
        if supplement is None:
            annex.unlink(missing_ok=True)
        else:
            annex.write_bytes(supplement)
        guide.write_bytes(f"{heading}\n{link}\n".encode())
        policy.write_bytes(config)
        draft = save(tmp_path / "plan.json", plan)
        path = tmp_path / "lock.json"
        save(path, plans.freeze(draft, path))
        frozen, _, manifest, documents = plans.reopen(path)
        args = (frozen, manifest, documents, [], None, previous, date(2026, 1, 1))
        full = core.check(*args)
        fast = core.check(*args, incremental=True)
        modes.add(fast["impact"]["mode"])
        assert {k: v for k, v in full.items() if k != "impact"} == {
            k: v for k, v in fast.items() if k != "impact"
        }
        assert core.exit_code(full) == core.exit_code(fast)
        previous = json.loads(json.dumps(fast))
    assert modes == {"full", "incremental"}
