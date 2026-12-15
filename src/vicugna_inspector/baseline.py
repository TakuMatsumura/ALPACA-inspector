"""Local comparison index. Never a source of evidence, decisions or approval."""

from .core import REPORT
from .plans import digest

SCHEMA = "vicugna-inspector.baseline/v1"
_HEADER = ("manifest", "plan_hash", "ruleset", "status", "target")
_FIELDS = (
    "id",
    "rule",
    "condition",
    "required",
    "state",
    "reasons",
    "scope",
    "environment",
    "parameters",
    "source",
    "sources",
    "candidates",
)


def compact(report):
    """Preserve all inputs to change tracking and relocation, including retired gaps."""
    if (
        report.get("schema") != REPORT
        or report.get("shared")
        or report.get("status") not in ("evaluated", "no_items")
    ):
        raise ValueError("Only local completed comparisons can be indexed")
    index = {k: report[k] for k in _HEADER}
    index.update(
        schema=SCHEMA,
        changes={"retired_items": report["changes"].get("retired_items", [])},
        items=[{k: item[k] for k in _FIELDS if k in item} for item in report["items"]],
    )
    index["checksum"] = digest(index)
    return index


def previous(data):
    """Check accidental damage and expose the same read-only comparison fields."""
    if data.get("schema") != SCHEMA:
        return data
    index = {k: v for k, v in data.items() if k != "checksum"}
    if (
        index.keys() != {*_HEADER, "schema", "items", "changes"}
        or data.get("checksum") != digest(index)
        or not isinstance(index["manifest"], dict)
        or not isinstance(index["changes"], dict)
        or not isinstance(index["items"], list)
        or any(not isinstance(item, dict) or item.keys() - set(_FIELDS) for item in index["items"])
    ):
        raise ValueError("Invalid comparison index. Use the complete local report")
    return {**index, "schema": REPORT}
