"""Read-only, local discovery. No document content is written into the manifest."""

import hashlib
import json
import os
import posixpath
import shutil
import stat
import subprocess
import time
from itertools import islice
from pathlib import Path, PureWindowsPath
from urllib.parse import unquote, urlsplit

from .readers import AnalysisLimitError, load_data, text_facts

_MAX_FILES = 25_000
_MAX_BYTES = 256 * 1024 * 1024
_MAX_DOCUMENT = 8 * 1024 * 1024
_MAX_SECONDS = 90
_STATES = ("parsed", "partial", "unsupported", "unreadable", "excluded", "missing")


def _paths(values):
    if not isinstance(values, list):
        raise TypeError("Expected a list of relative paths")
    for value in values:
        if (
            not isinstance(value, str)
            or "\\" in value
            or "\x00" in value
            or PureWindowsPath(value).drive
            or any(part in ("", ".", "..") for part in value.split("/"))
        ):
            raise ValueError("Invalid relative path")
    return sorted(set(values))


def _parents(path):
    while "/" in path:
        path = path.rpartition("/")[0]
        yield path


def _matches(path, paths):
    return path in paths or any(p in paths for p in _parents(path))


def _git_snapshot(base):
    # Avoid 'status' and 'diff': either may run arbitrary configured filters.
    # Never ask Git to retrieve a missing object from a promisor remote.
    git = shutil.which("git")
    if not git or Path(git).resolve().is_relative_to(base.resolve()):
        return None, {}
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(
        GIT_OPTIONAL_LOCKS="0",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_ALLOW_PROTOCOL="",
        GIT_NO_LAZY_FETCH="1",
        GIT_NO_REPLACE_OBJECTS="1",
    )

    def run(*args):
        return subprocess.run(
            [git, "-C", str(base), *args],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=5,
        ).stdout

    try:
        prefix = run("rev-parse", "--show-prefix").decode().rstrip("\n")
        try:
            origin = run("config", "--local", "--no-includes", "--get", "remote.origin.url")
            repository = origin.strip().split(b"?")[0].split(b"@")[-1]
        except subprocess.CalledProcessError:
            repository = run("rev-parse", "--show-toplevel").strip()
        blobs = {}
        try:
            head = run("rev-parse", "--verify", "HEAD").decode().strip()
        except subprocess.CalledProcessError:
            head = None  # Unborn branch.
        if head:
            for row in run("ls-tree", "-rz", head, "--", ".").split(b"\0"):
                if row:
                    attrs, name = row.split(b"\t", 1)
                    if attrs.split()[1] == b"blob":
                        blobs[name.decode()] = attrs.split()[2].decode()
        return {
            "commit": head,
            "prefix": prefix,
            "repository": hashlib.sha256(repository).hexdigest(),
        }, blobs
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None, {}


def _entry(path, status, reason, size=None, sha256=None):
    return {"path": path, "status": status, "reason": reason, "size": size, "sha256": sha256}


def _business_file(path, raw, digest, documents, ext):
    """Expose coordinates and reader limits without copying the document into the inventory."""
    if len(raw) > _MAX_DOCUMENT:
        return _entry(path, "partial", "DOCUMENT_LIMIT", len(raw), digest)
    if ext in {".csv", ".xlsx"}:
        from .tables import read
    else:
        from .prose import read
    try:
        rows = read(raw, ext)
    except (ValueError, RecursionError, OverflowError):
        return _entry(path, "partial", "INVALID_DATA", len(raw), digest)
    documents[path] = rows
    issues = [
        {k: v for k, v in row.items() if k not in {"value", "label", "heading"}}
        for row in rows
        if row.get("reason")
    ]
    state = "partial" if issues else "parsed"
    info = _entry(path, state, "UNCERTAIN_LOCATIONS" if issues else None, len(raw), digest)
    sample = [
        {k: v for k, v in row.items() if k not in {"value", "label", "heading"}}
        for row in islice((r for r in rows if not r.get("reason")), 8)
    ]
    info.update(locations=len(rows), issues=issues, sample=sample)
    return info


def _analyze(path, raw, digest, documents, findings):
    ext = Path(path).suffix.lower()
    if ext in {".csv", ".xlsx", ".docx", ".pdf"}:
        return _business_file(path, raw, digest, documents, ext)
    structured = ext in {".json", ".yaml", ".yml"}
    markdown = ext in {".md", ".markdown"}
    known = markdown or structured or ext == ".txt"
    if not known:
        if len(raw) <= _MAX_DOCUMENT and b"\x00" not in raw:
            try:
                documents[path] = raw.decode("utf-8-sig")  # Explicit code-line references.
            except UnicodeDecodeError:
                pass
        return _entry(path, "unsupported", "UNKNOWN_FORMAT", len(raw), digest)
    if len(raw) > _MAX_DOCUMENT:
        return _entry(path, "partial", "DOCUMENT_LIMIT", len(raw), digest)
    try:
        text = raw.decode("utf-8-sig")
        if "\x00" in text:
            raise ValueError("Binary input")
        info = _entry(path, "parsed", None, len(raw), digest)
        if structured:
            documents[path] = load_data(text, ext)
        else:
            headings, candidates = text_facts(text, path, markdown)
            if len(findings) + len(candidates) > 50_000:
                raise AnalysisLimitError("Finding limit exceeded")
            documents[path] = text
            info["headings"] = headings
            findings.extend(candidates)
        return info
    except UnicodeDecodeError:
        return _entry(path, "partial", "INVALID_UTF8", len(raw), digest)
    except AnalysisLimitError:
        return _entry(path, "partial", "ANALYSIS_LIMIT", len(raw), digest)
    except ValueError:
        return _entry(path, "partial", "INVALID_DATA", len(raw), digest)


def _resolve(finding, files, excluded, selected):
    try:
        url = urlsplit(finding["reference"])
    except ValueError:
        return "out_of_scope"
    if url.scheme or url.netloc:
        return "external"
    ref = unquote(url.path)
    source = finding["path"]
    path = posixpath.normpath(posixpath.join(posixpath.dirname(source), ref)) if ref else source
    if "\\" in path or path.startswith(("/", "../")) or path == ".." or not selected(path):
        return "out_of_scope"
    if _matches(path, excluded):
        return "out_of_scope"
    finding["resolved"] = path
    return "present" if path in files else "missing"


def discover(root: Path, include: list[str] | None = None, exclude: list[str] | None = None):
    """Return a serializable manifest and separate in-memory documents by logical path."""
    root = Path(root)
    if (
        root.is_symlink()
        or getattr(root.lstat(), "st_reparse_tag", 0)
        or not (root.is_file() or root.is_dir())
    ):
        raise ValueError("Expected a regular file or directory")
    single = root.name if root.is_file() else None
    base = root.parent if single else root
    include = _paths(include) if include is not None else None
    exclude = _paths(exclude) if exclude is not None else []
    wanted = set(include or [])
    parents = {directory for path in wanted for directory in _parents(path)}
    ignored = set(exclude)
    git, tracked = _git_snapshot(base)
    documents, findings, entries = {}, [], {}
    changes = {}
    deadline = time.monotonic() + _MAX_SECONDS
    remaining = _MAX_BYTES

    def selected(path):
        return (
            (not single or path == single)
            and (include is None or _matches(path, wanted))
            and not _matches(path, ignored)
            and ".git" not in path.lower().split("/")
        )

    pending = []
    folders = set()
    budget = _MAX_FILES

    def schedule(folder):
        nonlocal budget
        path = folder.relative_to(base).as_posix()
        with os.scandir(folder) as children:
            files = [Path(item.path) for item in islice(children, budget + 1)]
        if len(files) > budget:
            entries[path] = _entry(path, "unreadable", "SCAN_LIMIT")
        else:
            budget -= len(files)
            pending.extend(sorted(files, key=lambda f: f.name, reverse=True))
            folders.add(path)

    def visit(file):
        nonlocal remaining
        path = file.relative_to(base).as_posix()
        try:
            attrs = file.lstat()
            if file.name.lower() == ".git":
                return _entry(path, "excluded", "GIT_METADATA")
            if _matches(path, ignored):
                return _entry(path, "excluded", "EXCLUDE")
            directory = stat.S_ISDIR(attrs.st_mode)
            if not selected(path) and not (directory and path in parents):
                return _entry(path, "excluded", "OUT_OF_SCOPE")
            if stat.S_ISLNK(attrs.st_mode) or getattr(attrs, "st_reparse_tag", 0):
                return _entry(path, "excluded", "LINK")
            if directory:
                schedule(file)
                return None
            if not stat.S_ISREG(attrs.st_mode):
                return _entry(path, "excluded", "SPECIAL_FILE")
            if attrs.st_size > remaining:
                return _entry(path, "unreadable", "BYTE_LIMIT", attrs.st_size)
            with file.open("rb") as stream:
                raw = stream.read(attrs.st_size + 1)
            if len(raw) != attrs.st_size:
                return _entry(path, "unreadable", "CHANGED_DURING_READ")
            remaining -= len(raw)
            digest = hashlib.sha256(raw).hexdigest()
            if git:
                oid = tracked.pop(path, None)
                if not oid:
                    changes[path] = "untracked"
                else:
                    blob = (
                        hashlib.sha1(usedforsecurity=False) if len(oid) == 40 else hashlib.sha256()
                    )
                    blob.update(f"blob {len(raw)}\0".encode())
                    blob.update(raw)
                    if oid != blob.hexdigest():
                        changes[path] = "modified"
            return _analyze(path, raw, digest, documents, findings)
        except OSError:
            return _entry(path, "unreadable", "READ_ERROR")

    if single:
        pending.append(root)
    else:
        schedule(base)
    while pending:
        if time.monotonic() > deadline:
            entries["."] = _entry(".", "unreadable", "SCAN_LIMIT")
            break
        item = visit(pending.pop())
        if item:
            entries[item["path"]] = item

    excluded = {k for k, v in entries.items() if v["status"] in {"excluded", "unreadable"}}
    if git:
        for path in tracked:
            if selected(path) and not _matches(path, excluded):
                changes[path] = "deleted"
        git.update(dirty=bool(changes), changes=dict(sorted(changes.items())))

    for finding in findings:
        if finding["kind"] == "reference":
            finding["status"] = _resolve(finding, entries, excluded, selected)
    for path in include or []:
        if path not in entries and path not in folders:
            if not selected(path) or _matches(path, excluded):
                entries[path] = _entry(path, "excluded", "OUT_OF_SCOPE")
            else:
                entries[path] = _entry(path, "missing", "NOT_FOUND")

    files = [entries[k] for k in sorted(entries)]
    counts = {state: sum(f["status"] == state for f in files) for state in _STATES}
    scope = {"include": include, "exclude": exclude, "single": single, "git": git}
    inventory = [(f["path"], f["sha256"]) for f in files if f["status"] != "excluded"]
    payload = json.dumps([scope, inventory], sort_keys=True, separators=(",", ":")).encode()
    return {
        **scope,
        "target": None if counts["unreadable"] else hashlib.sha256(payload).hexdigest(),
        "files": files,
        "counts": counts,
        "findings": sorted(findings, key=lambda item: item["path"]),
    }, documents
