import hashlib
import json
import subprocess
import sys
from datetime import date

import pytest
import yaml

from vicugna_inspector import core
from vicugna_inspector.evidence import load
from vicugna_inspector.trials import evaluate

TARGET = "a" * 64
PLAN = "b" * 64
CASE = '<testcase classname="test_booking" name="test_ok"/>'
SUCCESS = f"<testsuite>{CASE}</testsuite>"


def check(name="ok", **options):
    return {"id": name, "rule": "test", "test": f"test_booking::test_{name}", **options}


def submission(directory, xml=SUCCESS, **options):
    directory.mkdir(exist_ok=True)
    (directory / "run.xml").write_bytes(xml.encode())
    metadata = {
        "schema": "vicugna-inspector.run/v1",
        "source": "pytest",
        "run_id": "run-05",
        "target": TARGET,
        "plan_hash": PLAN,
        "attempt": 1,
        "timestamp": "2026-12-15T00:00:00Z",
        "xml": "run.xml",
        "sha256": hashlib.sha256(xml.encode()).hexdigest(),
        **options,
    }
    path = directory / "run.json"
    path.write_text(json.dumps(metadata), encoding="utf-8")
    return path


def test_a06_pytest_xml_distinguishes_failure_error_skip_and_missing(tmp_path):
    # Generate real pytest XML in isolation; the inspector itself never runs target tests.
    (tmp_path / "test_booking.py").write_text(
        """
import pytest

@pytest.fixture
def unavailable():
    raise RuntimeError("fixture unavailable")

def test_ok():
    pass

def test_failure():
    assert False

def test_error(unavailable):
    pass

def test_skip():
    pytest.skip("not applicable")
""",
        encoding="utf-8",
    )
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "--junitxml=output.xml", "test_booking.py"],
        cwd=tmp_path,
        check=False,
        capture_output=True,
    )
    assert result.returncode == 1
    xml = (tmp_path / "output.xml").read_text(encoding="utf-8")
    records = load([submission(tmp_path, xml)])
    checks = [check(name) for name in ("ok", "failure", "error", "skip", "missing")]
    lock = {
        "plan": {"id": "A06", "checks": checks},
        "target": TARGET,
        "plan_hash": PLAN,
        "traces": [],
        "ruleset": "0.1.0",
    }
    report = core.check(lock, {"target": TARGET}, {}, records, None, None, date(2026, 12, 15))
    assert report["coverage"] == {"satisfied": 1, "required": 5}
    assert core.exit_code(report) == 1
    items = report["items"]
    assert [item["state"] for item in items] == [
        "satisfied",
        "mismatch",
        "mismatch",
        "missing_evidence",
        "missing_evidence",
    ]
    assert [item["reasons"] for item in items] == [
        [],
        ["FAILURE"],
        ["ERROR"],
        ["SKIPPED"],
        ["NO_RECORD"],
    ]
    assert items[-1]["next"]["action"] == "collect"
    assert "fixture unavailable" not in json.dumps(items)


def test_a07_conditions_match_by_environment_and_typed_parameters(tmp_path):
    path = submission(tmp_path, parameters={"days": 1}, environment="linux")
    manifest = path.with_suffix(".yaml")
    manifest.write_text(yaml.safe_dump(json.loads(path.read_text())), encoding="utf-8")
    checks = [
        check(parameters={"days": 1}, environment="linux"),
        check(parameters={"days": 1}, environment="mac"),
        check(parameters={"days": True}, environment="linux"),
        check(parameters={"days": 1}, environment="linux", scope="other"),
    ]
    items = evaluate(checks, load([manifest]), TARGET, PLAN)
    assert [item["reasons"] for item in items] == [
        [],
        ["WRONG_ENVIRONMENT"],
        ["WRONG_PARAMETERS"],
        ["WRONG_SCOPE"],
    ]
    assert [len(item["accepted"]) for item in items] == [1, 0, 0, 0]


def test_a08_retry_requires_prior_policy(tmp_path):
    failure = SUCCESS.replace("/>", "><failure/></testcase>")
    first = submission(tmp_path / "first", failure)
    second = submission(tmp_path / "second", attempt=2)
    records = load([second, first])
    (item,) = evaluate([check()], records, TARGET, PLAN)
    assert item["state"] == "review"
    assert item["reasons"] == ["CONFLICT", "FAILURE"]
    assert not item["accepted"]
    assert {r["result"] for r in item["excluded"]} == {"failure", "success"}
    assert evaluate([check()], list(reversed(records)), TARGET, PLAN) == [item]

    (latest,) = evaluate([check()], records, TARGET, PLAN, retry="latest")
    assert latest["state"] == "satisfied"
    assert latest["excluded"][0]["reason"] == "SUPERSEDED"
    for change in ({"run_id": "different"}, {"attempt": 1}):
        separate = [dict(records[0], **change), records[1]]
        assert evaluate([check()], separate, TARGET, PLAN, retry="latest")[0]["state"] == "review"


def test_wrong_target_and_plan_failures_do_not_conflict_with_current_duplicate(tmp_path):
    failure = SUCCESS.replace("/>", "><failure/></testcase>")
    old = submission(tmp_path / "old", failure, run_id="old", target="c" * 64, plan_hash="d" * 64)
    other = submission(tmp_path / "other", failure, plan_hash="e" * 64)
    current = submission(tmp_path / "current")
    records = load([current, other, old, current])
    (item,) = evaluate([check()], records, TARGET, PLAN)
    assert item["state"] == "satisfied"
    assert item["next"]["action"] == "none"
    assert len(item["accepted"]) == 1
    assert {r["reason"] for r in item["excluded"]} == {"DUPLICATE", "WRONG_TARGET", "WRONG_PLAN"}
    (unverified,) = evaluate([check()], records, TARGET, PLAN, require_verified=True)
    assert unverified["state"] == "indeterminate"
    assert unverified["reasons"][0] == "UNVERIFIED"
    assert not unverified["accepted"]


@pytest.mark.parametrize(
    "difference",
    [
        {"run_id": "other"},
        {"source": "other"},
        {"attempt": 2},
        {"timestamp": "2026-12-15T00:01:00Z"},
    ],
)
def test_a13_suite_never_combines_partial_runs(tmp_path, difference):
    first = submission(tmp_path / "first")
    second = submission(tmp_path / "second", SUCCESS.replace("test_ok", "test_extra"), **difference)
    checks = [check(), check("extra")]
    records = load([first, second])
    assert all(i["state"] == "satisfied" for i in evaluate(checks, records, TARGET, PLAN))
    items = evaluate(checks, records, TARGET, PLAN, execution="suite")
    assert sum(i["state"] == "satisfied" for i in items) == 1
    (missing,) = [i for i in items if i["state"] != "satisfied"]
    assert missing["reasons"] == ["OTHER_RUN"]
    assert missing["next"]["action"] == "rerun_suite"


@pytest.mark.parametrize(
    "xml",
    [
        "<testsuite>",
        "<unknown/>",
        "<testsuite><testcase/></testsuite>",
        f'<testsuite failures="1">{CASE}</testsuite>',
        SUCCESS.replace("/>", ' status="notrun"/>'),
        SUCCESS.replace("/>", "><flakyFailure/></testcase>"),
        SUCCESS.replace("/>", "><failure/><error/></testcase>"),
        SUCCESS.replace("/>", ">not run</testcase>"),
        SUCCESS.replace("/>", "><system-out><failure/></system-out></testcase>"),
        '<!DOCTYPE testsuite [<!ENTITY x "abc">]>' + SUCCESS,
    ],
)
def test_incompatible_or_unsafe_xml_is_not_success(tmp_path, xml):
    with pytest.raises(ValueError):
        load([submission(tmp_path, xml)])


@pytest.mark.parametrize(
    "options",
    [
        {"sha256": "f" * 64},
        {"attempt": 0},
        {"attempt": True},
        {"timestamp": "2026-12-15"},
        {"parameters": []},
        {"run_id": ""},
        {"target": "B"},
        {"verified": True},
        {"schema": "vicugna-inspector.run/v2"},
        {"xml": "../run.xml"},
        {"xml": "..\\run.xml"},
    ],
)
def test_malformed_run_aborts_inspection(tmp_path, options):
    with pytest.raises(ValueError):
        load([submission(tmp_path, **options)])


def test_xml_cannot_be_the_inspection_target(tmp_path):
    manifest = submission(tmp_path)
    with pytest.raises(ValueError, match="outside"):
        load([manifest], root=tmp_path / "run.xml")


def test_suite_keeps_optional_only_results_separate(tmp_path):
    records = load([submission(tmp_path)])
    (optional,) = evaluate([check(required=False)], records, TARGET, PLAN, execution="suite")
    assert optional["state"] == "satisfied"
    assert optional["required"] is False


@pytest.mark.parametrize(
    "change",
    [
        {"target": "d" * 64},
        {"plan_hash": "e" * 64},
        {"scope": "other"},
        {"environment": "mac"},
        {"parameters": {"days": True}},
        {"timestamp": "2026-12-15T00:10:00Z"},
    ],
)
def test_a07_same_xml_run_cannot_be_relabelled(tmp_path, change):
    metadata = {"parameters": {"days": 1}, "environment": "linux"}
    a = submission(tmp_path / "first", **metadata)
    b = submission(tmp_path / "second", **(metadata | change))
    for order in ([a, b], [b, a]):
        with pytest.raises(ValueError, match="Inconsistent"):
            load(order)


@pytest.mark.parametrize("change", [{"source": "ci"}, {"run_id": "R11"}, {"attempt": 2}])
def test_a07_distinct_runs_may_have_identical_xml(tmp_path, change):
    a = submission(tmp_path / "first", environment="mac")
    b = submission(tmp_path / "second", environment="linux", **change)
    checks = [check(environment=env) for env in ("mac", "linux")]
    items = evaluate(checks, load([a, b]), TARGET, PLAN)
    assert all(item["state"] == "satisfied" for item in items)
