#!/usr/bin/env python3
"""mwt.py — multi-worktree CLI.

Registers local git repos (services) into a sqlite database and, per
requirement, creates uniformly named branches and git worktrees for all
involved services. See docs/superpowers/specs/2026-12-12-multi-worktree-design.md.
"""

import argparse
import re
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

DB_NAME = ".multi-worktree.db"
GIT_CONFIG_KEY = "multi-worktree.root"

SCHEMA = """
CREATE TABLE IF NOT EXISTS services(
  id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL,
  path TEXT UNIQUE NOT NULL, default_branch TEXT,
  registered_at TEXT);
CREATE TABLE IF NOT EXISTS requests(
  id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL,
  status TEXT NOT NULL DEFAULT 'active',
  created_at TEXT, archived_at TEXT);
CREATE TABLE IF NOT EXISTS relations(
  request_id INTEGER NOT NULL, service_id INTEGER NOT NULL,
  branch TEXT NOT NULL, worktree_path TEXT NOT NULL,
  created_at TEXT, removed_at TEXT,
  PRIMARY KEY(request_id, service_id));
CREATE TABLE IF NOT EXISTS config(key TEXT PRIMARY KEY, value TEXT);
"""


def db_path(root: Path) -> Path:
    return root / DB_NAME


def open_db(root: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path(root))
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


REQ_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def valid_req_name(name: str) -> bool:
    """Requirement names become path components: keep them safe and simple."""
    if not REQ_NAME_RE.match(name):
        return False
    return ".." not in name


def render_branch(template: str, req: str) -> str:
    if "{req}" not in template:
        raise ValueError(f"branch template must contain {{req}}: {template!r}")
    return template.replace("{req}", req)


def valid_branch_name(template: str) -> bool:
    if "{req}" not in template:
        return False
    sample = render_branch(template, "x")
    try:
        subprocess.run(["git", "check-ref-format", "--branch", sample],
                       check=True, capture_output=True)
    except subprocess.CalledProcessError:
        return False
    return True


def probe_default_branch(repo: Path) -> str:
    """origin/HEAD → current branch → 'main'."""
    try:
        out = subprocess.run(
            ["git", "-C", str(repo), "symbolic-ref", "refs/remotes/origin/HEAD"],
            check=True, capture_output=True, text=True).stdout.strip()
        return out.removeprefix("refs/remotes/origin/").removeprefix("origin/")
    except subprocess.CalledProcessError:
        pass
    try:
        return subprocess.run(
            ["git", "-C", str(repo), "symbolic-ref", "--short", "HEAD"],
            check=True, capture_output=True, text=True).stdout.strip()
    except subprocess.CalledProcessError:
        return "main"


def scan_code_root(root: Path) -> list:
    """Repos directly under root: dirs containing .git. Does not descend
    into a discovered repo, .git, or node_modules."""
    found = []
    stack = [root]
    while stack:
        current = stack.pop()
        try:
            children = sorted(current.iterdir())
        except OSError:
            continue
        for child in children:
            if not child.is_dir():
                continue
            name = child.name
            if name == ".git" or name == "node_modules":
                continue
            if (child / ".git").exists():
                found.append(child)
            else:
                stack.append(child)
    return sorted(found)


def get_config(conn: sqlite3.Connection, key: str):
    row = conn.execute("SELECT value FROM config WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def set_config(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO config(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))
    conn.commit()


def git_config_get(key: str):
    try:
        out = subprocess.run(
            ["git", "config", "--global", "--get", key],
            check=True, capture_output=True, text=True).stdout
        return out.strip() or None
    except subprocess.CalledProcessError:
        return None


def insert_service(conn: sqlite3.Connection, name: str, path: Path) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO services(name, path, default_branch, registered_at) "
        "VALUES(?, ?, ?, ?)",
        (name, str(path), probe_default_branch(path),
         datetime.now(timezone.utc).isoformat(timespec="seconds")))
    conn.commit()


def populated_db_exists(root: Path) -> bool:
    db = db_path(root)
    if not db.exists():
        return False
    try:
        conn = sqlite3.connect(db)
        total = conn.execute(
            "SELECT (SELECT count(*) FROM services) + (SELECT count(*) FROM requests)"
        ).fetchone()[0]
        return total > 0
    except sqlite3.DatabaseError:
        return False
    finally:
        conn.close()


def cmd_init(args) -> int:
    if not valid_branch_name(args.branch_template):
        print(f"error: invalid branch template {args.branch_template!r} "
              "(must contain {req} and be a valid git ref)", file=sys.stderr)
        return 1
    root = Path(args.workspace_root).expanduser().absolute()
    existing = git_config_get(GIT_CONFIG_KEY)
    if (existing and not args.force and Path(existing) != root
            and populated_db_exists(Path(existing))):
        print(f"error: git config {GIT_CONFIG_KEY} already points at a populated "
              f"database in {existing}\n"
              "use --force to re-point the config at a new workspace root "
              "(the old database is kept but abandoned)", file=sys.stderr)
        return 1
    root.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["git", "config", "--global", GIT_CONFIG_KEY, str(root)], check=True)

    repos = {}
    collisions = []
    for code_root in args.code_root:
        for repo in scan_code_root(Path(code_root).expanduser().absolute()):
            name = repo.name
            if name in repos and repos[name] != repo:
                collisions.append((name, repos[name], repo))
            else:
                repos[name] = repo
    if collisions:
        for name, first, second in collisions:
            print(f"error: duplicate service name {name!r}: {first} and {second}",
                  file=sys.stderr)
        print("register colliding repos manually with unique names:\n"
              "  mwt.py register --name <unique> --path <repo-path>\n"
              "then re-run init with code roots excluding them", file=sys.stderr)
        return 1

    conn = open_db(root)
    set_config(conn, "branch_template", args.branch_template)
    for name, repo in repos.items():
        insert_service(conn, name, repo)
    conn.close()
    return 0


def repo_exists(path: Path) -> bool:
    return path.is_dir() and (path / ".git").exists()


def resolve_root(root_arg) -> Path:
    """Workspace root from arg or git config; error message on None."""
    if root_arg:
        return Path(root_arg).expanduser().absolute()
    existing = git_config_get(GIT_CONFIG_KEY)
    if not existing:
        raise LookupError(
            f"workspace root not configured; run init first "
            f"(or set git config {GIT_CONFIG_KEY})")
    return Path(existing).expanduser().absolute()


def cmd_register(args) -> int:
    path = Path(args.path).expanduser().absolute()
    if not repo_exists(path):
        print(f"error: not a git repo: {path}", file=sys.stderr)
        return 1
    root = resolve_root(None)
    conn = open_db(root)
    name = args.name
    if conn.execute("SELECT 1 FROM services WHERE name=?", (name,)).fetchone():
        print(f"error: service name already registered: {name}", file=sys.stderr)
        conn.close()
        return 1
    insert_service(conn, name, path)
    conn.close()
    print(f"registered: {name}\t{path}")
    return 0


def cmd_list(args) -> int:
    root = resolve_root(None)
    conn = open_db(root)
    for name, path, branch in conn.execute(
            "SELECT name, path, default_branch FROM services ORDER BY name"):
        exists = "yes" if repo_exists(Path(path)) else "missing"
        print(f"{name}\t{path}\t{branch}\t{exists}")
    conn.close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mwt", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init")
    p.add_argument("--workspace-root", required=True)
    p.add_argument("--code-root", action="append", required=True)
    p.add_argument("--branch-template", required=True)
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("register")
    p.add_argument("--name", required=True)
    p.add_argument("--path", required=True)
    p.set_defaults(func=cmd_register)

    p = sub.add_parser("list")
    p.set_defaults(func=cmd_list)

    for name in ("start", "archive", "restore", "status"):
        sub.add_parser(name)
    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "func"):
        raise SystemExit(f"not implemented: {args.command}")
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
