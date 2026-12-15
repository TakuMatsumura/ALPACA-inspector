"""Pure, deterministic matching of locked test checks to run records."""

import json
from collections import Counter, defaultdict

_MAX_PAIRS = 250_000
_KNOWN = {"success", "failure", "error", "skipped"}


def _key(value) -> str:
    # Structural JSON identity matters here: Python would equate True and 1.
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))


def _run(record: dict) -> tuple:
    return (
        record["source"],
        record["run_id"],
        record.get("format", "pytest"),
        record.get("ci_job", ""),
    )


def _suite(record: dict) -> tuple:
    return *_run(record), record["attempt"], record["timestamp"]


def _mismatch(check: dict, record: dict, target: str, plan_hash: str) -> str | None:
    if record.get("ci_reason"):
        return record["ci_reason"]
    if record.get("format", "pytest") != check.get("format", "pytest"):
        return "WRONG_FORMAT"
    if "ci_job" in check:
        if "ci_job" not in record:
            return "CI_REQUIRED"
        if record["ci_job"] != check["ci_job"]:
            return "WRONG_JOB"
    if record["target"] != target:
        return "WRONG_TARGET"
    if record["plan_hash"] != plan_hash:
        return "WRONG_PLAN"
    if "language" in check and record.get("language") != check["language"]:
        return "WRONG_LANGUAGE"
    if record["scope"] != check.get("scope", "."):
        return "WRONG_SCOPE"
    if record["environment"] != check.get("environment", "default"):
        return "WRONG_ENVIRONMENT"
    expected = check.get("parameters", {})
    if (expected or record["parameters"]) and _key(record["parameters"]) != _key(expected):
        return "WRONG_PARAMETERS"
    return None


def _partition(check, records, target, plan_hash, retry):
    eligible, excluded = [], []
    seen = set()
    for record in records:
        reason = _mismatch(check, record, target, plan_hash)
        identity = (_run(record), record.get("language"), record["attempt"], record["result"])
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
            run = _run(record), record.get("language")
            attempts[run] = max(attempts[run], record["attempt"])
        latest = []
        for record in eligible:
            if record["attempt"] == attempts[_run(record), record.get("language")]:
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
    unknown = bool(results - _KNOWN)
    ambiguous = len({r.get("language") for r in eligible}) > 1
    blockers = []
    if unknown:
        blockers.append("UNKNOWN_RESULT")
    if ambiguous:
        blockers.append("AMBIGUOUS")
    if require_verified and eligible:
        blockers.append("UNVERIFIED")
    accepted = []
    primary = []
    for record in eligible:
        if record["result"] not in _KNOWN:
            reason = "UNKNOWN_RESULT"
        elif require_verified:
            reason = "UNVERIFIED"
        elif ambiguous or (unknown and record["result"] == "success"):
            reason = "AMBIGUOUS"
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

    if blockers:
        state, action = "indeterminate", "inspect_source" if unknown or ambiguous else "verify"
        primary = blockers + primary
    elif conflict:
        state, action = "review", "review"
        primary.insert(0, "CONFLICT")
    elif accepted:
        state, action = "satisfied", "none"
    elif "FAILURE" in primary or "ERROR" in primary:
        state, action = "mismatch", "rerun"
        primary.sort(key=lambda reason: reason == "SKIPPED")
    elif excluded:
        # A namesake in a different package is no record of this test.
        foreign_only = all(row["reason"] == "WRONG_SCOPE" for row in excluded)
        state, action = "missing_evidence", "collect" if foreign_only else "rerun"
    else:
        state, action = "missing_evidence", "collect"
        primary = ["NO_RECORD"]
    if execution == "suite" and action in {"collect", "rerun"}:
        action = "rerun_suite"

    reasons = primary + [r["reason"] for r in excluded]
    return {
        "id": check["id"],
        "test": check["test"],
        **{k: check[k] for k in ("format", "language", "ci_job") if k in check},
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
    *,
    unavailable=(),
) -> list[dict]:
    """Evaluate the predeclared conditions; a record never creates a new check."""
    if execution not in {"individual", "suite"} or retry not in {"review", "latest"}:
        raise ValueError("Unsupported test policy")
    by_test = defaultdict(list)
    for record in records:
        if record.get("format", "pytest") != "generic" and record["result"] not in _KNOWN:
            raise ValueError("Unsupported test outcome")
        by_test[record["test"]].append(record)
    # Bound the cross product when many planned scopes share one trial name.
    pairs = sum(len(by_test.get(check["test"], ())) for check in checks)
    if pairs > _MAX_PAIRS:
        raise ValueError(f"Trial comparison limit exceeded ({pairs} pairs, maximum {_MAX_PAIRS})")
    # Only histories for the same test need an ordering. For a generic run
    # the canonical artifact hash and row number already determine the row.
    for candidates in by_test.values():
        if len(candidates) > 1:
            if all(
                r.get("format") == "generic" and "sha256" in r and "job_id" not in r
                for r in candidates
            ):
                candidates.sort(
                    key=lambda r: (r["source"], r["run_id"], r["attempt"], r["sha256"], r["record"])
                )
            else:
                candidates.sort(key=_key)
    batches = []
    for check in checks:
        candidates = by_test[check["test"]]
        if check.get("scope") in unavailable:
            excluded = [dict(r, reason="PACKAGE_UNAVAILABLE") for r in candidates]
            batches.append((check, [], excluded))
        else:
            batches.append((check, *_partition(check, candidates, target, plan_hash, retry)))
    selected = _select_suite(batches) if execution == "suite" else None
    items = []
    for check, eligible, excluded in batches:
        item = _decide(check, eligible, excluded, target, execution, selected, require_verified)
        if check.get("scope") in unavailable:
            item.update(state="indeterminate", reasons=["PACKAGE_UNAVAILABLE"])
            item["next"]["action"] = "inspect_source"
        items.append(item)
    return items
