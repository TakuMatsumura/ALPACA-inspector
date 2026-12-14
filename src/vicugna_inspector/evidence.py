"""Read a local run manifest and its pytest JUnit XML without executing the target."""

import hashlib
import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path
from xml.etree.ElementTree import Element, ParseError

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from .readers import load_data

_SCHEMA = "vicugna-inspector.run/v1"
_STRINGS = {"schema", "run_id", "source", "timestamp", "target", "plan_hash", "xml", "sha256"}
_DEFAULTS = {"environment": "default", "scope": ".", "parameters": {}}
_OUTCOMES = {"failure": "failures", "error": "errors", "skipped": "skipped"}
_COUNTS = {"tests", "failures", "errors", "skipped"}


def _read(path: Path, limit: int) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ValueError("Expected a regular evidence file")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Evidence file exceeds size limit")
    return data


def _manifest(path: Path) -> dict:
    if path.suffix.lower() not in {".json", ".yaml", ".yml"}:
        raise ValueError("Expected a JSON or YAML run manifest")
    raw = load_data(_read(path, 64 * 1024).decode("utf-8-sig"), path.suffix.lower())
    if not isinstance(raw, dict) or raw.get("schema") != _SCHEMA:
        raise ValueError("Unsupported run schema")
    run = {**_DEFAULTS, **raw}
    if set(run) != _STRINGS | {"attempt"} | set(_DEFAULTS):
        raise ValueError("Missing or unsupported run field")
    for key in _STRINGS | {"environment", "scope"}:
        if not isinstance(run[key], str) or not run[key].strip():
            raise ValueError(f"Invalid run field {key}")
    if type(run["attempt"]) is not int or run["attempt"] < 1:
        raise ValueError("Invalid attempt")
    if type(run["parameters"]) is not dict:
        raise ValueError("Expected a parameters object")
    if datetime.fromisoformat(run["timestamp"]).tzinfo is None:
        raise ValueError("Expected a timestamp with time zone")
    for key in ("target", "plan_hash", "sha256"):
        if not re.fullmatch("[0-9a-f]{64}", run[key]):
            raise ValueError(f"Invalid SHA-256 for {key}")
    if not re.fullmatch(r"[^/\\:\x00-\x1f]+\.[xX][mM][lL]", run["xml"]):
        raise ValueError("JUnit XML must be a sibling file")
    del run["schema"]
    return run


def _validate_totals(node: Element, counts: Counter) -> None:
    for key in _COUNTS.intersection(node.attrib):
        if not re.fullmatch("[0-9]+", node.get(key)) or int(node.get(key)) != counts[key]:
            raise ValueError(f"JUnit {key} count does not match test cases")


def _container(node: Element, children: set[str], attrs: set[str]) -> None:
    # Reject non-pytest dialects, especially attributes such as status="notrun".
    if (
        set(node.attrib) - attrs
        or (node.text or "").strip()
        or any(child.tag not in children or (child.tail or "").strip() for child in node)
    ):
        raise ValueError(f"Unsupported pytest JUnit {node.tag} structure")


def _properties(node: Element) -> None:
    _container(node, {"property"}, set())
    for prop in node:
        _container(prop, set(), {"name", "value"})


def _testcase(node: Element) -> tuple[str, str]:
    _container(
        node,
        set(_OUTCOMES) | {"properties", "system-out", "system-err"},
        {"classname", "name", "time", "file", "line", "url"},
    )
    classname, name = node.get("classname", ""), node.get("name", "")
    if not classname.strip() or not name.strip() or "::" in classname:
        raise ValueError("Missing or ambiguous pytest test identity")
    outcomes = []
    for child in node:
        if child.tag == "properties":
            _properties(child)
        elif len(child):
            raise ValueError("Unsupported nested JUnit result")
        elif child.tag in _OUTCOMES:
            outcomes.append(child.tag)
    if len(outcomes) > 1:
        raise ValueError("Ambiguous pytest outcome")
    return f"{classname}::{name}", outcomes[0] if outcomes else "success"


def _cases(xml: bytes) -> list[tuple[str, str]]:
    try:
        root = ElementTree.fromstring(xml, forbid_dtd=True)
    except (ParseError, DefusedXmlException, LookupError) as exc:
        raise ValueError("Invalid or unsafe JUnit XML") from exc
    if root.tag == "testsuites" and len(root):
        _container(root, {"testsuite"}, {"name", "time"} | _COUNTS)
        suites = list(root)
    elif root.tag == "testsuite":
        suites = [root]
    else:
        raise ValueError("Expected a pytest JUnit suite")
    totals = Counter()
    cases = []
    for suite in suites:
        _container(
            suite,
            {"testcase", "properties"},
            {"name", "time", "timestamp", "hostname"} | _COUNTS,
        )
        counts = Counter()
        for child in suite:
            if child.tag == "properties":
                _properties(child)
                continue
            test, result = _testcase(child)
            cases.append((test, result))
            counts["tests"] += 1
            if result != "success":
                counts[_OUTCOMES[result]] += 1
        _validate_totals(suite, counts)
        totals.update(counts)
    _validate_totals(root, totals)
    return cases


def load(paths: list[Path], *, root: Path | None = None) -> list[dict]:
    """Preserve each submission, including duplicates, for the decision history."""
    records = []
    contexts = {}
    budget = 64 * 1024 * 1024
    for path in paths:
        try:
            run = _manifest(path)
            sibling = path.with_name(run["xml"])
            if root is not None and sibling.resolve().is_relative_to(root.resolve()):
                raise ValueError("Keep JUnit XML outside the inspection target")
            xml = _read(sibling, 8 * 1024 * 1024)
        except OSError as exc:
            raise ValueError("Unable to read run manifest or XML") from exc
        if hashlib.sha256(xml).hexdigest() != run["sha256"]:
            raise ValueError("JUnit XML SHA-256 mismatch")
        artifact = (run["source"], run["run_id"], run["attempt"], run["sha256"])
        # A copy may be renamed, but cannot attest to another environment or version.
        context = json.dumps({k: v for k, v in run.items() if k != "xml"}, sort_keys=True)
        if contexts.setdefault(artifact, context) != context:
            raise ValueError("Inconsistent metadata for the same run artifact")
        cases = _cases(xml)
        # Bound repeated expansion of run metadata across many small test cases.
        budget -= len(xml) + len(cases) * len(json.dumps(run))
        if budget < 0:
            raise ValueError("Expanded evidence exceeds the input budget")
        for index, (test, result) in enumerate(cases, start=1):
            records.append(
                {
                    **run,
                    "record": f"{run['run_id']}/{index:06d}",
                    "test": test,
                    "result": result,
                }
            )
    return records
