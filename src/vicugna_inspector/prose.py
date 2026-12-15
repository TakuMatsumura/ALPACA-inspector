"""Bounded DOCX and PDF extraction for explicit local selectors (D14)."""

import logging
import math
import re
from contextlib import contextmanager
from io import BytesIO

from pypdf import PdfReader, apply_configuration, mult
from pypdf.errors import PyPdfError

from .ooxml import open_package, xml
from .readers import ActiveContentError, AnalysisLimitError, ExpansionLimitError

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_EDITS = {
    "ins",
    "del",
    "delText",
    "moveFrom",
    "moveTo",
    "moveFromRangeStart",
    "moveToRangeStart",
    "moveFromRangeEnd",
    "moveToRangeEnd",
    "cellIns",
    "cellDel",
    "cellMerge",
    "numberingChange",
}
_COMPLEX = {
    "altChunk",
    "tbl",
    "drawing",
    "object",
    "pict",
    "txbxContent",
    "fldChar",
    "instrText",
    "fldSimple",
    "sdt",
    "vanish",
    "webHidden",
    "gridSpan",
    "vMerge",
    "hMerge",
    "gridBefore",
    "gridAfter",
}
_MIB = 1024 * 1024
_MAX_ROWS = 20_000


def _labeled(text: str) -> dict:
    parts = re.split("[:：]", text, maxsplit=1)
    if len(parts) == 2 and parts[0].strip():
        return {"label": parts[0].strip(), "value": parts[1].strip()}
    return {"value": text.strip()}


def _uncertainty(element):
    complex_layout = False
    for node in element.iter():
        tag = node.tag.removeprefix(_W)
        if tag in _EDITS or tag.endswith("Change"):
            return "TRACKED_CHANGE"
        if tag in _COMPLEX or not node.tag.startswith(_W):
            complex_layout = True
    return "COMPLEX_LAYOUT" if complex_layout else None


def _text(element):
    return "".join(
        node.text or "" if node.tag == _W + "t" else " "
        for node in element.iter()
        if node.tag in {_W + "t", _W + "tab", _W + "br", _W + "cr"}
    ).strip()


def _paragraph(element, number):
    text = _text(element)
    style = element.find(f"{_W}pPr/{_W}pStyle")
    style_id = style.get(_W + "val", "") if style is not None else ""
    if re.fullmatch(r"(?:heading|見出し) ?[1-9]", style_id, re.IGNORECASE):
        record = {"paragraph": number, "heading": text, "value": text}
    else:
        record = {"paragraph": number, **_labeled(text)}
    if reason := _uncertainty(element):
        record.update(reason=reason, value="")
    return record


def _table(element, number):
    # Restrict extraction to ordinary tables. Uncertain row/column boundaries
    # invalidate positional selectors throughout the table.
    rows = element.findall(_W + "tr")
    if not rows or any(
        node.tag not in {_W + "tblPr", _W + "tblGrid", _W + "tr"} for node in element
    ):
        yield {"table": number, "value": "", "reason": _uncertainty(element) or "COMPLEX_LAYOUT"}
        return
    merged = any(
        node.tag
        in {_W + "vMerge", _W + "hMerge", _W + "gridSpan", _W + "gridBefore", _W + "gridAfter"}
        for node in element.iter()
    )
    for index, row in enumerate(rows, 1):
        cells = row.findall(_W + "tc")
        if not cells:
            yield {"table": number, "row": index, "value": "", "reason": "COMPLEX_LAYOUT"}
            continue
        reason = _uncertainty(row)
        if merged or any(len(cell.findall(_W + "p")) != 1 for cell in cells):
            reason = reason or "COMPLEX_LAYOUT"
        for column, cell in enumerate(cells, 1):
            record = {"table": number, "row": index, "column": column, "value": _text(cell)}
            if column == 2 and len(cells) == 2:
                record["label"] = _text(cells[0])
            if reason:
                record.update(reason=reason, value="")
            yield record


def _docx(raw):
    with open_package(raw, document="word/document.xml") as package:
        document = xml(package, "word/document.xml")
    body = document.find(_W + "body")
    if document.tag != _W + "document" or body is None:
        raise ValueError("Invalid DOCX document")
    records = []
    paragraph = table = 0
    fields = moves = 0
    for block in body:
        # A cached field result or a pending move may span several body
        # blocks. Never trust the paragraph between begin and end markers.
        in_field, in_move = bool(fields), bool(moves)
        for node in block.iter():
            if node.tag == _W + "fldChar":
                in_field = True
                kind = node.get(_W + "fldCharType")
                fields = max(0, fields + (kind == "begin") - (kind == "end"))
            if node.tag in {_W + "moveFromRangeStart", _W + "moveToRangeStart"}:
                in_move = True
                moves += 1
            if node.tag in {_W + "moveFromRangeEnd", _W + "moveToRangeEnd"}:
                in_move = True
                moves = max(0, moves - 1)
        start = len(records)
        if block.tag == _W + "p":
            paragraph += 1
            records.append(_paragraph(block, paragraph))
        elif block.tag == _W + "tbl":
            table += 1
            records.extend(_table(block, table))
        elif block.tag != _W + "sectPr":
            paragraph += 1
            records.append(
                {
                    "paragraph": paragraph,
                    "value": "",
                    "reason": _uncertainty(block) or "COMPLEX_LAYOUT",
                }
            )
        if in_field or in_move:
            for record in records[start:]:
                record.update(value="", reason="TRACKED_CHANGE" if in_move else "COMPLEX_LAYOUT")
        if len(records) > _MAX_ROWS:
            raise AnalysisLimitError("DOCX record limit exceeded")
    return records


# Restrict the reader to plain text. Without rendering we cannot establish
# whether a clipping path, painting operation or layer hides the extracted text.
_COMPLEX_PDF = set(b"S s f F f* B B* b b* sh W W* gs cs sc scn BDC BMC".split())


class _RejectPDFWarning(logging.Handler):
    def emit(self, record):
        # pypdf recovery warnings may include original strings or font names.
        raise ValueError("Unreliable PDF data")


@contextmanager
def _pdf_diagnostics():
    logger = logging.getLogger("pypdf")
    handler = _RejectPDFWarning(logging.WARNING)
    logger.addHandler(handler)
    try:
        yield
    finally:
        logger.removeHandler(handler)


def _pdf_page(page, number, content):
    """Accept only one simple top-to-bottom text column, without XObjects."""

    def hold(reason):
        return [{"page": number, "value": "", "reason": reason}]

    if content is None:
        return hold("NO_TEXT")
    if len(content.get_data()) > _MIB:
        raise ExpansionLimitError("Oversized PDF page")
    operators = {operator for _, operator in content.operations}
    if operators & {b"Do", b"INLINE IMAGE"}:
        # Never render or recurse into an embedded form. Only identify image
        # objects from their metadata, without decoding the image bytes.
        if operators.intersection({b"Tj", b"TJ", b"'", b'"'}):
            return hold("COMPLEX_LAYOUT")
        for operands, operator in content.operations:
            if operator == b"Do":
                xobject = page["/Resources"]["/XObject"][operands[0]]
                if xobject.get("/Subtype") != "/Image":
                    return hold("COMPLEX_LAYOUT")
        return hold("IMAGE_PAGE")
    if operators & _COMPLEX_PDF:
        return hold("COMPLEX_LAYOUT")
    for operands, operator in content.operations:
        if operator in {b"rg", b"g", b"Tr"} and any(operands):
            return hold("COMPLEX_LAYOUT")
        if operator == b"k" and operands != [0, 0, 0, 1]:
            return hold("COMPLEX_LAYOUT")
        if operator == b"TJ" and any(
            isinstance(value, (float, int)) and abs(value) >= 1000 for value in operands[0]
        ):
            return hold("AMBIGUOUS_ORDER")
    if page.rotation or operators & {b"'", b'"'}:
        return hold("AMBIGUOUS_ORDER")
    positions = []

    def before(operator, operands, cm, tm):
        if operator in {b"Tj", b"TJ"}:
            positions.append(mult(tm, cm))

    text = page.extract_text(visitor_operand_before=before)
    if len(text) > 64 * 1024:
        raise AnalysisLimitError("Oversized PDF text")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return hold("NO_TEXT")
    if len(lines) != len(positions) or "\ufffd" in text or "\x00" in text:
        return hold("AMBIGUOUS_ORDER")
    records = []
    for index, (line, position) in enumerate(zip(lines, positions, strict=True), 1):
        a, b, c, d, x, y = position
        if (
            not all(map(math.isfinite, position))
            or b
            or c
            or a <= 0
            or d <= 0
            or any(
                not (box.left <= x < box.right and box.bottom <= y < box.top)
                for box in (page.cropbox, page.mediabox)
            )
            or abs(x - positions[0][4]) > 2
            or (records and y >= records[-1]["y"])
        ):
            return hold("AMBIGUOUS_ORDER")
        records.append({"page": number, "line": index, "x": x, "y": y, **_labeled(line)})
    return records


def _pdf(raw):
    if len(raw) > 8 * _MIB:
        raise AnalysisLimitError("Oversized PDF")
    with (
        _pdf_diagnostics(),
        apply_configuration(
            jbig2dec_binary=None,
            disable_legacy_handling=True,
            page_tree_maximum_entries=512,
            page_tree_maximum_depth=32,
            stream_parsing_work_maximum_count=100_000,
            array_based_stream_maximum_output_length=4 * _MIB,
            zlib_maximum_output_length=4 * _MIB,
            stream_decoding_work_maximum_length=8 * _MIB,
        ),
    ):
        try:
            reader = PdfReader(BytesIO(raw), strict=True, xref_stream_maximum_entries=100_000)
            if reader.is_encrypted:
                raise ValueError("Encrypted PDF")
            catalog = reader.root_object
            names = catalog["/Names"].get_object() if "/Names" in catalog else {}
            if (
                "/AA" in catalog
                or "/JavaScript" in names
                or "/EmbeddedFiles" in names
                or ("/OpenAction" in catalog and isinstance(catalog["/OpenAction"], dict))
            ):
                raise ActiveContentError("Unsupported PDF actions or attachments")
            if not 1 <= len(reader.pages) <= 256:
                raise AnalysisLimitError("Unsupported PDF page count")
            records = []
            remaining = 16 * _MIB
            for number, page in enumerate(reader.pages, 1):
                if "/AA" in page:
                    raise ActiveContentError("Unsupported PDF page action")
                content = page.get_contents()
                if content is not None:
                    remaining -= len(content.get_data())
                    if remaining < 0:
                        raise ExpansionLimitError("PDF content limit exceeded")
                records.extend(_pdf_page(page, number, content))
                if len(records) > _MAX_ROWS:
                    raise AnalysisLimitError("PDF record limit exceeded")
            return records
        except (
            PyPdfError,
            AttributeError,
            LookupError,
            RecursionError,
            TypeError,
            AssertionError,
            ArithmeticError,
            OSError,
            NotImplementedError,
        ) as exc:
            raise ValueError("Invalid or unsupported PDF") from exc


def read(raw: bytes, suffix: str) -> list[dict]:
    if suffix.lower() == ".docx":
        return _docx(raw)
    if suffix.lower() == ".pdf":
        return _pdf(raw)
    raise ValueError("Unsupported prose format")
