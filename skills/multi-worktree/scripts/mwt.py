#!/usr/bin/env python3
"""mwt.py — multi-worktree CLI.

Registers local git repos (services) into a sqlite database and, per
requirement, creates uniformly named branches and git worktrees for all
involved services. See docs/superpowers/specs/2026-12-12-multi-worktree-design.md.
"""

import argparse
import sqlite3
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
