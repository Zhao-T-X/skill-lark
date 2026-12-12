---
name: multi-worktree
description: Set up a multi-repo requirement workspace with git worktrees — confirm the involved services in dialogue, create branches and one worktree per service in a per-requirement directory, and archive or restore the requirement later. Use when starting work on a requirement that spans several repos.
metadata:
  short-description: One workspace per requirement, across repos
---

# Multi-Worktree

One requirement that touches several repos gets one workspace: a directory holding one git worktree per involved service, all on a uniformly named branch, with every relation recorded in sqlite so the scene can be archived and revived.

The rules and steps below are authoritative. The CLI at `scripts/mwt.py` is the preferred convenience executor for stateful operations: use it so the database stays accurate, and never hand-craft sqlite changes. If the CLI errors, surface the message verbatim to the user instead of improvising a fix.

## Before you start

Check the machine before touching any state:

- `git --version` — required.
- `python3 --version` — required for the state CLI; version 3.9 or newer, standard library only.

If `python3` is missing or older than 3.9, tell the user and offer two choices:

1. Install Python 3.9+ (recommended) and use the full workflow.
2. Use the manual fallback in the last section, accepting that worktrees will not be recorded in the database and `status` / `archive` / `restore` cannot track them.

## Scope vs. other worktree skills

This skill owns **multi-repo requirement workspaces**: one requirement directory, one branch and worktree per involved service, all recorded in the sqlite database. For isolating a single repo's implementation work (one branch, one temporary workspace), use the `using-git-worktrees` skill instead. When both could apply, this skill takes precedence for requirements that span multiple services — do not also create a separate `.worktrees/` checkout for the same work.

## Step 1 — Initialization check

Run `git config --global multi-worktree.root`.

- **Set** → initialized. Read the workspace root and go to Step 2.
- **Unset** → gather three answers in dialogue, then run init once, non-interactively:
  1. **Workspace root** — where per-requirement directories will live (e.g. `~/req-workspaces`).
  2. **Code root(s)** — one or more directories that contain the user's cloned repos; the CLI scans them for git repos and registers each as a service (name = repo directory name).
  3. **Branch template** — the user's naming habit with `{req}` as the placeholder for the requirement directory name (e.g. `feat/{req}`, `feature/{req}`, or bare `{req}`).

```bash
python3 scripts/mwt.py init --workspace-root <dir> \
  --code-root <dir> [--code-root <dir> ...] --branch-template 'feat/{req}'
```

If init refuses with a duplicate service name, tell the user and register the colliding repos manually with unique names, then re-run init without those code roots:

```bash
python3 scripts/mwt.py register --name <unique-name> --path <repo-path>
```

If it refuses because the config points at another populated database, the user decides: re-point with `--force` (old database is kept but abandoned) or keep the current root.

## Step 2 — New requirement flow

1. **Pick services.** Run `python3 scripts/mwt.py list` and present the registered services; the user names the ones this requirement touches. If a needed service is missing, ask for its repo path and `register` it, then continue.
2. **Name the request.** Use the user's ID if they provide one; otherwise propose `YYYYMMDD-<english-brief>` (e.g. `20261212-order-refund`). Names must be English/digits with no path separators — the CLI rejects anything else.
3. **Create the scene.**

```bash
python3 scripts/mwt.py start <req> --services a,b,c
```

Each service gets a branch (template rendered with the request name, created from that repo's current default branch) and a worktree at `<workspace-root>/<req>/<service>/`. The command prints one line per service plus `request dir: <path>` — report those paths so the user can open them in the editor.

4. Re-running `start` is safe: registered worktrees are reused, a partially failed run resumes; unrelated branches or occupied directories are refused, never overwritten.

## Step 3 — Housekeeping

- **Check state:** `python3 scripts/mwt.py status [req]` — per-service branch, worktree path, present/removed, and a dirty flag. Run it before archiving so the user can commit first.
- **Archive:** `python3 scripts/mwt.py archive <req>` — removes each worktree, keeps the requirement directory and every user file in it, keeps all branches, marks the request archived in the database.
  - A dirty worktree refuses to archive without `--force`. With `--force`, untracked files are first moved to `<req>/untracked-<service>/` — nothing the user wrote is ever deleted.
- **Revive:** `python3 scripts/mwt.py restore <req>` — re-creates the worktrees at their recorded paths on the recorded branches and sets the request back to active. Existing content at a target path is never clobbered.

## Hard rules

- The sqlite database (`<workspace-root>/.multi-worktree.db`) is the only source of truth. Do not edit it directly.
- Never delete a requirement directory, a worktree, or a branch outside the CLI.
- Surface every CLI error to the user; let them decide on `--force` and conflict resolution.

## Manual fallback (only when the user accepts untracked state)

Use this only when Python 3.9+ is unavailable and the user explicitly accepts that the database will not know about the work:

- **Create:** `git -C <repo> worktree add -b <branch> <workspace-root>/<req>/<service> <default-branch>`
- **Remove:** move untracked files out first, then `git -C <repo> worktree remove <worktree>` (add `--force` only after the user confirms).
- **Never** write to the database by hand. `status`, `archive`, and `restore` will not see manually created worktrees; recommend installing Python 3.9+ to regain tracking.
