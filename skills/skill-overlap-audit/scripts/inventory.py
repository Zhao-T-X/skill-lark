#!/usr/bin/env python3
"""Read-only inventory of local Agent Skills."""

from __future__ import annotations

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
MAX_SKILLS = 500
MAX_FILES_PER_SKILL = 200
MAX_TOTAL_FILES = 5000
MAX_TOTAL_BYTES = 16 * 1024 * 1024
MAX_CANDIDATE_PAIRS = 200
MAX_CANDIDATE_EVALUATIONS = 100_000
SKIP_DIRS = {
    ".git",
    "node_modules",
    "vendor",
    "__pycache__",
    ".venv",
    "venv",
}
SKIP_SENSITIVE_DIRS = {
    ".aws",
    ".ssh",
    "certs",
    "credentials",
    "private",
    "secrets",
}
SENSITIVE_FILE_NAMES = {
    ".netrc",
    ".npmrc",
    "credentials",
    "id_dsa",
    "id_ecdsa",
    "id_ed25519",
    "id_rsa",
    "secret",
    "secrets",
    "token",
}
SENSITIVE_SUFFIXES = {".key", ".pem", ".p12", ".pfx", ".pkey", ".keystore"}
BINARY_SUFFIXES = {
    ".bin", ".bmp", ".gif", ".gz", ".ico", ".jpeg", ".jpg", ".pdf",
    ".png", ".so", ".tar", ".woff", ".woff2", ".zip",
}
SUPPORTED_SUFFIXES = {
    ".md", ".mdx", ".txt",
    ".py", ".sh", ".bash", ".zsh", ".js", ".jsx", ".ts", ".tsx",
    ".rb", ".go", ".rs", ".java", ".sql",
    ".yaml", ".yml", ".json", ".jsonl", ".toml", ".ini", ".cfg", ".conf", ".xml",
    ".html", ".css",
}
SUPPORTED_BASENAMES = {"makefile", "dockerfile", "justfile", "taskfile"}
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
    skill_limit_reached = False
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
            if key not in by_path and len(by_path) >= MAX_SKILLS:
                diagnostics.append({
                    "path": str(root_path),
                    "message": (
                        f"skill discovery limit reached ({MAX_SKILLS}); "
                        "additional skills or sources may be omitted"
                    ),
                    "scope": root.get("scope", "unknown"),
                })
                skill_limit_reached = True
                break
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
        if skill_limit_reached:
            break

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


def _kind(path: Path) -> str | None:
    if path.name.casefold() in SUPPORTED_BASENAMES:
        return "script" if path.name.casefold() in {"makefile", "justfile"} else "config"
    suffix = path.suffix.lower()
    if suffix in {".md", ".mdx"}:
        return "markdown"
    if suffix in {".py", ".sh", ".bash", ".js", ".ts", ".rb", ".go", ".rs"}:
        return "script"
    if suffix in SUPPORTED_SUFFIXES and suffix not in {
        ".md", ".mdx", ".txt", ".py", ".sh", ".bash", ".zsh",
        ".js", ".jsx", ".ts", ".tsx", ".rb", ".go", ".rs", ".java", ".sql",
        ".html", ".css",
    }:
        return "config"
    if suffix in SUPPORTED_SUFFIXES:
        return "text"
    return None


def _is_sensitive_file(path: Path, root: Path) -> bool:
    relative_parts = {part.casefold() for part in path.relative_to(root).parts[:-1]}
    if relative_parts & SKIP_SENSITIVE_DIRS:
        return True
    name = path.name.casefold()
    if name == ".env" or name.startswith(".env."):
        return True
    if name in SENSITIVE_FILE_NAMES or any(
        name.startswith(prefix)
        for prefix in ("credentials.", "secrets.", "secret.", "token.")
    ):
        return True
    return path.suffix.casefold() in SENSITIVE_SUFFIXES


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
    diagnostics = []
    lines = raw.splitlines()
    for index, line in enumerate(lines):
        name_match = re.match(r"^name:\s*(.*?)\s*$", line)
        if name_match:
            value = name_match.group(1).strip()
            if _invalid_scalar(value):
                diagnostics.append({
                    "path": str(skill_path),
                    "message": "invalid frontmatter scalar for name",
                })
            else:
                name = value.strip("'\"") or None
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
        elif _invalid_scalar(value):
            diagnostics.append({
                "path": str(skill_path),
                "message": "invalid frontmatter scalar for description",
            })
        else:
            description = value.strip("'\"") or None
    return raw, name, description, diagnostics


def _invalid_scalar(value: str) -> bool:
    if not value:
        return False
    if value.startswith("[") and "]" not in value:
        return True
    if value.startswith("{") and "}" not in value:
        return True
    if value.startswith("'") and (len(value) == 1 or not value.endswith("'")):
        return True
    if value.startswith('"') and (len(value) == 1 or not value.endswith('"')):
        return True
    return False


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


def collect_skill(
    skill_dir: Path, budget: dict | None = None
) -> tuple[dict, list[dict]]:
    """Read bounded, relevant text files without executing or exporting them."""
    root = skill_dir.resolve(strict=False)
    skill_file = root / "SKILL.md"
    diagnostics = []
    records = []
    budget = budget if budget is not None else {"files": 0, "bytes": 0}
    local_files = 0
    local_bytes = 0
    stop_walk = False

    def walk_error(exc):
        diagnostics.append({
            "path": str(getattr(exc, "filename", root)),
            "message": f"cannot read skill content: {exc}",
        })

    for current, dirs, filenames in os.walk(
        root, topdown=True, followlinks=False, onerror=walk_error
    ):
        current_path = Path(current)
        kept_dirs = []
        for dirname in sorted(dirs):
            child = current_path / dirname
            lowered = dirname.casefold()
            if dirname in SKIP_DIRS:
                diagnostics.append({
                    "path": str(child),
                    "message": f"excluded dependency/cache directory skipped: {dirname}",
                })
            elif lowered in SKIP_SENSITIVE_DIRS:
                diagnostics.append({
                    "path": str(child),
                    "message": f"sensitive directory skipped: {dirname}",
                })
            elif child.is_symlink():
                diagnostics.append({
                    "path": str(child),
                    "message": "directory symlink skipped",
                })
            else:
                kept_dirs.append(dirname)
        dirs[:] = kept_dirs

        filenames = sorted(filenames, key=str.casefold)
        if current_path == root and "SKILL.md" in filenames:
            filenames.remove("SKILL.md")
            filenames.insert(0, "SKILL.md")
        for filename in filenames:
            if local_files >= MAX_FILES_PER_SKILL:
                diagnostics.append({
                    "path": str(root),
                    "message": (
                        f"per-skill file limit reached ({MAX_FILES_PER_SKILL}); "
                        "additional files may be omitted"
                    ),
                })
                stop_walk = True
                break
            if budget["files"] >= MAX_TOTAL_FILES:
                diagnostics.append({
                    "path": str(root),
                    "message": (
                        f"scan-wide total file limit reached ({MAX_TOTAL_FILES}); "
                        "remaining skill files were omitted"
                    ),
                })
                stop_walk = True
                break
            local_files += 1
            budget["files"] += 1
            path = current_path / filename
            resolved = path.resolve(strict=False)
            if not _is_within(resolved, root):
                diagnostics.append({
                    "path": str(path),
                    "message": "file symlink outside skill root skipped",
                })
                continue
            relative = path.relative_to(root).as_posix()
            if _is_sensitive_file(path, root):
                diagnostics.append({
                    "path": str(path),
                    "message": "sensitive file skipped; contents were not read",
                })
                continue
            if path.suffix.casefold() in BINARY_SUFFIXES:
                diagnostics.append({
                    "path": str(path),
                    "message": "binary file skipped",
                })
                continue
            kind = _kind(path)
            if kind is None:
                diagnostics.append({
                    "path": str(path),
                    "message": "unsupported file type skipped",
                })
                continue
            available_skill = max(0, MAX_SKILL_BYTES - local_bytes)
            available_total = max(0, MAX_TOTAL_BYTES - budget["bytes"])
            if available_skill == 0:
                diagnostics.append({
                    "path": str(root),
                    "message": (
                        f"per-skill byte limit reached ({MAX_SKILL_BYTES}); "
                        "additional files may be omitted"
                    ),
                })
                stop_walk = True
                break
            if available_total == 0:
                diagnostics.append({
                    "path": str(root),
                    "message": (
                        f"scan-wide total byte limit reached ({MAX_TOTAL_BYTES}); "
                        "remaining skill files were omitted"
                    ),
                })
                stop_walk = True
                break
            try:
                size = path.stat().st_size
            except OSError as exc:
                diagnostics.append({"path": str(path), "message": f"cannot stat file: {exc}"})
                continue

            allowed = min(
                size, MAX_FILE_BYTES, available_skill, available_total)
            truncated = size > allowed
            if size > MAX_FILE_BYTES:
                diagnostics.append({
                    "path": str(path),
                    "message": f"file size limit reached ({MAX_FILE_BYTES} bytes)",
                })
            if size > available_skill and available_skill <= MAX_FILE_BYTES:
                diagnostics.append({
                    "path": str(path),
                    "message": f"skill size limit reached ({MAX_SKILL_BYTES} bytes)",
                })
            if size > available_total and available_total <= min(
                MAX_FILE_BYTES, available_skill
            ):
                diagnostics.append({
                    "path": str(path),
                    "message": f"scan-wide total byte limit reached ({MAX_TOTAL_BYTES} bytes)",
                })
            try:
                with path.open("rb") as stream:
                    raw_bytes = stream.read(allowed)
            except OSError as exc:
                diagnostics.append({"path": str(path), "message": f"cannot read file: {exc}"})
                continue

            local_bytes += len(raw_bytes)
            budget["bytes"] += len(raw_bytes)
            if b"\x00" in raw_bytes:
                diagnostics.append({"path": str(path), "message": "binary file skipped"})
                continue
            try:
                content = raw_bytes.decode("utf-8")
            except UnicodeDecodeError as exc:
                if (
                    truncated
                    and exc.reason == "unexpected end of data"
                    and exc.end == len(raw_bytes)
                ):
                    content = raw_bytes[:exc.start].decode("utf-8")
                else:
                    diagnostics.append({
                        "path": str(path),
                        "message": "binary or non-UTF-8 file skipped",
                    })
                    continue
            record = {
                "relative_path": relative,
                "kind": kind,
                "content": content,
                "truncated": truncated,
            }
            records.append(record)
            if kind == "markdown":
                diagnostics.extend(_markdown_link_diagnostics(path, content, root))
        if stop_walk:
            break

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
    """Collect skill contents under scan-wide file and byte budgets."""
    collected = []
    diagnostics = []
    budget = {"files": 0, "bytes": 0}
    for discovered in skills:
        if budget["files"] >= MAX_TOTAL_FILES or budget["bytes"] >= MAX_TOTAL_BYTES:
            skill_path = Path(discovered["path"])
            collected.append({
                "name": discovered.get("name", skill_path.name),
                "path": str(skill_path),
                "frontmatter": None,
                "description": None,
                "files": [],
                "sources": discovered.get("sources", []),
            })
            diagnostics.append({
                "path": str(skill_path),
                "message": "skill content omitted after scan-wide limit was reached",
            })
            continue
        skill, skill_diagnostics = collect_skill(
            Path(discovered["path"]), budget=budget)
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


def _rank_candidate_pairs(
    skills: list[dict],
    limit: int,
    max_evaluations: int,
) -> tuple[list[dict], int, int, int]:
    """Keep only top candidates and stop after a bounded number of pair checks."""
    limit = max(0, limit)
    max_evaluations = max(0, max_evaluations)
    ranked = []
    candidate_count = 0
    evaluated = 0
    ordered = sorted(skills, key=lambda skill: (
        skill.get("name", "").casefold(), skill.get("path", "")))
    terms = [_candidate_terms(skill) for skill in ordered]
    total_pairs = len(ordered) * (len(ordered) - 1) // 2
    for left_index, right_index in itertools.combinations(range(len(ordered)), 2):
        if evaluated >= max_evaluations:
            break
        evaluated += 1
        shared = terms[left_index] & terms[right_index]
        if not shared:
            continue
        union = terms[left_index] | terms[right_index]
        score = round(len(shared) / len(union), 4) if union else 0.0
        if score <= 0:
            continue
        candidate_count += 1
        if limit == 0:
            continue
        left, right = ordered[left_index], ordered[right_index]
        ranked.append({
            "skill_a": left["path"],
            "skill_b": right["path"],
            "lexical_score": score,
            "signals": sorted(shared)[:12],
        })
        if len(ranked) > limit * 2:
            ranked.sort(key=lambda pair: (
                -pair["lexical_score"], pair["skill_a"], pair["skill_b"]))
            del ranked[limit:]
    ranked.sort(key=lambda pair: (
        -pair["lexical_score"], pair["skill_a"], pair["skill_b"]))
    return ranked[:limit], candidate_count, evaluated, total_pairs


def candidate_pairs(skills: list[dict], limit: int = 200) -> list[dict]:
    """Rank lexical candidates; this is not semantic overlap or probability."""
    ranked, _, _, _ = _rank_candidate_pairs(
        skills, limit=limit, max_evaluations=MAX_CANDIDATE_EVALUATIONS)
    return ranked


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

    candidates, candidate_count, evaluated, total_pairs = _rank_candidate_pairs(
        inventory["skills"],
        limit=MAX_CANDIDATE_PAIRS,
        max_evaluations=MAX_CANDIDATE_EVALUATIONS,
    )
    inventory["candidate_pairs"] = candidates
    omitted = candidate_count - len(candidates)
    if omitted:
        inventory["diagnostics"].append({
            "path": "",
            "message": f"{omitted} candidate pairs omitted by the {MAX_CANDIDATE_PAIRS}-pair limit",
        })
    if evaluated < total_pairs:
        inventory["diagnostics"].append({
            "path": "",
            "message": (
                f"candidate evaluation limit reached after {evaluated} of "
                f"{total_pairs} possible pairs; unevaluated pairs may contain "
                "additional candidates"
            ),
        })

    payload = json.dumps(inventory, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        output = args.output.expanduser().resolve(strict=False)
        try:
            output.parent.mkdir(parents=True, exist_ok=True)
            if args.force:
                output.write_text(payload, encoding="utf-8")
            else:
                with output.open("x", encoding="utf-8") as stream:
                    stream.write(payload)
        except FileExistsError:
            print(f"error: output already exists: {output} (use --force to replace)",
                  file=sys.stderr)
            return 1
        except OSError as exc:
            print(f"error: cannot write output {output}: {exc}", file=sys.stderr)
            return 1
    else:
        sys.stdout.write(payload)
    return 0


if __name__ == "__main__":
    sys.exit(main())
