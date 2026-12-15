"""Validate plan v1, bind its external mapping and freeze a file inventory."""

import hashlib
import json
import os
from datetime import date
from pathlib import Path

from . import impact, readers, rules, sources

PLAN = "vicugna-inspector.plan/v1"
LOCK = "vicugna-inspector.lock/v1"
MAPPING = "vicugna-inspector.mapping/v1"
RULESET = "0.4.0"


_CANONICAL = json.JSONEncoder(sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    data = _CANONICAL.encode(value)
    return hashlib.sha256(data.encode()).hexdigest()


def read(path: Path, *, previous=False):
    # A local report includes the complete accepted and rejected histories.
    # Keep the larger bound specific to JSON reports, never target documents.
    suffix = path.suffix.lower()
    large = previous and suffix == ".json"
    mib = 128 if large else 32
    size = mib * 1024**2
    if not path.is_file() or path.is_symlink() or path.stat().st_size > size:
        raise ValueError(f"Expected a regular metadata file up to {mib} MiB")
    with path.open("rb") as stream:
        raw = stream.read(size + 1)
    if len(raw) > size:
        raise ValueError(f"Metadata exceeds {mib} MiB")
    obj = readers.load_data(raw.decode("utf-8-sig"), suffix, max_nodes=6_000_000 if large else None)
    if type(obj) is not dict:
        raise ValueError("Expected a JSON or YAML object")
    return obj


def relative(path: Path, parent: Path):
    return Path(os.path.relpath(path.absolute(), parent.absolute())).as_posix()


def outside(path: Path, root: Path):
    if path.resolve().is_relative_to(root.resolve()):
        raise ValueError("Keep plans, evidence and output outside the inspection target")


def _string(value):
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ValueError("Expected a non-empty string")
    return value


def _check(check):
    if type(check) is not dict:
        raise ValueError("Invalid check")
    for key in ("id", "rule"):
        _string(check.get(key))
    for key in ("environment", "scope", "role"):
        if key in check:
            _string(check[key])
    if (
        not isinstance(check.get("parameters", {}), dict)
        or type(check.get("required", True)) is not bool
    ):
        raise ValueError("Invalid parameters or required flag")
    applies = check.get("applicable", True)
    if type(applies) is not bool and applies != "unknown":
        raise ValueError("Expected true, false or unknown for applicable")
    if applies is False:
        exception = check.get("exception")
        if not isinstance(exception, dict) or set(exception) != {"reason", "owner", "expires"}:
            raise ValueError("An exception needs reason, owner and expires")
        for field in exception.values():
            _string(field)
        date.fromisoformat(exception["expires"])
    elif "exception" in check:
        raise ValueError("Exceptions require applicable: false")
    if check["rule"] == "test":
        test = _string(check.get("test"))
        if set(check) - rules.COMMON - {"test", "format", "language", "ci_job"}:
            raise ValueError("Unknown test condition")
        if check.get("format", "pytest") == "pytest":
            classname, _, name = test.partition("::")
            if (
                not classname.strip()
                or not name.strip()
                or "language" in check
                or "ci_job" in check
            ):
                raise ValueError("Expected pytest test: classname::name")
        elif check["format"] == "generic":
            for field in ("language", "ci_job"):
                if field in check:
                    _string(check[field])
        else:
            raise ValueError("Unsupported test format")
    elif check["rule"] == "review":
        from .reviews import validate as validate_review

        validate_review(check)
    elif check["rule"].startswith("business."):
        from .business import validate as validate_business

        validate_business(check)
    else:
        rules.validate(check)


def identity(check):
    return [
        check["id"],
        check.get("scope", "."),
        check.get("environment", "default"),
        check.get("parameters", {}),
    ]


def validate(plan):
    allowed = {
        "schema",
        "id",
        "root",
        "include",
        "exclude",
        "scope_complete",
        "checks",
        "execution",
        "retry",
        "require_verified",
        "mapping",
        "requirements",
        "change_reason",
        "packages",
        "ci",
    }
    if plan.get("schema") != PLAN or set(plan) - allowed:
        raise ValueError("Unsupported plan schema or field")
    for name in ("id", "root", "mapping", "change_reason"):
        if name in plan or name in ("id", "root"):
            _string(plan.get(name))
    for name in ("scope_complete", "require_verified"):
        if type(plan.get(name, False)) is not bool:
            raise ValueError("Invalid boolean in plan")
    for name in ("include", "exclude", "requirements"):
        values = plan.get(name, [])
        if not isinstance(values, list) or len({_string(x) for x in values}) != len(values):
            raise ValueError("Expected a list of unique names")
    if plan.get("execution", "individual") not in ("suite", "individual") or plan.get(
        "retry", "review"
    ) not in ("review", "latest"):
        raise ValueError("Unsupported execution or retry policy")
    if type(plan.get("checks")) is not list:
        raise ValueError("Provide checks, even if empty")
    if "ci" in plan:
        from . import actions

        actions.validate(plan["ci"])
    seen = set()
    tests = set()
    for check in plan["checks"]:
        _check(check)
        key = identity(check)
        identity_digest = digest(key)
        if identity_digest in seen:
            raise ValueError("Duplicate condition")
        seen.add(identity_digest)
        if check["rule"] == "test":
            if ("ci" in plan) != ("ci_job" in check):
                raise ValueError("Every CI test needs a generic result and a planned ci_job")
            test_key = digest([check["test"], *key[1:]])
            if test_key in tests:
                raise ValueError("Ambiguous duplicate test assignment")
            tests.add(test_key)
    impact.validate(plan)


def freeze(source: Path, output: Path):
    plan = read(source)
    validate(plan)
    root = source.parent / plan["root"]
    outside(source, root)
    outside(output, root)
    mapping = {"schema": MAPPING, "bindings": []}
    if "mapping" in plan:
        path = source.parent / plan["mapping"]
        outside(path, root)
        mapping = read(path)
    manifest, documents = sources.discover(root, plan.get("include"), plan.get("exclude"))
    if not manifest["target"]:
        raise ValueError("Cannot identify target. Check file permissions and limits")
    traces = rules.trace(mapping, plan.get("requirements", []), plan["checks"], manifest, documents)
    config = {"plan": plan, "mapping": mapping, "ruleset": RULESET}
    lock = dict(
        schema=LOCK,
        source=relative(source, output.parent),
        **config,
        plan_hash=digest(config),
        manifest=manifest,
        target=manifest["target"],
        traces=traces,
    )
    lock["checksum"] = digest(lock)
    return lock


def reopen(path: Path):
    lock = read(path)
    checksum = lock.pop("checksum", None)
    if lock.get("schema") != LOCK or checksum != digest(lock) or lock.get("ruleset") != RULESET:
        raise ValueError("Invalid lock or incompatible rules. Run lock again")
    config = {name: lock.get(name) for name in ("plan", "mapping", "ruleset")}
    expected = {
        "schema",
        "source",
        "plan_hash",
        "manifest",
        "target",
        "traces",
        *config,
    }
    if (
        set(lock) != expected
        or digest(config) != lock["plan_hash"]
        or not isinstance(lock["manifest"], dict)
        or not lock["target"]
        or lock["manifest"].get("target") != lock["target"]
    ):
        raise ValueError("Inconsistent lock contents")
    source = path.parent / _string(lock.get("source"))
    plan = read(source)
    validate(plan)
    root = source.parent / plan["root"]
    outside(path, root)
    outside(source, root)
    mapping = {"schema": MAPPING, "bindings": []}
    if "mapping" in plan:
        mapping_path = source.parent / plan["mapping"]
        outside(mapping_path, root)
        mapping = read(mapping_path)
    if digest({"plan": plan, "mapping": mapping, "ruleset": RULESET}) != lock["plan_hash"]:
        raise ValueError("Plan or mapping changed. Run lock again")
    manifest, documents = sources.discover(root, plan.get("include"), plan.get("exclude"))
    if manifest["reader"] != lock["manifest"].get("reader"):
        raise ValueError("Document readers changed. Run lock again")
    if manifest["target"] == lock["target"]:
        traces = rules.trace(
            mapping, plan.get("requirements", []), plan["checks"], manifest, documents
        )
        if digest(traces) != digest(lock["traces"]):
            raise ValueError("Inconsistent trace bindings. Run lock again")
    return lock, root, manifest, documents
