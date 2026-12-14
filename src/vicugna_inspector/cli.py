"""Inspection is offline. Only the separate actions command reads GitHub. Outputs must be new files outside the target."""

import argparse
import datetime
import json
import sys
from pathlib import Path

import yaml

from . import actions, baseline, core, evidence, plans, reports, results, sources


def parser():
    cli = argparse.ArgumentParser(
        prog="vicugna-inspector", description="Inspect documents and evidence offline"
    )
    cli.add_argument("--version", action="version", version=f"%(prog)s {plans.RULESET}")
    commands = cli.add_subparsers(dest="command", required=True)
    fetch = commands.add_parser(
        "actions",
        help="Fetch GitHub Actions job metadata (read-only, requires gh)",
        allow_abbrev=False,
    )
    fetch.add_argument("repository", metavar="OWNER/REPO")
    fetch.add_argument("run_id", type=int)
    fetch.add_argument("--attempt", type=int, required=True)
    fetch.add_argument("--out", type=Path, required=True, help="New JSON metadata file")
    for name, arg, help_text in [
        ("scan", "target", "Explore a file or directory without a plan"),
        ("init", "target", "Create an editable plan draft"),
        ("lock", "plan", "Freeze a plan, mapping and target inventory"),
        ("check", "lock", "Compare the current target and evidence with a lock"),
    ]:
        sub = commands.add_parser(name, help=help_text, allow_abbrev=False)
        sub.add_argument(arg, type=Path)
        reporting = name in ("scan", "check")
        sub.add_argument(
            "--out",
            type=Path,
            required=not reporting,
            help="Report directory (default: JSON to stdout)" if reporting else "New output file",
        )
        if reporting:
            sub.add_argument("--shared", action="store_true", help="Output only anonymized results")
        if name == "init":
            sub.add_argument("--profile", choices=["documents", "tests"], default="documents")
        if name == "check":
            sub.add_argument(
                "--results",
                type=Path,
                action="append",
                default=[],
                help="Generic results JSON (repeatable)",
            )
            sub.add_argument(
                "--actions",
                type=Path,
                action="append",
                default=[],
                help="Offline Actions snapshot with captures (repeatable)",
            )
            sub.add_argument(
                "--save-baseline",
                action="store_true",
                help="Also write a smaller local baseline.json for --previous",
            )
            sub.add_argument(
                "--incremental",
                action="store_true",
                help="Reuse eligible document observations from --previous",
            )
            sub.add_argument(
                "--evidence",
                action="append",
                type=Path,
                default=[],
                help="Run metadata file (repeatable)",
            )
            sub.add_argument(
                "--review",
                action="append",
                type=Path,
                default=[],
                help="Human review record (repeatable)",
            )
            sub.add_argument("--approval", type=Path, help="External pending record")
            sub.add_argument(
                "--previous",
                type=Path,
                help="Compare with a previous local report.json or baseline.json",
            )
    return cli


def _json(data):
    return json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False, sort_keys=True) + "\n"


def _write(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(data)


def _init(args):
    root, path = args.target, args.out
    plans.outside(path, root)
    if not root.exists() or root.is_symlink():
        raise ValueError("Expected an existing target")
    plan = {
        "schema": plans.PLAN,
        "id": args.profile,
        "root": plans.relative(root, path.parent),
        "scope_complete": False,
        "checks": [],
    }
    if args.profile == "tests":
        plan.update(execution="individual", retry="review", require_verified=False)
    if path.suffix.lower() == ".json":
        data = _json(plan)
    elif path.suffix.lower() in (".yaml", ".yml"):
        example = (
            '{id: T01, rule: test, test: "test_example::test_name"}'
            if args.profile == "tests"
            else "{id: DOC-01, rule: file.exists, path: guide.md}"
        )
        data = yaml.safe_dump(plan, sort_keys=False, allow_unicode=True)
        data += f"# Replace checks: [] with your required conditions, e.g.\n# checks:\n#   - {example}\n"
    else:
        raise ValueError("Choose a YAML or JSON draft")
    _write(path, data)


def _run(args):
    if args.out:
        if args.out.is_symlink():
            raise ValueError("Refusing symlink output")
        # Validate and create the same canonical path. mkdir on raw a/../b
        # could otherwise create an unrequested directory inside the target.
        args.out = args.out.resolve()
    if args.command == "actions":
        if args.out.suffix.lower() != ".json" or args.out.exists():
            raise ValueError("Choose a new .json snapshot file")
        snapshot = actions.fetch(args.repository, args.run_id, args.attempt)
        _write(args.out, _json(snapshot))
        print(f"run={args.run_id} attempt={args.attempt} jobs={len(snapshot['jobs'])}")
        return 0
    if args.command == "init":
        _init(args)
        return 0
    if args.command == "lock":
        if args.out.suffix.lower() != ".json":
            raise ValueError("Choose a .json lock file")
        lock = plans.freeze(args.plan, args.out)
        _write(args.out, _json(lock))
        print(f"target={lock['target']} plan_hash={lock['plan_hash']}")
        return 0
    if args.command == "scan":
        root = args.target
        report = core.scan(sources.discover(root)[0])
    else:
        if args.save_baseline and (not args.out or args.shared):
            raise ValueError("--save-baseline requires local --out")
        lock, root, manifest, documents = plans.reopen(args.lock)
        if args.incremental and not args.previous:
            raise ValueError("--incremental requires --previous")
        if "ci" in lock["plan"] and (args.results or args.evidence):
            raise ValueError("Use --actions to bind test evidence to CI jobs")
        for path in [
            *args.evidence,
            *args.review,
            *args.results,
            *args.actions,
            args.previous,
            args.approval,
        ]:
            if path:
                plans.outside(path, root)
        from . import reviews

        records, jobs = actions.load(args.actions, manifest, lock["plan"], root=root)
        records.extend(evidence.load(args.evidence, root=root))
        records.extend(results.load(args.results))
        report = core.check(
            lock,
            manifest,
            documents,
            records,
            plans.read(args.approval) if args.approval else None,
            baseline.previous(plans.read(args.previous, previous=True)) if args.previous else None,
            datetime.datetime.now(datetime.UTC).date(),
            review_records=reviews.load(args.review),
            incremental=args.incremental,
            ci_jobs=jobs,
        )
    code = core.exit_code(report)
    if args.shared:
        report = reports.redact(report)
    if args.out:
        plans.outside(args.out, root)
        html, data = args.out / "report.html", args.out / "report.json"
        index = None
        if (
            args.command == "check"
            and args.save_baseline
            and report["status"] in ("evaluated", "no_items")
        ):
            index = args.out / "baseline.json"
        for path in (html, data, index):
            if path is None:
                continue
            plans.outside(path, root)
            if path.exists() or path.is_symlink():
                raise ValueError("Use a new report directory")
        args.out.mkdir(exist_ok=True, parents=True)
        # Stream both formats from one report, including every original record.
        with (
            data.open("x", encoding="utf-8", newline="\n") as stream,
            html.open("x", encoding="utf-8", newline="\n") as page,
        ):

            def blocks():
                for block in reports.json_chunks(report):
                    stream.write(block)
                    yield block

            page.writelines(reports.chunks(report, data=blocks()))
            stream.write("\n")
        if index:
            with index.open("x", encoding="utf-8", newline="\n") as stream:
                stream.writelines(reports.json_chunks(baseline.compact(report)))
                stream.write("\n")
        coverage = report.get("coverage")
        count = f" {coverage['satisfied']}/{coverage['required']}" if coverage else ""
        print(f"{report['status']}{count} - report.html - report.json")
    else:
        for block in reports.json_chunks(report):
            sys.stdout.buffer.write(block.encode("utf-8"))
        sys.stdout.buffer.write(b"\n")
    return code


def main(argv=None):
    cli = parser()
    # Do not echo arbitrary paths, input fragments or malformed options in shared mode.
    raw = sys.argv[1:] if argv is None else argv
    shared = "--shared" in raw
    if shared:

        def fail(_):
            cli.exit(2, "Invalid shared report arguments\n")

        cli.error = fail
    args = cli.parse_args(raw)
    try:
        return _run(args)
    except (ValueError, OSError) as exc:
        print(
            "Invalid or unreadable input/output" if shared else f"Inspection incomplete: {exc}",
            file=sys.stderr,
        )
        return 2
    except Exception as exc:  # noqa: BLE001 - final boundary, never leak input in shared mode
        print(
            "Internal inspection error"
            if shared
            else f"Internal inspection error: {type(exc).__name__}",
            file=sys.stderr,
        )
        return 3
