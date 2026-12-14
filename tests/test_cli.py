"""Cross-layer acceptance of the public CLI and lock lifecycle."""

import hashlib
import json
import shutil
import subprocess

import pytest
import yaml

from vicugna_inspector import cli, plans


def run(*args, code=0):
    assert cli.main(list(map(str, args))) == code


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


@pytest.fixture
def target(tmp_path):
    folder = tmp_path / "target"
    folder.mkdir()
    (folder / "guide.md").write_bytes("担当者：TBD".encode())
    return folder


def lock(folder, checks, name="first", **options):
    source = folder.parent / (name + ".json")
    output = folder.parent / (name + ".lock.json")
    save(source, {"schema": plans.PLAN, "id": name, "root": "target", "checks": checks, **options})
    run("lock", source, "--out", output)
    return output


def check(locked, *args, code=0, name="report"):
    output = locked.parent / name
    run("check", locked, *args, "--out", output, code=code)
    return read(output / "report.json")


EXISTS = {"id": "G", "rule": "file.exists", "path": "guide.md"}


@pytest.mark.parametrize(
    ("checks", "status", "code"),
    [
        ([], "no_items", 0),
        ([{**EXISTS, "required": False}], "no_items", 0),
        ([{**EXISTS, "applicable": "unknown"}], "on_hold", 2),
        (
            [
                {
                    **EXISTS,
                    "applicable": False,
                    "exception": {"expires": "2000-01-01", "reason": "scope", "owner": "QA"},
                }
            ],
            "on_hold",
            2,
        ),
        (
            [
                {
                    **EXISTS,
                    "applicable": False,
                    "exception": {"expires": "2999-01-01", "reason": "scope", "owner": "QA"},
                }
            ],
            "no_items",
            0,
        ),
    ],
)
def test_a01_ratios_not_defined(target, tmp_path, checks, status, code):
    run("scan", target, "--out", tmp_path / "scan")
    result = read(tmp_path / "scan/report.json")
    assert result["status"] == "no_plan" and result["coverage"] is None
    result = check(lock(target, checks), code=code)
    assert result["status"] == status and result["coverage"] is None
    if checks and not checks[0].get("required", True):
        assert result["optional_coverage"] == {"satisfied": 1, "required": 1}


def test_a02_manual_oracle():
    from pathlib import Path

    expected = read(Path(__file__).resolve().parents[1] / "examples/expected.json")
    booking = expected["booking"]
    assert booking["initial"]["coverage"] == {"satisfied": 8 + 1, "required": 12}
    assert booking["initial"]["submitted_successes"] == 8 + 2 + 2
    work = expected["construction"]
    assert work["initial"]["satisfied"] == ["C01", "C02", "C03"]
    assert work["initial"]["mismatch"] == ["C04"]
    assert work["initial"]["missing_evidence"] == ["C05"]
    assert work["difference_jpy"] == 32_000_000 - 30_000_000
    assert len(work["required"]) == 5


@pytest.mark.skipif(not shutil.which("git"), reason="Git required for A03")
def test_a03_modified_worktree_cannot_use_previous_success(target, tmp_path):
    def git(*args):
        subprocess.run(["git", *args], cwd=target, check=True)

    git("init", "-q")
    git("add", ".")
    git("-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm", "fixture")
    checks = [{"id": "T", "rule": "test", "test": "booking::reserve"}]
    path = lock(target, checks)
    frozen = read(path)
    xml = tmp_path / "run.xml"
    xml.write_bytes(b'<testsuite><testcase classname="booking" name="reserve"/></testsuite>')
    record = save(
        tmp_path / "run.json",
        {
            "schema": "vicugna-inspector.run/v1",
            "target": frozen["target"],
            "plan_hash": frozen["plan_hash"],
            "run_id": "one",
            "source": "pytest",
            "attempt": 1,
            "timestamp": "2026-12-01T11:00:00Z",
            "xml": "run.xml",
            "sha256": hashlib.sha256(xml.read_bytes()).hexdigest(),
        },
    )
    assert check(path, "--evidence", record)["coverage"]["satisfied"] == 1
    (target / "guide.md").write_bytes(b"new")
    stale = check(path, "--evidence", record, code=2, name="stale")
    assert stale["status"] == "stale" and stale["coverage"] is None
    assert stale["manifest"]["git"]["commit"] == frozen["manifest"]["git"]["commit"]
    path2 = lock(target, checks, name="new")
    new = check(path2, "--evidence", record, code=1, name="new")
    assert new["items"][0]["reasons"] == ["WRONG_TARGET"]


def test_a05_follow_up_keeps_retired_gaps(tmp_path, target):
    missing = {**EXISTS, "path": "missing.md"}
    check(lock(target, [missing], scope_complete=True), code=1)
    empty = lock(target, [], name="smaller")
    for source, output in [("report", "reduced"), ("reduced", "again")]:
        changes = check(empty, "--previous", tmp_path / source / "report.json", name=output)[
            "changes"
        ]
        assert changes["retired"] == ["G"]
        assert changes["resolved"] == []


def test_init_edit_lock_and_verify_document_example(target, tmp_path, monkeypatch):
    plan = tmp_path / "draft.yaml"
    run("init", target, "--profile", "documents", "--out", plan)
    data = yaml.safe_load(plan.read_text(encoding="utf-8"))
    assert data["checks"] == []
    (target / "appendix-1.pdf").write_bytes(b"fixture")
    data.update(
        scope_complete=True,
        include=["guide.md", "appendix-1.pdf"],
        checks=[
            {"id": "GUIDE-01", "rule": "file.exists", "path": "appendix-1.pdf"},
            {
                "id": "GUIDE-02",
                "rule": "field.filled",
                "source": {"path": "guide.md", "label": "担当者"},
                "reject": ["TBD", "未定"],
            },
        ],
    )
    plan.write_text(yaml.safe_dump(data), encoding="utf-8")
    monkeypatch.chdir(target)
    locked = tmp_path / "locks" / "draft.lock.json"
    run("lock", plan, "--out", locked)
    result = check(locked, code=1)
    assert result["coverage"] == {"satisfied": 1, "required": 2}
    assert result["items"][1]["source"]["line"] == 1
    assert result["approval"] == {"state": "unknown"}
    # Synthetic bytes have a .pdf extension but are not a readable PDF.
    assert result["manifest"]["counts"]["partial"] == 1
    assert result["manifest"]["files"][0]["reason"] == "INVALID_DATA"


@pytest.mark.parametrize("change", ["mapping", "plan", "lock", "checksum", "traces"])
def test_untrusted_inputs_cannot_override_fixed_plan(target, tmp_path, change):
    mapping = save(tmp_path / "m.json", {"schema": plans.MAPPING, "bindings": []})
    path = lock(target, [EXISTS], mapping=mapping.name)
    frozen = read(path)
    if change == "mapping":
        save(mapping, {"schema": plans.MAPPING, "bindings": [{}]})
    elif change == "plan":
        save(tmp_path / "first.json", {**frozen["plan"], "checks": []})
    else:
        if change == "traces":
            frozen["traces"] = [{"id": "fabricated"}]
        else:
            frozen["plan"]["checks"] = []
        if change != "checksum":
            del frozen["checksum"]
            frozen["checksum"] = plans.digest(frozen)
        save(path, frozen)
    run("check", path, code=2)


@pytest.mark.parametrize(
    "checks",
    [
        [EXISTS, EXISTS],
        [{"id": "a", "rule": "unknown"}],
        [{**EXISTS, "applicable": False}],
        [{**EXISTS, "required": "no"}],
        [{**EXISTS, "path": "../secret.txt"}],
        [{"rule": "test", "test": "module::name", "id": name} for name in ("A", "B")],
    ],
)
def test_invalid_plan_rejected(checks):
    with pytest.raises(ValueError):
        plans.validate({"schema": plans.PLAN, "id": "demo", "root": ".", "checks": checks})


def test_no_overwrite_or_output_inside_target(target, tmp_path):
    run("scan", target, "--out", target / "report", code=2)
    run("init", target, "--out", target / "plan.yaml", code=2)
    assert [p.name for p in target.iterdir()] == ["guide.md"]
    path = tmp_path / "outside.json"
    save(path, {"existing": True})
    run("init", target, "--out", path, code=2)
    assert read(path) == {"existing": True}


def test_shared_mode_hides_identifiers_and_errors(target, tmp_path, capsys):
    locked = lock(target, [{**EXISTS, "id": "private-label"}])
    capsys.readouterr()
    check(locked, "--shared")
    run("check", tmp_path / "private-name", "--shared", code=2)
    out, err = capsys.readouterr()
    files = "".join(p.read_text(encoding="utf-8") for p in (tmp_path / "report").iterdir())
    for value in ["private-name", "private-label", "guide.md", read(locked)["target"]]:
        assert value not in files + out + err


def test_unparseable_is_not_a_pass(target):
    (target / "bad.yaml").write_bytes(b"x: true\nx: true")
    result = check(
        lock(
            target, [{"id": "X", "rule": "value.check", "source": {"path": "bad.yaml", "key": "x"}}]
        ),
        code=2,
    )
    assert result["coverage"] == {"satisfied": 0, "required": 1}
    assert result["items"][0]["state"] == "indeterminate"


def test_output_parent_traversal_does_not_create_directories_inside_target(target, tmp_path):
    run("scan", target, "--out", target / "created" / ".." / ".." / "outside")
    assert (tmp_path / "outside/report.json").is_file()
    assert not (target / "created").exists()


def test_relaxing_suite_policy_keeps_old_obligation(target, tmp_path):
    checks = [{"id": "T", "rule": "test", "test": "module::case"}]
    check(lock(target, checks, execution="suite"), code=1)
    result = check(
        lock(target, checks, name="relaxed"),
        "--previous",
        tmp_path / "report/report.json",
        code=1,
        name="second",
    )
    assert result["changes"]["retired"] == ["T"]
    assert result["changes"]["new"] == ["T"]
    assert not result["changes"]["resolved"]


@pytest.mark.parametrize("value", ["module::", "::name", "missing"])
def test_test_identity_requires_both_parts(value):
    with pytest.raises(ValueError):
        plans.validate(
            {
                "schema": plans.PLAN,
                "id": "a",
                "root": ".",
                "checks": [{"id": "T", "rule": "test", "test": value}],
            }
        )
