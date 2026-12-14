"""D22/A24. Network responses below are synthetic and read-only."""

import hashlib
import json
import subprocess
import sys
from copy import deepcopy
from pathlib import Path

import pytest

from vicugna_inspector import actions, trials

REPO = "example/test"
HEAD = "a" * 40
MERGE = "b" * 40
TARGET = "c" * 64
PLAN = "d" * 64
CHECK = {"id": "T", "test": "booking", "format": "generic", "ci_job": "tests"}
DONE = {"status": "completed", "conclusion": "success"}


@pytest.fixture
def run():
    return {
        "schema": "vicugna-inspector.actions/v1",
        "repository": REPO,
        "run_id": 7,
        "attempt": 2,
        "head_sha": HEAD,
        "event": "pull_request",
        **DONE,
        "jobs": [
            {
                "id": 10,
                "name": "tests",
                "run_id": 7,
                "run_attempt": 2,
                "head_sha": HEAD,
                **DONE,
                "steps": [{"number": 3, **DONE}],
            }
        ],
        "captures": [
            {
                "job_id": 10,
                "ci_job": "tests",
                "step": 3,
                "tested_sha": MERGE,
                "merge_sha": MERGE,
                "results": {
                    "schema": "vicugna-inspector.results/v1",
                    "source": "fixture",
                    "run_id": "7",
                    "attempt": 2,
                    "language": "javascript",
                    "timestamp": "2026-12-15T12:00:00Z",
                    "target": TARGET,
                    "plan_hash": PLAN,
                    "results": [{"test": "booking", "result": "success"}],
                },
            }
        ],
    }


def load(tmp_path, *snapshots, ref="merge", commit=MERGE, dirty=False):
    origin = hashlib.sha256(f"https://github.com/{REPO}.git".encode()).hexdigest()
    git = {"commit": commit, "dirty": dirty, "repository": origin, "parents": ["e" * 40, HEAD]}
    paths = []
    for index, snapshot in enumerate(snapshots):
        path = tmp_path / f"snapshot-{index}.json"
        path.write_text(json.dumps(snapshot), encoding="utf-8")
        paths.append(path)
    return actions.load(paths, {"git": git}, {"ci": {"ref": ref, "repository": REPO}})


def decision(records):
    return trials.evaluate([CHECK], records, TARGET, PLAN)[0]


def test_a24_refs_and_individual_results(run, tmp_path):
    records, jobs = load(tmp_path, run)
    assert decision(records)["state"] == "satisfied"
    assert jobs[0]["head_sha"] == HEAD and jobs[0]["tested_sha"] == MERGE
    assert jobs[0]["attempt"] == 2
    assert decision(load(tmp_path, run, ref="head", commit=HEAD)[0])["reasons"] == ["CI_WRONG_SHA"]
    run["captures"][0]["tested_sha"] = HEAD
    assert decision(load(tmp_path, run, ref="head", commit=HEAD)[0])["state"] == "satisfied"
    assert decision(load(tmp_path, run)[0])["reasons"] == ["CI_WRONG_SHA"]
    run["captures"] = []
    records, jobs = load(tmp_path, run)
    assert records == [] and jobs[0]["reason"] == "CI_NO_RESULTS"
    assert decision(records)["reasons"] == ["NO_RECORD"]


def test_a24_push_separate_from_pr(run, tmp_path):
    run["event"] = "push"
    capture = run["captures"][0]
    del capture["merge_sha"]
    capture["tested_sha"] = HEAD
    assert decision(load(tmp_path, run, ref="commit", commit=HEAD)[0])["state"] == "satisfied"
    assert decision(load(tmp_path, run, ref="head", commit=HEAD)[0])["reasons"] == ["CI_WRONG_REF"]


@pytest.mark.parametrize(
    "place,key,value,reason",
    [
        ("job", "conclusion", "skipped", "CI_SKIPPED"),
        ("step", "conclusion", "skipped", "CI_SKIPPED"),
        ("step", "status", "in_progress", "CI_INCOMPLETE"),
        ("job", "conclusion", "failure", "CI_FAILED"),
        ("run", "conclusion", "cancelled", "CI_CANCELLED"),
        ("run", "repository", "example/other", "CI_WRONG_REPOSITORY"),
        ("job", "run_attempt", 1, "CI_WRONG_ATTEMPT"),
        ("results", "attempt", 1, "CI_WRONG_ATTEMPT"),
        ("job", "run_id", 9, "CI_WRONG_RUN"),
        ("results", "run_id", "9", "CI_WRONG_RUN"),
        ("job", "head_sha", MERGE, "CI_WRONG_SHA"),
        ("capture", "step", 4, "CI_MISSING_STEP"),
        ("results", "target", "e" * 64, "WRONG_TARGET"),
        ("results", "plan_hash", "e" * 64, "WRONG_PLAN"),
    ],
)
def test_reject_inconsistent_metadata(tmp_path, run, place, key, value, reason):
    job = run["jobs"][0]
    capture = run["captures"][0]
    where = {
        "run": run,
        "job": job,
        "step": job["steps"][0],
        "capture": capture,
        "results": capture["results"],
    }
    where[place][key] = value
    item = decision(load(tmp_path, run)[0])
    assert item["reasons"] == [reason] and not item["accepted"]


def test_a24_cannot_override_a_skipped_job(tmp_path, run):
    other = deepcopy(run)
    other["jobs"][0]["conclusion"] = "skipped"
    with pytest.raises(ValueError, match="Contradictory"):
        load(tmp_path, run, other)
    other["head_sha"] = "c" * 40
    with pytest.raises(ValueError, match="Contradictory"):
        load(tmp_path, other, run)


def test_same_metadata_multiple_captures(tmp_path, run):
    other = deepcopy(run)
    other["captures"][0]["results"]["results"][0]["result"] = "failure"
    records, jobs = load(tmp_path, run, other)
    assert len(jobs) == 2
    assert decision(records)["state"] == "review"
    assert (records, jobs) == load(tmp_path, other, run)
    assert decision(load(tmp_path, run, run)[0])["reasons"] == ["DUPLICATE"]


def test_cannot_relabel_job_or_artifact(tmp_path, run):
    run["jobs"].append(dict(run["jobs"][0], id=11, name="other"))
    run["captures"].append(dict(run["captures"][0], job_id=11))
    with pytest.raises(ValueError):
        load(tmp_path, run)
    run["captures"][1]["ci_job"] = "other"
    with pytest.raises(ValueError, match="Contradictory"):
        load(tmp_path, run)


def test_uncommitted_and_unknown_targets(tmp_path, run):
    assert decision(load(tmp_path, run, dirty=True)[0])["reasons"] == ["CI_DIRTY"]
    assert decision(load(tmp_path, run, commit=None)[0])["reasons"] == ["CI_NO_GIT"]
    assert decision(load(tmp_path, run, commit=HEAD)[0])["reasons"] == ["CI_WRONG_SHA"]


@pytest.mark.parametrize(
    "name", ["../untrusted.json", "https://example.org/payload.json", "../../plan.json", "bad.xml"]
)
def test_unsafe_references(tmp_path, run, name):
    run["captures"][0]["results"] = name
    with pytest.raises(ValueError):
        load(tmp_path, run)


def test_fetch_uses_only_fixed_get_endpoints(monkeypatch, run):
    called = []
    monkeypatch.setenv("GH_DEBUG", "api")
    monkeypatch.setenv("GH_HOST", "elsewhere")
    monkeypatch.setattr(actions.shutil, "which", lambda _: str(Path.cwd().parent / "system-gh"))

    def request(args, **settings):
        assert args[1:-1] == ["api", "--hostname", "github.com", "--method", "GET"]
        assert settings["env"]["GH_CONFIG_DIR"] == settings["cwd"]
        assert not ({"GH_HOST", "GH_DEBUG"} & settings["env"].keys())
        assert settings["stderr"] == subprocess.DEVNULL
        called.append(args[-1])
        if "jobs?" in called[-1]:
            obj = {"total_count": 1, "jobs": [dict(run["jobs"][0], html_url="private")]}
        else:
            obj = {
                **run,
                "id": 7,
                "run_attempt": 2,
                "repository": {"full_name": REPO},
                "actor": "private",
            }
        return subprocess.CompletedProcess(args, 0, json.dumps(obj).encode())

    monkeypatch.setattr(subprocess, "run", request)
    assert actions.fetch(REPO, 7, 2) == dict(run, captures=[])
    base = "repos/example/test/actions/runs/7/attempts/2"
    assert called == [base, base + "/jobs?per_page=100&page=1"]


@pytest.mark.parametrize(
    "repo",
    ["a/..", "../a", "a/b?x", "a/a/b", "a/--bad/?", "@/a", "https://github.com/example/test"],
)
def test_untrusted_repository_rejected_before_fetch(repo, monkeypatch):
    monkeypatch.setattr(actions, "_get", lambda _: pytest.fail("unexpected network"))
    with pytest.raises(ValueError):
        actions.fetch(repo, 1, 1)


def test_a24_offline_demo(tmp_path):
    example = Path(__file__).resolve().parents[1] / "examples/actions.py"
    out = tmp_path / "demo"
    subprocess.run([sys.executable, example, out], check=True)
    initial = json.loads((out / "metadata/report.json").read_text(encoding="utf-8"))
    assert initial["coverage"] == {"required": 5, "satisfied": 0}
    checked = json.loads((out / "checked/report.json").read_text(encoding="utf-8"))
    assert checked["coverage"] == {"required": 5, "satisfied": 1}
    reasons = [i["reasons"] for i in checked["items"]]
    assert reasons == [[], ["CI_WRONG_SHA"], ["CI_SKIPPED"], ["CI_WRONG_ATTEMPT"], ["NO_RECORD"]]
    html = (out / "checked/report.html").read_text(encoding="utf-8")
    assert all(code in html for row in reasons for code in row)


@pytest.mark.parametrize("failure", ["failure", "error", "unknown"])
def test_a24_failed_job_retains_confirmed_individual_failures(tmp_path, run, failure):
    other = deepcopy(run)
    job = other["jobs"][0]
    capture = other["captures"][0]
    other["run_id"] = job["run_id"] = 8
    job["id"] = capture["job_id"] = 11
    capture["results"]["run_id"] = "8"
    capture["results"]["results"][0]["result"] = failure
    for stage in (other, job, job["steps"][0]):
        stage["conclusion"] = "failure"
    combined = decision(load(tmp_path, run, other)[0])
    isolated = decision(load(tmp_path, other)[0])
    if failure == "unknown":
        assert combined["state"] == isolated["state"] == "indeterminate"
        assert "UNKNOWN_RESULT" in combined["reasons"]
    else:
        assert combined["state"] == "review"
        assert isolated["state"] == "mismatch"
    capture["tested_sha"] = HEAD
    assert decision(load(tmp_path, run, other)[0])["state"] == "satisfied"
    assert decision(load(tmp_path, other)[0])["reasons"] == ["CI_WRONG_SHA"]


def test_merge_checkout_must_include_the_pr_head(tmp_path, run):
    run["head_sha"] = run["jobs"][0]["head_sha"] = "f" * 40
    assert decision(load(tmp_path, run)[0])["reasons"] == ["CI_WRONG_SHA"]


def test_pagination_refuses_missing_jobs(monkeypatch, run):
    def get(endpoint):
        if "jobs?" in endpoint:
            return {"total_count": 2, "jobs": run["jobs"]}
        return {**run, "id": 7, "run_attempt": 2, "repository": {"full_name": REPO}}

    monkeypatch.setattr(actions, "_get", get)
    with pytest.raises(ValueError):
        actions.fetch(REPO, 7, 2)


def test_api_read_failure_does_not_echo_response_or_credentials(monkeypatch):
    def request(*args, **kwargs):
        raise subprocess.CalledProcessError(1, args, stderr=b"sensitive response")

    monkeypatch.setattr(actions.shutil, "which", lambda _: str(Path.cwd().parent / "system-gh"))
    monkeypatch.setattr(subprocess, "run", request)
    with pytest.raises(ValueError) as caught:
        actions.fetch(REPO, 7, 2)
    assert "sensitive" not in str(caught.value)


def test_local_gh_is_never_called(monkeypatch):
    monkeypatch.setattr(actions.shutil, "which", lambda _: str(Path.cwd() / "gh"))
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("untrusted binary"))
    with pytest.raises(ValueError):
        actions.fetch(REPO, 7, 2)
