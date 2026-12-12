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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mwt", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init")
    sub.add_parser("register")
    sub.add_parser("list", aliases=["ls"])
    sub.add_parser("start")
    sub.add_parser("archive")
    sub.add_parser("restore")
    sub.add_parser("status")
    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    raise SystemExit(f"not implemented: {args.command}")


if __name__ == "__main__":
    main()
