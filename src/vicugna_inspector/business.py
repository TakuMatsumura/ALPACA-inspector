"""Pure, explicit comparisons of localized facts. Values stay in memory."""

import re
from datetime import date
from decimal import Decimal, localcontext
from pathlib import PurePosixPath

from . import rules

CONTEXT = ("project", "period", "unit", "tax", "scope")
_PAIRS = {"left", "right"}
_RULES = {
    "business.filled": {"source", "reject"},
    "business.equal": _PAIRS,
    "business.order": _PAIRS,
    "business.amount": _PAIRS | {"context"},
}
_POSITIONS = {"paragraph", "row", "column", "table", "line", "page", "cell", "sheet", "x", "y"}
_UNKNOWN = {"", "-", "?", "未定", "不明", "未記入", "未入力", "tbd", "unknown", "n/a", "todo"}
_TAX = {
    "税別": "net",
    "税抜": "net",
    "税抜き": "net",
    "税込": "gross",
    "税込み": "gross",
    "net": "net",
    "gross": "gross",
}
_UNITS = {"円": "JPY", "JPY": "JPY", "万円": "万円", "USD": "USD", "EUR": "EUR"}
_AMOUNT = re.compile(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]{1,4})?")


def _selector(source):
    if type(source) is not dict:
        raise ValueError("Expected a position selector")
    rules._path(source.get("path"))
    ext = PurePosixPath(source["path"]).suffix.lower()
    keys = set(source) - {"path", "confirmed_sha256"}
    if "confirmed_sha256" in source and not re.fullmatch(
        "[a-f0-9]{64}", rules._string(source["confirmed_sha256"])
    ):
        raise ValueError("Expected the confirmed file SHA-256")
    if ext == ".csv":
        valid = keys in ({"row", "column"}, {"key", "column"}, {"key", "row", "column"})
        if "key" in keys:
            key = source["key"]
            if not isinstance(key, dict) or set(key) != {"column", "value"}:
                raise ValueError("Expected CSV key column and value")
            rules._string(key["column"])
            rules._string(key["value"])
    elif ext == ".xlsx":
        valid = keys == {"sheet", "cell"} and re.fullmatch(
            "[A-Z]{1,3}[1-9][0-9]{0,6}", rules._string(source["cell"])
        )
    elif ext == ".docx":
        valid = keys in (
            {"label"},
            {"heading"},
            {"paragraph"},
            {"table", "row", "column"},
            {"label", "paragraph"},
            {"heading", "paragraph"},
            {"label", "table", "row", "column"},
        )
    elif ext == ".pdf":
        valid = keys in ({"page", "line"}, {"label"}, {"page", "label"}, {"page", "line", "label"})
    else:
        valid = False
    if not valid:
        raise ValueError("Invalid business document selector")
    for key in keys - {"key"}:
        if key in {"heading", "label", "sheet", "cell"} or (ext == ".csv" and key == "column"):
            rules._string(source[key])
        elif type(source[key]) is not int or source[key] < 1:
            raise ValueError("Use positive one-based positions")


def validate(check):
    name = check["rule"]
    if name not in _RULES or set(check) - rules.COMMON - _RULES[name]:
        raise ValueError("Unsupported business rule or field")
    if name == "business.filled":
        _selector(check.get("source"))
        rules._strings(check.get("reject", []))
        return
    for side in _PAIRS:
        _selector(check.get(side))
    if check["left"] == check["right"]:
        raise ValueError("Comparisons require distinct positions")
    if name == "business.amount":
        context = check.get("context")
        if not isinstance(context, dict) or set(context) != set(CONTEXT):
            raise ValueError("Amounts require project, period, unit, tax and scope selectors")
        for pair in context.values():
            if not isinstance(pair, dict) or set(pair) != _PAIRS:
                raise ValueError("Expected two context selectors")
            for side in _PAIRS:
                _selector(pair[side])
                if pair[side]["path"] != check[side]["path"]:
                    raise ValueError("Each amount and its context must come from the same document")


def _position(row):
    return {k: v for k, v in row.items() if k in _POSITIONS}


def _previous_sources(check, previous):
    if not previous or previous.get("shared"):
        return {}
    items = previous.get("items")
    if type(items) is not list:
        raise ValueError("Expected previous items")
    for item in items:
        if not isinstance(item, dict) or item.get("rule") != check["rule"]:
            continue
        if all(
            item.get(k, default) == check.get(k, default)
            for k, default in [
                ("id", None),
                ("environment", "default"),
                ("scope", "."),
                ("parameters", {}),
            ]
        ):
            old = item.get("sources", [])
            if not isinstance(old, list) or any(
                not isinstance(s, dict) or not isinstance(s.get("field"), str) for s in old
            ):
                raise ValueError("Malformed previous positions")
            result = {s["field"]: s for s in old}
            pending = item.get("candidates", [])
            if not isinstance(pending, list) or any(
                not isinstance(s, dict) or not isinstance(s.get("field"), str) for s in pending
            ):
                raise ValueError("Malformed previous candidates")
            for candidate in pending:
                result[candidate["field"]] = {**candidate, "pending": True}
            return result
    return {}


def _resolve(field, selector, previous, files, manifest, documents, item):
    path = selector["path"]
    anchor = {"field": field, "path": path}
    problem = rules._availability(path, files, manifest)
    if problem or path not in documents:
        item["sources"].append(anchor)
        return None, problem or "UNREADABLE"
    anchor["sha256"] = files[path]["sha256"]
    rows = documents[path]
    semantic = {k: v for k, v in selector.items() if k in {"heading", "label"}}
    coordinates = _position(selector)
    if "key" in selector:
        key = selector["key"]
        row_ids = {
            r["row"] for r in rows if r["column"] == key["column"] and r["value"] == key["value"]
        }
        rows = [r for r in rows if r["row"] in row_ids]
        semantic = {"column": selector["column"]}
    confirmed = selector.get("confirmed_sha256") == anchor["sha256"]
    # A previous position is a hint, not a tie-breaker for duplicate labels.
    query = semantic if semantic and not confirmed else semantic | coordinates
    matches = [row for row in rows if all(row.get(k) == v for k, v in query.items())]
    # A held page may contain another occurrence. A page-specific selector
    # may still use a readable page; an unscoped lookup cannot claim uniqueness.
    if semantic and not confirmed:
        for candidate in rows:
            if not candidate.get("reason"):
                continue
            if "page" in candidate and candidate["page"] != coordinates.get(
                "page", candidate["page"]
            ):
                continue
            if any(key in candidate and candidate[key] != value for key, value in semantic.items()):
                continue
            item["sources"].append({**anchor, **_position(candidate)})
            return None, candidate["reason"]
    if not matches:
        item["sources"].append({**anchor, **coordinates})
        for row in rows:
            if row.get("reason") and all(row.get(k, v) == v for k, v in coordinates.items()):
                return None, row["reason"]
        return None, "MISSING_FIELD"
    if len(matches) > 1:
        item["candidates"].extend({**anchor, **_position(r)} for r in matches)
        return None, "AMBIGUOUS"
    row = matches[0]
    position = _position(row)
    location = {**anchor, **position}
    if row.get("reason"):
        item["sources"].append(location)
        return None, row["reason"]
    moved = any(position.get(k) != v for k, v in coordinates.items())
    if semantic and previous and previous.get("path") == path:
        moved |= previous.get("pending", False) or _position(previous) != position
    if not confirmed and (moved or "confirmed_sha256" in selector):
        item["candidates"].append(location)
        return None, "MOVED"
    item["sources"].append(location)
    return row["value"].strip(), None


def _amount(values, item):
    for key in CONTEXT:
        left, right = (values[f"{key}.{side}"] for side in ("left", "right"))
        if key == "tax":
            left, right = _TAX.get(left.lower()), _TAX.get(right.lower())
            if not left or not right:
                return "TAX_UNKNOWN"
        if key == "unit":
            left, right = _UNITS.get(left), _UNITS.get(right)
        if not left or not right or left.casefold() in _UNKNOWN or right.casefold() in _UNKNOWN:
            return "CONTEXT_UNKNOWN"
        if left != right:
            return "CONTEXT_MISMATCH"
        if key == "unit":
            item["unit"] = left
    numbers = []
    for side in ("left", "right"):
        raw = values[side]
        if len(raw) > 25 or not _AMOUNT.fullmatch(raw):
            return "INVALID_AMOUNT"
        numbers.append(Decimal(raw.replace(",", "")))
    with localcontext() as context:
        context.prec = 32
        delta = abs(numbers[0] - numbers[1])
        item["difference"] = format(delta.normalize(), "f")
    return "VALUE_MISMATCH" if delta else None


def _compare(check, values, item):
    rule = check["rule"]
    if rule == "business.filled":
        value = values["source"]
        if value.casefold() in _UNKNOWN or value in check.get("reject", []):
            return "EMPTY"
        return None
    if rule == "business.amount":
        return _amount(values, item)
    left, right = values["left"], values["right"]
    if left.casefold() in _UNKNOWN or right.casefold() in _UNKNOWN:
        return "CONTEXT_UNKNOWN"
    if rule == "business.order":
        try:
            if not all(re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", v) for v in (left, right)):
                return "INVALID_DATE"
            ok = date.fromisoformat(left) <= date.fromisoformat(right)
        except ValueError:
            return "INVALID_DATE"
    else:
        ok = left == right
    return None if ok else "VALUE_MISMATCH"


def evaluate(check, manifest, documents, scope_complete, previous=None):
    files = {entry["path"]: entry for entry in manifest["files"]}
    item = {
        "id": check["id"],
        "scope": check.get("scope", "."),
        "environment": check.get("environment", "default"),
        "parameters": check.get("parameters", {}),
        "sources": [],
        "candidates": [],
        "links": [],
        "accepted": [],
        "excluded": [],
    }
    fields = {key: check[key] for key in ("source", "left", "right") if key in check}
    for key in CONTEXT:
        if key in check.get("context", {}):
            for side in ("left", "right"):
                fields[f"{key}.{side}"] = check["context"][key][side]
    old = _previous_sources(check, previous)
    values = {}
    reasons = []
    for key, source in fields.items():
        value, issue = _resolve(key, source, old.get(key), files, manifest, documents, item)
        if issue:
            if key.startswith("tax.") and issue == "MISSING_FIELD":
                issue = "TAX_UNKNOWN"
            elif "." in key and issue == "MISSING_FIELD":
                issue = "CONTEXT_UNKNOWN"
            reasons.append(issue)
        else:
            values[key] = value
    positions = {s["field"]: (s["path"], _position(s)) for s in item["sources"]}
    for prefix in ("", *(key + "." for key in CONTEXT)):
        left, right = positions.get(prefix + "left"), positions.get(prefix + "right")
        if not reasons and left and left == right:
            reasons.append("AMBIGUOUS")
            item["candidates"].extend(
                s for s in item["sources"] if s["field"] in (prefix + "left", prefix + "right")
            )
    if not reasons:
        issue = _compare(check, values, item)
        if issue:
            reasons.append(issue)
    definite = {"EMPTY", "VALUE_MISMATCH"}
    if scope_complete:
        definite.update({"MISSING_FILE", "MISSING_FIELD"})
    uncertain = {"AMBIGUOUS", "MOVED"}
    if set(reasons) - definite - uncertain:
        state, action = "indeterminate", "inspect_source"
        if "TAX_UNKNOWN" in reasons:
            action = "confirm_tax"
        elif {"CONTEXT_UNKNOWN", "CONTEXT_MISMATCH"}.intersection(reasons):
            action = "confirm_context"
    elif uncertain.intersection(reasons):
        state, action = "review", "choose_location"
    elif reasons:
        state, action = "mismatch", "revise"
        if check["rule"] == "business.amount" and "VALUE_MISMATCH" in reasons:
            action = "review_amount"
    else:
        state, action = "satisfied", "none"
    record = {"record": check["id"], "target": manifest["target"]}
    if reasons:
        item["excluded"].append({**record, "reason": reasons[0]})
    else:
        item["accepted"].append(record)
    item.update(
        state=state,
        reasons=list(dict.fromkeys(reasons)),
        next={"role": check.get("role", "author"), "action": action, "target": manifest["target"]},
    )
    return item
