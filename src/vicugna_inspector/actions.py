"""Read-only GitHub Actions metadata and offline, checkout-bound test records."""

import hashlib
import json
import os
import re
import shutil
import subprocess
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory

from . import readers, results

_SCHEMA = "vicugna-inspector.actions/v1"
_RUN = {"repository", "run_id", "attempt", "event", "head_sha", "status", "conclusion"}
_JOB = {"id", "name", "run_id", "run_attempt", "head_sha", "status", "conclusion", "steps"}
_STEP = {"number", "status", "conclusion"}
_MAX_JOBS = 1000
_BUDGET = 32 * 1024**2


def _require(ok):
    if not ok:
        raise ValueError("Invalid GitHub Actions metadata")


def _object(value, keys):
    _require(type(value) is dict and value.keys() == keys)


def _positive(value):
    _require(type(value) is int and 0 < value < 2**63)


def _text(value):
    _require(type(value) is str and 0 < len(value) <= 512 and value.strip() and value.isprintable())


def _sha(value):
    _require(type(value) is str and re.fullmatch("[a-f0-9]{40}", value) and value != "0" * 40)


def _repository(repo):
    _text(repo)
    _require(
        re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9-]{0,38}/[a-zA-Z0-9_.-]{1,100}", repo)
        and repo.split("/")[1] not in {".", ".."}
    )


def validate(ci: dict) -> None:
    _object(ci, {"repository", "ref"})
    _repository(ci["repository"])
    _require(ci["ref"] in ("head", "merge", "commit"))


def _state(obj):
    _text(obj["status"])
    if obj["conclusion"] is not None:
        _text(obj["conclusion"])


def _snapshot(data):
    _object(data, _RUN | {"schema", "jobs", "captures"})
    _require(data["schema"] == _SCHEMA)
    _repository(data["repository"])
    _text(data["event"])
    _sha(data["head_sha"])
    _positive(data["run_id"])
    _positive(data["attempt"])
    _state(data)
    _require(type(data["jobs"]) is list and len(data["jobs"]) <= _MAX_JOBS)
    _require(type(data["captures"]) is list and len(data["captures"]) <= 10_000)
    ids = set()
    for job in data["jobs"]:
        _object(job, _JOB)
        for key in ("id", "run_id", "run_attempt"):
            _positive(job[key])
        _require(job["id"] not in ids)
        ids.add(job["id"])
        _text(job["name"])
        _sha(job["head_sha"])
        _state(job)
        _require(type(job["steps"]) is list)
        numbers = set()
        for step in job["steps"]:
            _object(step, _STEP)
            _positive(step["number"])
            _require(step["number"] not in numbers)
            numbers.add(step["number"])
            _state(step)
        job["steps"].sort(key=lambda step: step["number"])
    data["jobs"].sort(key=lambda job: job["id"])
    return data


def _get(endpoint):
    # Only fixed github.com REST paths are allowed. Ignore project-local
    # executables, gh aliases, interactive prompts, inherited host and debug flags.
    executable = shutil.which("gh")
    if not executable or Path(executable).resolve().is_relative_to(Path.cwd().resolve()):
        raise ValueError("Install GitHub CLI outside the working directory")
    keep = {
        "PATH",
        "SystemRoot",
        "SYSTEMROOT",
        "GH_TOKEN",
        "GITHUB_TOKEN",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "HTTPS_PROXY",
        "HTTP_PROXY",
        "NO_PROXY",
        "https_proxy",
        "http_proxy",
        "no_proxy",
    }
    env = {key: value for key, value in os.environ.items() if key in keep}
    with TemporaryDirectory() as directory:
        env.update(
            GH_CONFIG_DIR=directory,
            HOME=directory,
            GH_PROMPT_DISABLED="1",
            GH_NO_UPDATE_NOTIFIER="1",
            GH_NO_EXTENSION_UPDATE_NOTIFIER="1",
        )
        try:
            response = subprocess.run(
                [
                    str(Path(executable).resolve()),
                    "api",
                    "--hostname",
                    "github.com",
                    "--method",
                    "GET",
                    endpoint,
                ],
                env=env,
                cwd=directory,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                check=True,
                timeout=30,
            )
        except (OSError, subprocess.SubprocessError):
            raise ValueError(
                "GitHub read failed. Check CLI access, repository, run and attempt"
            ) from None
    _require(len(response.stdout) <= _BUDGET)
    return readers.load_data(response.stdout.decode("utf-8"), ".json")


def fetch(repo: str, run_id: int, attempt: int) -> dict:
    """Read only run and job metadata, deliberately omitting actor, logs and URLs."""
    _repository(repo)
    _positive(run_id)
    _positive(attempt)
    endpoint = f"repos/{repo}/actions/runs/{run_id}/attempts/{attempt}"
    try:
        run = _get(endpoint)
        _require(run["repository"]["full_name"].casefold() == repo.casefold())
        _positive(run["id"])
        _positive(run["run_attempt"])
        _require(run["id"] == run_id and run["run_attempt"] == attempt)
        data = {key: run[key] for key in ("event", "head_sha", "status", "conclusion")}
        data.update(
            schema=_SCHEMA, repository=repo, run_id=run_id, attempt=attempt, jobs=[], captures=[]
        )
        if run["event"] == "pull_request" and run.get("pull_requests"):
            _require(all(pr["head"]["sha"] == run["head_sha"] for pr in run["pull_requests"]))
        page = 1
        count = None
        while True:
            payload = _get(f"{endpoint}/jobs?per_page=100&page={page}")
            if count is None:
                count = payload["total_count"]
                _require(type(count) is int and 0 <= count <= _MAX_JOBS)
            batch = payload["jobs"]
            _require(payload["total_count"] == count and type(batch) is list)
            for raw in batch:
                job = {key: raw[key] for key in _JOB - {"steps"}}
                job["steps"] = [{k: step[k] for k in _STEP} for step in raw.get("steps", [])]
                data["jobs"].append(job)
            if len(data["jobs"]) == count:
                return _snapshot(data)
            _require(len(batch) == 100 and len(data["jobs"]) < count)
            page += 1
    except (KeyError, TypeError, AttributeError):
        raise ValueError("Incomplete GitHub metadata") from None


def _read(path, root):
    _require(root is None or not path.resolve().is_relative_to(root.resolve()))
    _require(path.suffix.lower() == ".json" and not path.is_symlink() and path.is_file())
    with path.open("rb") as stream:
        raw = stream.read(_BUDGET + 1)
    _require(len(raw) <= _BUDGET)
    data = readers.load_data(raw.decode("utf-8-sig"), ".json")
    _require(type(data) is dict)
    return data


def _sibling(path, name, root):
    _require(type(name) is str and re.fullmatch(r"[a-zA-Z0-9_.-]+\.json", name))
    return _read(path.with_name(name), root)


def _envelope(path, root):
    data = _read(path, root)
    _require(data.get("schema") == _SCHEMA)
    if "metadata" in data:
        _object(data, {"schema", "metadata", "captures"})
        snapshot = _sibling(path, data["metadata"], root)
        _require(snapshot.get("captures") == [])
        data = dict(snapshot, captures=data["captures"])
    return _snapshot(data)


def _origin(repo):
    # sources._git_snapshot strips any user info through the last '@'.
    return {
        hashlib.sha256(f"{prefix}{repo}{suffix}".encode()).hexdigest()
        for prefix in ("https://github.com/", "github.com:", "github.com/")
        for suffix in ("", ".git")
    }


def _execution(obj):
    conclusion = obj["conclusion"]
    if conclusion == "skipped":
        return "CI_SKIPPED"
    if conclusion == "cancelled":
        return "CI_CANCELLED"
    if obj["status"] != "completed" or conclusion is None:
        return "CI_INCOMPLETE"
    if conclusion not in ("success", "failure"):
        return "CI_INCOMPLETE"
    return None


def _reason(run, job, capture, payload, git, ci, latest):
    if run["repository"].casefold() != ci["repository"].casefold():
        return "CI_WRONG_REPOSITORY"
    if not git or not git.get("commit"):
        return "CI_NO_GIT"
    if git.get("repository") not in _origin(ci["repository"]):
        return "CI_WRONG_REPOSITORY"
    if git.get("dirty") is not False:
        return "CI_DIRTY"
    if job["run_id"] != run["run_id"] or (capture and payload["run_id"] != str(run["run_id"])):
        return "CI_WRONG_RUN"
    if (
        run["attempt"] != latest
        or job["run_attempt"] != latest
        or (capture and payload["attempt"] != latest)
    ):
        return "CI_WRONG_ATTEMPT"
    if job["head_sha"] != run["head_sha"]:
        return "CI_WRONG_SHA"
    if ci["ref"] == "commit":
        if run["event"] not in ("push", "workflow_dispatch", "schedule"):
            return "CI_WRONG_REF"
    elif run["event"] != "pull_request":
        return "CI_WRONG_REF"
    if reason := _execution(job) or _execution(run):
        return reason
    if not capture:
        return "CI_NO_RESULTS"
    step = next((s for s in job["steps"] if s["number"] == capture["step"]), None)
    if not step:
        return "CI_MISSING_STEP"
    if reason := _execution(step):
        return reason
    expected = capture["merge_sha"] if ci["ref"] == "merge" else run["head_sha"]
    if capture["tested_sha"] != expected or expected != git["commit"]:
        return "CI_WRONG_SHA"
    if ci["ref"] == "merge":
        parents = git.get("parents", [])
        if len(parents) != 2 or parents[1] != run["head_sha"]:
            return "CI_WRONG_SHA"
    # A failed job can carry genuine individual failures. Mark this only after
    # proving those results belong to the expected run, step and checkout.
    if any(stage["conclusion"] == "failure" for stage in (run, job, step)):
        return "CI_FAILED"
    return None


def _consistent(known, key, value):
    if known.setdefault(key, value) != value:
        raise ValueError("Contradictory GitHub Actions metadata")


def _captures(run, key, known):
    jobs = {job["id"]: job["name"] for job in run["jobs"]}
    captures = defaultdict(list)
    fields = {"job_id", "ci_job", "step", "tested_sha", "results"}
    if run["event"] == "pull_request":
        fields.add("merge_sha")
    for capture in run["captures"]:
        _object(capture, fields)
        _positive(capture["job_id"])
        _positive(capture["step"])
        _text(capture["ci_job"])
        _require(jobs.get(capture["job_id"]) == capture["ci_job"])
        _sha(capture["tested_sha"])
        if "merge_sha" in fields:
            _sha(capture["merge_sha"])
            _require(capture["merge_sha"] != run["head_sha"])
            _consistent(known, ("merge", key, run["attempt"]), capture["merge_sha"])
        _consistent(
            known,
            ("checkout", key, run["attempt"], capture["job_id"], capture["step"]),
            capture["tested_sha"],
        )
        captures[capture["job_id"]].append(capture)
    return captures


def load(paths: list[Path], manifest: dict, plan: dict, *, root: Path | None = None):
    """Join explicitly supplied captures with immutable metadata, entirely offline."""
    if not paths:
        return [], []
    ci = plan.get("ci")
    validate(ci)
    latest = defaultdict(int)
    known = {}
    runs = []
    budget = _BUDGET
    for path in paths:
        run = _envelope(path, root)
        budget -= len(json.dumps(run))
        _require(budget >= 0)
        key = (run["repository"].casefold(), run["run_id"])
        # Jobs and steps are canonicalized by ID before comparing snapshots.
        _consistent(known, ("run", key), (run["event"], run["head_sha"]))
        _consistent(known, ("attempt", key, run["attempt"]), dict(run, captures=[]))
        latest[key] = max(latest[key], run["attempt"])
        runs.append((key, path, run))

    records, jobs = [], []
    for key, path, run in runs:
        captures = _captures(run, key, known)
        for job in run["jobs"]:
            for capture in captures[job["id"]] or [None]:
                payload = capture["results"] if capture else None
                if type(payload) is str:
                    payload = _sibling(path, payload, root)
                    budget -= len(json.dumps(payload))
                    _require(budget >= 0)
                batch = results.parse(payload) if capture else []
                if batch:
                    _consistent(
                        known,
                        ("results", batch[0]["sha256"]),
                        (key, run["attempt"], job["id"], capture["step"]),
                    )
                info = {k: run[k] for k in _RUN}
                info.update(
                    job_id=job["id"],
                    ci_job=job["name"],
                    run_status=run["status"],
                    run_conclusion=run["conclusion"],
                    status=job["status"],
                    conclusion=job["conclusion"],
                    records=len(batch),
                )
                if capture:
                    info.update({k: v for k, v in capture.items() if k != "results"})
                    for step in job["steps"]:
                        if step["number"] == capture["step"]:
                            info.update(
                                step_status=step["status"], step_conclusion=step["conclusion"]
                            )
                            break
                reason = _reason(run, job, capture, payload, manifest.get("git"), ci, latest[key])
                if reason or not batch:
                    info["reason"] = reason or "CI_NO_RESULTS"
                jobs.append(info)
                for entry in batch:
                    entry.update(
                        ci_job=job["name"],
                        job_id=job["id"],
                        tested_sha=capture["tested_sha"],
                        step=capture["step"],
                        source=f"github:{key[0]}:{job['id']}:{entry['source']}",
                    )
                    # Confirmed failures and unfamiliar statuses must remain
                    # visible to conflict resolution even in a failed job.
                    retain = reason == "CI_FAILED" and entry["result"] not in ("success", "skipped")
                    if reason and not retain:
                        entry["ci_reason"] = reason
                    budget -= len(json.dumps(entry))
                    _require(budget >= 0)
                    records.append(entry)
    return sorted(records, key=_sort), sorted(jobs, key=_sort)


def _sort(data):
    return json.dumps(data, sort_keys=True)
