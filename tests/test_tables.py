"""D13/A14 synthetic CSV and OOXML. No spreadsheet application or network needed."""

import io
import socket
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from vicugna_inspector import ooxml, sources, tables

_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
_CELLS = """
<row r="4">
  <c r="B4" t="s"><v>0</v></c>
  <c r="C4" t="inlineStr"><is><t>税別</t></is></c>
</row>
<row r="18">
  <c r="E18"><v>30000000</v></c>
  <c r="F18"><f>E18+2000000</f><v>32000000</v></c>
  <c r="G18"><f>'[1]工事'!F18</f><v>32000000</v></c>
  <c r="H18"><f>E18</f></c>
  <c r="I18" t="e"><v>#REF!</v></c>
</row>
"""


def _zip(parts):
    dest = io.BytesIO()
    with ZipFile(dest, "w", compression=ZIP_DEFLATED) as package:
        for key, content in parts.items():
            package.writestr(key, content)
    return dest.getvalue()


def _book(rows=_CELLS):
    return _zip(
        {
            "[Content_Types].xml": """
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
  <Override PartName="/xl/worksheets/sheet2.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
  <Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>
</Types>""",
            "_rels/.rels": f"""<Relationships xmlns="{_REL}">
<Relationship Id="r1" Type="{_OFFICE}/officeDocument" Target="xl/workbook.xml"/>
</Relationships>""",
            "xl/workbook.xml": f"""<workbook xmlns="{_MAIN}" xmlns:r="{_OFFICE}">
<sheets><sheet name="集計" sheetId="1" r:id="r1"/></sheets>
</workbook>""",
            "xl/_rels/workbook.xml.rels": f"""<Relationships xmlns="{_REL}">
<Relationship Id="r1" Type="{_OFFICE}/worksheet" Target="/xl/worksheets/sheet2.xml"/>
<Relationship Id="r2" Type="{_OFFICE}/sharedStrings" Target="sharedStrings.xml"/>
<Relationship Id="r3" Type="{_OFFICE}/externalLink" TargetMode="External"
 Target="https://example.invalid/unavailable.xlsx"/>
</Relationships>""",
            "xl/sharedStrings.xml": f"""<sst xmlns="{_MAIN}">
<si><r><t>K-</t></r><r><t>014</t></r><rPh sb="0" eb="1"><t>ケイ</t></rPh></si></sst>""",
            "xl/worksheets/sheet2.xml": f"""<worksheet xmlns="{_MAIN}">
<sheetData>{rows}</sheetData></worksheet>""",
        }
    )


def test_a14_csv_coordinates_and_logical_rows():
    raw = 'ID,部署\r\nK-014,"施設,管理部\n工務"\r\nK-015,\r\n'.encode("utf-8-sig")
    assert tables.read(raw, ".csv") == [
        {"row": 2, "column": "ID", "value": "K-014"},
        {"row": 2, "column": "部署", "value": "施設,管理部\n工務"},
        {"row": 3, "column": "ID", "value": "K-015"},
        {"row": 3, "column": "部署", "value": ""},
    ]


def test_a14_cached_and_external_values_never_supply_evidence(tmp_path, monkeypatch):
    def forbid_network(*args, **kwargs):
        pytest.fail("Unexpected network access")

    monkeypatch.setattr(socket, "socket", forbid_network)
    path = tmp_path / "estimate.xlsx"
    raw = _book()
    path.write_bytes(raw)
    manifest, docs = sources.discover(path)
    (file,) = manifest["files"]
    assert file["status"] == "partial"
    rows = docs[path.name]
    assert len(rows) == 7
    assert all(item["sheet"] == "集計" for item in rows)
    cells = {item["cell"]: item for item in rows}
    assert cells["B4"]["value"] == "K-014"
    assert cells["C4"]["value"] == "税別"
    assert cells["E18"]["value"] == "30000000"
    assert cells["F18"]["has_cache"] and cells["G18"]["has_cache"]
    assert not cells["H18"]["has_cache"]
    assert all(cells[c]["value"] == "" for c in ["F18", "G18", "H18", "I18"])
    assert [(i["cell"], i["reason"]) for i in file["issues"]] == [
        ("F18", "FORMULA"),
        ("G18", "EXTERNAL_REFERENCE"),
        ("H18", "FORMULA"),
        ("I18", "CELL_ERROR"),
    ]
    assert "32000000" not in str((manifest, docs))
    assert path.read_bytes() == raw


def test_array_formula_followers_do_not_count_as_fixed_values():
    raw = _book(
        '<row r="1"><c r="A1"><f t="array" ref="A1:B1">A2:B2</f><v>2</v></c>'
        '<c r="B1"><v>3</v></c></row>'
    )
    cells = tables.read(raw, ".xlsx")
    assert [item["reason"] for item in cells] == ["FORMULA", "FORMULA"]
    assert all(item["value"] == "" for item in cells)


@pytest.mark.parametrize(
    "raw", [b"", b"X,X\na,b", b",\na,b", b"x,y\na", b'x\n"open', b"x\n\xff", b"x\n\x00"]
)
def test_reject_malformed_csv(raw):
    with pytest.raises(ValueError):
        tables.read(raw, ".csv")


@pytest.mark.parametrize(
    "cells",
    [
        '<c r="A1"/><c r="A1"/>',
        '<c r="A1" t="s"><v>5</v></c>',
        '<c r="A1" t="s"><v>-1</v></c>',
        '<c r="A1"><f ref="A1:XFD1048576">A2</f></c>',
        '<c r="XFE1"/>',
        '<c r="A2"/>',
        '<c r="A1"><v>1</v><v>2</v></c>',
    ],
)
def test_invalid_or_excessive_worksheet(cells):
    with pytest.raises(ValueError):
        tables.read(_book(f'<row r="1">{cells}</row>'), ".xlsx")


def test_table_size_limit(monkeypatch):
    monkeypatch.setattr(tables, "_MAX_CELLS", 1)
    with pytest.raises(ValueError):
        tables.read(b"key\n1\n2", ".csv")
    with pytest.raises(ValueError):
        tables.read(_book(), ".xlsx")


@pytest.mark.parametrize(
    "unsafe", ["../x", "dir/../x", "%2e%2e/x", "/x", "C:/x", "dir\\x", "PART.XML"]
)
def test_reject_unsafe_or_duplicate_office_paths(unsafe):
    # ZipInfo normalizes Windows separators when writing. Preserve the exact
    # bytes in both the local header and central directory for this input.
    raw = _zip({"part.xml": "ok", unsafe.replace(chr(92), "|"): "text"})
    if chr(92) in unsafe:
        raw = raw.replace(b"dir|x", unsafe.encode())
        assert raw.count(unsafe.encode()) == 2
    with pytest.raises(ValueError), ooxml.open_package(raw):
        pytest.fail("Invalid package opened")


def test_office_limits_and_xml_safety(monkeypatch):
    with pytest.raises(ValueError):
        tables.read(b"malformed ZIP", ".xlsx")
    for xml in ["<!DOCTYPE root><root/>", "<root>", "<a>" * 129 + "</a>" * 129]:
        raw = _zip({"part.xml": xml})
        with pytest.raises(ValueError), ooxml.open_package(raw) as package:
            ooxml.xml(package, "part.xml")
    monkeypatch.setattr(ooxml, "_MAX_TOTAL", 10)
    with pytest.raises(ValueError), ooxml.open_package(_zip({"a": "12345678", "b": "123"})):
        pytest.fail("Oversized archive opened")


def test_a14_selection_and_formula_hold(tmp_path):
    from vicugna_inspector import business

    (tmp_path / "estimate.xlsx").write_bytes(_book())
    (tmp_path / "ref.csv").write_bytes(b"project,cost\nK-014,32000000\n")
    manifest, docs = sources.discover(tmp_path)
    check = {
        "id": "C01",
        "rule": "business.equal",
        "left": {"path": "ref.csv", "row": 2, "column": "project"},
        "right": {"path": "estimate.xlsx", "sheet": "集計", "cell": "B4"},
    }
    business.validate(check)
    result = business.evaluate(check, manifest, docs, True)
    assert result["state"] == "satisfied"
    left, right = result["sources"]
    assert left["row"] == 2 and left["column"] == "project"
    assert right["sheet"] == "集計" and right["cell"] == "B4"
    check["left"]["column"] = "cost"
    for cell, reason in [("F18", "FORMULA"), ("G18", "EXTERNAL_REFERENCE")]:
        check["right"]["cell"] = cell
        result = business.evaluate(check, manifest, docs, True)
        assert result["state"] == "indeterminate"
        assert result["reasons"] == [reason]
        assert result["accepted"] == []


@pytest.mark.parametrize("expected", ["xl/workbook.xml", "word/document.xml"])
def test_redirected_root_never_uses_orphaned_part(expected):
    raw = _zip(
        {
            "_rels/.rels": f"""<Relationships xmlns="{_REL}">
<Relationship Id="r1" Type="{_OFFICE}/officeDocument" Target="live.xml"/>
</Relationships>""",
            expected: "<orphan/>",
            "live.xml": "<actual/>",
        }
    )
    with pytest.raises(ValueError), ooxml.open_package(raw, document=expected):
        pytest.fail("Orphaned document read")
