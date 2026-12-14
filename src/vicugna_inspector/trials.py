"""Pure, deterministic matching of locked test checks to run records."""

import json
from collections import Counter, defaultdict


def _key(value) -> str:
    # Structural JSON identity matters here: Python would equate True and 1.
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))


def _run(record: dict) -> tuple:
    return record["source"], record["run_id"]


def _suite(record: dict) -> tuple:
    return *_run(record), record["attempt"], record["timestamp"]


def _mismatch(check: dict, record: dict, target: str, plan_hash: str) -> str | None:
    if record["target"] != target:
        return "WRONG_TARGET"
    if record["plan_hash"] != plan_hash:
        return "WRONG_PLAN"
    if record["scope"] != check.get("scope", "."):
        return "WRONG_SCOPE"
    if record["environment"] != check.get("environment", "default"):
        return "WRONG_ENVIRONMENT"
    if _key(record["parameters"]) != _key(check.get("parameters", {})):
        return "WRONG_PARAMETERS"
    return None


def _partition(check, records, target, plan_hash, retry):
    eligible, excluded = [], []
    seen = set()
    for record in records:
        reason = _mismatch(check, record, target, plan_hash)
        identity = (_run(record), record["attempt"], record["result"])
        if reason:
            excluded.append(dict(record, reason=reason))
        elif identity in seen:
            excluded.append(dict(record, reason="DUPLICATE"))
        else:
            eligible.append(record)
            seen.add(identity)

    if retry == "latest":
        attempts = defaultdict(int)
        for record in eligible:
            run = _run(record)
            attempts[run] = max(attempts[run], record["attempt"])
        latest = []
        for record in eligible:
            if record["attempt"] == attempts[_run(record)]:
                latest.append(record)
            else:
                excluded.append(dict(record, reason="SUPERSEDED"))
        eligible = latest
    return eligible, excluded


def _select_suite(batches) -> tuple | None:
    """Choose a single run by scope, without preferring successes."""
    counts = Counter()
    optional = Counter()
    for check, eligible, _ in batches:
        scope = counts if check.get("required", True) else optional
        scope.update({_suite(record) for record in eligible})
    counts = counts or optional
    return min(counts, key=lambda run: (-counts[run], run), default=None)


def _decide(check, eligible, excluded, target, execution, selected, require_verified):
    results = {record["result"] for record in eligible}
    conflict = "success" in results and bool({"failure", "error"} & results)
    accepted = []
    primary = []
    for record in eligible:
        if require_verified:
            reason = "UNVERIFIED"
        elif execution == "suite" and _suite(record) != selected:
            reason = "OTHER_RUN"
        elif record["result"] != "success":
            reason = record["result"].upper()
            primary.append(reason)
        elif conflict:
            reason = "CONFLICT"
        else:
            accepted.append(record)
            continue
        excluded.append(dict(record, reason=reason))

    if require_verified and eligible:
        state, action = "indeterminate", "verify"
        primary = ["UNVERIFIED"]
    elif conflict:
        state, action = "review", "review"
        primary.insert(0, "CONFLICT")
    elif accepted:
        state, action = "satisfied", "none"
    elif "FAILURE" in primary or "ERROR" in primary:
        state, action = "mismatch", "rerun"
        primary.sort(key=lambda reason: reason == "SKIPPED")
    elif excluded:
        state, action = "missing_evidence", "rerun"
    else:
        state, action = "missing_evidence", "collect"
        primary = ["NO_RECORD"]
    if execution == "suite" and action in {"collect", "rerun"}:
        action = "rerun_suite"

    reasons = primary + [r["reason"] for r in excluded]
    return {
        "id": check["id"],
        "test": check["test"],
        "scope": check.get("scope", "."),
        "parameters": check.get("parameters", {}),
        "environment": check.get("environment", "default"),
        "required": check.get("required", True),
        "state": state,
        "links": [],
        "accepted": accepted,
        "excluded": excluded,
        "reasons": list(dict.fromkeys(reasons)),
        "next": {"action": action, "role": check.get("role", "QA"), "target": target},
    }


def evaluate(
    checks: list[dict],
    records: list[dict],
    target: str,
    plan_hash: str,
    execution: str = "individual",
    retry: str = "review",
    require_verified: bool = False,
) -> list[dict]:
    """Evaluate the predeclared conditions; a record never creates a new check."""
    if execution not in {"individual", "suite"} or retry not in {"review", "latest"}:
        raise ValueError("Unsupported test policy")
    by_test = defaultdict(list)
    for record in sorted(records, key=_key):
        if record["result"] not in {"success", "failure", "error", "skipped"}:
            raise ValueError("Unsupported test outcome")
        by_test[record["test"]].append(record)
    batches = [
        (check, *_partition(check, by_test[check["test"]], target, plan_hash, retry))
        for check in checks
    ]
    selected = _select_suite(batches) if execution == "suite" else None
    return [
        _decide(check, eligible, excluded, target, execution, selected, require_verified)
        for check, eligible, excluded in batches
    ]
