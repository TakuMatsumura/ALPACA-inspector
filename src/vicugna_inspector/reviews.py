"""Whole-file review records, independent of organizational approval."""

import re
from datetime import datetime
from pathlib import Path

from . import plans, rules

_SCHEMA = "vicugna-inspector.review/v1"
_DEFAULTS = {"scope": ".", "environment": "default", "parameters": {}}
_FIELDS = {
    "schema",
    "record",
    "check_id",
    "source",
    "reviewer",
    "reviewer_role",
    "timestamp",
    "decision",
    "target",
    "plan_hash",
    "files",
    *_DEFAULTS,
}


def validate(check: dict) -> None:
    """Validate review-specific fields in addition to the common plan checks."""
    if check.get("rule") != "review" or set(check) - rules.COMMON - {"reviewer_role", "paths"}:
        raise ValueError("Unknown review condition")
    plans._string(check.get("reviewer_role"))
    paths = check.get("paths")
    if not paths or not isinstance(paths, list):
        raise ValueError("Expected a nonempty list of reviewed file paths")
    for path in paths:
        rules._path(path)
    if len(set(paths)) != len(paths):
        raise ValueError("Duplicate review path")


def _validate_record(record: dict) -> None:
    if set(record) != _FIELDS or record["schema"] != _SCHEMA:
        raise ValueError("Invalid review record fields or schema")
    for key in _FIELDS - {"files", "parameters"}:
        plans._string(record[key])
    if record["decision"] not in {"accepted", "rejected"}:
        raise ValueError("Unknown review decision")
    if datetime.fromisoformat(record["timestamp"]).tzinfo is None:
        raise ValueError("Expected a review timestamp with time zone")
    files = record["files"]
    if not isinstance(record["parameters"], dict) or not isinstance(files, dict) or not files:
        raise ValueError("Invalid review parameters or files")
    for path in files:
        rules._path(path)
    for value in (record["target"], record["plan_hash"], *files.values()):
        if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{64}", value):
            raise ValueError("Invalid review SHA-256")


def load(paths: list[Path]) -> list[dict]:
    """Read external records and reject reuse of an ID for a different context."""
    contexts = {}
    records = []
    for path in paths:
        record = {**_DEFAULTS, **plans.read(path)}
        _validate_record(record)
        key = record["source"], record["record"]
        context = plans.digest({k: v for k, v in record.items() if k != "decision"})
        if contexts.setdefault(key, context) != context:
            raise ValueError("Inconsistent metadata for the same review ID")
        records.append(record)
    return sorted(records, key=plans.digest)


def _mismatch(record, check, target, plan_hash, expected):
    if record["target"] != target:
        return "WRONG_TARGET"
    if record["plan_hash"] != plan_hash:
        return "WRONG_PLAN"
    for key, default in _DEFAULTS.items():
        if plans.digest(record[key]) != plans.digest(check.get(key, default)):
            return f"WRONG_{key.upper()}"
    if record["reviewer_role"] != check["reviewer_role"]:
        return "WRONG_ROLE"
    if record["files"].keys() != expected.keys():
        return "WRONG_FILES"
    if record["files"] != expected:
        return "WRONG_CONTENT"
    return None


def evaluate(check, records, manifest, plan_hash, require_verified):
    """Count only current, unopposed reviews of the entire specified file set."""
    target = manifest["target"]
    inventory = {entry["path"]: entry for entry in manifest["files"]}
    expected = {}
    issues = []
    for path in check["paths"]:
        issue = rules._availability(path, inventory, manifest)
        if issue:
            issues.append(issue)
        else:
            expected[path] = inventory[path]["sha256"]

    eligible, excluded = [], []
    seen = set()
    for record in records:
        if record["check_id"] != check["id"]:
            continue
        reason = issues[0] if issues else _mismatch(record, check, target, plan_hash, expected)
        key = record["source"], record["record"], record["decision"]
        if reason:
            excluded.append(dict(record, reason=reason))
        elif key in seen:
            excluded.append(dict(record, reason="DUPLICATE"))
        else:
            eligible.append(record)
            seen.add(key)

    decisions = {r["decision"] for r in eligible}
    if issues:
        state, action = "indeterminate", "inspect_source"
    elif not eligible:
        state, action = "missing_evidence", "request_review"
        if not excluded:
            issues.append("NO_RECORD")
    elif require_verified:
        state, action = "indeterminate", "verify"
        issues.append("UNVERIFIED")
    elif len(decisions) > 1:
        state, action = "review", "review"
        issues.append("CONFLICT")
    elif "rejected" in decisions:
        state, action = "mismatch", "revise"
        issues.append("REJECTED")
    else:
        state, action = "satisfied", "none"

    if state != "satisfied" and eligible:
        excluded.extend(dict(r, reason=issues[0]) for r in eligible)
        eligible = []
    reasons = issues + [record["reason"] for record in excluded]
    return {
        "id": check["id"],
        "reviewer_role": check["reviewer_role"],
        **{key: check.get(key, default) for key, default in _DEFAULTS.items()},
        "state": state,
        "links": list(check["paths"]),
        "accepted": eligible,
        "excluded": excluded,
        "reasons": list(dict.fromkeys(reasons)),
        "next": {
            "action": action,
            "role": check.get("role", check["reviewer_role"]),
            "target": target,
        },
    }
