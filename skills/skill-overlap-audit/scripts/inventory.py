#!/usr/bin/env python3
"""Read-only inventory of local Agent Skills."""

import argparse
import itertools
import json
import os
import re
import sys
from urllib.parse import unquote, urlsplit
from pathlib import Path


MAX_FILE_BYTES = 256 * 1024
MAX_SKILL_BYTES = 1024 * 1024
MAX_CANDIDATE_PAIRS = 200
SKIP_DIRS = {
    ".git",
    "node_modules",
    "vendor",
    "__pycache__",
    ".venv",
    "venv",
}
MARKDOWN_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
FRONTMATTER_RE = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.S)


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


def _is_within(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def _kind(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in {".md", ".mdx"}:
        return "markdown"
    if suffix in {".py", ".sh", ".bash", ".js", ".ts", ".rb", ".go", ".rs"}:
        return "script"
    if suffix in {".yaml", ".yml", ".json", ".toml", ".ini", ".cfg", ".conf", ".xml"}:
        return "config"
    return "text"


def _extract_frontmatter(
    text: str, skill_path: Path
) -> tuple[str | None, str | None, str | None, list[dict]]:
    match = FRONTMATTER_RE.match(text)
    if not match:
        return None, None, None, [{
            "path": str(skill_path),
            "message": "malformed or missing SKILL.md frontmatter",
        }]
    raw = match.group(1)
    name = None
    description = None
    lines = raw.splitlines()
    for index, line in enumerate(lines):
        name_match = re.match(r"^name:\s*(.*?)\s*$", line)
        if name_match:
            name = name_match.group(1).strip("'\"") or None
        desc_match = re.match(r"^description:\s*(.*)$", line)
        if not desc_match:
            continue
        value = desc_match.group(1).strip()
        if value in {">", "|", ">-", "|-"}:
            block = []
            for following in lines[index + 1:]:
                if following and not following[0].isspace():
                    break
                block.append(following.strip())
            description = " ".join(part for part in block if part) or None
        else:
            description = value.strip("'\"") or None
    return raw, name, description, []


def _markdown_link_diagnostics(path: Path, text: str, root: Path) -> list[dict]:
    diagnostics = []
    for match in MARKDOWN_LINK_RE.finditer(text):
        target = match.group(1).strip().split()[0].strip("<>")
        parsed = urlsplit(target)
        if parsed.scheme or target.startswith("#") or not parsed.path:
            continue
        destination = (path.parent / unquote(parsed.path)).resolve(strict=False)
        if not _is_within(destination, root):
            diagnostics.append({
                "path": str(path),
                "message": f"reference outside skill root skipped: {target}",
            })
        elif not destination.exists():
            diagnostics.append({
                "path": str(path),
                "message": f"referenced file not found: {target}",
            })
    return diagnostics


def collect_skill(skill_dir: Path) -> tuple[dict, list[dict]]:
    """Read bounded text files in a skill without executing their contents."""
    root = skill_dir.resolve(strict=False)
    skill_file = root / "SKILL.md"
    diagnostics = []
    records = []
    total_bytes = 0

    def walk_error(exc):
        diagnostics.append({
            "path": str(getattr(exc, "filename", root)),
            "message": f"cannot read skill content: {exc}",
        })

    file_paths = []
    for current, dirs, filenames in os.walk(root, topdown=True, followlinks=False, onerror=walk_error):
        current_path = Path(current)
        kept_dirs = []
        for dirname in sorted(dirs):
            child = current_path / dirname
            if dirname in SKIP_DIRS:
                diagnostics.append({
                    "path": str(child),
                    "message": f"excluded dependency/cache directory skipped: {dirname}",
                })
            elif child.is_symlink():
                diagnostics.append({
                    "path": str(child),
                    "message": "directory symlink skipped",
                })
            else:
                kept_dirs.append(dirname)
        dirs[:] = kept_dirs
        for filename in filenames:
            path = current_path / filename
            resolved = path.resolve(strict=False)
            if not _is_within(resolved, root):
                diagnostics.append({
                    "path": str(path),
                    "message": "file symlink outside skill root skipped",
                })
                continue
            file_paths.append(path)

    file_paths.sort(key=lambda path: (path != skill_file, path.relative_to(root).as_posix().casefold()))
    for path in file_paths:
        relative = path.relative_to(root).as_posix()
        try:
            size = path.stat().st_size
        except OSError as exc:
            diagnostics.append({"path": str(path), "message": f"cannot stat file: {exc}"})
            continue
        if size > MAX_FILE_BYTES:
            read_limit = MAX_FILE_BYTES
        else:
            read_limit = size
        available = max(0, MAX_SKILL_BYTES - total_bytes)
        allowed = min(read_limit, available)
        truncated = size > allowed
        try:
            with path.open("rb") as stream:
                raw_bytes = stream.read(allowed + 1 if allowed < size else allowed)
        except OSError as exc:
            diagnostics.append({"path": str(path), "message": f"cannot read file: {exc}"})
            continue
        if b"\x00" in raw_bytes:
            diagnostics.append({"path": str(path), "message": "binary file skipped"})
            continue
        content_bytes = raw_bytes[:allowed]
        try:
            content = content_bytes.decode("utf-8")
        except UnicodeDecodeError:
            diagnostics.append({
                "path": str(path),
                "message": "binary or non-UTF-8 file skipped",
            })
            continue
        if size > MAX_FILE_BYTES:
            diagnostics.append({
                "path": str(path),
                "message": f"file size limit reached ({MAX_FILE_BYTES} bytes)",
            })
        if size > allowed and allowed == MAX_SKILL_BYTES - total_bytes:
            diagnostics.append({
                "path": str(path),
                "message": f"skill size limit reached ({MAX_SKILL_BYTES} bytes)",
            })
        record = {
            "relative_path": relative,
            "kind": _kind(path),
            "content": content,
            "truncated": truncated,
        }
        records.append(record)
        total_bytes += len(content_bytes)
        if path.suffix.lower() in {".md", ".mdx"}:
            diagnostics.extend(_markdown_link_diagnostics(path, content, root))

    skill_md = next((record["content"] for record in records
                     if record["relative_path"] == "SKILL.md"), "")
    frontmatter, name, description, frontmatter_diagnostics = _extract_frontmatter(
        skill_md, skill_file)
    diagnostics.extend(frontmatter_diagnostics)
    skill = {
        "name": name or root.name,
        "path": str(root),
        "frontmatter": frontmatter,
        "description": description,
        "files": records,
    }
    diagnostics.sort(key=lambda item: (item["path"], item["message"]))
    return skill, diagnostics


def build_inventory(roots: list[dict], skills: list[dict]) -> dict:
    """Collect all discovered skill contents into the versioned JSON shape."""
    collected = []
    diagnostics = []
    for discovered in skills:
        skill, skill_diagnostics = collect_skill(Path(discovered["path"]))
        skill["sources"] = discovered.get("sources", [])
        collected.append(skill)
        diagnostics.extend(skill_diagnostics)
    collected.sort(key=lambda skill: (skill["name"].casefold(), skill["path"]))
    diagnostics.sort(key=lambda item: (item["path"], item["message"]))
    return {
        "schema_version": 1,
        "roots": roots,
        "skills": collected,
        "diagnostics": diagnostics,
    }


def _candidate_terms(skill: dict) -> set[str]:
    parts = [skill.get("name", ""), skill.get("description", ""),
             skill.get("frontmatter", "")]
    for record in skill.get("files", []):
        if record.get("relative_path") == "SKILL.md":
            parts.append(record.get("content", ""))
    text = "\n".join(parts).casefold()
    terms = set(re.findall(r"[a-z0-9]+(?:[._+#-][a-z0-9]+)*", text))
    for phrase in re.findall(r"[\u3400-\u9fff]+", text):
        if len(phrase) == 1:
            terms.add(phrase)
        else:
            terms.update(phrase[i:i + 2] for i in range(len(phrase) - 1))
    return terms


def candidate_pairs(skills: list[dict], limit: int = 200) -> list[dict]:
    """Rank lexical candidates; this is not semantic overlap or probability."""
    ranked = []
    ordered = sorted(skills, key=lambda skill: (
        skill.get("name", "").casefold(), skill.get("path", "")))
    terms = [_candidate_terms(skill) for skill in ordered]
    for left_index, right_index in itertools.combinations(range(len(ordered)), 2):
        shared = terms[left_index] & terms[right_index]
        if not shared:
            continue
        union = terms[left_index] | terms[right_index]
        score = round(len(shared) / len(union), 4) if union else 0.0
        if score <= 0:
            continue
        left, right = ordered[left_index], ordered[right_index]
        ranked.append({
            "skill_a": left["path"],
            "skill_b": right["path"],
            "lexical_score": score,
            "signals": sorted(shared)[:12],
        })
    ranked.sort(key=lambda pair: (
        -pair["lexical_score"], pair["skill_a"], pair["skill_b"]))
    return ranked[:max(0, limit)]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Build a read-only JSON inventory of discoverable Agent Skills.")
    parser.add_argument("--root", action="append", default=[], metavar="PATH",
                        help="additional skill root (repeatable)")
    parser.add_argument("--cwd", type=Path, default=Path.cwd(),
                        help="project directory to inspect (default: current directory)")
    parser.add_argument("--home", type=Path, default=Path.home(),
                        help="user home to inspect (default: current home)")
    parser.add_argument("--output", type=Path,
                        help="write JSON here instead of stdout")
    parser.add_argument("--force", action="store_true",
                        help="allow replacing an existing --output file")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    roots = discover_roots(args.home, args.cwd, [Path(root) for root in args.root])
    discovered, discovery_diagnostics = discover_skills(roots)
    inventory = build_inventory(roots, discovered)
    inventory["diagnostics"].extend(discovery_diagnostics)
    inventory["diagnostics"].sort(
        key=lambda item: (item.get("path", ""), item.get("message", "")))

    all_candidates = candidate_pairs(inventory["skills"], limit=10**9)
    inventory["candidate_pairs"] = all_candidates[:MAX_CANDIDATE_PAIRS]
    omitted = len(all_candidates) - len(inventory["candidate_pairs"])
    if omitted:
        inventory["diagnostics"].append({
            "path": "",
            "message": f"{omitted} candidate pairs omitted by the {MAX_CANDIDATE_PAIRS}-pair limit",
        })

    payload = json.dumps(inventory, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        output = args.output.expanduser().resolve(strict=False)
        if output.exists() and not args.force:
            print(f"error: output already exists: {output} (use --force to replace)",
                  file=sys.stderr)
            return 1
        try:
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(payload, encoding="utf-8")
        except OSError as exc:
            print(f"error: cannot write output {output}: {exc}", file=sys.stderr)
            return 1
    else:
        sys.stdout.write(payload)
    return 0


if __name__ == "__main__":
    sys.exit(main())
