"""Bounded ZIP/XML access for Office readers. Never extract archive paths."""

import io
import stat
import zlib
from contextlib import contextmanager
from urllib.parse import unquote
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile

from defusedxml import ElementTree

from .readers import ActiveContentError, AnalysisLimitError, ExpansionLimitError

_MAX_PARTS = 1024
_MAX_PART = 8 * 1024 * 1024
_MAX_TOTAL = 24 * 1024 * 1024
_MAX_ELEMENTS = 100_000
_MAX_DEPTH = 128


@contextmanager
def open_package(raw: bytes, *, document: str | None = None):
    """Validate the entire directory before granting access to any package part."""
    if len(raw) > _MAX_PART:
        raise ExpansionLimitError("Office package too large")
    try:
        with ZipFile(io.BytesIO(raw)) as package:
            seen = set()
            total = 0
            if len(package.infolist()) > _MAX_PARTS:
                raise ExpansionLimitError("Too many package parts")
            for part in package.infolist():
                name = unquote(part.filename, errors="strict").casefold()
                total += part.file_size
                if part.file_size > _MAX_PART or total > _MAX_TOTAL:
                    raise ExpansionLimitError("Office expansion budget exceeded")
                if (
                    name.endswith("/vbaproject.bin")
                    or "/embeddings/" in name
                    or "/activex/" in name
                ):
                    raise ActiveContentError("Unsupported active or embedded document")
                if (
                    part.filename != part.orig_filename
                    or any(c in name for c in ("\\", ":", "\x00"))
                    or any(p in ("", ".", "..") for p in name.removesuffix("/").split("/"))
                    or name in seen
                    or stat.S_ISLNK(part.external_attr >> 16)
                    or part.flag_bits & 1
                    or part.compress_type not in (ZIP_DEFLATED, ZIP_STORED)
                ):
                    raise ValueError("Unsafe, ambiguous or oversized Office package")
                seen.add(name)
            if "_rels/.rels" in seen:
                _check_root(package, document)
            yield package
    except (BadZipFile, NotImplementedError, zlib.error, EOFError) as error:
        raise ValueError("Invalid Office package") from error


def xml(package: ZipFile, name: str):
    """Parse a local part, stopping oversized trees before retaining all nodes."""
    try:
        with package.open(name) as stream:
            parser = ElementTree.iterparse(stream, events=("start", "end"), forbid_dtd=True)
            depth = count = 0
            for event, _ in parser:
                if event == "start":
                    depth += 1
                    count += 1
                    if depth > _MAX_DEPTH or count > _MAX_ELEMENTS:
                        raise AnalysisLimitError("Office XML limit exceeded")
                else:
                    depth -= 1
            return parser.root
    except (ElementTree.ParseError, LookupError) as error:
        raise ValueError("Invalid or missing Office XML part") from error


def _check_root(package, expected):
    # Do not inspect an orphaned part when the package declares a different main file.
    rels = xml(package, "_rels/.rels")
    roots = [
        rel
        for rel in rels.findall(
            "{http://schemas.openxmlformats.org/package/2006/relationships}Relationship"
        )
        if rel.get("Type", "").endswith("/officeDocument")
    ]
    if len(roots) != 1 or roots[0].get("TargetMode", "Internal") != "Internal":
        raise ValueError("Missing, ambiguous or external Office document")
    target = roots[0].get("Target", "").removeprefix("/")
    if target not in package.namelist() or (expected and target != expected):
        raise ValueError("Unsupported Office document target")
