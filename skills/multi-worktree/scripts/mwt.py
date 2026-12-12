#!/usr/bin/env python3
"""mwt.py — multi-worktree CLI.

Registers local git repos (services) into a sqlite database and, per
requirement, creates uniformly named branches and git worktrees for all
involved services. See docs/superpowers/specs/2026-12-12-multi-worktree-design.md.
"""

import argparse
import re
import shutil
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
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


REQ_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def valid_req_name(name: str) -> bool:
    """Requirement names become path components: keep them safe and simple."""
    if not REQ_NAME_RE.match(name):
        return False
    return ".." not in name


def valid_service_name(name: str) -> bool:
    """Service names also become path components (worktree + quarantine dirs)."""
    return valid_req_name(name)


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
    code_roots = []
    for cr in args.code_root:
        path = Path(cr).expanduser().absolute()
        if not path.is_dir():
            print(f"error: code root is not an existing directory: {path}",
                  file=sys.stderr)
            return 1
        code_roots.append(path)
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
    invalid_names = []
    for code_root in code_roots:
        for repo in scan_code_root(code_root):
            name = repo.name
            if not valid_service_name(name):
                invalid_names.append((name, repo))
            elif name in repos and repos[name] != repo:
                collisions.append((name, repos[name], repo))
            else:
                repos[name] = repo
    if invalid_names:
        for name, repo in invalid_names:
            print(f"error: invalid service name {name!r}: {repo} "
                  "(register manually with a unique name)", file=sys.stderr)
        return 1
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
    if not repos:
        print(f"warning: no git repos found under "
              f"{', '.join(str(c) for c in code_roots)}; "
              "register repos with 'mwt.py register --name <n> --path <p>'",
              file=sys.stderr)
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
    name = args.name
    if not valid_service_name(name):
        print(f"error: invalid service name {name!r} (use english/digits, "
              "no path separators)", file=sys.stderr)
        return 1
    path = Path(args.path).expanduser().absolute()
    if not repo_exists(path):
        print(f"error: not a git repo: {path}", file=sys.stderr)
        return 1
    try:
        root = resolve_root(None)
    except LookupError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    conn = open_db(root)
    if conn.execute("SELECT 1 FROM services WHERE name=?", (name,)).fetchone():
        print(f"error: service name already registered: {name}", file=sys.stderr)
        conn.close()
        return 1
    owner = conn.execute(
        "SELECT name FROM services WHERE path=?", (str(path),)).fetchone()
    if owner:
        print(f"error: path already registered as {owner['name']}: {path}",
              file=sys.stderr)
        conn.close()
        return 1
    insert_service(conn, name, path)
    conn.close()
    print(f"registered: {name}\t{path}")
    return 0


def cmd_list(args) -> int:
    try:
        root = resolve_root(None)
    except LookupError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    conn = open_db(root)
    for name, path, branch in conn.execute(
            "SELECT name, path, default_branch FROM services ORDER BY name"):
        exists = "yes" if repo_exists(Path(path)) else "missing"
        print(f"{name}\t{path}\t{branch}\t{exists}")
    conn.close()
    return 0


class MwtError(Exception):
    """User-facing CLI error: printed to stderr, exit 1."""


def branch_exists(repo: Path, branch: str) -> bool:
    return subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--verify", "--quiet",
         f"refs/heads/{branch}"],
        capture_output=True).returncode == 0


def ensure_worktree(root: Path, conn: sqlite3.Connection, req_row: dict,
                    service_row: dict, branch: str):
    """Reconcile one service for one request; returns (branch, path).

    Creates the worktree when this request has no relation row yet; reuses
    the recorded worktree otherwise. Raises MwtError on unowned conflicts.
    """
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    req_name = req_row["name"]
    svc_id = service_row["id"]
    svc_name = service_row["name"]
    repo = Path(service_row["path"])
    path = root / req_name / svc_name
    rel = conn.execute(
        "SELECT branch, worktree_path, removed_at FROM relations "
        "WHERE request_id = ? AND service_id = ?",
        (req_row["id"], svc_id)).fetchone()
    if rel is None:
        if path.exists():
            raise MwtError(
                f"worktree path exists but is not registered for this "
                f"request: {path}")
        if branch_exists(repo, branch):
            raise MwtError(
                f"branch {branch!r} already exists in {repo} but is not "
                f"registered to this request; refusing to reuse it")
        base = probe_default_branch(repo)
        try:
            subprocess.run(
                ["git", "-C", str(repo), "worktree", "add", "-b", branch,
                 str(path), base],
                check=True, capture_output=True, text=True)
        except subprocess.CalledProcessError as e:
            raise MwtError(f"worktree add failed for {svc_name}: {e.stderr.strip()}")
        conn.execute(
            "INSERT INTO relations(request_id, service_id, branch, "
            "worktree_path, created_at) VALUES(?, ?, ?, ?, ?)",
            (req_row["id"], svc_id, branch, str(path), now))
    elif Path(rel["worktree_path"]).exists():
        path = Path(rel["worktree_path"])
        branch = rel["branch"]
    else:
        path = Path(rel["worktree_path"])
        branch = rel["branch"]
        try:
            subprocess.run(
                ["git", "-C", str(repo), "worktree", "add", str(path), branch],
                check=True, capture_output=True, text=True)
        except subprocess.CalledProcessError as e:
            raise MwtError(f"worktree add failed for {svc_name}: {e.stderr.strip()}")
    conn.commit()
    return branch, str(path)


def cmd_start(args) -> int:
    req = args.req
    if not valid_req_name(req):
        print(f"error: invalid requirement name {req!r} (use english/digits, "
              "no path separators)", file=sys.stderr)
        return 1
    try:
        root = resolve_root(None)
    except LookupError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    conn = open_db(root)
    req_db = conn.execute(
        "SELECT id, status FROM requests WHERE name=?", (req,)).fetchone()
    if req_db and req_db["status"] == "archived":
        print(f"error: request {req!r} is archived; use 'mwt.py restore {req}'",
              file=sys.stderr)
        conn.close()
        return 1
    wanted = [s.strip() for s in args.services.split(",") if s.strip()]
    if not wanted:
        print("error: --services must name at least one service", file=sys.stderr)
        conn.close()
        return 1
    known = {row["name"]: dict(row) for row in conn.execute(
        "SELECT id, name, path, default_branch FROM services")}
    unknown = [s for s in wanted if s not in known]
    if unknown:
        print(f"error: unknown service(s): {', '.join(unknown)}\n"
              f"known: {', '.join(sorted(known)) or '(none)'}\n"
              "register with: mwt.py register --name <name> --path <repo>",
              file=sys.stderr)
        conn.close()
        return 1
    template = get_config(conn, "branch_template")
    if not template:
        print("error: branch template not configured; run init first",
              file=sys.stderr)
        conn.close()
        return 1
    try:
        branch = render_branch(template, req)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        conn.close()
        return 1

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if req_db is None:
        conn.execute(
            "INSERT INTO requests(name, status, created_at) "
            "VALUES(?, 'active', ?)", (req, now))
    req_id = conn.execute(
        "SELECT id FROM requests WHERE name=?", (req,)).fetchone()[0]
    req_row = {"id": req_id, "name": req}
    conn.commit()

    req_dir = root / req
    req_dir.mkdir(parents=True, exist_ok=True)
    failures = 0
    for name in wanted:
        try:
            svc_branch, path = ensure_worktree(
                root, conn, req_row, known[name], branch)
            print(f"{name}\t{svc_branch}\t{path}")
        except MwtError as e:
            print(f"error: {e}", file=sys.stderr)
            failures += 1
    conn.close()
    print(f"request dir: {req_dir}")
    return 1 if failures else 0


def dirty(worktree: Path) -> bool:
    out = subprocess.run(
        ["git", "-C", str(worktree), "status", "--porcelain"],
        capture_output=True, text=True)
    return out.returncode == 0 and out.stdout.strip() != ""


def untracked_files(worktree: Path) -> list:
    out = subprocess.run(
        ["git", "-C", str(worktree), "ls-files", "--others",
         "--exclude-standard"],
        check=True, capture_output=True, text=True).stdout
    return [line for line in out.splitlines() if line.strip()]


def cmd_archive(args) -> int:
    try:
        root = resolve_root(None)
    except LookupError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    conn = open_db(root)
    req_db = conn.execute(
        "SELECT id, status FROM requests WHERE name=?", (args.req,)).fetchone()
    if req_db is None:
        print(f"error: unknown request: {args.req}", file=sys.stderr)
        conn.close()
        return 1
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    relations = conn.execute(
        "SELECT r.service_id, r.branch, r.worktree_path, s.name AS svc_name "
        "FROM relations r JOIN services s ON s.id = r.service_id "
        "WHERE r.request_id = ? AND r.removed_at IS NULL",
        (req_db["id"],)).fetchall()
    if not relations:
        print(f"error: request {args.req!r} has no active relations",
              file=sys.stderr)
        conn.close()
        return 1
    failures = 0
    for rel in relations:
        wt = Path(rel["worktree_path"])
        svc = rel["svc_name"]
        if not wt.exists():
            print(f"{svc}\tmissing\tnothing to remove")
        elif dirty(wt) and not args.force:
            print(f"error: worktree for {svc!r} has uncommitted changes; "
                  "use --force to archive anyway", file=sys.stderr)
            failures += 1
            continue
        elif dirty(wt):
            quarantine = root / args.req / f"untracked-{svc}"
            for rel_path in untracked_files(wt):
                src = wt / rel_path
                dst = quarantine / rel_path
                if dst.exists():
                    stem, suffix = dst.stem, dst.suffix
                    i = 1
                    while (dst.parent / f"{stem}.{i}{suffix}").exists():
                        i += 1
                    dst = dst.parent / f"{stem}.{i}{suffix}"
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src), str(dst))
                print(f"quarantined: {svc}\t{rel_path} -> {dst}")
            try:
                subprocess.run(
                    ["git", "-C", str(wt), "worktree", "remove", "--force",
                     str(wt)],
                    check=True, capture_output=True, text=True)
                print(f"{svc}\tarchived\t{wt}")
            except subprocess.CalledProcessError as e:
                print(f"error: worktree remove failed for {svc}: "
                      f"{e.stderr.strip()}", file=sys.stderr)
                failures += 1
                continue
        else:
            try:
                subprocess.run(
                    ["git", "-C", str(wt), "worktree", "remove", str(wt)],
                    check=True, capture_output=True, text=True)
                print(f"{svc}\tarchived\t{wt}")
            except subprocess.CalledProcessError as e:
                print(f"error: worktree remove failed for {svc}: "
                      f"{e.stderr.strip()}", file=sys.stderr)
                failures += 1
                continue
        if not wt.exists() and wt.is_dir():
            shutil.rmtree(wt, ignore_errors=True)
        conn.execute(
            "UPDATE relations SET removed_at = ? WHERE request_id = ? "
            "AND service_id = ?", (now, req_db["id"], rel["service_id"]))
    if failures:
        conn.commit()
        conn.close()
        return 1
    conn.execute(
        "UPDATE requests SET status='archived', archived_at=? WHERE id=?",
        (now, req_db["id"]))
    conn.commit()
    conn.close()
    print(f"archived: {args.req} (branches kept; restore to re-create worktrees)")
    return 0


def cmd_restore(args) -> int:
    try:
        root = resolve_root(None)
    except LookupError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    conn = open_db(root)
    req_db = conn.execute(
        "SELECT id, status FROM requests WHERE name=?", (args.req,)).fetchone()
    if req_db is None:
        print(f"error: unknown request: {args.req}", file=sys.stderr)
        conn.close()
        return 1
    if req_db["status"] != "archived":
        print(f"error: request {args.req!r} is not archived "
              "(nothing to restore)", file=sys.stderr)
        conn.close()
        return 1
    relations = conn.execute(
        "SELECT r.service_id, r.branch, r.worktree_path, s.name AS svc_name, "
        "s.path AS repo_path FROM relations r "
        "JOIN services s ON s.id = r.service_id "
        "WHERE r.request_id = ? AND r.removed_at IS NOT NULL",
        (req_db["id"],)).fetchall()
    if not relations:
        print(f"error: nothing to restore for {args.req!r}: "
              "no archived relations", file=sys.stderr)
        conn.close()
        return 1
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    failures = 0
    restored = 0
    for rel in relations:
        svc = rel["svc_name"]
        wt = Path(rel["worktree_path"])
        repo = Path(rel["repo_path"])
        if wt.exists():
            print(f"error: {svc}: target path exists, not clobbering: {wt}",
                  file=sys.stderr)
            failures += 1
            continue
        try:
            subprocess.run(
                ["git", "-C", str(repo), "worktree", "add", str(wt),
                 rel["branch"]],
                check=True, capture_output=True, text=True)
        except subprocess.CalledProcessError as e:
            print(f"error: {svc}: worktree add failed: {e.stderr.strip()}",
                  file=sys.stderr)
            failures += 1
            continue
        conn.execute(
            "UPDATE relations SET removed_at = NULL WHERE request_id = ? "
            "AND service_id = ?", (req_db["id"], rel["service_id"]))
        restored += 1
        print(f"restored: {svc}\t{rel['branch']}\t{wt}")
    if failures == 0:
        conn.execute(
            "UPDATE requests SET status='active', archived_at=NULL WHERE id=?",
            (req_db["id"],))
    conn.commit()
    conn.close()
    if failures:
        return 1
    print(f"restored: {args.req} ({restored} service(s) back to active)")
    return 0


def cmd_status(args) -> int:
    try:
        root = resolve_root(None)
    except LookupError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    conn = open_db(root)
    if args.req:
        req_db = conn.execute(
            "SELECT id, name, status, created_at FROM requests WHERE name=?",
            (args.req,)).fetchone()
        if req_db is None:
            print(f"error: unknown request: {args.req}", file=sys.stderr)
            conn.close()
            return 1
        print(f"request: {req_db['name']}\t{req_db['status']}\t"
              f"created {req_db['created_at']}")
        for rel in conn.execute(
                "SELECT r.branch, r.worktree_path, r.removed_at, "
                "s.name AS svc_name FROM relations r "
                "JOIN services s ON s.id = r.service_id "
                "WHERE r.request_id = ?", (req_db["id"],)):
            wt = Path(rel["worktree_path"])
            exists = wt.exists()
            is_dirty = dirty(wt) if exists else False
            state = "present" if exists else "removed"
            removed = "" if rel["removed_at"] is None else "\t(dropped)"
            print(f"{rel['svc_name']}\t{rel['branch']}\t{wt}\t{state}\t"
                  f"dirty: {'yes' if is_dirty else 'no'}{removed}")
        conn.close()
        return 0
    for row in conn.execute(
            "SELECT r.name, r.status, r.created_at, "
            "(SELECT count(*) FROM relations x WHERE x.request_id = r.id) "
            "AS svc_count FROM requests r ORDER BY r.created_at"):
        print(f"{row['name']}\t{row['status']}\t"
              f"services({row['svc_count']})\tcreated {row['created_at']}")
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

    p = sub.add_parser("start")
    p.add_argument("req")
    p.add_argument("--services", required=True)
    p.set_defaults(func=cmd_start)

    p = sub.add_parser("archive")
    p.add_argument("req")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_archive)

    p = sub.add_parser("restore")
    p.add_argument("req")
    p.set_defaults(func=cmd_restore)

    p = sub.add_parser("status")
    p.add_argument("req", nargs="?")
    p.set_defaults(func=cmd_status)
    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "func"):
        raise SystemExit(f"not implemented: {args.command}")
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
