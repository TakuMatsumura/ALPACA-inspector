"""Combine document and trial decisions without accessing files or the network."""

import json
from datetime import date

from . import rules, trials
from .plans import digest, identity

REPORT = "vicugna-inspector.report/v1"


def scan(manifest):
    return {
        "schema": REPORT,
        "status": "no_plan",
        "target": manifest["target"],
        "manifest": manifest,
        "coverage": None,
        "optional_coverage": None,
        "plan_hash": None,
        "items": [],
        "exceptions": [],
        "provenance": "unverified",
        "approval": {"state": "unknown"},
        "traces": [],
        "unmapped": [],
        "submitted_successes": 0,
        "changes": {},
        "execution": "individual",
    }


def _approval(record, target, plan_hash):
    if record is None:
        return {"state": "unknown"}
    if (
        set(record) - {"kind"} != {"schema", "state", "source", "target", "plan_hash"}
        or record.get("kind", "approval") not in ("decision", "approval")
        or record["schema"] != "vicugna-inspector.approval/v1"
        or record["state"] != "pending"
        or not isinstance(record["source"], str)
        or not record["source"].strip()
        or record["target"] != target
        or record["plan_hash"] != plan_hash
    ):
        raise ValueError("Expected an external pending record for this target and plan")
    approval = {"state": "pending", "source": record["source"]}
    if "kind" in record:
        approval["kind"] = record["kind"]
    return approval


def _coverage(items):
    if not items:
        return None
    return {"satisfied": sum(i["state"] == "satisfied" for i in items), "required": len(items)}


def _changes(previous, current, reason):
    if previous is None:
        return {}
    if (
        previous.get("schema") != REPORT
        or previous.get("status") not in ("evaluated", "no_items")
        or previous.get("shared")
        or not isinstance(previous.get("items"), list)
    ):
        raise ValueError("Provide a complete, local previous check report")

    def index(items):
        result = {}
        if type(items) is not list:
            raise ValueError("Invalid comparison input")
        for item in items:
            if (
                not isinstance(item, dict)
                or not isinstance(item.get("id"), str)
                or not isinstance(item.get("condition"), str)
                or type(item.get("required")) is not bool
                or item.get("state")
                not in ("satisfied", "missing_evidence", "indeterminate", "review", "mismatch")
                or item["condition"] in result
            ):
                raise ValueError("Invalid previous item")
            if item["required"]:
                result[item["condition"]] = item
        return result

    def label(item):
        key = identity(item)
        if key[1:] == [".", "default", {}]:
            return item["id"]
        return item["id"] + " " + json.dumps(key[1:], ensure_ascii=False, sort_keys=True)

    old_changes = previous.get("changes", {})
    if type(old_changes) is not dict:
        raise ValueError("Invalid previous changes")
    prior = index(previous["items"])
    before = index(old_changes.get("retired_items", [])) | prior
    now = index(current)
    gaps = {k for k, i in before.items() if i["state"] != "satisfied"}
    open_now = {k for k, i in now.items() if i["state"] != "satisfied"}
    removed = prior.keys() - now.keys()
    retired = gaps - now.keys()
    fields = (
        "id",
        "condition",
        "state",
        "required",
        "scope",
        "environment",
        "parameters",
        "reasons",
    )
    return {
        "previous_plan": previous.get("plan_hash"),
        "previous_target": previous.get("target"),
        "removed": sorted(label(before[k]) for k in removed),
        "retired": sorted(label(before[k]) for k in retired),
        "retired_items": [
            {f: before[k][f] for f in fields if f in before[k]} for k in sorted(retired)
        ],
        "previous_unresolved": sorted(label(before[k]) for k in gaps),
        "resolved": sorted(label(now[k]) for k in (gaps & now.keys()) - open_now),
        "ongoing": sorted(label(now[k]) for k in gaps & open_now),
        "new": sorted(label(now[k]) for k in open_now - gaps),
        "reason": reason or ("未記録" if removed else ""),
    }


def check(lock, manifest, documents, records, approval, previous, today: date, review_records=()):
    plan = lock["plan"]
    target = manifest["target"]
    report = scan(manifest)
    report.update(
        plan_hash=lock["plan_hash"],
        plan_id=plan["id"],
        ruleset=lock["ruleset"],
        execution=plan.get("execution", "individual"),
        as_of=today.isoformat(),
        submitted_successes=sum(r["result"] == "success" for r in records),
    )
    if not target or target != lock["target"]:
        report.update(status="stale", expected_target=lock["target"])
        return report
    report["approval"] = _approval(approval, target, lock["plan_hash"])
    traces = lock["traces"]
    requirements = set(plan.get("requirements", [])) | {t["id"] for t in traces}
    report["unmapped"] = sorted(
        requirements - {t["id"] for t in traces if t["status"] == "confirmed"}
    )
    report["traces"] = traces
    active = []
    hold = False
    for c in plan["checks"]:
        if c.get("applicable", True) is True:
            active.append(c)
            continue
        unknown = (
            c["applicable"] == "unknown" or date.fromisoformat(c["exception"]["expires"]) < today
        )
        report["exceptions"].append(dict(c, status="on_hold" if unknown else "exempt"))
        hold |= unknown and c.get("required", True)

    tests = [c for c in active if c["rule"] == "test"]
    evaluated = iter(
        trials.evaluate(
            tests,
            records,
            target,
            lock["plan_hash"],
            report["execution"],
            plan.get("retry", "review"),
            plan.get("require_verified", False),
        )
    )
    names = {c["test"] for c in tests}
    report["unmatched_records"] = [
        dict(r, reason="NOT_PLANNED") for r in sorted(records, key=digest) if r["test"] not in names
    ]
    review_ids = {c["id"] for c in active if c["rule"] == "review"}
    report["unmatched_records"].extend(
        dict(r, reason="NOT_PLANNED")
        for r in sorted(review_records, key=digest)
        if r["check_id"] not in review_ids
    )
    for c in active:
        if c["rule"] == "test":
            item = next(evaluated)
            for trace in traces:
                if trace["status"] == "confirmed" and item["id"] in trace["tests"]:
                    item["links"].extend(trace["links"])
        elif c["rule"] == "review":
            from . import reviews

            item = reviews.evaluate(
                c, review_records, manifest, lock["plan_hash"], plan.get("require_verified", False)
            )
        elif c["rule"].startswith("business."):
            from . import business

            item = business.evaluate(
                c, manifest, documents, plan.get("scope_complete", False), previous
            )
        else:
            item = rules.evaluate(c, manifest, documents, plan.get("scope_complete", False))
        # A changed expectation cannot silently close a previous gap with the same label.
        definition = {k: v for k, v in c.items() if k not in rules.COMMON}
        if c["rule"] == "test":
            definition.update(
                execution=report["execution"],
                retry=plan.get("retry", "review"),
                require_verified=plan.get("require_verified", False),
            )
        if c["rule"] == "review":
            definition["require_verified"] = plan.get("require_verified", False)
        item.update(
            required=c.get("required", True),
            rule=c["rule"],
            condition=digest([identity(c), c["rule"], definition]),
        )
        report["items"].append(item)
    required = [i for i in report["items"] if i["required"]]
    report["optional_coverage"] = _coverage([i for i in report["items"] if not i["required"]])
    report["status"] = "on_hold" if hold else ("evaluated" if required else "no_items")
    report["coverage"] = None if hold else _coverage(required)
    report["changes"] = _changes(previous, report["items"], plan.get("change_reason"))
    return report


def exit_code(report):
    if report["status"] in ("on_hold", "stale") or not report["target"]:
        return 2
    required = [i for i in report["items"] if i["required"]]
    if any(i["state"] == "indeterminate" for i in required):
        return 2
    return int(any(i["state"] != "satisfied" for i in required))
