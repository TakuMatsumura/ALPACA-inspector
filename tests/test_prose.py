"""D14 / A15. Build all office and PDF records locally from synthetic data."""

from io import BytesIO
from zipfile import ZipFile

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject, NumberObject

from vicugna_inspector.prose import read

_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _docx(body):
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        archive.writestr(
            "word/document.xml", f'<w:document xmlns:w="{_W}"><w:body>{body}</w:body></w:document>'
        )
    return data.getvalue()


def _row(label, value):
    return f"""<w:tr><w:tc><w:p><w:r><w:t>{label}</w:t></w:r></w:p></w:tc>
                <w:tc><w:p>{value}</w:p></w:tc></w:tr>"""


def test_a15_readable_docx_and_pending_revisions():
    table = _row("Site", "<w:r><w:t>K-014</w:t></w:r>") + _row(
        "Tax", "<w:ins><w:r><w:t>Included</w:t></w:r></w:ins>"
    )
    data = _docx(f"""
        <w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>工事</w:t></w:r></w:p>
        <w:p><w:r><w:t>担当者：</w:t></w:r><w:r><w:t> 営業部</w:t></w:r></w:p>
        <w:tbl>{table}</w:tbl>
        <w:p><w:r><w:t>Price: </w:t></w:r><w:del><w:r><w:delText>30</w:delText></w:r></w:del>
             <w:ins><w:r><w:t>32</w:t></w:r></w:ins></w:p>
    """)
    records = read(data, ".docx")
    assert records[:2] == [
        {"paragraph": 1, "value": "工事", "heading": "工事"},
        {"paragraph": 2, "label": "担当者", "value": "営業部"},
    ]
    assert records[3] == {"table": 1, "row": 1, "column": 2, "label": "Site", "value": "K-014"}
    assert records[5] == {
        "table": 1,
        "row": 2,
        "column": 2,
        "label": "Tax",
        "value": "",
        "reason": "TRACKED_CHANGE",
    }
    assert records[6] == {"paragraph": 3, "label": "Price", "value": "", "reason": "TRACKED_CHANGE"}


def test_word_field_and_merged_cells_not_trusted():
    data = _docx("""
        <w:p><w:fldSimple w:instr="DATE"><w:r><w:t>2027</w:t></w:r></w:fldSimple></w:p>
        <w:tbl><w:tr><w:tc><w:tcPr><w:gridSpan w:val="2"/></w:tcPr>
        <w:p><w:r><w:t>12</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
    """)
    results = read(data, ".docx")
    assert len(results) == 2
    assert all(record["reason"] == "COMPLEX_LAYOUT" and not record["value"] for record in results)


def _pdf(*pages, encrypted=False):
    writer = PdfWriter()
    for commands in pages:
        page = writer.add_blank_page(width=600, height=800)
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        image = DecodedStreamObject()
        image.set_data(b"\xff")
        image.update(
            {
                NameObject("/Type"): NameObject("/XObject"),
                NameObject("/Subtype"): NameObject("/Image"),
                NameObject("/ColorSpace"): NameObject("/DeviceGray"),
                NameObject("/BitsPerComponent"): NumberObject(8),
                NameObject("/Width"): NumberObject(1),
                NameObject("/Height"): NumberObject(1),
            }
        )
        page[NameObject("/Resources")] = DictionaryObject(
            {
                NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
                NameObject("/XObject"): DictionaryObject(
                    {NameObject("/Img"): writer._add_object(image)}
                ),
            }
        )
        stream = DecodedStreamObject()
        stream.set_data(commands)
        page[NameObject("/Contents")] = writer._add_object(stream)
    if encrypted:
        writer.encrypt("sample")
    data = BytesIO()
    writer.write(data)
    return data.getvalue()


def test_a15_pdf_mixed_pages():
    data = _pdf(
        b"BT /F1 12 Tf 72 700 Td (ID: K-014) Tj 0 -20 Td (Status: open) Tj ET",
        b"q 600 0 0 800 0 0 cm /Img Do Q",
        b"",
    )
    assert read(data, ".pdf") == [
        {"page": 1, "line": 1, "x": 72, "y": 700, "label": "ID", "value": "K-014"},
        {"page": 1, "line": 2, "x": 72, "y": 680, "label": "Status", "value": "open"},
        {"page": 2, "value": "", "reason": "IMAGE_PAGE"},
        {"page": 3, "value": "", "reason": "NO_TEXT"},
    ]


@pytest.mark.parametrize("offset", [b"240 -20", b"0 100", b"0 0"])
def test_uncertain_reading_order(offset):
    data = _pdf(b"BT /F1 12 Tf 72 600 Td (ID: K-014) Tj " + offset + b" Td (ID: K-015) Tj ET")
    assert read(data, ".pdf") == [{"page": 1, "value": "", "reason": "AMBIGUOUS_ORDER"}]


def test_pdf_guards():
    with pytest.raises(ValueError):
        read(_pdf(b"", encrypted=True), ".pdf")
    with pytest.raises(ValueError):
        read(_pdf(b" " * (1024 * 1024 + 1)), ".pdf")


@pytest.mark.parametrize("suffix", [".docx", ".pdf", ".pptx"])
def test_invalid_data(suffix):
    with pytest.raises(ValueError):
        read(b"invalid", suffix)


@pytest.mark.parametrize(
    "commands",
    [
        b"BT /F1 12 Tf 72 850 Td (ID: A) Tj ET",
        b"BT /F1 12 Tf 72 -50 Td (ID: A) Tj ET",
        b"BT /F1 12 Tf 72 700 Td (ID: A) Tj ET 0 0 0 rg 0 0 600 800 re f",
        b"BT /F1 12 Tf 72 700 Td 3 Tr (ID: A) Tj ET",
        b"BT /F1 12 Tf 72 700 Td [(ID: ) -3000 (A)] TJ ET",
    ],
)
def test_pdf_hidden_or_disconnected_text_held(commands):
    result = read(_pdf(commands), ".pdf")
    assert result[0]["reason"] in {"AMBIGUOUS_ORDER", "COMPLEX_LAYOUT"}
    assert result[0]["value"] == ""


def test_a15_select_only_reliable_locations(tmp_path):
    from vicugna_inspector import business, sources

    (tmp_path / "proof.pdf").write_bytes(
        _pdf(b"BT /F1 12 Tf 72 700 Td (ID: K-014) Tj ET", b"q 600 0 0 800 0 0 cm /Img Do Q")
    )
    (tmp_path / "draft.docx").write_bytes(
        _docx("<w:p><w:ins><w:r><w:t>Total: 3200</w:t></w:r></w:ins></w:p>")
    )
    manifest, docs = sources.discover(tmp_path)
    assert manifest["counts"]["partial"] == 2
    assert "K-014" not in str(manifest)

    def item(**source):
        check = {"id": "C", "rule": "business.filled", "source": source}
        business.validate(check)
        return business.evaluate(check, manifest, docs, True)

    assert item(path="proof.pdf", page=1, line=1)["state"] == "satisfied"
    image = item(path="proof.pdf", page=2, line=1)
    assert image["state"] == "indeterminate" and image["reasons"] == ["IMAGE_PAGE"]
    edit = item(path="draft.docx", paragraph=1)
    assert edit["state"] == "indeterminate" and edit["reasons"] == ["TRACKED_CHANGE"]


def test_word_cached_field_across_paragraphs():
    data = _docx("""
        <w:p><w:r><w:fldChar w:fldCharType="begin"/></w:r>
             <w:r><w:fldChar w:fldCharType="separate"/></w:r></w:p>
        <w:p><w:r><w:t>Owner: Old</w:t></w:r></w:p>
        <w:p><w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>
        <w:p><w:r><w:t>Project: K-014</w:t></w:r></w:p>
    """)
    result = read(data, ".docx")
    assert result[1]["reason"] == "COMPLEX_LAYOUT" and not result[1]["value"]
    assert result[3] == {"paragraph": 4, "label": "Project", "value": "K-014"}
