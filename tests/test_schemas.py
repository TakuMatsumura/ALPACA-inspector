"""D24/A26: packaged contracts, adapter examples and real CLI compatibility."""

import json
import subprocess
import sys
from copy import deepcopy
from importlib.resources import files
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, ValidationError

from vicugna_inspector import cli, plans, reports

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
CONTRACTS = ("plan", "mapping", "results", "report")


def validator(name):
    path = files("vicugna_inspector").joinpath("schemas", f"{name}.schema.json")
    schema = json.loads(path.read_text("utf-8"))
    assert schema["properties"]["schema"]["const"] == f"vicugna-inspector.{name}/v1"
    return Draft202012Validator(schema)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def example(tmp_path_factory):
    output = tmp_path_factory.mktemp("extension") / "demo"
    subprocess.run([sys.executable, EXAMPLES / "extensions.py", output], check=True)
    return output


def artifact(example, name):
    return read(example / ("report/report.json" if name == "report" else f"{name}.json"))


@pytest.mark.parametrize("name", CONTRACTS)
def test_a26_schema_and_instances(example, name):
    contract = validator(name)
    contract.check_schema(contract.schema)
    data = artifact(example, name)
    contract.validate(data)
    for key in contract.schema["required"]:
        with pytest.raises(ValidationError):
            contract.validate({k: v for k, v in data.items() if k != key})
    with pytest.raises(ValidationError):
        contract.validate({**data, "unsupported": True})


def test_a26_trace_history_and_independent_approval(example):
    report = artifact(example, "report")
    assert report["coverage"] == {"satisfied": 1, "required": 1}
    assert report["approval"] == {"state": "unknown"}
    assert report["provenance"] == "unverified"
    assert report["items"][0]["links"] == ["R01", "D01", "booking.js"]
    assert report["items"][0]["accepted"][0]["result"] == "success"
    assert "1/1" in (example / "report/report.html").read_text(encoding="utf-8")
    shared = reports.redact(report)
    validator("report").validate(shared)
    with pytest.raises(ValidationError):
        validator("report").validate({**shared, "target": report["target"]})


@pytest.mark.parametrize("name", CONTRACTS)
def test_a26_unknown_version_rejected_by_schema_and_cli(name, example, tmp_path, capsys):
    data = artifact(example, name)
    data["schema"] = f"vicugna-inspector.{name}/v2"
    with pytest.raises(ValidationError):
        validator(name).validate(data)
    path = tmp_path / f"{name}.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    if name in ("plan", "mapping"):
        if name == "mapping":
            plan = artifact(example, "plan")
            plan["root"] = str(example / "target")
            path = tmp_path / "plan.json"
            path.write_text(json.dumps(plan), encoding="utf-8")
        args = ["lock", str(path), "--out", str(tmp_path / "bad.json")]
    else:
        option = "--results" if name == "results" else "--previous"
        args = [
            "check",
            str(example / "lock.json"),
            option,
            str(path),
            "--out",
            str(tmp_path / "report"),
        ]
    assert cli.main(args) == 2
    message = capsys.readouterr().err.lower()
    assert "unsupported" in message and "schema" in message
    assert not (tmp_path / "bad.json").exists()
    assert not (tmp_path / "report").exists()


def test_unknown_result_is_valid_text_but_never_success(example, tmp_path):
    data = artifact(example, "results")
    data["results"][0]["result"] = "vendor:unknown"
    validator("results").validate(data)
    path = tmp_path / "inconclusive.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    args = [
        "check",
        str(example / "lock.json"),
        "--results",
        str(path),
        "--out",
        str(tmp_path / "out"),
    ]
    assert cli.main(args) == 2
    report = read(tmp_path / "out/report.json")
    validator("report").validate(report)
    assert report["coverage"] == {"satisfied": 0, "required": 1}
    assert report["items"][0]["reasons"] == ["UNKNOWN_RESULT"]
    assert report["items"][0]["state"] == "indeterminate"


@pytest.mark.parametrize(
    ("name", "collection", "field"),
    [
        ("plan", "checks", "rule"),
        ("mapping", "bindings", "status"),
        ("report", "items", "state"),
    ],
)
def test_unsupported_control_values_fail_schema(example, name, collection, field):
    data = artifact(example, name)
    data[collection][0][field] = "unrecognized"
    with pytest.raises(ValidationError):
        validator(name).validate(data)


def test_distributed_plans_and_mapping_use_compatible_selectors():
    plan_schema = validator("plan")
    for name in (
        "booking-demo/plan",
        "construction/plan",
        "monorepo/packages",
        "monorepo/language",
    ):
        plan_schema.validate(plans.read(EXAMPLES / (name + ".yaml")))
    validator("mapping").validate(plans.read(EXAMPLES / "booking-demo/mapping.yaml"))


def test_shared_and_local_scan_have_no_coverage(example, tmp_path):
    for mode, extra in (("local", []), ("shared", ["--shared"])):
        output = tmp_path / mode
        assert cli.main(["scan", str(example / "target"), "--out", str(output), *extra]) == 0
        scan = read(output / "report.json")
        contract = validator("report")
        contract.validate(scan)
        with pytest.raises(ValidationError):
            contract.validate({**scan, "coverage": {"satisfied": 1, "required": 1}})


def test_strict_rule_fields_and_applicability(example):
    data = artifact(example, "plan")
    contract = validator("plan")
    draft = deepcopy(data)
    draft["checks"][0].update(applicable=False)
    with pytest.raises(ValidationError):
        contract.validate(draft)
    draft["checks"][0]["exception"] = {"owner": "qa", "reason": "deferred", "expires": "2027-01-01"}
    contract.validate(draft)
    for change in (
        {"unknown": True},
        {"format": "pytest"},
        {"parameters": []},
        {"required": "yes"},
    ):
        with pytest.raises(ValidationError):
            contract.validate({**data, "checks": [data["checks"][0] | change]})
