"""Bounded document readers. Findings here are candidates, never decisions."""

import json
import math
import re
from decimal import Decimal, InvalidOperation

import yaml

_MAX_YAML_NODES = 100_000
_MAX_JSON_NODES = 1_000_000
_MAX_DEPTH = 64
_NUMBER = re.compile(r"-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][-+]?\d+)?", re.ASCII)


class AnalysisLimitError(ValueError):
    """The whole document must remain unevaluated after a reader limit."""


def _parse_float(token):
    # Reject inputs that would silently collapse distinct expected/actual values.
    value = float(token)
    try:
        if not math.isfinite(value) or Decimal(str(value)) != Decimal(token):
            raise ValueError("Number cannot round-trip without precision loss")
    except InvalidOperation as error:
        raise ValueError("Invalid decimal number") from error
    return value


def _mapping(pairs):
    result = {}
    for key, value in pairs:
        if not isinstance(key, str) or key in result:
            raise ValueError("Keys must be unique strings")
        result[key] = value
    return result


class _Loader(yaml.BaseLoader):
    """Read syntax only. Never resolve tags, aliases, constructors or YAML 1.1 types."""

    depth = 0
    nodes = 0

    def compose_node(self, parent, index):
        event = self.peek_event()
        self.nodes += 1
        self.depth += 1
        if self.depth > _MAX_DEPTH or self.nodes > _MAX_YAML_NODES:
            raise AnalysisLimitError("YAML limit exceeded")
        if event.anchor is not None or event.tag is not None:
            raise ValueError("YAML anchors, aliases and tags are unsupported")
        node = super().compose_node(parent, index)
        self.depth -= 1
        return node


def _yaml_value(node):
    if isinstance(node, yaml.SequenceNode):
        return [_yaml_value(item) for item in node.value]
    if isinstance(node, yaml.MappingNode):
        return _mapping((_yaml_value(k), _yaml_value(v)) for k, v in node.value)

    value = node.value
    if not node.style:
        if value in ("", "~", "null", "NULL", "Null"):
            return None
        if value in ("true", "True", "TRUE", "false", "False", "FALSE"):
            return value.lower() == "true"
        if value == "<<":
            raise ValueError("YAML merge keys are unsupported")
        if _NUMBER.fullmatch(value):
            return json.loads(value, parse_float=_parse_float)
    return value


def _validate(value, depth=1):
    if depth > _MAX_DEPTH:
        raise AnalysisLimitError("Document nesting limit exceeded")
    if isinstance(value, list):
        return 1 + sum(_validate(v, depth + 1) for v in value)
    if isinstance(value, dict):
        return 1 + sum(_validate(v, depth + 1) for pair in value.items() for v in pair)
    if isinstance(value, str):
        value.encode("utf-8")  # Reject unpaired surrogate escapes.
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("Non-finite number")
    return 1


def load_data(text: str, suffix: str):
    """Read JSON or a JSON-compatible subset of YAML without silent key loss."""
    try:
        if suffix.lower().lstrip(".") == "json":
            result = json.loads(text, object_pairs_hook=_mapping, parse_float=_parse_float)
        elif suffix.lower().lstrip(".") in ("yaml", "yml"):
            node = yaml.compose(text, Loader=_Loader)
            if node is None:
                raise ValueError("Empty YAML document")
            result = _yaml_value(node)
        else:
            raise ValueError("Unsupported data format")
        if _validate(result) > _MAX_JSON_NODES:
            raise AnalysisLimitError("Document size limit exceeded")
        return result
    except (yaml.YAMLError, RecursionError, OverflowError) as error:
        raise ValueError("Invalid or oversized document") from error


_HEADING = re.compile(r"^ {0,3}#{1,6}[ \t]+(.+)")
_PLACEHOLDER = re.compile(
    r"\b(?:TBD|TODO|FIXME|TBC)\b|未定|未記入|未入力|仮記入", re.IGNORECASE | re.ASCII
)
# Prefer an explicit Markdown destination to an inferred bare filename.
_REFERENCE = re.compile(
    r'\[[^\[\]\n]*\]\(\s*(?:<([^>]+)>|([^\s)]+))(?:\s+"[^"]*")?\s*\)'
    r"|(?<![\w./-])([\w./-]+\.(?:md|txt|pdf|docx?|xlsx?|csv|ya?ml|json))(?![\w/-])",
    re.IGNORECASE,
)


def _strip_comments(line, in_comment):
    parts = []
    while line:
        if in_comment:
            _, close, line = line.partition("-->")
            in_comment = not close
        else:
            prefix, start, line = line.partition("<!--")
            parts.append(prefix)
            in_comment = bool(start)
    return "".join(parts), in_comment


def visible_lines(text: str, markdown: bool):
    """Yield 1-based lines, excluding Markdown block samples and HTML comments."""
    fence = None
    in_comment = False
    for number, line in enumerate(text.splitlines(), 1):
        if len(line) > 8192:
            raise AnalysisLimitError("Text line limit exceeded")
        if markdown:
            if not in_comment and (match := re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line)):
                if fence is None:
                    fence = match[1]
                elif match[1].startswith(fence) and not match[2].strip():
                    fence = None
                continue
            if fence or (not in_comment and line.expandtabs(4).startswith("    ")):
                continue
            line, in_comment = _strip_comments(line, in_comment)
        yield number, line


def text_facts(text: str, path: str, markdown: bool):
    """Extract ATX headings and single-line link / placeholder candidates."""
    headings = []
    findings = []
    for number, line in visible_lines(text, markdown):
        if markdown and (match := _HEADING.match(line)):
            title = re.sub(r"\s+#+$", "", match[1]).strip()
            headings.append({"line": number, "title": title})
        for match in _REFERENCE.finditer(line):
            ref = match[1] or match[2] or match[3]
            findings.append({"path": path, "line": number, "kind": "reference", "reference": ref})
        if _PLACEHOLDER.search(line):
            findings.append({"path": path, "line": number, "kind": "placeholder"})
        if len(headings) + len(findings) > 10_000:
            raise AnalysisLimitError("Text analysis limit exceeded")
    return headings, findings
