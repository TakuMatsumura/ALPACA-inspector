"""Read-only, local discovery. No document content is written into the manifest."""

import hashlib
import json
import os
import posixpath
import shutil
import stat
import subprocess
import time
from contextlib import contextmanager
from importlib.metadata import version
from itertools import islice
from pathlib import Path, PureWindowsPath
from urllib.parse import unquote, urlsplit

from .readers import (
    ActiveContentError,
    AnalysisLimitError,
    ExpansionLimitError,
    load_data,
    text_facts,
)

_READER = f"0.4.0/PyYAML-{version('PyYAML')}/pypdf-{version('pypdf')}"
_MAX_FILES = 25_000
_MAX_BYTES = 256 * 1024 * 1024
_MAX_DOCUMENT = 8 * 1024 * 1024
_MAX_SECONDS = 90
_MAX_MEMORY = 384 * 1024 * 1024
_MAX_DETAILS = 250_000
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
        blobs, parents = {}, []
        filemode = (
            os.name == "posix"
            and run(
                "config",
                "--local",
                "--no-includes",
                "--type=bool",
                "--default",
                "true",
                "--get",
                "core.filemode",
            ).strip()
            == b"true"
        )
        try:
            head = run("rev-parse", "--verify", "HEAD").decode().strip()
        except subprocess.CalledProcessError:
            head = None  # Unborn branch.
        if head:
            # The raw commit retains its actual parents even at a shallow-clone boundary.
            headers = run("cat-file", "commit", head).split(b"\n\n", 1)[0].splitlines()
            parents = [line[7:].decode("ascii") for line in headers if line.startswith(b"parent ")]
            for row in run("ls-tree", "-rz", head, "--", ".").split(b"\0"):
                if row:
                    attrs, name = row.split(b"\t", 1)
                    mode, kind, digest = attrs.split()
                    if kind == b"blob":
                        blobs[name.decode()] = mode, digest.decode()
        return {
            "commit": head,
            "parents": parents,
            "filemode": filemode,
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
    except ExpansionLimitError:
        return _entry(path, "partial", "EXPANSION_LIMIT", len(raw), digest)
    except ActiveContentError:
        return _entry(path, "partial", "ACTIVE_CONTENT", len(raw), digest)
    except (AnalysisLimitError, RecursionError, OverflowError):
        return _entry(path, "partial", "ANALYSIS_LIMIT", len(raw), digest)
    except ValueError:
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
    except ActiveContentError:
        return _entry(path, "partial", "ACTIVE_CONTENT", len(raw), digest)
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


def target_digest(manifest):
    """Bind scope and sorted content identities without trusting a report's target claim."""
    scope = {key: manifest[key] for key in ("include", "exclude", "single", "git")}
    inventory = sorted(
        (f["path"], f["sha256"]) for f in manifest["files"] if f["status"] != "excluded"
    )
    payload = json.dumps([scope, inventory], sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(payload).hexdigest()


def _retained(value):
    """Deterministic conservative accounting for retained JSON-shaped reader data."""
    if isinstance(value, str):
        return 80 + len(value) * (1 if value.isascii() else 4)
    if isinstance(value, list):
        return 64 + 16 * len(value) + sum(map(_retained, value))
    if isinstance(value, dict):
        return (
            128 + 64 * len(value) + sum(map(_retained, value)) + sum(map(_retained, value.values()))
        )
    return 32


@contextmanager
def _directory(base, folder):
    """On POSIX, open each component relative to its parent, refusing links."""
    if not (os.open in os.supports_dir_fd and os.scandir in os.supports_fd):
        if folder.resolve() != base.resolve() / folder.relative_to(base):
            raise OSError("Directory changed during inspection")
        yield folder
        return
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(base, flags)
    try:
        for part in folder.relative_to(base).parts:
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def _read_regular(base, file, expected, root_fd):
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    if isinstance(root_fd, int):
        fd = os.open(file.name, flags, dir_fd=root_fd)
    else:
        with _directory(base, file.parent) as parent:
            if isinstance(parent, int):
                fd = os.open(file.name, flags, dir_fd=parent)
            else:
                fd = os.open(file, flags | getattr(os, "O_BINARY", 0))
    with os.fdopen(fd, "rb") as stream:
        current = os.fstat(fd)
        if not stat.S_ISREG(current.st_mode) or not os.path.samestat(current, expected):
            return None
        raw = stream.read(expected.st_size + 1)
        after = os.fstat(fd)
        if len(raw) != expected.st_size or after.st_mtime_ns != expected.st_mtime_ns:
            return None
        return raw


def _display(path):
    # POSIX surrogate escapes cannot be serialized as UTF-8. Mark them unreadable.
    return path.encode("utf-8", "backslashreplace").decode("utf-8")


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
    deadline = time.monotonic() + _MAX_SECONDS
    git, tracked = _git_snapshot(base)
    documents, findings, entries = {}, [], {}
    changes, executables = {}, []
    remaining = _MAX_BYTES
    memory, details = _MAX_MEMORY, _MAX_DETAILS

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

    def schedule(folder, path):
        nonlocal budget
        with _directory(base, folder) as directory, os.scandir(directory) as children:
            files = [item.name for item in islice(children, budget + 1)]
        if len(files) > budget:
            entries[path] = _entry(path, "unreadable", "SCAN_LIMIT")
        else:
            budget -= len(files)
            prefix = "" if path == "." else path + "/"
            pending.extend((folder / name, prefix + name) for name in sorted(files, reverse=True))
            folders.add(path)

    def visit(file, path):
        nonlocal remaining, memory, details
        if _display(path) != path:
            return _entry(_display(path), "unreadable", "INVALID_PATH")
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
                schedule(file, path)
                return None
            if not stat.S_ISREG(attrs.st_mode):
                return _entry(path, "excluded", "SPECIAL_FILE")
            if attrs.st_size > remaining:
                return _entry(path, "unreadable", "BYTE_LIMIT", attrs.st_size)
            raw = _read_regular(base, file, attrs, root_fd if "/" not in path else None)
            if raw is None:
                return _entry(path, "unreadable", "CHANGED_DURING_READ")
            remaining -= len(raw)
            digest = hashlib.sha256(raw).hexdigest()
            if git:
                executable = git["filemode"] and bool(attrs.st_mode & stat.S_IXUSR)
                if executable:
                    executables.append(path)
                tracked_blob = tracked.pop(path, None)
                if not tracked_blob:
                    changes[path] = "untracked"
                else:
                    mode, oid = tracked_blob
                    blob = (
                        hashlib.sha1(usedforsecurity=False) if len(oid) == 40 else hashlib.sha256()
                    )
                    blob.update(f"blob {len(raw)}\0".encode())
                    blob.update(raw)
                    mode_changed = git["filemode"] and (mode == b"100755") != executable
                    if mode_changed or mode == b"120000" or oid != blob.hexdigest():
                        changes[path] = "modified"
            start = len(findings)
            info = _analyze(path, raw, digest, documents, findings)
            new = findings[start:]
            size = _retained(documents.get(path)) + _retained(info) + _retained(new)
            count = len(new) + len(info.get("headings", ())) + len(info.get("issues", ()))
            if size > memory or count > details:
                documents.pop(path, None)
                del findings[start:]
                reason = "MEMORY_LIMIT" if size > memory else "ANALYSIS_LIMIT"
                return _entry(path, "partial", reason, len(raw), digest)
            memory -= size
            details -= count
            return info
        except OSError:
            return _entry(path, "unreadable", "READ_ERROR")

    # Keep the root descriptor open for direct children. Relative names come
    # only from scandir, avoiding path resolution and reopened parents per file.
    with _directory(base, base) as root_fd:
        if single:
            pending.append((root, single))
        else:
            schedule(base, ".")
        while pending:
            if time.monotonic() > deadline:
                for _, path in pending:
                    path = _display(path)
                    entries[path] = _entry(path, "unreadable", "TIME_LIMIT")
                break
            file, path = pending.pop()
            start = len(findings)
            item = visit(file, path)
            if time.monotonic() > deadline:
                path = _display(path)
                documents.pop(path, None)
                del findings[start:]
                item = _entry(path, "unreadable", "TIME_LIMIT")
            if item:
                entries[item["path"]] = item

    excluded = {k for k, v in entries.items() if v["status"] in {"excluded", "unreadable"}}
    if git:
        for path, (mode, _) in tracked.items():
            if not selected(path):
                continue
            reason = entries.get(path, {}).get("reason")
            if reason in ("LINK", "SPECIAL_FILE"):
                if reason != "LINK" or mode != b"120000":
                    changes[path] = "modified"
            elif not _matches(path, excluded) or any(
                entries.get(p, {}).get("reason") == "LINK" for p in _parents(path)
            ):
                changes[path] = "deleted"
        git.update(
            dirty=bool(changes),
            changes=dict(sorted(changes.items())),
            executables=sorted(executables),
        )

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
    scope = {
        "include": include,
        "exclude": exclude,
        "single": _display(single) if single else None,
        "git": git,
    }
    target = None if counts["unreadable"] else target_digest({**scope, "files": files})
    return {
        **scope,
        "reader": _READER,
        "target": target,
        "files": files,
        "counts": counts,
        "findings": sorted(findings, key=lambda item: item["path"]),
    }, documents
