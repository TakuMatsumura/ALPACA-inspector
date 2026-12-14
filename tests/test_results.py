"""Generic runner conversion, result histories and admission boundaries (D20/A22)."""

import json

import pytest

from vicugna_inspector import results, trials

TARGET = "a" * 64
PLAN = "b" * 64


def check(name="reserve", **options):
    return {"rule": "test", "id": name, "test": name, "format": "generic", **options}


def run(outcome="success", **options):
    return {
        "schema": "vicugna-inspector.results/v1",
        "language": "javascript",
        "source": "node:test",
        "run_id": "run-23",
        "attempt": 1,
        "timestamp": "2026-12-15T12:00:00Z",
        "target": TARGET,
        "plan_hash": PLAN,
        "results": [{"test": "reserve", "result": outcome}],
        **options,
    }


def evaluate(records, condition=None, **policy):
    (item,) = trials.evaluate([condition or check()], records, TARGET, PLAN, **policy)
    return item


def test_a22_foreign_outcomes_preserved_and_unknown_blocks(tmp_path):
    checks = [check(name, language="javascript") for name in ("reserve", "cancel", "retry")]
    # A converter maps only documented outcomes. The runner's new state must survive.
    exports = [("reserve", "passed"), ("cancel", "failed"), ("retry", "inconclusive")]
    states = {"passed": "success", "failed": "failure"}
    rows = [{"test": name, "result": states.get(status, status)} for name, status in exports]
    path = tmp_path / "javascript.json"
    path.write_text(json.dumps(run(results=rows)), encoding="utf-8")
    records = results.load([path])
    items = trials.evaluate(checks, records, TARGET, PLAN)
    assert [item["state"] for item in items] == ["satisfied", "mismatch", "indeterminate"]
    assert [item["reasons"] for item in items] == [[], ["FAILURE"], ["UNKNOWN_RESULT"]]
    assert items[2]["excluded"][0]["result"] == "inconclusive"
    assert items[2]["next"]["action"] == "inspect_source"
    accepted = items[0]["accepted"][0]
    assert accepted["format"] == "generic"
    assert accepted["language"] == "javascript"
    assert len(accepted["sha256"]) == 64


@pytest.mark.parametrize("outcome", ["pending", "SUCCESS", "skipped ", "not run"])
def test_unknown_cannot_be_hidden_by_success(outcome):
    records = results.parse(run()) + results.parse(run(outcome, attempt=2))
    item = evaluate(records)
    assert item == evaluate(records[::-1])
    assert item["state"] == "indeterminate"
    assert "UNKNOWN_RESULT" in item["reasons"]
    assert not item["accepted"]
    assert evaluate(records, retry="latest")["state"] == "indeterminate"


def test_excluded_unknown_does_not_block_current_result():
    records = results.parse(run("unknown", target="c" * 64)) + results.parse(run())
    item = evaluate(records)
    assert item["state"] == "satisfied"
    assert item["excluded"][0]["reason"] == "WRONG_TARGET"


def test_ambiguous_language_cannot_be_deduplicated_or_superseded():
    records = results.parse(run()) + results.parse(run(language="go", attempt=2))
    item = evaluate(records, retry="latest")
    assert item["state"] == "indeterminate"
    assert item["reasons"] == ["AMBIGUOUS"]
    pinned = evaluate(records, check(language="javascript"), retry="latest")
    assert pinned["state"] == "satisfied"
    assert pinned["reasons"] == ["WRONG_LANGUAGE"]


def test_wrong_format_even_with_same_name():
    name = "booking::reserve"
    (generic,) = results.parse(run(results=[{"test": name, "result": "success"}]))
    pytest_record = {k: v for k, v in generic.items() if k not in {"format", "language"}}
    for plan, record in [(check(name, format="pytest"), generic), (check(name), pytest_record)]:
        item = evaluate([record], plan)
        assert item["state"] == "missing_evidence"
        assert item["reasons"] == ["WRONG_FORMAT"]


def test_duplicate_retry_and_skips_follow_common_policy():
    first = results.parse(run("failure"))
    second = results.parse(run(attempt=2))
    assert evaluate(first + second)["state"] == "review"
    latest = evaluate(first + second + second, retry="latest")
    assert len(latest["accepted"]) == 1
    assert set(latest["reasons"]) == {"DUPLICATE", "SUPERSEDED"}
    assert evaluate(results.parse(run("skipped")))["reasons"] == ["SKIPPED"]
    assert evaluate(results.parse(run("error")))["reasons"] == ["ERROR"]
    assert evaluate(results.parse(run(results=[])))["reasons"] == ["NO_RECORD"]


def test_ci_requires_eligible_individual_result_from_bound_job():
    (record,) = results.parse(run())
    plan = check(ci_job="web")
    for attrs, reason in [
        ({}, "CI_REQUIRED"),
        ({"ci_job": "api"}, "WRONG_JOB"),
        ({"ci_job": "web", "ci_reason": "JOB_SKIPPED"}, "JOB_SKIPPED"),
    ]:
        item = evaluate([record | attrs], plan)
        assert item["state"] == "missing_evidence"
        assert item["reasons"] == [reason]
    assert evaluate([record | {"ci_job": "web"}], plan)["state"] == "satisfied"


@pytest.mark.parametrize(
    "options",
    [
        {"schema": "vicugna-inspector.results/v2"},
        {"target": "A"},
        {"plan_hash": "bad"},
        {"verified": True},
        {"attempt": False},
        {"attempt": 0},
        {"timestamp": "2026-12-15"},
        {"language": ""},
        {"scope": 42},
        {"source": None},
        {"parameters": []},
        {"results": {}},
        {"results": [{"test": "a", "result": True}]},
        {"results": [{"test": "a", "result": "success", "ci_job": "web"}]},
        {"results": [{"test": "a", "result": " "}]},
        {"results": [{"test": "", "result": "success"}]},
    ],
)
def test_malformed_results_are_rejected(options):
    with pytest.raises(ValueError):
        results.parse(run(**options))


def test_duplicate_keys_fail_closed(tmp_path):
    path = tmp_path / "run.json"
    path.write_text(
        json.dumps(run()).replace('"success"', '"failure", "result": "success"'), encoding="utf-8"
    )
    with pytest.raises(ValueError):
        results.load([path])
