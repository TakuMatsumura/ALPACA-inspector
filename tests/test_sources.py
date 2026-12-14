"""Regression tests for scope, working tree identity and immutable inputs."""

import hashlib
import json
import os
import shutil
import subprocess

import pytest

from vicugna_inspector import readers, sources


def test_a04_standalone_guide_without_git(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", "")
    guide = tmp_path / "guide.md"
    text = "# 手続き\n" + "\n" * 10 + "[別紙](appendix-1.pdf)\n" + "\n" * 5 + "担当者：TBD"
    raw = text.encode("utf-8-sig")
    guide.write_bytes(raw)
    manifest, documents = sources.discover(guide)
    assert manifest["git"] is None
    assert "coverage" not in manifest
    assert documents == {"guide.md": text}
    (file,) = manifest["files"]
    assert file["sha256"] == hashlib.sha256(raw).hexdigest()
    assert file["headings"] == [{"line": 1, "title": "手続き"}]
    reference, placeholder = manifest["findings"]
    assert reference["line"] == 12
    assert reference["reference"] == "appendix-1.pdf"
    assert reference["status"] == "out_of_scope"
    assert placeholder == {"path": "guide.md", "kind": "placeholder", "line": 18}
    assert guide.read_bytes() == raw
    assert list(tmp_path.iterdir()) == [guide]


def test_text_references_never_followed(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    (tmp_path / "appendix-1.pdf").write_bytes(b"")
    (docs / "read.txt").write_text(
        "TBD\n別紙「../appendix-1.pdf」\n[web](https://example.org/x.pdf)\n"
        "[outside](../../other.pdf)\n[missing](new.txt)\n[ignored](other.md)",
        encoding="utf-8",
    )
    manifest, _ = sources.discover(tmp_path, exclude=["docs/other.md"])
    assert [f.get("status") for f in manifest["findings"]] == [
        None,
        "present",
        "external",
        "out_of_scope",
        "missing",
        "out_of_scope",
    ]


def test_fenced_markdown_suppresses_example_fields_and_links():
    title = "Example"
    text = "# Example ##\n```md\n# bad\n[example](x.py) TODO\n```\nActual"
    headings, facts = readers.text_facts(text, "guide.md", True)
    assert headings == [{"line": 1, "title": title}]
    assert facts == []
    assert list(readers.visible_lines(text, True)) == [(1, "# Example ##"), (6, "Actual")]


def test_scope_version_and_failures(tmp_path):
    paths = ["missing.md", "config.yaml", "src", "bad.txt", "data.json"]
    (tmp_path / "src").mkdir()
    code = tmp_path / "src" / "module.py"
    code.write_bytes(b'raise RuntimeError("Must not execute!")')
    (tmp_path / "config.yaml").write_bytes(b"v: 1\nv: 2")
    (tmp_path / "data.json").write_bytes(b'{"ok": true}')
    (tmp_path / "bad.txt").write_bytes(b"\xff")
    ignored = tmp_path / "ignored.bin"
    ignored.write_bytes(b"ignored")
    result, docs = sources.discover(tmp_path, paths)
    assert result["counts"] == {
        "parsed": 1,
        "partial": 2,
        "unsupported": 1,
        "unreadable": 0,
        "excluded": 1,
        "missing": 1,
    }
    assert docs == {"src/module.py": code.read_text(), "data.json": {"ok": True}}
    ignored.write_bytes(b"altered")
    assert result == sources.discover(tmp_path, paths[::-1])[0]
    assert result["target"] != sources.discover(tmp_path, paths, ["other"])[0]["target"]
    code.write_bytes(b"replaced")
    assert result["target"] != sources.discover(tmp_path, paths)[0]["target"]
    assert result["target"]
    assert json.loads(json.dumps(result)) == result


@pytest.mark.parametrize("path", ["../outside", "C:drive", "a/../file", "/path", "foo\\bar", ""])
def test_reject_absolute_or_parent_paths(path, tmp_path):
    with pytest.raises(ValueError):
        sources.discover(tmp_path, include=[path])


@pytest.mark.parametrize(
    ("suffix", "data"),
    [
        (".json", '{"outer":{"x":null,"x":0}}'),
        (".json", '{"v":NaN}'),
        (".json", '{"v":1e500}'),
        (".json", "[" * 65 + "]" * 65),
        (".yaml", "v: [invalid"),
        (".yaml", "v: !!python/object:foo {}"),
        (".yml", "{v: &base [1], z: *base}"),
        (".yaml", "v: 1\n---\nv: 2"),
        (".yaml", "v: {a: 1, a: 2}"),
        (".yaml", "[x,y]: value"),
    ],
)
def test_invalid_documents_are_not_silently_accepted(suffix, data):
    with pytest.raises(ValueError):
        readers.load_data(data, suffix)


def test_yaml_scalar_types_are_portable():
    value = readers.load_data('on: [yes, "true", 1, false, null, 1.25, 2026-12-15, 1e2]', ".yml")
    assert value == {"on": ["yes", "true", 1, False, None, 1.25, "2026-12-15", 100.0]}


def test_never_follow_symlinks(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    original = tmp_path / "elsewhere"
    original.mkdir()
    (original / "data.txt").write_bytes(b"TBD")
    link = root / "link"
    try:
        link.symlink_to(original, target_is_directory=True)
    except OSError as error:
        pytest.skip(f"No symlink support: {error}")
    manifest, docs = sources.discover(root)
    assert docs == {}
    assert manifest["files"][0]["reason"] == "LINK"
    with pytest.raises(ValueError):
        sources.discover(link)


def test_document_and_inventory_limits_are_visible(tmp_path, monkeypatch):
    (tmp_path / "f.md").write_bytes(b"12345")
    monkeypatch.setattr(sources, "_MAX_DOCUMENT", 4)
    manifest, docs = sources.discover(tmp_path)
    assert docs == {}
    assert manifest["files"][0]["reason"] == "DOCUMENT_LIMIT"
    assert manifest["target"]
    monkeypatch.setattr(sources, "_MAX_BYTES", 4)
    manifest, docs = sources.discover(tmp_path)
    assert manifest["files"][0]["reason"] == "BYTE_LIMIT"
    assert manifest["target"] is None
    monkeypatch.setattr(sources, "_MAX_FILES", 0)
    assert sources.discover(tmp_path)[0]["files"][0]["reason"] == "SCAN_LIMIT"


@pytest.mark.skipif(not shutil.which("git"), reason="requires Git")
def test_a03_git_changes_without_filters(tmp_path):
    def git(*args):
        subprocess.run(["git", *args], check=True, cwd=tmp_path)

    git("init", "-q")
    git("config", "user.name", "Example")
    git("config", "user.email", "example@example.org")
    git("config", "core.autocrlf", "false")
    file = tmp_path / "app.py"
    file.write_bytes(b"x = 1\n")
    (tmp_path / ".gitattributes").write_bytes(b"*.py filter=trap\n")
    git("add", ".")
    git("commit", "-qm", "initial")
    git("config", "filter.trap.clean", "echo executed > marker")
    initial, _ = sources.discover(tmp_path)
    assert initial["git"]["dirty"] is False
    file.write_bytes(b"x = 2\n")
    changed, _ = sources.discover(tmp_path)
    assert changed["git"]["commit"] == initial["git"]["commit"]
    assert changed["git"]["changes"] == {"app.py": "modified"}
    assert changed["target"] != initial["target"]
    os.rename(file, tmp_path / "other.py")
    moved, _ = sources.discover(tmp_path)
    assert moved["git"]["changes"] == {"app.py": "deleted", "other.py": "untracked"}
    assert moved["target"] != changed["target"]
    assert not (tmp_path / "marker").exists()


@pytest.mark.parametrize("suffix", [".json", ".yaml"])
def test_decimal_comparison_cannot_lose_precision(suffix):
    assert readers.load_data('{"x": 1.0}', suffix) == {"x": 1.0}
    with pytest.raises(ValueError, match="precision loss"):
        readers.load_data('{"x": 1.0000000000000000001}', suffix)
    with pytest.raises(ValueError):
        readers.load_data('{"x": 1e-1000}', suffix)


def test_markdown_comments_and_indented_samples_do_not_supply_evidence():
    text = (
        "<!--\nOwner: Alice\n# Policy\n-->\n"
        "    [sample](sample.pdf)\n\t# Policy\nOwner: <!--example-->TBD\n"
    )
    headings, findings = readers.text_facts(text, "guide.md", True)
    assert headings == []
    assert findings == [{"path": "guide.md", "line": 7, "kind": "placeholder"}]
    assert [line for _, line in readers.visible_lines(text, True) if line] == ["Owner: TBD"]


@pytest.fixture
def git_repo(tmp_path):
    if not shutil.which("git"):
        pytest.skip("requires Git")
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=repo).decode().strip()

    git("init", "-q")
    git("config", "user.name", "Example")
    git("config", "user.email", "example@example.org")
    git("config", "core.autocrlf", "false")
    (repo / "run.sh").write_bytes(b"echo example\n")
    git("add", "run.sh")
    git("commit", "-qm", "initial")
    return repo, git


def test_shallow_merge_keeps_real_parent_order(tmp_path, git_repo):
    repo, git = git_repo
    base = git("rev-parse", "HEAD")
    assert sources.discover(repo)[0]["git"]["parents"] == []
    git("checkout", "-qb", "candidate")
    git("commit", "--allow-empty", "-qm", "new version")
    candidate = git("rev-parse", "HEAD")
    git("checkout", "-q", "-")
    git("merge", "--no-ff", "-qm", "merge\n\nparent ignored-message-text", "candidate")
    shallow = tmp_path / "shallow"
    # A new clone does not inherit the source repository's local autocrlf.
    git("clone", "-q", "-c", "core.autocrlf=false", "--depth=1", repo.as_uri(), str(shallow))
    assert (shallow / ".git/shallow").is_file()
    info = sources.discover(shallow)[0]["git"]
    assert info["commit"] == git("rev-parse", "HEAD")
    assert info["parents"] == [base, candidate]
    assert info["dirty"] is False
    (shallow / "run.sh").write_bytes(b"echo example\r\n")
    changed = sources.discover(shallow)[0]["git"]
    assert changed["dirty"] is True
    assert changed["changes"] == {"run.sh": "modified"}


@pytest.mark.skipif(os.name != "posix", reason="POSIX owner execute bit")
def test_git_executable_mode_changes_invalidate_lock(tmp_path, git_repo):
    from vicugna_inspector import plans

    repo, git = git_repo
    git("config", "core.filemode", "true")
    script = repo / "run.sh"
    draft = tmp_path / "plan.json"
    draft.write_text(
        json.dumps({"schema": plans.PLAN, "root": "repo", "checks": [], "id": "mode"}),
        encoding="utf-8",
    )
    initial = plans.freeze(draft, tmp_path / "lock.json")
    script.chmod(0o755)
    changed = sources.discover(repo)[0]
    assert changed["target"] != initial["target"]
    assert changed["git"]["dirty"]
    assert changed["git"]["changes"] == {"run.sh": "modified"}
    assert changed["git"]["executables"] == ["run.sh"]
    # The mode must still distinguish targets when an edit already sets the dirty flag.
    script.write_bytes(b"echo changed\n")
    edited = sources.discover(repo)[0]
    script.chmod(0o644)
    assert sources.discover(repo)[0]["target"] != edited["target"]
    git("config", "core.filemode", "false")
    script.write_bytes(b"echo example\n")
    ignored = sources.discover(repo)[0]
    script.chmod(0o755)
    assert sources.discover(repo)[0] == ignored
    assert not ignored["git"]["dirty"]


def test_git_tracked_file_replaced_by_symlink_is_not_clean(git_repo):
    repo, _ = git_repo
    path = repo / "run.sh"
    path.unlink()
    try:
        path.symlink_to("absent")
    except OSError as error:
        pytest.skip(f"No symlink support: {error}")
    manifest, documents = sources.discover(repo)
    assert manifest["git"]["dirty"]
    assert manifest["git"]["changes"] == {"run.sh": "modified"}
    assert "run.sh" not in documents
