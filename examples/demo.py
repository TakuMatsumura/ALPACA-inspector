"""Replay synthetic submissions. No code from inspected targets is executed."""

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

EXAMPLES = Path(__file__).resolve().parent
FIXTURES = EXAMPLES / "booking-demo"


def inspect(*args, expect=0):
    print("vicugna-inspector", *args, flush=True)
    result = subprocess.run([sys.executable, "-m", "vicugna_inspector", *args], check=False)
    if result.returncode != expect:
        raise SystemExit(f"Expected exit {expect}, got {result.returncode}")


def write_json(path, values):
    path.write_text(json.dumps(values, indent=2) + "\n", encoding="utf-8")


def candidate(directory, release, suite):
    """Lock separate versions. Version labels are part of each synthetic target."""
    for name in (
        "mapping.yaml",
        "target/design.md",
        "target/booking/service.py",
        "target/test_booking.py",
    ):
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(FIXTURES / name, path)
    (directory / "target/release.txt").write_text(release + "\n", encoding="utf-8")
    plan = yaml.safe_load((FIXTURES / "plan.yaml").read_text(encoding="utf-8"))
    if suite:
        plan["execution"] = "suite"
    draft = directory / "plan.yaml"
    draft.write_text(yaml.safe_dump(plan, sort_keys=False), encoding="utf-8")
    locked = directory / "plan.lock.json"
    inspect("lock", draft, "--out", locked)
    return json.loads(locked.read_text(encoding="utf-8"))


def submission(output, lock, name, hour):
    xml = output / f"{name}.xml"
    shutil.copyfile(FIXTURES / "submissions" / xml.name, xml)
    metadata = xml.with_suffix(".json")
    write_json(
        metadata,
        {
            "schema": "vicugna-inspector.run/v1",
            "target": lock["target"],
            "plan_hash": lock["plan_hash"],
            "run_id": name,
            "attempt": 1,
            "source": "synthetic-pytest",
            "timestamp": f"2026-12-15T{hour:02}:00:00Z",
            "xml": xml.name,
            "sha256": hashlib.sha256(xml.read_bytes()).hexdigest(),
        },
    )
    return metadata


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new directory to create")
    parser.add_argument("--suite", action="store_true", help="require one run for all tests")
    args = parser.parse_args()
    output = args.output.resolve()
    if output.exists():
        parser.error("Choose a new directory. Existing outputs are preserved.")
    output.mkdir(parents=True)

    with tempfile.TemporaryDirectory() as tmp:
        guide = Path(tmp) / "guide.md"
        shutil.copyfile(EXAMPLES / "guide.md", guide)
        inspect("scan", guide, "--out", output / "guide")

    old = candidate(output / "prior", "A", args.suite)
    current = candidate(output, "B", args.suite)
    approval = output / "approval.json"
    write_json(
        approval,
        {
            "schema": "vicugna-inspector.approval/v1",
            "target": current["target"],
            "plan_hash": current["plan_hash"],
            "source": "demo-workflow",
            "state": "pending",
        },
    )

    initial = [
        "check",
        output / "plan.lock.json",
        "--approval",
        approval,
        "--evidence",
        submission(output, old, "prior", 8),
        "--evidence",
        submission(output, current, "current", 9),
    ]
    inspect(*initial, "--out", output / "initial", expect=1)
    extra = submission(output, current, "additional", 10)
    inspect(
        *initial,
        "--evidence",
        extra,
        "--previous",
        output / "initial/report.json",
        "--out",
        output / "final",
        expect=1 if args.suite else 0,
    )
    for phase in ("guide", "initial", "final"):
        print(output / phase / "report.html")


if __name__ == "__main__":
    main()
