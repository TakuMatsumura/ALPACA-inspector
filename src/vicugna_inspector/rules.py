"""Pure document checks and traceability against a fixed inventory."""

import json
import re
from pathlib import PurePosixPath, PureWindowsPath

from .readers import visible_lines

COMMON = {
    "id",
    "rule",
    "required",
    "applicable",
    "exception",
    "scope",
    "environment",
    "parameters",
    "role",
}
_FIELDS = {
    "file.exists": {"path"},
    "field.filled": {"source", "reject"},
    "heading.exists": {"source"},
    "link.exists": {"source"},
    "text.contains": {"source", "text"},
    "value.check": {"source", "type", "enum", "equals"},
    "ids.unique": {"source", "member"},
}
_TYPES = {
    "string": (str,),
    "number": (float, int),
    "integer": (int,),
    "boolean": (bool,),
    "object": (dict,),
    "array": (list,),
    "null": (type(None),),
}
_ACTIONS = {
    "satisfied": "none",
    "mismatch": "revise",
    "review": "review",
    "indeterminate": "inspect_source",
}


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _string(value):
    _require(isinstance(value, str) and value.strip(), "Expected a nonempty string")
    return value


def _strings(values):
    _require(isinstance(values, list), "Expected a list of strings")
    for value in values:
        _string(value)
    _require(len(set(values)) == len(values), "Duplicate entry")


def _path(value):
    path = _string(value)
    _require(
        len(path) <= 4096
        and not PureWindowsPath(path).anchor
        and "\\" not in path
        and "\0" not in path
        and all(part not in ("", ".", "..") for part in path.split("/")),
        "Expected a relative file path",
    )


def _validate_source(source, allowed):
    _require(isinstance(source, dict) and set(source) <= {"path", *allowed}, "Invalid source")
    _path(source.get("path"))
    for key in ("label", "heading", "reference", "key"):
        if key in source:
            _string(source[key])
    if "line" in source:
        _require(type(source["line"]) is int and source["line"] > 0, "Invalid source line")
    if "pointer" in source:
        pointer = source["pointer"]
        _require(
            isinstance(pointer, str)
            and (pointer == "" or pointer.startswith("/"))
            and not re.search("~(?![01])", pointer),
            "Invalid JSON Pointer",
        )


def validate(check: dict) -> None:
    """Reject unsupported rule fields before freezing a plan."""
    rule = check.get("rule")
    _require(isinstance(rule, str) and rule in _FIELDS, "Unsupported document rule")
    _require(set(check) <= COMMON | _FIELDS[rule], "Unknown document condition")
    if rule == "file.exists":
        _path(check.get("path"))
        return

    source = check.get("source")
    if rule == "field.filled":
        _validate_source(source, {"label", "aliases"})
        _string(source.get("label"))
        _strings(source.get("aliases", []))
        _strings(check.get("reject", []))
    elif rule == "text.contains":
        _validate_source(source, set())
        _string(check.get("text"))
    elif rule in ("heading.exists", "link.exists"):
        field = "heading" if rule == "heading.exists" else "reference"
        _validate_source(source, {field})
        _string(source.get(field))
    else:
        _validate_source(source, {"key", "pointer"})
        _require(("key" in source) != ("pointer" in source), "Specify one key or pointer")
        if "type" in check:
            _require(_string(check["type"]) in _TYPES, "Unknown document value type")
        if "enum" in check:
            _require(isinstance(check["enum"], list) and check["enum"], "Empty or invalid enum")
        if "member" in check:
            _string(check["member"])


def _availability(path, files, manifest):
    """An excluded parent also puts an absent descendant outside the scope."""
    prefixes = [p.as_posix() for p in PurePosixPath(path).parents] + [path]
    if manifest.get("single") and path != manifest["single"]:
        return "OUT_OF_SCOPE"
    if manifest.get("include") is not None and not set(manifest["include"]).intersection(prefixes):
        return "OUT_OF_SCOPE"
    if set(manifest.get("exclude", [])).intersection(prefixes) or ".git" in path.lower().split("/"):
        return "OUT_OF_SCOPE"
    for prefix in prefixes:
        status = files.get(prefix, {}).get("status")
        if status == "excluded":
            return "OUT_OF_SCOPE"
        if status == "unreadable":
            return "UNREADABLE"
    entry = files.get(path)
    if not entry or entry["status"] == "missing":
        return "MISSING_FILE"
    return None if entry.get("sha256") else "UNREADABLE"


def _heading(file, source):
    matches = [h["line"] for h in file.get("headings", []) if h["title"] == source["heading"]]
    if len(matches) == 1:
        source["line"] = matches[0]
        return None
    return "AMBIGUOUS" if matches else "MISSING_HEADING"


def _text_check(check, source, entry, text, findings, complete):
    rule = check["rule"]
    markdown = PurePosixPath(source["path"]).suffix.lower() in {".md", ".markdown"}
    lines = visible_lines(text, markdown)
    if rule == "heading.exists":
        return _heading(entry, source) if markdown else "UNREADABLE"
    if rule == "text.contains":
        for index, line in lines:
            if check["text"] in line:
                source["line"] = index
                return None
        return "MISSING_TEXT"
    if rule == "link.exists":
        refs = [
            finding
            for finding in findings
            if finding["path"] == source["path"]
            and finding["kind"] == "reference"
            and finding["reference"] == source["reference"]
        ]
        if not refs:
            return "MISSING_REFERENCE"
        source["line"] = refs[0]["line"]
        if all(ref["status"] == "present" for ref in refs):
            return None
        if complete and all(ref["status"] == "missing" for ref in refs):
            return "MISSING_FILE"
        return "OUT_OF_SCOPE"

    labels = {source["label"], *source.get("aliases", [])}
    fields = []
    for index, line in lines:
        parts = re.split("[:：]", line, maxsplit=1)
        if len(parts) == 2 and parts[0].strip() in labels:
            fields.append((index, parts[1].strip()))
    if not fields:
        return "MISSING_FIELD"
    if len(fields) > 1:
        return "AMBIGUOUS"
    source["line"], value = fields[0]
    if not value:
        return "EMPTY"
    if value in check.get("reject", []):
        return "VALUE_MISMATCH"
    return None


def _lookup(document, source):
    if "key" in source:
        if not isinstance(document, dict):
            raise KeyError
        return document[source["key"]]
    for part in source["pointer"].split("/")[1:]:
        key = part.replace("~1", "/").replace("~0", "~")
        if isinstance(document, dict):
            document = document[key]
        elif isinstance(document, list) and re.fullmatch("0|[1-9][0-9]*", key) and len(key) <= 18:
            document = document[int(key)]
        else:
            raise KeyError
    return document


def _value_check(check, source, document):
    try:
        value = _lookup(document, source)
    except (KeyError, IndexError):
        return "MISSING_KEY"
    if check["rule"] == "ids.unique":
        if not isinstance(value, list):
            return "TYPE_MISMATCH"
        if not value:
            return "EMPTY"
        seen = set()
        for index, row in enumerate(value):
            identifier = row.get(check.get("member", "id")) if isinstance(row, dict) else None
            if not isinstance(identifier, str) or not identifier.strip():
                source["index"] = index
                return "INVALID_ID"
            if identifier in seen:
                source["index"] = index
                return "DUPLICATE_ID"
            seen.add(identifier)
    elif "type" in check and type(value) not in _TYPES[check["type"]]:
        return "TYPE_MISMATCH"
    else:
        # Compare serialized JSON so Python's True == 1 cannot fulfill a condition.
        actual = json.dumps(value, sort_keys=True)
        if "equals" in check and actual != json.dumps(check["equals"], sort_keys=True):
            return "VALUE_MISMATCH"
        if "enum" in check and all(actual != json.dumps(v, sort_keys=True) for v in check["enum"]):
            return "VALUE_MISMATCH"
    return None


def evaluate(
    check: dict, manifest: dict, documents: dict, scope_complete: bool, files=None
) -> dict:
    """Evaluate one condition, sharing the inventory index across a plan."""
    if files is None:
        files = {entry["path"]: entry for entry in manifest["files"]}
    source = dict(check["source"]) if "source" in check else {"path": check["path"]}
    path = source["path"]
    entry = files.get(path, {})
    reason = _availability(path, files, manifest)
    if reason is None:
        source["sha256"] = entry["sha256"]
        if check["rule"] != "file.exists":
            suffix = PurePosixPath(path).suffix.lower()
            if entry["status"] != "parsed" or path not in documents:
                reason = "UNREADABLE"
            elif check["rule"] in ("value.check", "ids.unique"):
                if suffix in {".yaml", ".yml", ".json"}:
                    reason = _value_check(check, source, documents[path])
                else:
                    reason = "UNREADABLE"
            elif suffix in {".md", ".markdown", ".txt"} and isinstance(documents[path], str):
                reason = _text_check(
                    check,
                    source,
                    entry,
                    documents[path],
                    manifest.get("findings", []),
                    scope_complete,
                )
            else:
                reason = "UNREADABLE"
    return decide(check, manifest, scope_complete, source, reason)


def verify_sources(checks, manifest, affected):
    """Index current facts once. Prior locations are hints, never trusted verdicts."""
    files = {f["path"]: f for f in manifest["files"] if f["sha256"] and f["path"] not in affected}
    headings, links = {}, {}
    for path, entry in files.items():
        for heading in entry.get("headings", []):
            key = path, heading["title"]
            # Duplicate headings cannot establish a unique location.
            headings[key] = None if key in headings else heading["line"]
    for finding in manifest["findings"]:
        if finding["kind"] == "reference":
            key = finding["path"], finding["reference"]
            if finding["status"] == "present":
                links.setdefault(key, finding["line"])
            else:
                links[key] = None

    for check in checks:
        rule = check["rule"]
        if rule not in ("file.exists", "heading.exists", "link.exists"):
            continue
        source = dict(check["source"]) if "source" in check else {"path": check["path"]}
        path = source["path"]
        entry = files.get(path)
        if not entry:
            continue
        source["sha256"] = entry["sha256"]
        if rule != "file.exists":
            if entry["status"] != "parsed":
                continue
            if rule == "heading.exists":
                line = headings.get((path, source["heading"]))
            else:
                line = links.get((path, source["reference"]))
            if line is None:
                continue
            source["line"] = line
        yield check, source


def decide(check, manifest, scope_complete, source, reason):
    """Rebuild the decision and evidence against the current version."""
    path = source["path"]
    if reason is None:
        state = "satisfied"
    elif reason in {"OUT_OF_SCOPE", "UNREADABLE"} or (
        reason == "MISSING_FILE" and not scope_complete
    ):
        state = "indeterminate"
    elif reason == "AMBIGUOUS":
        state = "review"
    else:
        state = "mismatch"

    target = manifest["target"]
    record = {"record": path, "target": target, "source": source}
    return {
        "id": check["id"],
        "state": state,
        "links": [],
        "source": source,
        "scope": check.get("scope", "."),
        "environment": check.get("environment", "default"),
        "parameters": check.get("parameters", {}),
        "reasons": [reason] if reason else [],
        "accepted": [] if reason else [record],
        "excluded": [{**record, "reason": reason}] if reason else [],
        "next": {"action": _ACTIONS[state], "role": check.get("role", "author"), "target": target},
    }


def _locate(source, files, manifest, documents):
    path = source["path"]
    reason = _availability(path, files, manifest)
    if reason:
        return reason
    entry = files[path]
    source["sha256"] = entry["sha256"]
    if "heading" in source:
        if entry["status"] != "parsed" or PurePosixPath(path).suffix.lower() not in {
            ".md",
            ".markdown",
        }:
            return "UNREADABLE"
        return _heading(entry, source)
    if "line" in source:
        document = documents.get(path)
        if (
            not isinstance(document, str)
            or entry["status"] == "partial"
            or PurePosixPath(path).suffix.lower() in {".json", ".yaml", ".yml"}
        ):
            return "UNREADABLE"
        if source["line"] > len(document.splitlines()):
            return "MISSING_REFERENCE"
    return None


def trace(
    mapping: dict, requirements: list[str], checks: list[dict], manifest: dict, documents: dict
) -> list[dict]:
    """Resolve explicit mappings. Keep broken and provisional bindings for review."""
    if isinstance(mapping, dict) and mapping.get("schema") != "vicugna-inspector.mapping/v1":
        raise ValueError("Unsupported mapping schema")
    _require(
        isinstance(mapping, dict)
        and set(mapping) == {"schema", "bindings"}
        and isinstance(mapping["bindings"], list),
        "Invalid mapping",
    )
    _strings(requirements)
    files = {entry["path"]: entry for entry in manifest["files"]}
    scopes = {}
    for check in checks:
        if check["rule"] == "test" and check.get("applicable", True) is True:
            scopes.setdefault(check["id"], set()).add(check.get("scope", "."))
    seen = set()
    entries = []
    fields = {"id", "status", "design", "source", "implementation", "tests", "scope"}
    for binding in mapping["bindings"]:
        _require(isinstance(binding, dict) and set(binding) <= fields, "Unknown mapping field")
        identity = _string(binding.get("id"))
        _require(identity not in seen, "Duplicate requirement binding")
        seen.add(identity)
        status = binding.get("status")
        _require(status in ("confirmed", "candidate"), "Invalid binding status")
        _validate_source(binding.get("source"), {"line", "heading"})
        source = dict(binding["source"])
        _require(len(source) <= 2, "Specify one line or heading")
        _strings(binding.get("tests"))
        _require(isinstance(binding.get("implementation"), list), "Invalid implementation list")
        implementation = []
        for ref in binding["implementation"]:
            location = {"path": ref} if isinstance(ref, str) else ref
            _validate_source(location, {"line"})
            implementation.append(dict(location))

        reasons = []
        for ref in [source, *implementation]:
            problem = _locate(ref, files, manifest, documents)
            if problem and problem not in reasons:
                reasons.append(problem)
        scope = _string(binding["scope"]) if "scope" in binding else None
        incomplete = not implementation or not binding["tests"]
        for test in binding["tests"]:
            matches = scopes.get(test, set())
            if not matches or (scope is not None and scope not in matches):
                incomplete = True
            elif scope is None and len(matches) > 1 and "AMBIGUOUS" not in reasons:
                reasons.append("AMBIGUOUS")
        if incomplete and "MISSING_REFERENCE" not in reasons:
            reasons.append("MISSING_REFERENCE")
        if status == "confirmed" and reasons:
            status = "unresolved"
        links = [identity]
        if "design" in binding:
            links.append(_string(binding["design"]))
        links.extend(ref["path"] for ref in implementation)
        entries.append(
            {
                **binding,
                "source": source,
                "implementation": implementation,
                "links": links,
                "status": status,
                "reasons": reasons,
            }
        )
    return entries
