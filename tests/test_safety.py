"""A27. Synthetic input-only probes. Run irreversible audit hooks in a child."""

import hashlib
import json
import os
import subprocess
import sys
from contextlib import nullcontext
from types import SimpleNamespace
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from pypdf import PdfWriter
from pypdf.actions import JavaScript

from vicugna_inspector import core, readers, rules, sources

_AUDIT = r"""
import os
import sys
from pathlib import Path
from vicugna_inspector import cli

target, outside = map(Path, sys.argv[1:])
# A fake Git executable inside the inspected directory must not be selected.
os.environ["PATH"] = str(target)
attempts = []
reads = []

def audit(event, args):
    if event == "open":
        name, _, flags = args
        if isinstance(name, (bytes, str)):
            path = Path(os.fsdecode(name))
            if path.name == outside.name:
                attempts.append("outside read")
            if path.name == "guide.md":
                reads.append(path.name)
        if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
            attempts.append("write")
    elif event.startswith("socket.") or event in {
        "os.system", "os.exec", "os.posix_spawn", "subprocess.Popen",
        "os.mkdir", "os.rename", "os.remove", "os.rmdir", "os.link", "os.chmod", "os.symlink",
    }:
        attempts.append(event)
    elif event == "exec" and Path(args[0].co_filename).is_relative_to(target):
        attempts.append("input code")
    if attempts:
        raise AssertionError("Forbidden input side effect: " + attempts[-1])

sys.addaudithook(audit)
result = cli.main(["scan", str(target)])
assert reads and not attempts, (reads, attempts)
sys.exit(result)
"""


def _inventory(target):
    return {
        path.name: (path.stat().st_mtime_ns, hashlib.sha256(path.read_bytes()).hexdigest())
        for path in target.iterdir()
    }


def test_a27_read_only_discovery_with_audited_side_effects(tmp_path):
    target = tmp_path / "target"
    target.mkdir()
    outside = tmp_path / "sentinel-private.txt"
    outside.write_text("out-of-scope", encoding="utf-8")
    marker = tmp_path / "executed"
    (target / "guide.md").write_text(
        f"[local](../{outside.name})\n[external](https://example.invalid/guide)\n",
        encoding="utf-8",
    )
    (target / "script.md").write_bytes(b"<script>document.title='executed'</script>")
    (target / "task.py").write_text(
        f"from pathlib import Path\nPath({str(marker)!r}).touch()\n", encoding="utf-8"
    )
    fake_git = target / ("git.cmd" if os.name == "nt" else "git")
    fake_git.write_text(
        f'@echo run > "{marker}"' if os.name == "nt" else f'#!/bin/sh\necho run > "{marker}"\n',
        encoding="utf-8",
    )
    fake_git.chmod(0o755)
    (target / "object.yaml").write_bytes(b"!!python/object:example.Class {}")
    with ZipFile(target / "macro.docx", "w") as package:
        package.writestr("word/vbaProject.bin", b"synthetic macro placeholder")
    with ZipFile(target / "external.docx", "w") as package:
        package.writestr(
            "word/document.xml",
            f'<!DOCTYPE doc [<!ENTITY x SYSTEM "{outside.as_uri()}">]><doc>&x;</doc>',
        )
    before = _inventory(target)
    result = subprocess.run(
        [sys.executable, "-I", "-B", "-c", _AUDIT, str(target), str(outside)],
        check=False,
        capture_output=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert _inventory(target) == before
    assert not marker.exists()
    assert b"out-of-scope" not in result.stdout
    manifest = json.loads(result.stdout)["manifest"]
    assert [f["status"] for f in manifest["findings"]] == ["out_of_scope", "external"]
    records = {f["path"]: f for f in manifest["files"]}
    for path in ("script.md", "macro.docx"):
        assert records[path]["reason"] == "ACTIVE_CONTENT"
    for path in ("external.docx", "object.yaml"):
        assert records[path]["status"] == "partial"


@pytest.mark.parametrize("kind", ["javascript", "attachment"])
def test_a27_embedded_pdf_content_is_not_evaluated(tmp_path, kind):
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    if kind == "javascript":
        writer.add_open_action(JavaScript("app.alert('synthetic');"))
    else:
        writer.add_attachment("data.txt", b"hidden payload")
    path = tmp_path / "attachment.pdf"
    with path.open("wb") as stream:
        writer.write(stream)
    manifest, documents = sources.discover(path)
    assert not documents
    assert manifest["files"][0]["reason"] == "ACTIVE_CONTENT"


def test_a27_over_expansion_is_reported_before_opening_members(tmp_path):
    path = tmp_path / "oversized.docx"
    with ZipFile(path, "w", compression=ZIP_DEFLATED) as package:
        package.writestr("word/document.xml", b"x" * (8 * 1024**2 + 1))
    assert path.stat().st_size < 20_000
    manifest, documents = sources.discover(path)
    assert not documents
    assert manifest["files"][0]["reason"] == "EXPANSION_LIMIT"


@pytest.mark.parametrize(
    ("limit", "reason"),
    [
        ("_MAX_DOCUMENT", "DOCUMENT_LIMIT"),
        ("_MAX_MEMORY", "MEMORY_LIMIT"),
        ("_MAX_DETAILS", "ANALYSIS_LIMIT"),
    ],
)
def test_a27_partial_documents_never_satisfy_content(tmp_path, monkeypatch, limit, reason):
    path = tmp_path / "guide.md"
    path.write_bytes(b"# Title\nOwner: Alice\nTODO")
    monkeypatch.setattr(sources, limit, 1)
    manifest, docs = sources.discover(path)
    assert not docs and not manifest["findings"]
    assert manifest["files"][0]["reason"] == reason
    assert manifest["files"][0]["sha256"] and manifest["target"]
    check = {"id": "A", "rule": "field.filled", "source": {"path": path.name, "label": "Owner"}}
    item = rules.evaluate(check, manifest, docs, True)
    assert item["state"] == "indeterminate" and not item["accepted"]


@pytest.mark.parametrize(
    ("limit", "reason"),
    [("_MAX_BYTES", "BYTE_LIMIT"), ("_MAX_FILES", "SCAN_LIMIT"), ("_MAX_SECONDS", "TIME_LIMIT")],
)
def test_a27_unknown_inventory_prevents_lock(tmp_path, monkeypatch, limit, reason):
    (tmp_path / "a.txt").write_bytes(b"abc")
    (tmp_path / "b.txt").write_bytes(b"def")
    monkeypatch.setattr(sources, limit, 0)
    manifest, documents = sources.discover(tmp_path)
    assert manifest["target"] is None and not documents
    assert all(f["reason"] == reason for f in manifest["files"])
    assert core.exit_code(core.scan(manifest)) == 2


def test_a27_timeout_in_last_document_is_not_silently_ignored(tmp_path, monkeypatch):
    single = tmp_path / "slow.md"
    single.write_bytes(b"Owner: Alice\nTODO")
    clock = iter((0, 1, 91))
    monkeypatch.setattr(sources, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    manifest, documents = sources.discover(single)
    assert not documents and not manifest["findings"] and not manifest["target"]
    assert manifest["files"][0]["reason"] == "TIME_LIMIT"


def test_comment_boundaries_do_not_hide_review_candidates():
    _, findings = readers.text_facts("TO<!-- sample -->DO guide.m<!-- note -->d", "guide.md", True)
    assert [f["kind"] for f in findings] == ["reference", "placeholder"]


def test_parser_budget_override_is_local(monkeypatch):
    monkeypatch.setattr(readers, "_MAX_JSON_NODES", 2)
    assert readers.load_data("[1,2]", ".json", max_nodes=3) == [1, 2]
    with pytest.raises(readers.AnalysisLimitError):
        readers.load_data("[1,2]", ".json")


@pytest.mark.parametrize(
    "mode",
    ["directory_entry", "native"] if sys.platform.startswith("linux") else ["directory_entry"],
)
def test_a27_path_not_encodable_as_utf8(tmp_path, monkeypatch, mode):
    # APFS cannot store arbitrary invalid UTF-8 names. Exercise the exact
    # surrogate-escaped entry on every platform and the actual bytes on Linux.
    if mode == "native":
        with open(os.fsencode(tmp_path) + b"/broken-\xff.txt", "wb") as stream:
            stream.write(b"secret")
    else:
        original = os.scandir

        def listing(directory):
            if directory == tmp_path:
                return nullcontext(iter([SimpleNamespace(name="broken-\udcff.txt")]))
            return original(directory)

        monkeypatch.setattr(os, "scandir", listing)
    manifest, docs = sources.discover(tmp_path)
    assert not docs and not manifest["target"]
    assert manifest["files"][0]["reason"] == "INVALID_PATH"
    json.dumps(manifest, ensure_ascii=False).encode("utf-8")


@pytest.mark.parametrize(
    "text",
    [
        r'{"\ud800": 1}',
        r'{"id": ["\udc00"]}',
        r'{"item": {"id": 1, "\u0069d": 1}}',
        '{"id": ["\ud800"]}',
        '{"cost": [NaN]}',
    ],
)
def test_json_limits_reject_invalid_keys_and_values(text):
    with pytest.raises(ValueError):
        readers.load_data(text, ".json", max_nodes=100)


def test_json_budget_counts_all_containers_keys_and_scalars():
    payload = '{"a": [1, 1, 2], "b": {"c": false}}'
    assert readers.load_data(payload, ".json", max_nodes=10) == json.loads(payload)
    with pytest.raises(readers.AnalysisLimitError):
        readers.load_data(payload, ".json", max_nodes=9)
