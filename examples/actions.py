"""A24: synthetic GitHub Actions metadata. No network, gh login or remote write."""

import argparse
import json
import os
import subprocess
from pathlib import Path

from demo import inspect, write_json

REPO = "vicugna-example/local-demo"
JOBS = ["merge-checkout", "head-checkout", "skipped", "previous", "metadata-only"]
DONE = {"status": "completed", "conclusion": "success"}


def commits(target):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_ALLOW_PROTOCOL="",
        GIT_AUTHOR_DATE="2026-12-15T00:00:00Z",
        GIT_COMMITTER_DATE="2026-12-15T00:00:00Z",
    )

    def git(*args):
        return (
            subprocess.run(
                ["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.org", *args],
                cwd=target,
                env=env,
                check=True,
                stdout=subprocess.PIPE,
            )
            .stdout.decode()
            .strip()
        )

    target.mkdir()
    git("init", "-q", "--template=", "--initial-branch=main")
    # Only this new, synthetic repository has an origin set. No fetch or push.
    git("remote", "add", "origin", f"https://github.com/{REPO}.git")
    (target / "feature.txt").write_bytes(b"base")
    git("add", "feature.txt")
    git("commit", "-qm", "Base")
    git("checkout", "-qb", "feature")
    (target / "feature.txt").write_bytes(b"pull request")
    git("commit", "-qam", "Feature")
    head = git("rev-parse", "HEAD")
    git("checkout", "-q", "main")
    git("merge", "-q", "--no-ff", "-m", "Merge candidate", "feature")
    return head, git("rev-parse", "HEAD")


def snapshot(head, attempt):
    jobs = []
    for number, name in enumerate(JOBS, 1):
        skipped = name == "skipped"
        jobs.append(
            {
                "id": attempt * 100 + number,
                "run_id": 42,
                "run_attempt": attempt,
                "name": name,
                "head_sha": head,
                "status": "completed",
                "conclusion": "skipped" if skipped else "success",
                "steps": [] if skipped else [{"number": 2, **DONE}],
            }
        )
    return {
        "schema": "vicugna-inspector.actions/v1",
        "repository": REPO,
        "event": "pull_request",
        "run_id": 42,
        "attempt": attempt,
        "head_sha": head,
        **DONE,
        "jobs": jobs,
        "captures": [],
    }


def generate(output):
    target = output / "target"
    head, merge = commits(target)
    plan = {
        "schema": "vicugna-inspector.plan/v1",
        "id": "actions",
        "root": "target",
        "ci": {"repository": REPO, "ref": "merge"},
        "checks": [
            {
                "id": f"T{i}",
                "rule": "test",
                "format": "generic",
                "language": "javascript",
                "test": name,
                "ci_job": name,
            }
            for i, name in enumerate(JOBS, 1)
        ],
    }
    write_json(output / "plan.json", plan)
    fixed = output / "lock.json"
    inspect("lock", output / "plan.json", "--out", fixed)
    lock = json.loads(fixed.read_text(encoding="utf-8"))
    for attempt, selected in [(1, [4]), (2, [1, 2, 3])]:
        metadata = snapshot(head, attempt)
        metadata_name = f"attempt-{attempt}.json"
        write_json(output / metadata_name, metadata)
        captures = []
        for number in selected:
            job = metadata["jobs"][number - 1]
            filename = f"result-{job['id']}.json"
            write_json(
                output / filename,
                {
                    "schema": "vicugna-inspector.results/v1",
                    "run_id": "42",
                    "attempt": attempt,
                    "plan_hash": lock["plan_hash"],
                    "target": lock["target"],
                    "source": "fixture",
                    "language": "javascript",
                    "timestamp": f"2026-12-15T0{attempt}:00:00Z",
                    "results": [{"test": job["name"], "result": "success"}],
                },
            )
            # T2 reports the wrong checkout. T3 contradicts the job metadata.
            captures.append(
                {
                    "job_id": job["id"],
                    "ci_job": job["name"],
                    "step": 2,
                    "tested_sha": head if number == 2 else merge,
                    "merge_sha": merge,
                    "results": filename,
                }
            )
        write_json(
            output / f"capture-{attempt}.json",
            {"schema": metadata["schema"], "metadata": metadata_name, "captures": captures},
        )

    inspect(
        "check",
        fixed,
        "--actions",
        output / "attempt-2.json",
        "--out",
        output / "metadata",
        expect=1,
    )
    inspect(
        "check",
        fixed,
        "--actions",
        output / "capture-1.json",
        "--actions",
        output / "capture-2.json",
        "--out",
        output / "checked",
        expect=1,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    root = parser.parse_args().output.resolve()
    if root.exists():
        parser.error("Choose a new output directory")
    root.mkdir(parents=True)
    generate(root)
