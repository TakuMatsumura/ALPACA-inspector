"""A30. Measure real lock/check subprocesses with a fixed synthetic workload on Linux."""

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def save(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, separators=(",", ":"))


def text_file(index, updated):
    heading = ("Revised" if updated else "Rule") + f" {index:05}"
    lines = [f"# {heading}".ljust(99)]
    for line in range(1, 100):
        lines.append(
            f"Requirement {index:05}-{line:02}. Check the current reservation and its record before the deadline.".ljust(
                99
            )
        )
    content = ("\n".join(lines) + "\n").encode("ascii")
    if len(content) != 10_000:
        raise ValueError("Incorrect document length")
    return content


def fixture(folder, count):
    target = folder / "target"
    target.mkdir()
    checks = []
    for i in range(count):
        name = f"guide-{i:05}.md"
        (target / name).write_bytes(text_file(i, False))
        checks.append(
            {
                "id": f"D{i}",
                "rule": "heading.exists",
                "source": {"path": name, "heading": f"Rule {i:05}"},
            }
        )
        checks.append({"id": f"T{i}", "rule": "test", "format": "generic", "test": f"booking-{i}"})
    save(
        folder / "plan.json",
        {
            "id": "benchmark",
            "schema": "vicugna-inspector.plan/v1",
            "root": "target",
            "scope_complete": True,
            "checks": checks,
        },
    )


def submissions(folder, lock, count, updated, repeat):
    # Ten distinct runs per test. All current records are rebound to a newly
    # generated synthetic run after a change, never imported from a prior run.
    paths = []
    for run in range(10):
        path = folder / f"run-{run}.json"
        save(
            path,
            {
                "schema": "vicugna-inspector.results/v1",
                "language": "javascript",
                "source": "synthetic-runner",
                "target": lock["target"],
                "plan_hash": lock["plan_hash"],
                "run_id": f"{int(updated)}-{run}",
                "attempt": 1,
                "timestamp": f"2026-01-01T{run:02}:00:00Z",
                "results": [
                    {
                        "test": f"booking-{i}",
                        "result": "failure" if updated and i % 100 == 0 else "success",
                    }
                    for i in range(count)
                ],
            },
        )
        paths.append(path)
    return [a for path in paths[repeat:] + paths[:repeat] for a in ("--results", str(path))]


def measure(args, expected):
    # wait4 reports a separate peak for each isolated CLI process.
    start = time.perf_counter()
    with subprocess.Popen(
        [sys.executable, "-m", "vicugna_inspector", *args],
        stdout=subprocess.DEVNULL,
    ) as process:
        _, status, usage = os.wait4(process.pid, 0)
        process.returncode = os.waitstatus_to_exitcode(status)
    elapsed = time.perf_counter() - start
    if process.returncode != expected:
        raise RuntimeError(f"{args[0]} exited {process.returncode}, expected {expected}")
    return {"seconds": round(elapsed, 6), "rss_bytes": usage.ru_maxrss * 1024}


def verify(folder, count, updated, incremental):
    report = json.loads((folder / "report.json").read_bytes())
    impact = report.pop("impact")
    changed = count // 100 if updated else 0
    if (
        not (folder / "report.html").stat().st_size
        or report["manifest"]["counts"]["parsed"] != count
        or sum(f["size"] for f in report["manifest"]["files"]) != 10_000 * count
        or len(report["items"]) != count * 2
        or report["coverage"] != {"satisfied": 2 * (count - changed), "required": count * 2}
        or report["submitted_successes"] != 10 * (count - changed)
        or report["unmatched_records"]
        or impact["mode"] != ("incremental" if incremental else "full")
        or (
            incremental
            and (len(impact["modified"]) != changed or len(impact["reused"]) != count - changed)
        )
    ):
        raise ValueError("Workload or coverage differs from the required values")
    for number, item in enumerate(report["items"]):
        i = number // 2
        test = number % 2
        failed = updated and i % 100 == 0
        if (
            item["id"] != ("T" if test else "D") + str(i)
            or item["state"] != ("mismatch" if failed else "satisfied")
            or item["reasons"] != (["FAILURE" if test else "MISSING_HEADING"] if failed else [])
            or item["next"]["action"] != (("rerun" if test else "revise") if failed else "none")
            or len(item["excluded" if failed else "accepted"]) != (10 if test else 1)
            or item["accepted" if failed else "excluded"]
        ):
            raise ValueError("Wrong decision or missing evidence for " + item["id"])
    # Compare every field except impact, whose job is to distinguish the two paths.
    from vicugna_inspector.reports import json_chunks

    digest = hashlib.sha256()
    for chunk in json_chunks(report):
        digest.update(chunk.encode())
    return digest.hexdigest()


def one_run(folder, count, repeat):
    fixture(folder, count)
    metrics = {}
    initial = folder / "initial"
    for phase in ("initial", "incremental", "full"):
        updated = phase != "initial"
        output = folder / phase
        if phase != "full":
            if updated:
                for i in range(0, count, 100):
                    (folder / "target" / f"guide-{i:05}.md").write_bytes(text_file(i, True))
            inputs = folder / (phase + "-inputs")
            inputs.mkdir()
            lock = inputs / "lock.json"
            metrics[phase + "_lock"] = measure(["lock", folder / "plan.json", "--out", lock], 0)
            args = submissions(inputs, json.loads(lock.read_bytes()), count, updated, repeat)
        command = ["check", lock, *args, "--out", output]
        if updated:
            previous = initial / ("baseline.json" if phase == "incremental" else "report.json")
            command.extend(["--previous", previous])
        if phase != "full":
            command.append("--save-baseline")
        if phase == "incremental":
            command.append("--incremental")
        metrics[phase] = measure(command, 1 if updated else 0)
        print(phase, metrics[phase], flush=True)
        metrics[phase]["digest"] = verify(output, count, updated, phase == "incremental")
    if metrics["incremental"]["digest"] != metrics["full"]["digest"]:
        raise ValueError("Full and incremental decisions differ")
    return metrics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path, help="New measurement JSON")
    parser.add_argument("--quick", action="store_true", help="Small functional smoke test only")
    parser.add_argument("--once", action="store_true", help="One profiling pass only")
    args = parser.parse_args()
    if not sys.platform.startswith("linux") or len(os.sched_getaffinity(0)) < 4:
        parser.error("Requires Linux with at least four available CPUs")
    if args.out.exists():
        parser.error("Provide a new output file")
    import resource

    # All measured children inherit the same limits from this dedicated launcher.
    os.sched_setaffinity(0, sorted(os.sched_getaffinity(0))[:4])
    resource.setrlimit(resource.RLIMIT_AS, (8_000_000_000, 8_000_000_000))
    count = 100 if args.quick else 10000
    from vicugna_inspector.plans import RULESET

    measurements = []
    for repeat in range(1 if args.quick or args.once else 3):
        with tempfile.TemporaryDirectory() as folder:
            measurements.append(one_run(Path(folder), count, repeat))
    for phase in ("initial", "incremental", "full"):
        if len({m[phase]["digest"] for m in measurements}) != 1:
            raise ValueError("Order-dependent result: " + phase)
    peaks = {phase: max(m[phase]["seconds"] for m in measurements) for phase in measurements[0]}
    rss = max(item["rss_bytes"] for m in measurements for item in m.values())
    eligible = count == 10000 and len(measurements) == 3
    within = peaks["initial"] <= 60 and peaks["incremental"] <= 10 and rss <= 1_000_000_000
    save(
        args.out,
        {
            "ruleset": RULESET,
            "system": platform.system(),
            "python": platform.python_version(),
            "cpus": 4,
            "address_space_bytes": 8_000_000_000,
            "files": count,
            "bytes": 10000 * count,
            "records": 10 * count,
            "updated_files": count // 100,
            "changed_results": count // 10,
            "measurements": measurements,
            "slowest_seconds": peaks,
            "peak_rss_bytes": rss,
            "within_check_targets": within if eligible else None,
        },
    )
    print(peaks, "peak RSS", rss, "eligible", eligible, flush=True)
    return int(eligible and not within)


if __name__ == "__main__":
    sys.exit(main())
