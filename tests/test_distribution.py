"""A32 verifier tests on local synthetic archives. No package build or Git required."""

import base64
import hashlib
import importlib.util
import io
import tarfile
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "verify_distribution", ROOT / "tools/verify_distribution.py"
)
verifier = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verifier)
PREFIX = "vicugna_inspector-0.4.0"
INFO = PREFIX + ".dist-info/"
EGG = "src/vicugna_inspector.egg-info/"
CLI = b"[console_scripts]\nvicugna-inspector = vicugna_inspector.cli:main\n"


@pytest.fixture
def source(tmp_path, monkeypatch):
    project = b"""[project]
name = "vicugna-inspector"
version = "0.4.0"
license = "MIT"
dependencies = ["PyYAML>=6", "defusedxml>=0.7", "pypdf>=6"]

[project.scripts]
vicugna-inspector = "vicugna_inspector.cli:main"

[project.optional-dependencies]
dev = ["pytest>=8"]
"""
    path = tmp_path / "licenses" / "LICENSE"
    path.parent.mkdir()
    path.write_bytes(b"sample terms  \n")
    monkeypatch.setattr(
        verifier.metadata, "distribution", lambda _: SimpleNamespace(version="1", files=[path])
    )
    files = {
        "LICENSE": (ROOT / "LICENSE").read_bytes(),
        "NOTICE.md": b"## PyYAML 1 (MIT)\nsample terms\n## pypdf 1 (BSD)\nsample terms\n## defusedxml 1 (PSFL)\nsample terms\n",
        "pyproject.toml": project,
        "MANIFEST.in": b"",
        "CONTRIBUTING.md": b"",
        "README.md": b"# Vicugna Inspector\n\nLocal example\n",
        "src/vicugna_inspector/cli.py": b"def main(): pass\n",
    }
    for name, data in files.items():
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    return files


def archives(root, source, *, wheel_patch=None, sdist_patch=None):
    metadata = b"""Name: vicugna-inspector
Version: 0.4.0
License-Expression: MIT
License-File: LICENSE
License-File: NOTICE.md
Requires-Dist: PyYAML>=6
Requires-Dist: defusedxml>=0.7
Requires-Dist: pypdf>=6
Requires-Dist: pytest>=8; extra == "dev"

""" + source["README.md"]
    files = {
        INFO + "METADATA": metadata,
        INFO + "WHEEL": b"Root-Is-Purelib: true\nTag: py3-none-any\n",
        INFO + "entry_points.txt": CLI,
        INFO + "top_level.txt": b"vicugna_inspector",
        INFO + "licenses/LICENSE": source["LICENSE"],
        INFO + "licenses/NOTICE.md": source["NOTICE.md"],
        "vicugna_inspector/cli.py": source["src/vicugna_inspector/cli.py"],
    }
    rows = []
    for name, data in files.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
        rows.append(f"{name},sha256={digest},{len(data)}")
    rows.append(INFO + "RECORD,,")
    files[INFO + "RECORD"] = "\n".join(rows).encode()
    wheel = root / (PREFIX + "-py3-none-any.whl")
    with zipfile.ZipFile(wheel, "w") as z:
        for name, data in (files | (wheel_patch or {})).items():
            z.writestr(name, data)
    sd = {
        **source,
        EGG + "entry_points.txt": CLI,
        EGG + "top_level.txt": b"vicugna_inspector",
        EGG + "PKG-INFO": metadata,
        EGG + "dependency_links.txt": b"\n",
        EGG + "requires.txt": b"PyYAML>=6\ndefusedxml>=0.7\npypdf>=6\n\n[dev]\npytest>=8\n",
    }
    sd[EGG + "SOURCES.txt"] = "\n".join([*sd, EGG + "SOURCES.txt"]).encode()
    sd["PKG-INFO"] = metadata
    sd["setup.cfg"] = b"[egg_info]\ntag_build = \ntag_date = 0\n"
    sdist = root / (PREFIX + ".tar.gz")
    with tarfile.open(sdist, "w:gz") as archive:
        for name, data in (sd | (sdist_patch or {})).items():
            item = tarfile.TarInfo(f"{PREFIX}/{name}")
            item.size = len(data)
            archive.addfile(item, io.BytesIO(data))
    return wheel, sdist


def test_valid_pair(tmp_path, source):
    wheel, sdist = archives(tmp_path, source)
    result = verifier.verify(tmp_path, wheel, sdist)
    assert result["name"] == "vicugna-inspector" and result["version"] == "0.4.0"
    assert result["files"] == {wheel.name: 8, sdist.name: 15}
    assert result["sha256"][wheel.name] == hashlib.sha256(wheel.read_bytes()).hexdigest()


@pytest.mark.parametrize(
    "patch,issue",
    [
        ({"wheel_patch": {INFO + "licenses/LICENSE": b"MIT"}}, "License file"),
        ({"wheel_patch": {INFO + "licenses/NOTICE.md": b""}}, "License file"),
        ({"wheel_patch": {INFO + "entry_points.txt": b"other"}}, "CLI entry point"),
        ({"wheel_patch": {INFO + "METADATA": b"Name: other"}}, "Name metadata"),
        ({"wheel_patch": {INFO + "RECORD": b""}}, "RECORD"),
        ({"wheel_patch": {"extra.py": b""}}, "unexpected wheel"),
        ({"sdist_patch": {"00_input/README.md": b"original"}}, "unexpected sdist"),
        ({"sdist_patch": {"../hidden.py": b""}}, "Unsafe"),
        ({"sdist_patch": {"report.json": b"{}"}}, "Unsafe"),
        ({"sdist_patch": {"README.md": b"ghp_" + b"x" * 36}}, "sensitive"),
        ({"sdist_patch": {"setup.cfg": b"[options]"}}, "setup.cfg"),
    ],
)
def test_bad_archives_rejected(tmp_path, source, patch, issue):
    with pytest.raises(ValueError, match=issue):
        verifier.verify(tmp_path, *archives(tmp_path, source, **patch))


def test_dependency_license_changed(tmp_path, source):
    (tmp_path / "licenses/LICENSE").write_text("new terms", encoding="utf-8")
    with pytest.raises(ValueError, match="license for"):
        verifier.verify(tmp_path, *archives(tmp_path, source))
