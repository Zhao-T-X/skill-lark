#!/usr/bin/env python3
"""Read-only inventory of local Agent Skills."""

from pathlib import Path


USER_ROOTS = (
    Path(".agents/skills"),
    Path(".claude/skills"),
    Path(".cursor/skills"),
    Path(".windsurf/skills"),
    Path(".opencode/skills"),
)
PROJECT_ROOTS = USER_ROOTS


def _canonical(path: Path) -> Path:
    return path.expanduser().resolve(strict=False)


def discover_roots(
    home: Path, cwd: Path, extra_roots: list[Path]
) -> list[dict]:
    """Return existing known roots and all explicitly requested roots."""
    candidates = []
    for relative in USER_ROOTS:
        candidates.append((home / relative, "user"))
    candidates.append((home / ".config" / "opencode" / "skill", "user"))
    for relative in PROJECT_ROOTS:
        candidates.append((cwd / relative, "project"))
    candidates.extend((Path(root), "explicit") for root in extra_roots)

    roots = []
    seen = set()
    for path, scope in candidates:
        canonical = _canonical(path)
        key = (str(canonical), scope)
        if key in seen:
            continue
        if scope != "explicit" and not canonical.is_dir():
            continue
        seen.add(key)
        roots.append({"path": str(canonical), "scope": scope})
    return sorted(roots, key=lambda root: (root["path"], root["scope"]))


def discover_skills(roots: list[dict]) -> tuple[list[dict], list[dict]]:
    """Find immediate skill children and deduplicate resolved skill paths."""
    by_path = {}
    diagnostics = []
    for root in roots:
        root_path = Path(root["path"])
        if not root_path.exists():
            diagnostics.append({
                "path": str(root_path),
                "message": "root not found",
                "scope": root.get("scope", "unknown"),
            })
            continue
        if not root_path.is_dir():
            diagnostics.append({
                "path": str(root_path),
                "message": "root is not a directory",
                "scope": root.get("scope", "unknown"),
            })
            continue
        try:
            children = sorted(root_path.iterdir(), key=lambda path: path.name.casefold())
        except OSError as exc:
            diagnostics.append({
                "path": str(root_path),
                "message": f"cannot read root: {exc}",
                "scope": root.get("scope", "unknown"),
            })
            continue
        for child in children:
            try:
                if not child.is_dir() or not (child / "SKILL.md").is_file():
                    continue
                canonical = _canonical(child)
            except OSError as exc:
                diagnostics.append({
                    "path": str(child),
                    "message": f"cannot inspect skill directory: {exc}",
                    "scope": root.get("scope", "unknown"),
                })
                continue
            key = str(canonical)
            skill = by_path.setdefault(key, {
                "path": key,
                "name": child.name,
                "sources": [],
            })
            source = {
                "path": str(child),
                "scope": root.get("scope", "unknown"),
            }
            if source not in skill["sources"]:
                skill["sources"].append(source)

    skills = sorted(by_path.values(), key=lambda skill: (skill["name"].casefold(), skill["path"]))
    for skill in skills:
        skill["sources"].sort(key=lambda source: (source["scope"], source["path"]))
    diagnostics.sort(key=lambda item: (item["path"], item["message"]))
    return skills, diagnostics
