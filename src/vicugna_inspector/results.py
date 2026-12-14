"""Strict results/v1 adapter for local JSON and read-only CI artifacts."""

import json
import re
from datetime import datetime
from pathlib import Path

from . import plans

_SCHEMA = "vicugna-inspector.results/v1"
_DEFAULTS = {"scope": ".", "environment": "default", "parameters": {}}
_STRINGS = {
    "source",
    "run_id",
    "timestamp",
    "language",
    "scope",
    "environment",
    "target",
    "plan_hash",
}
_BUDGET = 64 * 1024 * 1024


def parse(obj: dict) -> list[dict]:
    """Preserve unrecognized statuses for the common decision logic."""
    return _parse(obj, _BUDGET)[0]


def _parse(obj, budget):
    if not isinstance(obj, dict) or obj.get("schema") != _SCHEMA:
        raise ValueError("Unsupported generic results schema")
    run = {**_DEFAULTS, **obj}
    if set(run) != _STRINGS | {"schema", "results", "attempt", "parameters"}:
        raise ValueError("Missing or unsupported generic result field")
    for key in _STRINGS:
        plans._string(run[key])
    for key in ("target", "plan_hash"):
        if not re.fullmatch("[0-9a-f]{64}", run[key]):
            raise ValueError(f"Invalid SHA-256 for {key}")
    if type(run["attempt"]) is not int or run["attempt"] < 1:
        raise ValueError("Invalid attempt")
    if datetime.fromisoformat(run["timestamp"]).tzinfo is None:
        raise ValueError("Expected a timestamp with time zone")
    rows = run.pop("results")
    if type(rows) is not list or type(run["parameters"]) is not dict:
        raise ValueError("Expected a results array and parameters object")
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"test", "result"}:
            raise ValueError("Invalid individual result")
        plans._string(row["test"])
        plans._string(row["result"])
    del run["schema"]
    run.update(format="generic", sha256=plans.digest(obj))
    return _expand(run, rows, budget)


def _expand(run, rows, budget):
    # Keys in a row never overlap the common run metadata. Joining their two
    # JSON objects removes two braces and adds a comma and space. Budget using
    # the longest record ID and the encoded row array (including separators).
    last = {**run, "record": f"{run['run_id']}/{len(rows):06d}"}
    expanded = len(rows) * len(json.dumps(last)) + len(json.dumps(rows))
    if expanded > budget:
        raise ValueError("Expanded results exceed the input budget")
    return [
        {**run, **row, "record": f"{run['run_id']}/{index:06d}"}
        for index, row in enumerate(rows, start=1)
    ], budget - expanded


def load(paths: list[Path]) -> list[dict]:
    records = []
    budget = _BUDGET
    for path in paths:
        if path.suffix.lower() != ".json":
            raise ValueError("Expected a generic results JSON file")
        batch, budget = _parse(plans.read(path), budget)
        records.extend(batch)
    return records
