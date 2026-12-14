"""D19/D21: scope separation and conservative two-snapshot analysis."""

import json
from copy import deepcopy

import pytest

from vicugna_inspector import impact, plans, sources, trials


@pytest.fixture
def plan():
    return {
        "packages": [
            {"id": name, "root": f"apps/{name}", "depends_on": ["shared/guide.md"]}
            for name in ("web", "api")
        ],
        "checks": [
            {"id": "T01", "rule": "test", "scope": name, "test": "test_reserve::basic"}
            for name in ("web", "api")
        ],
    }


@pytest.fixture
def tree(tmp_path):
    for path, text in {
        "apps/web/index.md": "[guide](../../shared/guide.md)",
        "apps/api/stable.md": "# Policy",
        "shared/guide.md": "[appendix](appendix.md)",
        "shared/appendix.md": "# Dates",
    }.items():
        file = tmp_path / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")
    return tmp_path


def snapshot(tree):
    manifest, _ = sources.discover(tree)
    return {
        "manifest": manifest,
        "target": manifest["target"],
        "plan_hash": "plan",
        "ruleset": "v1",
    }


def compare(plan, tree, previous):
    return impact.analyze(plan, snapshot(tree)["manifest"], previous, "plan", "v1")


def test_a21_scoped_success_is_not_reassigned(plan, tree):
    impact.validate(plan)
    record = {
        "source": "pytest",
        "target": "v",
        "plan_hash": "plan",
        "test": "test_reserve::basic",
        "attempt": 1,
        "run_id": "run1",
        "environment": "default",
        "scope": "web",
        "parameters": {},
        "result": "success",
    }
    web, api = trials.evaluate(plan["checks"], [record], "v", "plan")
    assert (web["state"], api["state"]) == ("satisfied", "missing_evidence")
    assert api["reasons"] == ["WRONG_SCOPE"] and not api["accepted"]
    initial = compare(plan, tree, None)
    assert initial["mode"] == "full" and initial["reason"] == "NO_BASELINE"
    assert initial["dependencies"] == {"web": ["shared/guide.md"], "api": ["shared/guide.md"]}


@pytest.mark.parametrize(
    "entry",
    [
        {"id": ".", "root": "other"},
        {"id": "web", "root": "other"},
        {"id": "x", "root": "apps"},
        {"id": "x", "root": "apps/web"},
        {"id": "x", "root": "apps/Web/sub"},
        {"id": "x", "root": "C:/x"},
        {"id": "x", "root": "../x"},
        {"id": "x", "root": "x", "depends_on": ["a", "a"]},
        {"id": "x", "root": "x", "depends_on": ["../outside"]},
        {"id": "x", "root": "x", "unknown": True},
    ],
)
def test_invalid_package_declarations(plan, entry):
    plan["packages"].append(entry)
    with pytest.raises(ValueError):
        impact.validate(plan)


@pytest.mark.parametrize("fields", [{}, {"scope": "."}, {"scope": "apps/web"}])
def test_tests_need_an_explicit_package_id(plan, fields):
    plan["checks"] = [{"rule": "test", **fields}]
    with pytest.raises(ValueError):
        impact.validate(plan)
    impact.validate({"checks": plan["checks"]})  # No package namespace for legacy plans.


def test_global_documents_and_separate_prefixes(plan):
    plan["checks"].append({"rule": "file.exists", "scope": ".", "path": "shared/guide.md"})
    plan["packages"].append({"id": "web2", "root": "apps/web2", "depends_on": []})
    impact.validate(plan)


def test_a23_reverse_links_and_shared_dependency(plan, tree):
    before = snapshot(tree)
    (tree / "shared/appendix.md").unlink()
    change = compare(plan, tree, before)
    assert change["mode"] == "incremental"
    assert change["deleted"] == ["shared/appendix.md"]
    assert change["affected"] == ["apps/web/index.md", "shared/appendix.md", "shared/guide.md"]
    assert change["packages"] == ["api", "web"]
    after_delete = snapshot(tree)
    (tree / "shared/guide.md").write_text("# Revised", encoding="utf-8")
    change = compare(plan, tree, after_delete)
    assert change["modified"] == ["shared/guide.md"]
    assert change["affected"] == ["apps/web/index.md", "shared/guide.md"]
    assert change["packages"] == ["api", "web"]
    assert change["mode"] == "incremental"
    before_rules = snapshot(tree)
    before_rules["plan_hash"] = "previous-rules"
    result = compare(plan, tree, before_rules)
    assert result["mode"] == "full" and result["reason"] == "PLAN_CHANGED"
    assert "apps/api/stable.md" in result["affected"]


def test_add_move_and_reference_cycle(plan, tree):
    appendix = tree / "shared/appendix.md"
    appendix.write_text("[cycle](guide.md)", encoding="utf-8")
    before = snapshot(tree)
    appendix.rename(tree / "apps/web/moved.md")
    change = compare(plan, tree, before)
    assert change["mode"] == "incremental"
    assert change["moved"] == [{"from": "shared/appendix.md", "to": "apps/web/moved.md"}]
    assert change["added"] == ["apps/web/moved.md"]
    assert change["deleted"] == ["shared/appendix.md"]
    assert change["affected"] == [
        "apps/web/index.md",
        "apps/web/moved.md",
        "shared/appendix.md",
        "shared/guide.md",
    ]
    before = snapshot(tree)
    appendix.write_text("# Replaced", encoding="utf-8")
    change = compare(plan, tree, before)
    assert change["added"] == ["shared/appendix.md"]
    assert change["affected"] == ["apps/web/index.md", "shared/appendix.md", "shared/guide.md"]


def test_dont_guess_moves_from_duplicate_hashes(tree):
    before = snapshot(tree)
    (tree / "shared/appendix.md").unlink()
    for name in ("copy1.md", "copy2.md"):
        (tree / name).write_text("# Dates", encoding="utf-8")
    assert compare({}, tree, before)["moved"] == []


def test_only_one_package_changes_and_input_order_does_not_matter(plan, tree):
    before = snapshot(tree)
    (tree / "apps/api/stable.md").write_text("# New", encoding="utf-8")
    change = compare(plan, tree, before)
    assert change["mode"] == "incremental"
    assert change["packages"] == ["api"]
    assert change["affected"] == ["apps/api/stable.md"]
    before["manifest"]["files"].reverse()
    before["manifest"]["findings"].reverse()
    plan["packages"].reverse()
    inputs = deepcopy((plan, before))
    assert compare(plan, tree, before) == change
    assert inputs == (plan, before)


@pytest.mark.parametrize(
    ("field", "reason"),
    [
        ("reader", "READER_CHANGED"),
        ("ruleset", "RULESET_CHANGED"),
        ("plan_hash", "PLAN_CHANGED"),
        ("git", "SCOPE_CHANGED"),
        ("include", "SCOPE_CHANGED"),
    ],
)
def test_metadata_changes_force_full_comparison(plan, tree, field, reason):
    before = snapshot(tree)
    if field in ("ruleset", "plan_hash"):
        before[field] = "old"
    elif field == "git":
        before["manifest"][field] = {"repository": "old", "prefix": "other/"}
    else:
        before["manifest"][field] = "old"
    result = compare(plan, tree, before)
    assert result["mode"] == "full" and result["reason"] == reason


@pytest.mark.parametrize(
    "fault", ["unknown", "outside", "external", "missing", "unsupported", "undeclared", "broken"]
)
def test_a25_unresolved_dependencies_force_full_without_mutation(plan, tree, fault):
    before = snapshot(tree)
    shared = tree / "shared/guide.md"
    if fault == "unknown":
        (tree / "unknown.txt").write_text("change", encoding="utf-8")
    elif fault == "outside":
        shared.write_text("[outside](../../outside.md)", encoding="utf-8")
    elif fault == "external":
        shared.write_text("[external](https://example.invalid)", encoding="utf-8")
    elif fault == "missing":
        shared.unlink()
    elif fault == "unsupported":
        (tree / "apps/web/unknown.bin").write_bytes(b"?")
    elif fault == "undeclared":
        del plan["packages"][0]["depends_on"]
    elif fault == "broken":
        (tree / "apps/api/bad.yaml").write_text("[", encoding="utf-8")
    frozen = deepcopy(plan)
    result = compare(plan, tree, before)
    assert result["mode"] == "full" and result["reason"] == "UNKNOWN_DEPENDENCY"
    assert "apps/api/stable.md" in result["affected"]
    assert result["packages"] == ["api", "web"]
    assert plan == frozen


@pytest.mark.parametrize("field", ["sha256", "source", "resolved", "incomplete"])
def test_corrupt_prior_report_cannot_select_incremental_mode(tree, plan, field):
    before = snapshot(tree)
    manifest = before["manifest"]
    if field == "sha256":
        manifest["files"][0][field] = []
    elif field == "incomplete":
        del manifest["findings"]
    else:
        manifest["findings"][0]["path" if field == "source" else field] = {}
    result = compare(plan, tree, before)
    assert result["mode"] == "full" and result["reason"] == "INVALID_BASELINE"


def test_a23_mapping_change_requires_new_observations(tmp_path):
    root = tmp_path / "target"
    root.mkdir()
    (root / "design.md").write_text("# Cancel", encoding="utf-8")
    (root / "service.py").write_text("def cancel(): pass", encoding="utf-8")
    source = tmp_path / "plan.json"
    mapping = tmp_path / "mapping.json"
    source.write_text(
        json.dumps(
            {
                "schema": plans.PLAN,
                "id": "sample",
                "root": "target",
                "mapping": "mapping.json",
                "checks": [{"rule": "test", "test": "test_booking::cancel", "id": "T01"}],
            }
        ),
        encoding="utf-8",
    )
    binding = {
        "id": "R01",
        "source": {"path": "design.md", "heading": "Cancel"},
        "implementation": ["service.py"],
        "tests": ["T01"],
        "status": "candidate",
    }

    def freeze():
        mapping.write_text(
            json.dumps({"schema": plans.MAPPING, "bindings": [binding]}), encoding="utf-8"
        )
        return plans.freeze(source, tmp_path / "lock.json")

    old = freeze()
    binding["status"] = "confirmed"
    new = freeze()
    assert old["target"] == new["target"]
    result = impact.analyze(new["plan"], new["manifest"], old, new["plan_hash"], new["ruleset"])
    assert result["mode"] == "full" and result["reason"] == "PLAN_CHANGED"


def test_explicit_missing_path_classified_as_deletion(tree):
    wanted = ["shared/guide.md", "shared/appendix.md"]
    prior = snapshot(tree)
    prior["manifest"] = sources.discover(tree, include=wanted)[0]
    prior["target"] = prior["manifest"]["target"]
    (tree / "shared/appendix.md").unlink()
    now, _ = sources.discover(tree, include=wanted)
    result = impact.analyze({}, now, prior, "plan", "v1")
    assert result["mode"] == "incremental"
    assert result["deleted"] == ["shared/appendix.md"]
    assert result["affected"] == ["shared/appendix.md", "shared/guide.md"]


def test_incomplete_old_inventory_cannot_hide_a_deletion(tree):
    note = tree / "note.md"
    note.write_text("# Existing file", encoding="utf-8")
    before = snapshot(tree)
    note.unlink()
    files = before["manifest"]["files"]
    before["manifest"]["files"] = [f for f in files if f["path"] != "note.md"]
    result = compare({}, tree, before)
    assert result["mode"] == "full"
    assert result["reason"] == "INVALID_BASELINE"
