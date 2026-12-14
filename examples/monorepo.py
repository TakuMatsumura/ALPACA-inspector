"""Replay Node.js results and compare incremental and full inspection offline."""

import argparse
import json
import shutil
from pathlib import Path

import yaml
from demo import inspect, write_json

FIXTURES = Path(__file__).with_name("monorepo")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def setup(target):
    files = {
        "apps/web/index.md": "# Web\n[Shared rules](../../shared/guide.md)\n",
        "apps/api/index.md": "# API\n[Shared rules](../../shared/guide.md)\n",
        "shared/guide.md": "# Shared rules\n[Appendix](appendix.md)\n",
        "shared/appendix.md": "# Cancellation policy\n",
        "policy.md": "# Safety\n",
        ".github/workflows/verify.yml": (
            'name: Verify\n"on": push\njobs:\n  test:\n    runs-on: ubuntu-latest\n'
            '    steps:\n      - run: echo "synthetic"\n'
        ),
        "merge-policy.json": '{"required":["test"]}\n',
    }
    for name, content in files.items():
        path = target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    shutil.copyfile(FIXTURES / "reservations.mjs", target / "apps/web/reservations.mjs")


def freeze(output, phase, plan):
    draft = output / f"{phase}.yaml"
    draft.write_text(yaml.safe_dump(plan, sort_keys=False), encoding="utf-8")
    lock = output / f"{phase}.lock.json"
    inspect("lock", draft, "--out", lock)
    return lock


def convert(event):
    data = event["data"]
    # Node emits a pass event even for TODO tests. Keep the unsupported state.
    if data.get("todo", False) is not False:
        outcome = "todo"
    elif data.get("skip", False) is not False:
        outcome = "skipped"
    else:
        outcome = {"test:pass": "success", "test:fail": "failure"}.get(event["type"], "unknown")
    return {"test": data["name"], "result": outcome}


def submission(lock, run_id, events):
    snapshot = read(lock)
    path = lock.parent / f"{run_id}.json"
    write_json(
        path,
        {
            "schema": "vicugna-inspector.results/v1",
            "target": snapshot["target"],
            "plan_hash": snapshot["plan_hash"],
            "source": "node:test",
            "language": "javascript",
            "scope": "web",
            "run_id": run_id,
            "attempt": 1,
            "timestamp": "2026-12-15T10:00:00Z",
            "results": [convert(event) for event in events],
        },
    )
    return path


def compare(output, plan, old_record, phase, previous):
    lock = freeze(output, phase, plan)
    args = ["check", lock, "--results", old_record, "--previous", output / previous / "report.json"]
    inspect(*args, "--incremental", "--out", output / phase, expect=1)
    inspect(*args, "--out", output / "full" / phase, expect=1)
    fast = read(output / phase / "report.json")
    full = read(output / "full" / phase / "report.json")
    for key in ("items", "coverage", "changes"):
        if fast[key] != full[key]:
            raise SystemExit(f"{phase}: {key} differs from full inspection")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new output directory")
    output = parser.parse_args().output.resolve()
    if output.exists():
        parser.error("Choose a new directory. Existing outputs are preserved.")
    output.mkdir(parents=True)
    target = output / "target"
    setup(target)

    packages = yaml.safe_load((FIXTURES / "packages.yaml").read_text(encoding="utf-8"))
    language = yaml.safe_load((FIXTURES / "language.yaml").read_text(encoding="utf-8"))
    events = read(FIXTURES / "node-events.json")
    single = [event for event in events if event["data"]["name"] == "reserve"]
    lock = freeze(output, "packages", packages)
    web = submission(lock, "web", single)
    inspect("check", lock, "--results", web, "--out", output / "packages", expect=1)

    lock = freeze(output, "language", language)
    all_events = submission(lock, "node", events)
    inspect("check", lock, "--results", all_events, "--out", output / "language", expect=2)

    # Only edit the synthetic workspace created above. Each stage has its own lock.
    docs = yaml.safe_load((FIXTURES / "documents.yaml").read_text(encoding="utf-8"))
    packages["checks"].extend(docs)
    lock = freeze(output, "baseline", packages)
    record = submission(lock, "original", single)
    inspect("check", lock, "--results", record, "--out", output / "baseline", expect=1)

    (target / "shared/appendix.md").unlink()
    compare(output, packages, record, "deleted", "baseline")
    (target / "shared/guide.md").write_text(
        "# Reservation rules\n[Appendix](appendix.md)\n", encoding="utf-8"
    )
    compare(output, packages, record, "modified", "deleted")
    title = next(check for check in docs if check["id"] == "TITLE")
    title["source"]["heading"] = "Reservation rules"
    packages["change_reason"] = "Use the revised guide title"
    compare(output, packages, record, "rules", "modified")
    (target / "unclassified.txt").write_text("New dependency\n", encoding="utf-8")
    compare(output, packages, record, "unknown", "rules")

    for phase in ("packages", "language", "baseline", "deleted", "modified", "rules", "unknown"):
        print(output / phase / "report.html")


if __name__ == "__main__":
    main()
