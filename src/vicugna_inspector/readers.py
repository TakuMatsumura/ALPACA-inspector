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


class ActiveContentError(ValueError):
    """An active block prevents us from treating extracted lines as evidence."""


class ExpansionLimitError(ValueError):
    """The declared size of an archive or decompressed document exceeds its budget."""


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


def _json_mapping(pairs):
    # JSON object keys are always strings. Count before accepting the constructed dict.
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Keys must be unique strings")
    return result


def _validate(value, depth=1, check_text=True):
    """Count keys and values once. Only descend recursively into containers."""
    kind = type(value)
    if kind is not dict and kind is not list:
        if check_text and kind is str:
            value.encode("utf-8")
        if kind is float and not math.isfinite(value):
            raise ValueError("Non-finite number")
        return 1
    if value and depth >= _MAX_DEPTH:
        raise AnalysisLimitError("Document nesting limit exceeded")
    count = 1 + len(value)
    if kind is dict:
        count += len(value)
        if check_text:
            for key in value:
                key.encode("utf-8")
        value = value.values()
    for child in value:
        child_type = type(child)
        if child_type is list or child_type is dict:
            count += _validate(child, depth + 1, check_text) - 1
        elif check_text and child_type is str:
            child.encode("utf-8")
        elif child_type is float and not math.isfinite(child):
            raise ValueError("Non-finite number")
    return count


def load_data(text: str, suffix: str, *, max_nodes: int | None = None):
    """Read JSON or a JSON-compatible subset of YAML without silent key loss."""
    try:
        check_text = True
        if suffix.lower().lstrip(".") == "json":
            result = json.loads(text, object_pairs_hook=_json_mapping, parse_float=_parse_float)
            # A raw surrogate requires non-ASCII input or a JSON Unicode escape.
            check_text = not text.isascii() or "\\u" in text
        elif suffix.lower().lstrip(".") in ("yaml", "yml"):
            node = yaml.compose(text, Loader=_Loader)
            if node is None:
                raise ValueError("Empty YAML document")
            result = _yaml_value(node)
        else:
            raise ValueError("Unsupported data format")
        if _validate(result, check_text=check_text) > (
            _MAX_JSON_NODES if max_nodes is None else max_nodes
        ):
            raise AnalysisLimitError("Document size limit exceeded")
        return result
    except (RecursionError, OverflowError) as error:
        raise AnalysisLimitError("Document exceeds parser limits") from error
    except yaml.YAMLError as error:
        raise ValueError("Invalid YAML") from error


_ACTIVE = re.compile(r"<(?:script|style|iframe|object|embed)(?=[\s/>]|$)", re.IGNORECASE)
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_HEADING = re.compile(r"^ {0,3}#{1,6}[ \t]+(.+)")
_PLACEHOLDER = re.compile(
    r"\b(?:TBD|TODO|FIXME|TBC)\b|未定|未記入|未入力|仮記入", re.IGNORECASE | re.ASCII
)
# Prefer an explicit Markdown destination to an inferred bare filename.
_EXTENSION = r"\.(?:md|txt|pdf|docx?|xlsx?|csv|ya?ml|json)"
_BARE_HINT = re.compile(_EXTENSION, re.IGNORECASE)
_REFERENCE = re.compile(
    r'\[[^\[\]\n]*\]\(\s*(?:<([^>]+)>|([^\s)]+))(?:\s+"[^"]*")?\s*\)'
    rf"|(?<![\w./-])([\w./-]+{_EXTENSION})(?![\w/-])",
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
        if markdown and (
            in_comment or fence or line.startswith((" ", "\t", "`", "~")) or "<" in line
        ):
            if not in_comment and (match := _FENCE.match(line)):
                if fence is None:
                    fence = match[1]
                elif match[1].startswith(fence) and not match[2].strip():
                    fence = None
                continue
            if fence or (not in_comment and line.expandtabs(4).startswith("    ")):
                continue
            if in_comment or "<!--" in line:
                line, in_comment = _strip_comments(line, in_comment)
            if "<" in line and _ACTIVE.search(line):
                raise ActiveContentError("Unsupported active HTML block")
        yield number, line


def _fact_lines(text, markdown, candidates):
    if candidates or (markdown and ("<" in text or "```" in text or "~~~" in text)):
        return visible_lines(text, markdown)
    # With no links, placeholders, HTML or code fences, only headings remain.
    lines = text.splitlines()
    if max(map(len, lines), default=0) > 8192:
        raise AnalysisLimitError("Text line limit exceeded")
    if not markdown:
        return ()
    return ((number, line) for number, line in enumerate(lines, 1) if "#" in line)


def text_facts(text: str, path: str, markdown: bool):
    """Extract ATX headings and single-line link / placeholder candidates."""
    headings = []
    findings = []
    # Most prose contains no references or placeholders. Cheap, necessary
    # substrings let such files skip both regular expressions without sampling.
    joinable = markdown and "<!--" in text
    lower = text.lower()
    placeholders = joinable or any(
        word in lower for word in ("tbd", "todo", "fixme", "tbc", "未", "仮記入")
    )
    references = joinable or "](" in text or _BARE_HINT.search(text)
    for number, line in _fact_lines(text, markdown, references or placeholders):
        if markdown and line.startswith(("#", " ")) and (match := _HEADING.match(line)):
            title = match[1].strip()
            body = title.rstrip("#")
            if body and body[-1].isspace():
                title = body.rstrip()
            headings.append({"line": number, "title": title})
        if references and ("." in line or "](" in line):
            for match in _REFERENCE.finditer(line):
                ref = match[1] or match[2] or match[3]
                findings.append(
                    {"path": path, "line": number, "kind": "reference", "reference": ref}
                )
        if placeholders and _PLACEHOLDER.search(line):
            findings.append({"path": path, "line": number, "kind": "placeholder"})
        if len(headings) + len(findings) > 10_000:
            raise AnalysisLimitError("Text analysis limit exceeded")
    return headings, findings
