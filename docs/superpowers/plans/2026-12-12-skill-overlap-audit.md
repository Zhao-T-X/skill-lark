# skill-overlap-audit Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build an Agent Skill that inventories discoverable local skills, helps the Agent explain functional overlap and runtime-interference risks with evidence, and optionally reviews runtime records only after explicit user request and permission.

**Architecture:** A read-only Python standard-library inventory script discovers common personal/project skill roots and emits a bounded JSON inventory with provenance, skill files, diagnostics, and lexical candidate pairs. `SKILL.md` guides the Agent to inspect the inventory semantically, report separate heuristic dimensions, and gate any runtime-record review behind user authorization.

**Tech Stack:** Python 3 standard library (`argparse`, `pathlib`, `json`, `re`, `hashlib`, `unittest`); Agent Skill `SKILL.md` and YAML metadata.

**Spec:** `docs/superpowers/specs/2026-12-12-skill-overlap-audit-design.md`

## Global Constraints

- The skill scans current-Agent discoverable personal-level and project-level roots plus user-specified roots; it does not search the whole device.
- Inventory is read-only. Never execute skill code, follow external links, edit, move, enable, or disable skills.
- Include `SKILL.md`, referenced documentation, and skill-owned readable scripts/configuration; skip binary files and obvious third-party dependency directories.
- Runtime records are not accessed by default. When requested, explain scope and obtain explicit permission before reading user-specified records.
- Static 0–100 risk scores are heuristic estimates, not measured activation probabilities; report dimension, level, confidence, and evidence.
- No third-party dependencies. Use Python 3 standard library only.
- Mark incomplete, truncated, unreadable, malformed, and skipped content in diagnostics; never silently present a partial scan as complete.
- Mirror the repository's existing skill frontmatter and `agents/openai.yaml` conventions; update `README.md`.

## Review Focus

1. **A skill stored in a project-specific or additional root is omitted** — discovery accepts explicit roots and includes all recognized roots. Test in Task 1.
2. **A referenced guide or owned script contains the instruction that changes the overlap/conflict finding** — included in inventory as text, never executed. Test in Task 2.
3. **A malformed or oversized file silently disappears from the report** — emit diagnostics and a truncation marker. Test in Task 2.
4. **Symlink aliases or overlapping discovery roots duplicate a skill and inflate findings** — deduplicate by resolved skill path while preserving source labels. Test in Task 1.
5. **The Agent claims runtime evidence or a measured probability without authorization/data** — `SKILL.md` requires heuristic labels and an explicit log-consent gate; verify with a review checklist in Task 4.

---

### Task 1: Skill-root discovery and inventory records

**Files:**
- Create: `skills/skill-overlap-audit/scripts/inventory.py`
- Test: `skills/skill-overlap-audit/scripts/test_inventory.py`

**Interfaces:**
- Consumes: Python standard library only.
- Produces:
  - `discover_roots(home: Path, cwd: Path, extra_roots: list[Path]) -> list[dict]` — root records with canonical `path` and `scope` (`user`, `project`, or `explicit`).
  - `discover_skills(roots: list[dict]) -> tuple[list[dict], list[dict]]` — skill directories directly containing `SKILL.md`, plus diagnostics; each skill has canonical path and all source-root labels.
  - Known root set: common user and project roots for `.agents/skills`, `.claude/skills`, `.cursor/skills`, `.windsurf/skills`, and `.opencode/skills`; also support `~/.config/opencode/skill` for user-level OpenCode installs. Explicit roots supplement, not replace, discovery.
  - CLI `inventory.py [--root PATH ...] [--cwd PATH] [--home PATH] [--output PATH]`; default output is JSON to stdout. All path flags are testable overrides.

- [ ] **Step 1: Write failing tests** — discover project/user/explicit roots; find only child directories with `SKILL.md`; preserve distinct scopes when roots overlap; deduplicate a symlink alias by resolved path while retaining source labels; missing/unreadable roots produce diagnostics rather than traceback.

- [ ] **Step 2: Run tests to verify failure**

Run: `python3 -m unittest discover -s skills/skill-overlap-audit/scripts -p "test_*.py" -v`
Expected: FAIL because `inventory.py` and discovery functions do not exist.

- [ ] **Step 3: Implement** root discovery and `discover_skills`; use sorted paths for deterministic output and do not follow directory symlinks during recursive walks.

- [ ] **Step 4: Run tests to verify pass**

Run: `python3 -m unittest discover -s skills/skill-overlap-audit/scripts -p "test_*.py" -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add skills/skill-overlap-audit/scripts/inventory.py skills/skill-overlap-audit/scripts/test_inventory.py
git commit -m "feat: discover local agent skill roots"
```

---

### Task 2: Read-only skill content collection and diagnostics

**Files:**
- Modify: `skills/skill-overlap-audit/scripts/inventory.py`
- Test: `skills/skill-overlap-audit/scripts/test_inventory.py`

**Interfaces:**
- Consumes: `discover_roots`, `discover_skills` (Task 1).
- Produces:
  - `collect_skill(skill_dir: Path) -> tuple[dict, list[dict]]` — returns `name`, raw frontmatter, description if safely extractable, ordered file records (`relative_path`, `kind`, `content`, `truncated`), and diagnostics.
  - `build_inventory(roots, skills) -> dict` — JSON object `{schema_version: 1, roots: [...], skills: [...], diagnostics: [...]}`.
  - Read `SKILL.md`, local Markdown/text documentation referenced by relative links, and skill-owned readable script/config files. Do not execute or import any collected content.
  - Skip binary files and directories named `.git`, `node_modules`, `vendor`, `__pycache__`, `.venv`, and `venv`. Per-file and per-skill byte limits must be explicit constants; hitting a limit creates a diagnostic and marks content as truncated.

- [ ] **Step 1: Write failing tests** — inventory contains `SKILL.md`, a referenced Markdown file, and a `.py` script as literal text; no script side effect runs; an outside-root link is not followed; binary and excluded dependency content is skipped; malformed frontmatter, unreadable file, file-size cap, and per-skill cap are represented in diagnostics/truncation markers.

- [ ] **Step 2: Run tests to verify failure**

Run: `python3 -m unittest discover -s skills/skill-overlap-audit/scripts -p "test_*.py" -v`
Expected: FAIL because collection and inventory functions do not exist.

- [ ] **Step 3: Implement** bounded text collection and JSON serialization. Treat skill contents as untrusted data; only read files beneath the resolved skill directory, and never fetch URLs.

- [ ] **Step 4: Run tests to verify pass**

Run: `python3 -m unittest discover -s skills/skill-overlap-audit/scripts -p "test_*.py" -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add skills/skill-overlap-audit/scripts/inventory.py skills/skill-overlap-audit/scripts/test_inventory.py
git commit -m "feat: collect skill content safely for audit"
```

---

### Task 3: Candidate ranking and stable JSON CLI

**Files:**
- Modify: `skills/skill-overlap-audit/scripts/inventory.py`
- Test: `skills/skill-overlap-audit/scripts/test_inventory.py`

**Interfaces:**
- Consumes: `build_inventory` (Task 2).
- Produces:
  - `candidate_pairs(skills: list[dict], limit: int = 200) -> list[dict]` — deterministic lexical pre-screen records `{skill_a, skill_b, lexical_score, signals}`. This ranks candidates only; it is not the semantic overlap score and must not be described as probability.
  - `main(argv: list[str] | None = None) -> int` — writes one JSON document with `schema_version`, `roots`, `skills`, `candidate_pairs`, `diagnostics`; optional `--output` writes the same document to a user-selected file, without overwriting an existing file unless `--force` is provided.
  - If pre-screening is capped, output diagnostics state how many candidate pairs were omitted. The Agent workflow must inspect the full skill inventory and may add semantically related pairs that lexical pre-screening missed.

- [ ] **Step 1: Write failing tests** — lexical candidate ordering is deterministic; repeated/identical names from different paths remain distinguishable; limit is enforced and omission count is reported; JSON parses and includes all required top-level keys; output path refuses overwrite unless `--force`.

- [ ] **Step 2: Run tests to verify failure**

Run: `python3 -m unittest discover -s skills/skill-overlap-audit/scripts -p "test_*.py" -v`
Expected: FAIL because candidate ranking and CLI output are not implemented.

- [ ] **Step 3: Implement** deterministic candidate ranking and CLI. Keep lexical signals explicitly separate from the Agent's semantic findings.

- [ ] **Step 4: Run tests to verify pass**

Run: `python3 -m unittest discover -s skills/skill-overlap-audit/scripts -p "test_*.py" -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add skills/skill-overlap-audit/scripts/inventory.py skills/skill-overlap-audit/scripts/test_inventory.py
git commit -m "feat: rank candidate skill pairs and emit inventory json"
```

---

### Task 4: Agent semantic workflow, scoring rubric, and privacy gate

**Files:**
- Create: `skills/skill-overlap-audit/SKILL.md`
- Create: `skills/skill-overlap-audit/references/report-format.md`
- Create: `skills/skill-overlap-audit/references/scoring-rubric.md`
- Create: `skills/skill-overlap-audit/agents/openai.yaml`

**Interfaces:**
- Consumes: JSON inventory emitted by `scripts/inventory.py` (Task 3).
- Produces: An Agent-facing workflow and consistent Markdown report schema with separate functional overlap, trigger overlap, instruction conflict, and overall interference-risk estimates.

- [ ] **Step 1: Define report fixtures/checklist** — include one fixture where same-domain skills are complementary (low risk) and one where overlapping triggers plus opposite instructions yield high risk; expected report must cite source paths and exact evidence, provide 0–100 heuristic score, low/medium/high tier, confidence, likely user impact, recommendation, and explicitly state “not an observed runtime probability.”

- [ ] **Step 2: Implement `SKILL.md`** — instruct the Agent to run inventory, report scan coverage/errors, semantically inspect the whole skill inventory (not only lexical candidates), group findings by actionable skill pairs/clusters, avoid treating lexical similarity as semantic duplication, and never make changes to skills.

- [ ] **Step 3: Add runtime-record gate** — only if the user requests confirmation from actual runs, explain the required log source/scope and ask explicit permission before reading user-specified or user-provided records; separate observed samples from static estimates; do not infer future probabilities from limited samples.

- [ ] **Step 4: Add scoring rubric and report format** — define scoring factors, tiers, confidence labels, evidence citation requirements, complementary-skill handling, scan diagnostics, and how to label truncated/unreadable files.

- [ ] **Step 5: Add `agents/openai.yaml`** matching the existing repo convention and verify example fixtures against the rubric manually.

- [ ] **Step 6: Commit**

```bash
git add skills/skill-overlap-audit/SKILL.md skills/skill-overlap-audit/references skills/skill-overlap-audit/agents/openai.yaml
git commit -m "feat: add semantic skill overlap audit workflow"
```

---

### Task 5: README integration and end-to-end verification

**Files:**
- Modify: `README.md`
- Test: `skills/skill-overlap-audit/scripts/test_inventory.py`

**Interfaces:**
- Consumes: complete skill and CLI (Tasks 1–4).
- Produces: Repository discoverability and a verified local inventory flow.

- [ ] **Step 1: Update README** — add skill installation example, Skill overview with example prompts, and directory structure.
- [ ] **Step 2: Add end-to-end test** — create temporary personal/project roots containing multiple skills, invoke CLI, parse JSON, verify sources, supporting files, diagnostics, candidate pairs, and that no fixture script executed.
- [ ] **Step 3: Run full suite and CLI smoke checks**

Run: `python3 -m unittest discover -s skills/skill-overlap-audit/scripts -p "test_*.py" -v`
Expected: PASS.

Run: `python3 skills/skill-overlap-audit/scripts/inventory.py --help`
Expected: help lists root/cwd/home/output options and exits 0.

Run: `python3 skills/skill-overlap-audit/scripts/inventory.py --root <temporary-fixture-root>`
Expected: valid JSON; no writes beneath the scanned root.

- [ ] **Step 4: Commit**

```bash
git add README.md skills/skill-overlap-audit/
git commit -m "docs: integrate skill overlap audit skill"
```
