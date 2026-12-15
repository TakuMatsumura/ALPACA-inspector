"""Extract fixed, located table values. Never calculate or follow a formula."""

import csv
import io
import re

from .ooxml import open_package, xml
from .readers import AnalysisLimitError

_MAX_CELLS = 100_000
_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?")
_X = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}Relationship"


def _csv(raw):
    with io.StringIO(raw.decode("utf-8-sig"), newline="") as stream:
        reader = csv.reader(stream, strict=True)
        columns = next(reader, [])
        if len(columns) > 16_384:
            raise AnalysisLimitError("CSV column limit exceeded")
        if (
            not columns
            or any(not name.strip() for name in columns)
            or len(set(columns)) != len(columns)
        ):
            raise ValueError("CSV needs unique non-empty headers")
        result = []
        for number, row in enumerate(reader, 2):
            if len(result) + len(row) > _MAX_CELLS:
                raise AnalysisLimitError("CSV cell limit exceeded")
            if len(row) != len(columns):
                raise ValueError("Invalid CSV row")
            for column, value in zip(columns, row, strict=True):
                result.append({"row": number, "column": column, "value": value})
        return result


def _relationships(package):
    rels = xml(package, "xl/_rels/workbook.xml.rels")
    paths = {}
    strings = []
    parts = set(package.namelist())
    for rel in rels.findall(_REL):
        kind = rel.get("Type")
        if kind not in (_R + "/worksheet", _R + "/sharedStrings"):
            continue
        rid, target = rel.get("Id"), rel.get("Target")
        if not rid or rid in paths or not target or rel.get("TargetMode", "Internal") != "Internal":
            raise ValueError("Missing, duplicate or external worksheet relationship")
        path = target[1:] if target.startswith("/") else "xl/" + target
        if not path.startswith("xl/") or path not in parts:
            raise ValueError("Invalid sheet or shared strings target")
        paths[rid] = path
        if kind == _R + "/sharedStrings":
            strings.append(path)
    if len(strings) > 1:
        raise ValueError("Multiple shared strings tables")
    return paths, strings


def _text(node):
    # Include each rich-text run but not phonetic guides or formatting.
    return "".join(t.text or "" for t in node.findall(f"{_X}t") + node.findall(f"{_X}r/{_X}t"))


def _coordinates(address):
    match = re.fullmatch(r"([A-Z]{1,3})([1-9][0-9]{0,6})", address)
    if not match:
        raise ValueError("Expected an A1 cell address")
    col = 0
    for letter in match[1]:
        col = col * 26 + ord(letter) - ord("A") + 1
    row = int(match[2])
    if col > 16_384 or row > 1_048_576:
        raise ValueError("Cell outside worksheet")
    return row, col


def _formula_cells(data, remaining):
    # An array's followers can contain only cached values, without their own f tag.
    results = {}
    for cell in data.iter(_X + "c"):
        formula = cell.find(_X + "f")
        if formula is None:
            continue
        expression = formula.text or ""
        external = ("[" in expression and "!" in expression) or "://" in expression
        reason = "EXTERNAL_REFERENCE" if external else "FORMULA"
        address = cell.get("r", "")
        first, _, last = formula.get("ref", address).partition(":")
        top, left = _coordinates(first)
        bottom, right = _coordinates(last or first)
        if bottom < top or right < left:
            raise ValueError("Invalid formula range")
        remaining -= (bottom - top + 1) * (right - left + 1)
        if remaining < 0:
            raise AnalysisLimitError("Formula range limit exceeded")
        for row in range(top, bottom + 1):
            for col in range(left, right + 1):
                if results.get((row, col)) != "EXTERNAL_REFERENCE":
                    results[row, col] = reason
    return results, remaining


def _value(cell, strings, formula):
    kind = cell.get("t", "n")
    stored = cell.findtext(_X + "v", "")
    if formula or cell.find(_X + "f") is not None or kind == "str":
        return {"value": "", "reason": formula or "FORMULA", "has_cache": bool(stored)}
    if any(child.tag not in {_X + "v", _X + "is"} for child in cell):
        return {"value": "", "reason": "UNSUPPORTED_CELL"}
    if kind == "e":
        return {"value": "", "reason": "CELL_ERROR"}
    if kind == "s":
        if not stored.isascii() or not stored.isdigit() or int(stored) >= len(strings):
            raise ValueError("Invalid shared string index")
        return {"value": strings[int(stored)]}
    if kind == "inlineStr":
        inline = cell.find(_X + "is")
        return {"value": "" if inline is None else _text(inline)}
    if kind == "b" and stored in ("0", "1"):
        return {"value": "true" if stored == "1" else "false"}
    if kind == "d" or (kind == "n" and (not stored or _NUMBER.fullmatch(stored))):
        return {"value": stored}
    return {"value": "", "reason": "UNSUPPORTED_CELL"}


def _worksheet(data, name, strings, result, budget):
    seen = set()
    formula_cells, remaining = _formula_cells(data, budget)
    for row in data.findall(_X + "row"):
        for cell in row.findall(_X + "c"):
            address = cell.get("r", "")
            pos = _coordinates(address)
            if len(result) >= _MAX_CELLS:
                raise AnalysisLimitError("Workbook cell limit exceeded")
            if (
                address in seen
                or row.get("r", str(pos[0])) != str(pos[0])
                or len(cell.findall(_X + "f")) > 1
                or len(cell.findall(_X + "v")) > 1
                or len(cell.findall(_X + "is")) > 1
            ):
                raise ValueError("Invalid, duplicate or excessive worksheet cell")
            seen.add(address)
            result.append(
                {"sheet": name, "cell": address, **_value(cell, strings, formula_cells.get(pos))}
            )
    return remaining


def _xlsx(package):
    paths, shared = _relationships(package)
    strings = []
    if shared:
        strings = [_text(item) for item in xml(package, shared[0]).findall(_X + "si")]
    book = xml(package, "xl/workbook.xml")
    sheets = book.findall(f"{_X}sheets/{_X}sheet")
    if book.tag != _X + "workbook" or not sheets:
        raise ValueError("Missing workbook sheets")
    result, names, used = [], set(), set()
    budget = _MAX_CELLS
    for sheet in sheets:
        name = sheet.get("name", "")
        path = paths.get(sheet.get(f"{{{_R}}}id"))
        if not name or name.casefold() in names or not path or path in used:
            raise ValueError("Invalid or duplicate worksheet")
        names.add(name.casefold())
        used.add(path)
        root = xml(package, path)
        data = root.findall(_X + "sheetData")
        if root.tag != _X + "worksheet" or len(data) != 1:
            raise ValueError("Invalid worksheet data")
        budget = _worksheet(data[0], name, strings, result, budget)
    return result


def read(raw: bytes, suffix: str) -> list[dict]:
    """CSV row 1 holds column names. XLSX coordinates are explicit A1 references."""
    if len(raw) > 8 * 1024 * 1024:
        raise AnalysisLimitError("Table too large")
    if suffix.lower() == ".csv":
        if b"\x00" in raw:
            raise ValueError("Expected text CSV")
        try:
            return _csv(raw)
        except csv.Error as error:
            raise ValueError("Invalid CSV") from error
    if suffix.lower() == ".xlsx":
        with open_package(raw, document="xl/workbook.xml") as package:
            return _xlsx(package)
    raise ValueError("Unsupported table format")
