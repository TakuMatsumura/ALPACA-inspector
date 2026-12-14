"""Convert synthetic runner events into versioned JSON. Never execute the target."""

import argparse
import json
import subprocess
import sys
from importlib.resources import files
from pathlib import Path


def sample(name):
    return files("vicugna_inspector").joinpath("schemas", f"{name}.example.json").read_text("utf-8")


def convert(events, lock):
    """Only this fictional runner defines 0, 1, 2 as success, failure, skipped."""
    states = {0: "success", 1: "failure", 2: "skipped"}
    rows = []
    for event in events["tests"]:
        code = event["code"]
        if type(code) is not int:
            raise ValueError("Expected an integer event code")
        rows.append({"test": event["name"], "result": states.get(code, f"unknown:{code}")})
    return {
        "schema": "vicugna-inspector.results/v1",
        "source": "synthetic-runner",
        "language": "javascript",
        "target": lock["target"],
        "plan_hash": lock["plan_hash"],
        "run_id": events["run_id"],
        "attempt": 1,
        "timestamp": events["timestamp"],
        "results": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new directory")
    output = parser.parse_args().output
    output.mkdir(parents=True)
    target = output / "target"
    target.mkdir()
    (target / "design.md").write_text("# Reservation\nReserve a free room.\n", encoding="utf-8")
    (target / "booking.js").write_text("export const reserve = free => free;\n", encoding="utf-8")
    for name in ("plan", "mapping"):
        (output / f"{name}.json").write_text(sample(name), encoding="utf-8")

    cli = [sys.executable, "-m", "vicugna_inspector"]
    subprocess.run([*cli, "lock", "plan.json", "--out", "lock.json"], cwd=output, check=True)
    lock = json.loads((output / "lock.json").read_text(encoding="utf-8"))
    events = json.loads(sample("events"))
    data = json.dumps(convert(events, lock), indent=2)
    (output / "results.json").write_text(data + "\n", encoding="utf-8")
    subprocess.run(
        [*cli, "check", "lock.json", "--results", "results.json", "--out", "report"],
        cwd=output,
        check=True,
    )


if __name__ == "__main__":
    main()
