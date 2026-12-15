"""Inspect this release's wheel and sdist in memory. Never install their contents."""

import argparse
import base64
import csv
import hashlib
import json
import re
import stat
import tarfile
import tomllib
import zipfile
from email.parser import BytesHeaderParser
from importlib import metadata
from pathlib import Path, PureWindowsPath

ROOT = Path(__file__).resolve().parents[1]
NAME = "vicugna-inspector"
PACKAGE = "vicugna_inspector"
ENTRY = f"[console_scripts]\n{NAME} = {PACKAGE}.cli:main"
MIT_SHA256 = "7d6e4769e242648f8219127a70c01ab721426d7bb19dbb032a046c1fc7523f67"
RUNTIME = {"PyYAML", "defusedxml", "pypdf"}
SENSITIVE = re.compile(
    rb"-----BEGIN (?:[A-Z0-9]+ )?PRIVATE KEY-----|gh[pousr]_[A-Za-z0-9]{32,}"
    rb"|github_pat_[A-Za-z0-9_]{50,}|AKIA[0-9A-Z]{16}"
    rb"|https?://[^\s/:]+:[^\s/@]+@|Authorization: *(?:Basic|Bearer) +[A-Za-z0-9_.-]{16,}"
    rb"|/(?:home|Users|workspace)/[^/\s]+/",
    re.IGNORECASE,
)
PRIVATE_NAMES = {
    "private",
    "internal",
    "secrets",
    "credentials",
    "report.json",
    "report.html",
    "plan.lock.json",
    "node_modules",
    "dist",
    "build",
    "__pycache__",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def normalized(text):
    return "\n".join(line.rstrip() for line in text.strip().splitlines())


def licenses(project, root):
    license_bytes = (root / "LICENSE").read_bytes().replace(b"\r\n", b"\n")
    require(hashlib.sha256(license_bytes).hexdigest() == MIT_SHA256, "Unexpected root MIT license")
    notice = normalized((root / "NOTICE.md").read_text(encoding="utf-8"))
    dependencies = {re.split(r"[<>=!~ ]", entry, 1)[0] for entry in project["dependencies"]}
    require(dependencies == RUNTIME, "Review changed runtime dependencies")
    for name in sorted(dependencies):
        dist = metadata.distribution(name)
        title = f"## {name} {dist.version} ("
        require(title in notice, f"Review installed {name} version in NOTICE.md")
        section = notice.split(title, 1)[1].split("\n## ", 1)[0]
        texts = [p.read_text(encoding="utf-8") for p in dist.files or [] if p.name == "LICENSE"]
        require(
            texts and all(normalized(t) and normalized(t) in section for t in texts),
            f"Missing or changed license for {name}",
        )


def safe_name(name):
    require(
        not PureWindowsPath(name).drive
        and "\\" not in name
        and ":" not in name
        and all(
            component and not component.startswith(".") and component.lower() not in PRIVATE_NAMES
            for component in name.split("/")
        ),
        "Unsafe or private distribution path",
    )


def unpack(path, is_wheel, prefix):
    """Check each path before reading it. No extraction to the filesystem."""
    files = {}
    seen = set()
    total = 0
    with zipfile.ZipFile(path) if is_wheel else tarfile.open(path, "r:gz") as package:
        for entry in package.infolist() if is_wheel else package:
            if is_wheel:
                kind = stat.S_IFMT(entry.external_attr >> 16)
                require(
                    kind in (0, stat.S_IFREG, stat.S_IFDIR) and not entry.flag_bits & 1,
                    "Unsafe wheel member",
                )
                directory, size, name = entry.is_dir(), entry.file_size, entry.filename
                require(entry.orig_filename == name, "Invalid ZIP name")
            else:
                require(entry.isfile() or entry.isdir(), "Unsafe sdist member")
                directory, size, name = entry.isdir(), entry.size, entry.name
            name = name.removesuffix("/")
            safe_name(name)
            key = name.casefold()
            require(key not in seen, "Duplicate distribution path")
            seen.add(key)
            total += size
            require(
                len(seen) <= 2048 and 0 <= size <= 8 * 1024**2 and total <= 64 * 1024**2,
                "Oversized distribution",
            )
            if not is_wheel:
                base, _, name = name.partition("/")
                require(base == prefix, "Wrong sdist root")
            if directory:
                continue
            with package.open(entry) if is_wheel else package.extractfile(entry) as stream:
                data = stream.read(size + 1)
            require(
                len(data) == size and not SENSITIVE.search(data),
                "Truncated file or possible sensitive content",
            )
            files[name] = data
    return files


def inventory(root):
    """Only declared public source areas and formats may enter an sdist."""
    public = {
        "LICENSE",
        "NOTICE.md",
        "README.md",
        "CONTRIBUTING.md",
        "MANIFEST.in",
        "pyproject.toml",
    }
    for pattern in (
        "src/vicugna_inspector/*.py",
        "src/vicugna_inspector/*.css",
        "src/vicugna_inspector/schemas/*.json",
        "docs/**/*.md",
        "docs/screenshots/*.png",
        "tools/*.py",
        "tests/**/*.py",
        "tests/fixtures/**/*.json",
        "examples/**/*.mjs",
        "examples/**/*.py",
        "examples/**/*.yaml",
        "examples/**/*.xml",
        "examples/**/*.md",
        "examples/**/*.json",
    ):
        public.update(p.relative_to(root).as_posix() for p in root.glob(pattern) if p.is_file())
    return public


def verify_record(files, record):
    recorded = set()
    for name, digest, size in csv.reader(files[record].decode("utf-8").splitlines()):
        require(name in files and name not in recorded, "Invalid wheel RECORD path")
        recorded.add(name)
        if name == record:
            require(not digest and not size, "Unexpected RECORD self-reference")
            continue
        data = files[name]
        expected = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
        require(digest == "sha256=" + expected and size == str(len(data)), "Wheel RECORD mismatch")
    require(recorded == files.keys(), "Incomplete wheel RECORD")


def expected_dependencies(project):
    # These dependencies use plain names and numeric PEP 440 constraints.
    # Require a review if packaging starts using extras, URLs or markers.
    def canonical(item):
        match = re.fullmatch(r"([a-zA-Z0-9_.-]+)([<>=!~.,0-9]+)", item)
        require(match, "Review dependency notation")
        return match[1] + ",".join(sorted(match[2].split(",")))

    required = [canonical(d) for d in project["dependencies"]]
    dev = [canonical(d) for d in project["optional-dependencies"]["dev"]]
    return required, dev


def verify_metadata(raw, version, readme, required, dev):
    headers = BytesHeaderParser().parsebytes(raw)
    for name, value in {"Name": NAME, "Version": version, "License-Expression": "MIT"}.items():
        require(headers.get_all(name) == [value], f"Wrong {name} metadata")
    require(
        sorted(headers.get_all("License-File", [])) == ["LICENSE", "NOTICE.md"],
        "Wrong license files",
    )
    expected = required + [f'{item}; extra == "dev"' for item in dev]
    require(
        sorted(headers.get_all("Requires-Dist", [])) == sorted(expected), "Unexpected dependencies"
    )
    body = raw.replace(b"\r\n", b"\n").partition(b"\n\n")[2].strip()
    require(
        body.startswith(b"# Vicugna Inspector\n")
        and body == readme.replace(b"\r\n", b"\n").strip(),
        "Product name or README mismatch",
    )


def verify(root, wheel, sdist):
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    version = project["version"]
    require(
        project["name"] == NAME
        and project["license"] == "MIT"
        and project["scripts"] == {NAME: PACKAGE + ".cli:main"},
        "Wrong project name, license or CLI",
    )
    licenses(project, root)
    prefix = f"{PACKAGE}-{version}"
    require(
        wheel.name == prefix + "-py3-none-any.whl" and sdist.name == prefix + ".tar.gz",
        "Unexpected artifact filename",
    )
    wh = unpack(wheel, True, prefix)
    sd = unpack(sdist, False, prefix)
    info = prefix + ".dist-info/"
    egg = f"src/{PACKAGE}.egg-info/"
    public = inventory(root)
    package = {name[4:] for name in public if name.startswith(f"src/{PACKAGE}/")}
    require(
        wh.keys()
        == package
        | {
            info + key
            for key in (
                "METADATA",
                "WHEEL",
                "RECORD",
                "entry_points.txt",
                "top_level.txt",
                "licenses/LICENSE",
                "licenses/NOTICE.md",
            )
        },
        "Missing or unexpected wheel files",
    )
    require(
        sd.keys()
        == public
        | {"PKG-INFO", "setup.cfg"}
        | {
            egg + key
            for key in (
                "PKG-INFO",
                "SOURCES.txt",
                "dependency_links.txt",
                "entry_points.txt",
                "requires.txt",
                "top_level.txt",
            )
        },
        "Missing or unexpected sdist files",
    )
    for name in public:
        require(sd[name] == (root / name).read_bytes(), "Distribution differs from source")
    for name in package:
        require(wh[name] == sd["src/" + name], "Wheel differs from source")
    for name in ("LICENSE", "NOTICE.md"):
        require(wh[info + "licenses/" + name] == sd[name], "License file mismatch")
    for files, folder in ((wh, info), (sd, egg)):
        require(
            files[folder + "entry_points.txt"].decode().strip() == ENTRY, "CLI entry point mismatch"
        )
        require(
            files[folder + "top_level.txt"].decode().strip() == PACKAGE, "Package name mismatch"
        )
    required, dev = expected_dependencies(project)
    expected = required + ["", "[dev]", *dev]
    require(
        sd[egg + "requires.txt"].decode().splitlines() == expected, "Unexpected sdist dependencies"
    )
    require(
        normalized(sd["setup.cfg"].decode()) == "[egg_info]\ntag_build =\ntag_date = 0",
        "Unexpected generated setup.cfg",
    )
    wheel_meta = BytesHeaderParser().parsebytes(wh[info + "WHEEL"])
    require(
        wheel_meta.get_all("Tag") == ["py3-none-any"]
        and wheel_meta.get_all("Root-Is-Purelib") == ["true"],
        "Expected a pure Python wheel",
    )
    for data in (wh[info + "METADATA"], sd["PKG-INFO"], sd[egg + "PKG-INFO"]):
        verify_metadata(data, version, sd["README.md"], required, dev)
    require(
        set(sd[egg + "SOURCES.txt"].decode().splitlines()) == sd.keys() - {"PKG-INFO", "setup.cfg"},
        "sdist source manifest mismatch",
    )
    require(not sd[egg + "dependency_links.txt"].strip(), "Unexpected dependency links")
    verify_record(wh, info + "RECORD")
    return {
        "name": NAME,
        "version": version,
        "files": {wheel.name: len(wh), sdist.name: len(sd)},
        "sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (wheel, sdist)},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, nargs="?", default=ROOT / "dist")
    parser.add_argument("--wheel", type=Path)
    parser.add_argument("--sdist", type=Path)
    args = parser.parse_args()
    if bool(args.wheel) != bool(args.sdist):
        parser.error("Provide both --wheel and --sdist")
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"][
        "version"
    ]
    prefix = f"{PACKAGE}-{version}"
    try:
        result = verify(
            ROOT,
            args.wheel or args.directory / (prefix + "-py3-none-any.whl"),
            args.sdist or args.directory / (prefix + ".tar.gz"),
        )
    except (
        ValueError,
        OSError,
        KeyError,
        zipfile.BadZipFile,
        tarfile.TarError,
        metadata.PackageNotFoundError,
    ) as exc:
        parser.exit(1, f"Distribution verification failed ({type(exc).__name__}): {exc}\n")
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
