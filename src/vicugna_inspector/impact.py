"""Pure package validation and conservative old/new dependency analysis."""

import re
from collections import defaultdict
from itertools import pairwise

from . import rules
from .sources import target_digest


def validate(plan):
    """Package IDs namespace test conditions. Paths stay relative to the whole target."""
    packages = plan.get("packages", [])
    rules._require(isinstance(packages, list), "Expected a package list")
    if not packages:
        return
    ids, roots = set(), []
    for package in packages:
        if not isinstance(package, dict) or set(package) - {"id", "root", "depends_on"}:
            raise ValueError("Invalid package definition")
        name = rules._string(package.get("id"))
        if name in ids or name in (".", "..") or name.strip() != name or "\x00" in name:
            raise ValueError("Package IDs must be unique and cannot use the global scope")
        ids.add(name)
        rules._path(package.get("root"))
        roots.append(package["root"].casefold() + "/")
        paths = package.get("depends_on", [])
        rules._strings(paths)
        for path in paths:
            rules._path(path)
    # The trailing slash distinguishes siblings such as 'app' and 'app2'.
    if any(b.startswith(a) for a, b in pairwise(sorted(roots))):
        raise ValueError("Package roots must not overlap")
    for check in plan.get("checks", []):
        scope = check.get("scope", ".")
        if scope == "." and check.get("rule") == "test":
            raise ValueError("Package tests require an explicit package scope")
        if not isinstance(scope, str) or (scope != "." and scope not in ids):
            raise ValueError("Undefined package scope")


def _snapshot(manifest):
    if not isinstance(manifest, dict) or not manifest.get("target"):
        raise ValueError("Unknown target")
    if not isinstance(manifest["files"], list) or not isinstance(manifest["findings"], list):
        raise TypeError("Invalid file or reference list")
    files, excluded, refs = {}, set(), set()
    seen = set()
    git = manifest.get("git") or {}
    executables = set(git.get("executables", []))
    unknown_link = False
    for item in manifest["files"]:
        path = item["path"]
        if not isinstance(path, str) or path in seen:
            raise ValueError("Ambiguous manifest path")
        seen.add(path)
        status = item["status"]
        if status == "excluded":
            excluded.add(path)
        elif status != "missing":
            if status not in ("parsed", "partial", "unreadable", "unsupported"):
                raise ValueError("Unknown reader state")
            digest = item["sha256"]
            if not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest):
                raise ValueError("Invalid file hash")
            files[path] = (
                digest,
                status,
                item.get("size"),
                item.get("reason"),
                path in executables,
            )
    for finding in manifest["findings"]:
        if finding["kind"] == "placeholder":
            continue
        if finding["kind"] != "reference" or finding["status"] in ("out_of_scope", "external"):
            unknown_link = True
            continue
        source, target = finding["path"], finding["resolved"]
        if (
            source not in files
            or not isinstance(target, str)
            or not target
            or (target in files) != (finding["status"] == "present")
            or finding["status"] not in ("present", "missing")
        ):
            raise ValueError("Invalid reference")
        refs.add((source, target))
    scope = (
        manifest.get("include"),
        manifest.get("exclude"),
        manifest.get("single"),
        git.get("repository"),
        git.get("prefix"),
        excluded,
    )
    return files, refs, scope, unknown_link


def _moves(old, new, deleted, added):
    def by_hash(paths, inventory):
        groups = defaultdict(list)
        for path in paths:
            digest = inventory[path][0]
            if digest:
                groups[digest].append(path)
        return groups

    sources, destinations = by_hash(deleted, old), by_hash(added, new)
    return sorted(
        [
            {"from": paths[0], "to": destinations[key][0]}
            for key, paths in sources.items()
            if len(paths) == 1 and len(destinations[key]) == 1
        ],
        key=lambda pair: pair["from"],
    )


def _closure(seeds, edges):
    seen = set(seeds)
    pending = list(seen)
    while pending:
        for other in edges.get(pending.pop(), ()):
            if other not in seen:
                seen.add(other)
                pending.append(other)
    return seen


def _owners(packages, old, new):
    """Resolve directory membership and explicitly declared shared files."""
    owners = defaultdict(set)
    roots = {}
    for package in packages:
        if "depends_on" not in package:
            return None
        name = package["id"]
        roots[package["root"]] = name
        for path in package["depends_on"]:
            if path not in new or path not in old:
                return None
            owners[path].add(name)
    for inventory in (old, new):
        present = set()
        for path in inventory:
            parent = path
            while "/" in parent:
                parent = parent.rpartition("/")[0]
                if parent in roots:
                    owners[path].add(roots[parent])
                    present.add(parent)
                    break
        if present != roots.keys():
            return None
    return owners


def analyze(plan, manifest, previous, plan_hash, ruleset):
    """Never authorize evidence reuse. Return affected files and the reasoning for scope."""
    packages = plan.get("packages", [])
    dependencies = {p["id"]: sorted(p.get("depends_on", [])) for p in packages}
    result = {
        "mode": "full",
        "reason": "NO_BASELINE",
        "added": [],
        "modified": [],
        "deleted": [],
        "moved": [],
        "affected": [],
        "packages": sorted(dependencies),
        "dependencies": dependencies,
    }

    def full(reason):
        return {**result, "reason": reason}

    try:
        new, refs, scope, unknown_link = _snapshot(manifest)
        result["affected"] = sorted(new)
        if previous is None:
            return result
        before = previous["manifest"]
        old, old_refs, old_scope, old_unknown_link = _snapshot(before)
        if previous.get("shared") or previous.get("target", before["target"]) != before["target"]:
            return full("INVALID_BASELINE")
        added = new.keys() - old.keys()
        deleted = old.keys() - new.keys()
        modified = {p for p in old.keys() & new.keys() if old[p] != new[p]}
        result.update(
            added=sorted(added),
            modified=sorted(modified),
            deleted=sorted(deleted),
            moved=_moves(old, new, deleted, added),
            affected=sorted(old.keys() | new.keys()),
        )
    except (AttributeError, KeyError, TypeError, ValueError):
        return full("INVALID_BASELINE")

    if previous.get("ruleset") != ruleset:
        return full("RULESET_CHANGED")
    if (
        not isinstance(manifest.get("reader"), str)
        or not manifest["reader"]
        or before.get("reader") != manifest["reader"]
    ):
        return full("READER_CHANGED")
    if previous.get("plan_hash") != plan_hash:
        return full("PLAN_CHANGED")
    if scope != old_scope:
        return full("SCOPE_CHANGED")
    try:
        if target_digest(before) != before["target"]:
            return full("INVALID_BASELINE")
    except (TypeError, KeyError, ValueError):
        return full("INVALID_BASELINE")
    if (
        unknown_link
        or old_unknown_link
        or any(
            metadata[1] in ("partial", "unreadable")
            for files in (old, new)
            for metadata in files.values()
        )
    ):
        return full("UNKNOWN_DEPENDENCY")

    forward, reverse = defaultdict(set), defaultdict(set)
    for source, target in old_refs | refs:
        forward[source].add(target)
        reverse[target].add(source)
    changed = added | deleted | modified
    # Both graphs matter when a referring file changes its destination or disappears.
    changed.update(source for source, _ in refs ^ old_refs)
    affected = _closure(changed, reverse)
    impacted = set()
    if any((new.get(p) or old[p])[1] != "parsed" for p in changed):
        return full("UNKNOWN_DEPENDENCY")
    if packages:
        owners = _owners(packages, old, new)
        if owners is None or not changed <= _closure(owners, forward):
            return full("UNKNOWN_DEPENDENCY")
        for path in affected:
            impacted.update(owners.get(path, ()))
    return {
        **result,
        "mode": "incremental",
        "reason": "INCREMENTAL",
        "affected": sorted(affected),
        "packages": sorted(impacted),
    }
