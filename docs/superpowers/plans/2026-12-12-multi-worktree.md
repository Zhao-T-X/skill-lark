# multi-worktree Skill Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the `multi-worktree` Agent Skill: a SKILL.md plus a single-file Python CLI (`mwt.py`) that registers local git repos into sqlite, then per requirement creates branches + worktrees for all involved services, and supports archive/restore/status.

**Architecture:** One CLI (`skills/multi-worktree/scripts/mwt.py`) owns all state (sqlite at `<workspace-root>/.multi-worktree.db`) and all git operations. SKILL.md handles the dialogue (which services, requirement naming) and invokes subcommands non-interactively. Tests are stdlib `unittest` integration tests against temporary git repos.

**Tech Stack:** Python 3 standard library only (sqlite3, argparse, subprocess, pathlib). External tools: `git`.

**Spec:** `docs/superpowers/specs/2026-12-12-multi-worktree-design.md` — read it first; this plan implements its "已确定的决策" and "实现者审查后的补充决策" sections verbatim.

## Global Constraints

- Python 3 standard library only; no third-party runtime or test dependencies.
- Platforms: macOS / Linux only. No Windows support.
- Database file is always `<workspace-root>/.multi-worktree.db`.
- Git global config key: `multi-worktree.root` (workspace root). No other global config keys.
- Branch template placeholder is `{req}`; template must contain it.
- Requirement directory names: user-supplied ID, else `YYYYMMDD-<english-brief>`; CLI enforces regex `^[A-Za-z0-9][A-Za-z0-9._-]*$` (no path separators, no leading `.`).
- Worktrees always live at `<workspace-root>/<req>/<service-name>/`.
- Archive must never delete the requirement directory or any file not recorded in `relations` (quarantined untracked files are moved, not deleted).
- SKILL.md is English, frontmatter format matches `skills/feishu-card-design/SKILL.md` (`name`, `description`, `metadata.short-description`).
- Commit style: conventional commits (`feat:`, `test:`, `docs:`), as the repo already does.

## Review Focus

Failure modes a real user will hit; each is pinned by a test in its owning task.

1. **`archive --force` destroying user files in a worktree** — untracked files must be moved to `<req>/untracked-<service>/` before removal, never deleted. Test in Task 8.
2. **Branch/worktree path collision with content this request does not own** — `start` must error, never silently adopt or overwrite. Test in Task 7.
3. **Restore clobbering an occupied path** — `restore` must fail without touching existing content when `<req>/<service>/` exists. Test in Task 9.
4. **Requirement name used as a path component** (`../x`, `a/b`, leading `.`) — CLI must reject before touching the filesystem. Test in Task 6.
5. **Dirty worktree archived without `--force`** — must refuse with a clear message; `status` must report dirtiness so the agent can warn first. Test in Tasks 8/9.

---

### Task 1: Module skeleton, schema, and config helpers

**Files:**
- Create: `skills/multi-worktree/scripts/mwt.py`
- Test: `skills/multi-worktree/scripts/test_mwt.py`

**Interfaces:**
- Consumes: nothing.
- Produces:
  - `DB_NAME = ".multi-worktree.db"` (module constant)
  - `open_db(root: Path) -> sqlite3.Connection` — connects to `root/DB_NAME`, creates the four tables if missing (see schema below), returns connection.
  - `get_config(conn, key: str) -> str | None`, `set_config(conn, key: str, value: str) -> None`
  - Test fixture helper `make_repo(parent: Path, name: str) -> Path` — `git init`, set local `user.email/name`, create `README.md`, commit on current branch; returns repo path.
  - Schema (exact):
    ```sql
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
    ```
  - `main(argv: list[str] | None = None) -> int` — argparse entry with subparsers `init, register, list, start, archive, restore, status`; in this task each subcommand is a stub raising `SystemExit("not implemented")` except none wired yet; later tasks fill them in.

- [ ] **Step 1: Write the failing tests** — `open_db` creates all four tables and is idempotent when called twice; `set_config` then `get_config` round-trips; `get_config` on missing key returns `None`; `make_repo` produces a directory containing `.git` and at least one commit.

- [ ] **Step 2: Run tests, verify they fail**

Run: `python3 -m unittest discover -s skills/multi-worktree/scripts -p "test_*.py" -v`
Expected: FAIL (ImportError / AttributeError — mwt.py does not exist)

- [ ] **Step 3: Implement** `mwt.py` — module docstring, constants, schema DDL exactly as above, `open_db`, `get_config`, `set_config`, `make_repo` lives in `test_mwt.py` (test helper, not the CLI), and the `main()` argparse skeleton with subcommand stubs.

- [ ] **Step 4: Run tests, verify they pass**

Run: `python3 -m unittest discover -s skills/multi-worktree/scripts -p "test_*.py" -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add skills/multi-worktree/scripts/mwt.py skills/multi-worktree/scripts/test_mwt.py
git commit -m "feat: multi-worktree db schema and config helpers"
```

---

### Task 2: Name, branch-template, and default-branch probing utilities

**Files:**
- Modify: `skills/multi-worktree/scripts/mwt.py`
- Test: `skills/multi-worktree/scripts/test_mwt.py`

**Interfaces:**
- Consumes: `make_repo` (Task 1).
- Produces:
  - `valid_req_name(name: str) -> bool` — true iff matches `^[A-Za-z0-9][A-Za-z0-9._-]*$` and contains no `..` sequence.
  - `render_branch(template: str, req: str) -> str` — replaces `{req}` with `req`; raises `ValueError` if template lacks `{req}`.
  - `valid_branch_name(template: str) -> bool` — template contains `{req}` and rendering with a sample name (e.g. `x`) passes `git check-ref-format --branch`.
  - `probe_default_branch(repo: Path) -> str` — in order: parse `git symbolic-ref refs/remotes/origin/HEAD` (strip `origin/`), else current branch via `git symbolic-ref --short HEAD`, else `"main"`.

- [ ] **Step 1: Write the failing tests** — `valid_req_name`: accept `20261212-order-refund`, `REQ-001`, `fix_1`; reject `../x`, `a/b`, `.hidden`, `x..y`, `` (empty). `render_branch`: `feat/{req}` + `20261212-x` → `feat/20261212-x`; template without `{req}` raises. `valid_branch_name`: `feat/{req}` true, `{req}` true, `feat` false, `feat//{req}` false. `probe_default_branch`: repo with no remote → current branch name (create repo on branch `trunk` via `git init -b trunk` to make this deterministic); repo with a fake remote: `git remote add origin <tmp>/origin.git && git symbolic-ref refs/remotes/origin/HEAD refs/remotes/origin/prod` → returns `prod`.

- [ ] **Step 2: Run tests, verify they fail**

Run: `python3 -m unittest discover -s skills/multi-worktree/scripts -p "test_*.py" -v`
Expected: FAIL (functions not defined)

- [ ] **Step 3: Implement** the four functions (subprocess calls with `check=True` where the step is expected to succeed; `probe_default_branch` falls through on `CalledProcessError`).

- [ ] **Step 4: Run tests, verify they pass**

Run: `python3 -m unittest discover -s skills/multi-worktree/scripts -p "test_*.py" -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add skills/multi-worktree/scripts/mwt.py skills/multi-worktree/scripts/test_mwt.py
git commit -m "feat: name validation, branch template, default-branch probe"
```

---

### Task 3: Code-root scanning

**Files:**
- Modify: `skills/multi-worktree/scripts/mwt.py`
- Test: `skills/multi-worktree/scripts/test_mwt.py`

**Interfaces:**
- Consumes: `make_repo` (Task 1).
- Produces: `scan_code_root(root: Path) -> list[Path]` — returns paths of directories directly containing `.git` (file or dir); does NOT descend into a discovered repo, `.git`, or a `node_modules` directory; sorted for determinism.

- [ ] **Step 1: Write the failing tests** — temp tree: `a/` (repo), `b/` (plain dir), `b/c/` (repo), `a/vendor/` (repo, inside repo a — must NOT be returned because a is already a repo), `d/node_modules/e/` (repo — must NOT be returned). Assert result == `[<tmp>/a, <tmp>/b/c]`.

- [ ] **Step 2: Run tests, verify they fail**

Run: `python3 -m unittest discover -s skills/multi-worktree/scripts -p "test_*.py" -v`
Expected: FAIL (function not defined)

- [ ] **Step 3: Implement** `scan_code_root` — recursive walk with an explicit stack; skip permission errors silently (collect them for the CLI warning is not needed; spec leaves error detail to builder).

- [ ] **Step 4: Run tests, verify they pass**

Run: `python3 -m unittest discover -s skills/multi-worktree/scripts -p "test_*.py" -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add skills/multi-worktree/scripts/mwt.py skills/multi-worktree/scripts/test_mwt.py
git commit -m "feat: scan code roots for git repos"
```

---

### Task 4: `init` command

**Files:**
- Modify: `skills/multi-worktree/scripts/mwt.py`
- Test: `skills/multi-worktree/scripts/test_mwt.py`

**Interfaces:**
- Consumes: `open_db`, `set_config`, `scan_code_root` (Task 1/3), `valid_branch_name` (Task 2), `probe_default_branch` (Task 2).
- Produces:
  - CLI: `mwt.py init --workspace-root <dir> --code-root <dir> [--code-root <dir>...] --branch-template <tmpl>` (all required, non-interactive; the agent gathers values by dialogue per SKILL.md). At least one `--code-root` required (argparse validation).
  - Behavior: validate template; create workspace root; refuse if git config `multi-worktree.root` already points to an existing populated database (error, suggest `--force`); `--force` overrides and re-points config. Write `git config --global multi-worktree.root <root>`. Scan every code root; insert services (name = repo dir basename, path, default_branch via probe, registered_at now). On basename collision across/within roots: abort with an error listing the colliding repo paths and instruct: register colliding repos manually with `register --name <unique> --path <path>` and re-run init excluding them (decision recorded in design doc §补充决策 4; non-interactive form of "ask user for a unique name").
  - Internal: `cmd_init(args) -> int` and `insert_service(conn, name, path) -> None` (probes default branch, ISO-8601 UTC timestamp).

- [ ] **Step 1: Write the failing tests** — (a) happy path with two code roots containing repos `api`, `web`: exit 0, db has both services with probed default branches, `git config --global multi-worktree.root` prints the workspace root (use a temp `GIT_CONFIG_GLOBAL` env var in tests so global state is isolated). (b) template without `{req}` → exit non-zero, no db created. (c) re-run init against same root: exit 0, services not duplicated. (d) init pointing config at another root that already has a populated db → error; with `--force` → proceeds. (e) two repos both named `api` under different roots → error naming both paths.

- [ ] **Step 2: Run tests, verify they fail**

Run: `python3 -m unittest discover -s skills/multi-worktree/scripts -p "test_*.py" -v`
Expected: FAIL (SystemExit "not implemented")

- [ ] **Step 3: Implement** `cmd_init` per behavior above; git config writes via `git config --global ...` inheriting the process env (tests set `GIT_CONFIG_GLOBAL`).

- [ ] **Step 4: Run tests, verify they pass**

Run: `python3 -m unittest discover -s skills/multi-worktree/scripts -p "test_*.py" -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add skills/multi-worktree/scripts/mwt.py skills/multi-worktree/scripts/test_mwt.py
git commit -m "feat: init command (workspace root, code-root scan, branch template)"
```

---

### Task 5: `register` and `list` commands

**Files:**
- Modify: `skills/multi-worktree/scripts/mwt.py`
- Test: `skills/multi-worktree/scripts/test_mwt.py`

**Interfaces:**
- Consumes: `open_db`, `insert_service` (Task 4), `probe_default_branch` (Task 2).
- Produces:
  - CLI: `mwt.py register --name <unique> --path <repo>` — path must exist and be a git repo (contains `.git`); name must not collide with an existing service; inserts with probed default branch. Exit 0; non-zero with message on violation.
  - CLI: `mwt.py list` — one line per service: `name\tpath\tdefault_branch\texists?` where exists = path still present on disk (`yes`/`missing`).

- [ ] **Step 1: Write the failing tests** — register happy path round-trips into db; register with bad path → non-zero; register duplicate name → non-zero; list output contains the registered line with `yes`, and after deleting the repo dir a re-list shows `missing`.

- [ ] **Step 2: Run tests, verify they fail**

Run: `python3 -m unittest discover -s skills/multi-worktree/scripts -p "test_*.py" -v`
Expected: FAIL

- [ ] **Step 3: Implement** both commands (thin wrappers over `insert_service`; list reads services ordered by name).

- [ ] **Step 4: Run tests, verify they pass**

Run: `python3 -m unittest discover -s skills/multi-worktree/scripts -p "test_*.py" -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add skills/multi-worktree/scripts/mwt.py skills/multi-worktree/scripts/test_mwt.py
git commit -m "feat: register and list commands"
```

---

### Task 6: `start` command — happy path

**Files:**
- Modify: `skills/multi-worktree/scripts/mwt.py`
- Test: `skills/multi-worktree/scripts/test_mwt.py`

**Interfaces:**
- Consumes: `open_db`, `valid_req_name`, `render_branch`, `probe_default_branch`, `get_config` (branch_template) from Tasks 1–2.
- Produces:
  - CLI: `mwt.py start <req> --services <name> [--service <name>...]` (at least one; or accept `--services a,b,c` comma form — pick comma form only, one flag).
  - Internal: `cmd_start(args) -> int`; `ensure_worktree(root: Path, conn, req_row: dict, service_row: dict, branch: str) -> tuple[str branch, str path]` — the single place that reconciles one service for one request (create / reuse per the rules below). Later tasks (7) extend, not replace, this function.
  - Behavior (design doc §新需求 + §补充决策 1/7): validate req name (Task 2) → reject unsafe names before any filesystem touch (Review Focus 4). Reject if request exists with status `archived` (message: use `restore`). Reject unknown service names with the list of known ones. Reject if the branch template is missing from config. Probe each repo's default branch fresh at start time. Branch = template rendered. Create `<root>/<req>/` if missing. For each service: if no relation row — if branch does not exist in repo: `git -C <repo> worktree add -b <branch> <worktree-path> <default-branch>`; if branch exists but no relation row for THIS request: error (branch not owned). Insert relation row + request row if new. Output: one line per service `service\tbranch\tpath`, plus a final `request dir: <path>` line.

- [ ] **Step 1: Write the failing tests** — temp workspace (init done via `cmd_init` internals or CLI with `GIT_CONFIG_GLOBAL`) + two fake repos; run start; assert: dirs `<ws>/<req>/<svc>` exist and are worktrees (`git -C <path> rev-parse --is-inside-work-tree` = true); branch names exist in each repo (`git rev-parse --verify feat/<req>`); db has request row (active) and two relation rows with branch + path; stdout lists both services. Name rejection: `mwt.py start ../evil --services api` → non-zero, and no `<ws>/../evil` directory created.

- [ ] **Step 2: Run tests, verify they fail**

Run: `python3 -m unittest discover -s skills/multi-worktree/scripts -p "test_*.py" -v`
Expected: FAIL

- [ ] **Step 3: Implement** `cmd_start` + `ensure_worktree` per behavior above.

- [ ] **Step 4: Run tests, verify they pass**

Run: `python3 -m unittest discover -s skills/multi-worktree/scripts -p "test_*.py" -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add skills/multi-worktree/scripts/mwt.py skills/multi-worktree/scripts/test_mwt.py
git commit -m "feat: start command creates branches and worktrees"
```

---

### Task 7: `start` — resume and conflict paths

**Files:**
- Modify: `skills/multi-worktree/scripts/mwt.py`
- Test: `skills/multi-worktree/scripts/test_mwt.py`

**Interfaces:**
- Consumes: `ensure_worktree`, `cmd_start` (Task 6).
- Produces: extends `ensure_worktree` with the owned-reuse rules; no new public names.

- [ ] **Step 1: Write the failing tests** — (a) re-run `start` with same args: exit 0, no duplicate relation rows, no new worktrees (mtimes/dirs unchanged), stdout still lists both. (b) partial-failure resume: after a start where service `b`'s repo path was made invalid (temporarily renamed), fix the path and re-run `start` with both services → `a` untouched, `b` created now, exactly two relation rows. (c) branch collision: pre-create branch `feat/<req>` in repo `api` manually (not via db), run start → non-zero with a message naming the branch and repo; db has no relation row for api. (d) worktree path occupied: create `<ws>/<req>/api/` containing a user file, then start → non-zero, user file intact. (e) archived request: archive it first (use Task 8's `cmd_archive` — if Task 8 not yet done, set `requests.status='archived'` via db directly), run start → non-zero, message contains `restore`.

- [ ] **Step 2: Run tests, verify they fail**

Run: `python3 -m unittest discover -s skills/multi-worktree/scripts -p "test_*.py" -v`
Expected: FAIL (cases a–e behave wrong or crash)

- [ ] **Step 3: Implement** in `ensure_worktree`/`cmd_start`: owned-reuse checks (relation row exists → verify path exists else re-create it at recorded path with recorded branch; path exists but not owned → error before touching; branch exists but unowned → error).

- [ ] **Step 4: Run tests, verify they pass**

Run: `python3 -m unittest discover -s skills/multi-worktree/scripts -p "test_*.py" -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add skills/multi-worktree/scripts/mwt.py skills/multi-worktree/scripts/test_mwt.py
git commit -m "feat: start resume, owned-reuse, and conflict refusal"
```

---

### Task 8: `archive` command with untracked-file quarantine

**Files:**
- Modify: `skills/multi-worktree/scripts/mwt.py`
- Test: `skills/multi-worktree/scripts/test_mwt.py`

**Interfaces:**
- Consumes: `open_db` (Task 1), relations/requests rows (Tasks 6–7).
- Produces:
  - CLI: `mwt.py archive <req> [--force]`.
  - Internal: `cmd_archive(args) -> int`; `dirty(worktree: Path) -> bool` (`git status --porcelain` non-empty); `untracked_files(worktree: Path) -> list[str]` (`git ls-files --others --exclude-standard`, relative paths).
  - Behavior (design doc §归档 + §补充决策 + Review Focus 1/5): request must exist; each relation with a worktree still on disk — if `dirty()` and no `--force`: error naming the service, nothing removed. With `--force`: move every untracked file (preserving relative subpaths) to `<req>/untracked-<service>/`, then `git worktree remove --force <path>`; if not dirty: plain `git worktree remove <path>`. Remove the now-empty `<req>/<service>/` directory if it still exists and is empty. Missing-on-disk worktrees: just record. All relations get `removed_at = now`; request status → `archived`, `archived_at = now`. Branches untouched. The requirement directory and any other files in it are never deleted.

- [ ] **Step 1: Write the failing tests** — (a) clean archive: after `archive`, worktree dirs gone, `git worktree list` in each repo no longer mentions them, request archived in db, `removed_at` set, `<req>/` directory still exists. (b) dirty without force: modify a tracked file inside a worktree, archive → non-zero, worktree still present, status still active. (c) force with untracked file: put `notes.txt` and `sub/dir/deep.txt` in the worktree, archive --force → non-zero NOT; worktree gone; `<req>/untracked-api/notes.txt` and `<req>/untracked-api/sub/dir/deep.txt` exist with original contents. (d) user file in req dir root survives: create `<req>/my-notes.md`, archive, assert it still exists (Review Focus 1).

- [ ] **Step 2: Run tests, verify they fail**

Run: `python3 -m unittest discover -s skills/multi-worktree/scripts -p "test_*.py" -v`
Expected: FAIL

- [ ] **Step 3: Implement** `cmd_archive`, `dirty`, `untracked_files`, and the quarantine move (`shutil.move`, creating parent dirs).

- [ ] **Step 4: Run tests, verify they pass**

Run: `python3 -m unittest discover -s skills/multi-worktree/scripts -p "test_*.py" -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add skills/multi-worktree/scripts/mwt.py skills/multi-worktree/scripts/test_mwt.py
git commit -m "feat: archive with dirty refusal and untracked-file quarantine"
```

---

### Task 9: `restore` and `status` commands

**Files:**
- Modify: `skills/multi-worktree/scripts/mwt.py`
- Test: `skills/multi-worktree/scripts/test_mwt.py`

**Interfaces:**
- Consumes: relations/requests rows (Tasks 6–8), `open_db` (Task 1).
- Produces:
  - CLI: `mwt.py restore <req>` — only for archived requests. For each relation in order: target path exists → error, nothing done for that service (and nothing clobbered; other services may still be restored — restore is per-service best-effort with per-service errors). Else `git -C <repo> worktree add <path> <branch>`; branch missing from repo → per-service error. On any success: set that relation's `removed_at = NULL`; if all relations restored, set request status → `active`, `archived_at = NULL` (design doc §恢复 + §补充决策 3).
  - CLI: `mwt.py status [<req>]` — without arg: one line per request `name\tstatus\tservices(n)\tcreated`. With arg: one line per relation `service\tbranch\tpath\tdir_exists?\tdirty?` plus request header line (Review Focus 5: dirty flag here).

- [ ] **Step 1: Write the failing tests** — (a) archive then restore: worktree dirs exist again on the recorded branches, `removed_at` NULL, status active; (b) restore with occupied path: create `<req>/api/` with a user file before restore → api errors, web (clean) restores, user file untouched; (c) restore of an active request → non-zero; (d) status without arg lists request lines; status with arg lists per-service lines and shows `dirty: yes` after modifying a tracked file in a worktree (Review Focus 5).

- [ ] **Step 2: Run tests, verify they fail**

Run: `python3 -m unittest discover -s skills/multi-worktree/scripts -p "test_*.py" -v`
Expected: FAIL

- [ ] **Step 3: Implement** both commands (`cmd_restore` reuses worktree-add logic similar to `ensure_worktree`'s non-`-b` path; `cmd_status` reads rows + `dirty()` from Task 8).

- [ ] **Step 4: Run tests, verify they pass**

Run: `python3 -m unittest discover -s skills/multi-worktree/scripts -p "test_*.py" -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add skills/multi-worktree/scripts/mwt.py skills/multi-worktree/scripts/test_mwt.py
git commit -m "feat: restore and status commands"
```

---

### Task 10: SKILL.md, README, and skill metadata

**Files:**
- Create: `skills/multi-worktree/SKILL.md`
- Create: `skills/multi-worktree/agents/openai.yaml` (mirror `skills/feishu-card-design/agents/openai.yaml` structure, adjusted fields)
- Modify: `README.md`

**Interfaces:**
- Consumes: all CLI subcommands (Tasks 4–9), with exact flags as implemented.
- Produces: the skill document the agent loads; no code.

- [ ] **Step 1: Write `SKILL.md`** — English, frontmatter `name: multi-worktree`, `description` covering trigger scenarios (start a multi-repo requirement workspace, set up worktrees, archive/restore a requirement), `metadata.short-description`. Body covers:
  1. Initialization check: run `git config --global multi-worktree.root`; if unset → gather by dialogue (workspace root, one or more code roots, branch template with `{req}`) then run `mwt.py init` non-interactively; explain name-collision error handling (register manually with unique names, per design doc).
  2. New requirement flow: dialogue to pick services (run `mwt.py list` and present), name the request (user ID else `YYYYMMDD-<english-brief>`), run `mwt.py start <req> --services a,b,c`, report the printed worktree paths so the user can open them.
  3. Housekeeping: `status` before archive to warn about dirty worktrees; `archive` (mention `--force` quarantines untracked files to `untracked-<service>/` — never destructive to user files); `restore` to revive.
  4. Hard rules for the agent: never hand-craft `git worktree`/sqlite commands to work around the CLI; on CLI errors, surface them verbatim to the user instead of improvising.
- [ ] **Step 2: Write `agents/openai.yaml`** mirroring the existing skill's metadata fields.
- [ ] **Step 3: Update `README.md`** — add `multi-worktree` to 安装 (`--skill` example), Skill 一览 (with example trigger requests), and 目录结构 (new skill tree).
- [ ] **Step 4: Verify** — run the full suite once more; run `python3 skills/multi-worktree/scripts/mwt.py --help` and `mwt.py status` (uninitialized) and confirm exit codes/messages are sane.

Run: `python3 -m unittest discover -s skills/multi-worktree/scripts -p "test_*.py" -v`
Expected: PASS (all tasks)

- [ ] **Step 5: Commit**

```bash
git add skills/multi-worktree/ README.md
git commit -m "docs: multi-worktree SKILL.md, metadata, and README"
```
