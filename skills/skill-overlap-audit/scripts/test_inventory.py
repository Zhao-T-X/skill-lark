import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import inventory


class DiscoveryTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.home = self.base / "home"
        self.cwd = self.base / "project"
        self.home.mkdir()
        self.cwd.mkdir()

    def make_skill(self, root: Path, name: str) -> Path:
        skill = root / name
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("---\nname: " + name + "\n---\n")
        return skill

    def test_discovers_user_project_and_explicit_roots(self):
        user_skills = self.home / ".agents" / "skills"
        project_skills = self.cwd / ".claude" / "skills"
        extra_skills = self.base / "custom-skills"
        user_skills.mkdir(parents=True)
        project_skills.mkdir(parents=True)
        extra_skills.mkdir()

        roots = inventory.discover_roots(
            self.home, self.cwd, [extra_skills])

        found = {(Path(r["path"]), r["scope"]) for r in roots}
        self.assertIn((user_skills.resolve(), "user"), found)
        self.assertIn((project_skills.resolve(), "project"), found)
        self.assertIn((extra_skills.resolve(), "explicit"), found)

    def test_discovers_only_direct_skill_children(self):
        root = self.base / "skills"
        self.make_skill(root, "alpha")
        (root / "plain-dir").mkdir(parents=True)
        nested = root / "container" / "nested-skill"
        nested.mkdir(parents=True)
        (nested / "SKILL.md").write_text("# nested\n")

        skills, diagnostics = inventory.discover_skills([
            {"path": str(root), "scope": "explicit"}])

        self.assertEqual([s["name"] for s in skills], ["alpha"])
        self.assertEqual(diagnostics, [])

    def test_overlapping_roots_keep_both_source_labels(self):
        root = self.base / "skills"
        skill = self.make_skill(root, "shared")

        skills, diagnostics = inventory.discover_skills([
            {"path": str(root), "scope": "user"},
            {"path": str(root), "scope": "project"},
        ])

        self.assertEqual(diagnostics, [])
        self.assertEqual(len(skills), 1)
        self.assertEqual(Path(skills[0]["path"]), skill.resolve())
        self.assertEqual(
            {source["scope"] for source in skills[0]["sources"]},
            {"user", "project"},
        )

    def test_symlink_alias_is_deduplicated_but_source_is_preserved(self):
        root = self.base / "skills"
        alias = self.base / "skills-alias"
        skill = self.make_skill(root, "linked")
        try:
            alias.symlink_to(root, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"directory symlinks unavailable: {exc}")

        skills, diagnostics = inventory.discover_skills([
            {"path": str(root), "scope": "user"},
            {"path": str(alias), "scope": "explicit"},
        ])

        self.assertEqual(diagnostics, [])
        self.assertEqual(len(skills), 1)
        self.assertEqual(Path(skills[0]["path"]), skill.resolve())
        self.assertEqual(
            {source["scope"] for source in skills[0]["sources"]},
            {"user", "explicit"},
        )

    def test_missing_root_is_reported_as_diagnostic(self):
        missing = self.base / "does-not-exist"

        skills, diagnostics = inventory.discover_skills([
            {"path": str(missing), "scope": "explicit"}])

        self.assertEqual(skills, [])
        self.assertEqual(len(diagnostics), 1)
        self.assertEqual(diagnostics[0]["path"], str(missing))
        self.assertIn("not found", diagnostics[0]["message"].lower())


class ContentCollectionTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.skill_dir = self.base / "skill"
        self.skill_dir.mkdir()

    def test_reads_skill_docs_and_scripts_as_text_without_running_them(self):
        sentinel = self.base / "executed"
        (self.skill_dir / "SKILL.md").write_text(
            "---\nname: sample\ndescription: test skill\n---\n"
            "[guide](references/guide.md)\n"
        )
        refs = self.skill_dir / "references"
        refs.mkdir()
        (refs / "guide.md").write_text("The guide says be precise.\n")
        scripts = self.skill_dir / "scripts"
        scripts.mkdir()
        source = (
            "from pathlib import Path\n"
            f"Path({str(sentinel)!r}).write_text('ran')\n"
        )
        (scripts / "helper.py").write_text(source)

        skill, diagnostics = inventory.collect_skill(self.skill_dir)

        files = {f["relative_path"]: f["content"] for f in skill["files"]}
        self.assertIn("SKILL.md", files)
        self.assertIn("references/guide.md", files)
        self.assertEqual(files["scripts/helper.py"], source)
        self.assertFalse(sentinel.exists())
        self.assertEqual(diagnostics, [])

    def test_does_not_follow_links_outside_skill_root(self):
        outside = self.base / "private.md"
        outside.write_text("must not be read")
        (self.skill_dir / "SKILL.md").write_text(
            "---\nname: sample\n---\n[private](../private.md)\n"
        )

        skill, diagnostics = inventory.collect_skill(self.skill_dir)

        self.assertEqual([f["relative_path"] for f in skill["files"]], ["SKILL.md"])
        self.assertTrue(any("outside skill root" in d["message"] for d in diagnostics))
        self.assertNotIn("must not be read", repr(skill))

    def test_skips_binary_files_and_obvious_dependency_directories(self):
        (self.skill_dir / "SKILL.md").write_text("---\nname: sample\n---\n")
        (self.skill_dir / "image.bin").write_bytes(b"\x00\x01\x02")
        vendor = self.skill_dir / "vendor"
        vendor.mkdir()
        (vendor / "vendored.md").write_text("third party")
        (self.skill_dir / "__pycache__").mkdir()
        (self.skill_dir / "__pycache__" / "module.py").write_text("compiled cache")

        skill, diagnostics = inventory.collect_skill(self.skill_dir)

        paths = {f["relative_path"] for f in skill["files"]}
        self.assertEqual(paths, {"SKILL.md"})
        self.assertTrue(any("binary" in d["message"].lower() for d in diagnostics))
        self.assertTrue(any("vendor" in d["message"] for d in diagnostics))

    def test_malformed_frontmatter_and_missing_reference_are_reported(self):
        (self.skill_dir / "SKILL.md").write_text(
            "---\nname: sample\n[guide](missing.md)\n"
        )

        skill, diagnostics = inventory.collect_skill(self.skill_dir)

        self.assertIsNone(skill["description"])
        messages = " ".join(d["message"].lower() for d in diagnostics)
        self.assertIn("frontmatter", messages)
        self.assertIn("missing", messages)

    def test_unreadable_file_is_reported_without_aborting_inventory(self):
        skill_md = self.skill_dir / "SKILL.md"
        skill_md.write_text("---\nname: sample\n---\n")
        blocked = self.skill_dir / "blocked.py"
        blocked.write_text("print('never run')\n")
        original_open = Path.open

        def selective_open(path, *args, **kwargs):
            if path.resolve(strict=False) == blocked.resolve(strict=False):
                raise PermissionError("fixture denies read")
            return original_open(path, *args, **kwargs)

        with mock.patch.object(Path, "open", selective_open):
            skill, diagnostics = inventory.collect_skill(self.skill_dir)

        self.assertIn("SKILL.md", {f["relative_path"] for f in skill["files"]})
        self.assertNotIn("blocked.py", {f["relative_path"] for f in skill["files"]})
        self.assertTrue(any(
            Path(d["path"]).resolve(strict=False) == blocked.resolve(strict=False)
            and "cannot read file" in d["message"]
            for d in diagnostics))

    def test_file_size_limit_marks_content_truncated(self):
        (self.skill_dir / "SKILL.md").write_text(
            "---\nname: sample\n---\n" + ("x" * 100)
        )

        with mock.patch.object(inventory, "MAX_FILE_BYTES", 40):
            skill, diagnostics = inventory.collect_skill(self.skill_dir)

        record = skill["files"][0]
        self.assertTrue(record["truncated"])
        self.assertLessEqual(len(record["content"].encode("utf-8")), 40)
        self.assertTrue(any("file size limit" in d["message"] for d in diagnostics))

    def test_total_skill_size_limit_marks_remaining_content_truncated(self):
        (self.skill_dir / "SKILL.md").write_text("---\nname: sample\n---\n")
        (self.skill_dir / "a.md").write_text("a" * 20)
        (self.skill_dir / "b.md").write_text("b" * 20)

        with mock.patch.object(inventory, "MAX_FILE_BYTES", 100):
            with mock.patch.object(inventory, "MAX_SKILL_BYTES", 45):
                skill, diagnostics = inventory.collect_skill(self.skill_dir)

        self.assertTrue(any(f["truncated"] for f in skill["files"]))
        self.assertTrue(any("skill size limit" in d["message"] for d in diagnostics))

    def test_build_inventory_includes_skill_records_and_diagnostics(self):
        (self.skill_dir / "SKILL.md").write_text(
            "---\nname: sample\ndescription: useful skill\n---\n"
        )
        roots = [{"path": str(self.base), "scope": "explicit"}]
        skills, diagnostics = inventory.discover_skills(roots)

        result = inventory.build_inventory(roots, skills)

        self.assertEqual(result["schema_version"], 1)
        self.assertEqual(result["roots"], roots)
        self.assertEqual(result["skills"][0]["name"], "sample")
        self.assertEqual(result["skills"][0]["description"], "useful skill")
        self.assertEqual(result["diagnostics"], diagnostics)


class CandidateAndCliTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / "skills"
        self.root.mkdir()
        self.home = self.base / "home"
        self.cwd = self.base / "cwd"
        self.home.mkdir()
        self.cwd.mkdir()

    def make_skill(self, name, description, body=""):
        skill_dir = self.root / name
        skill_dir.mkdir()
        (skill_dir / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: {description}\n---\n{body}\n"
        )
        return {
            "name": name,
            "path": str(skill_dir.resolve()),
            "description": description,
            "frontmatter": f"name: {name}\ndescription: {description}",
            "files": [{
                "relative_path": "SKILL.md",
                "kind": "markdown",
                "content": body,
                "truncated": False,
            }],
            "sources": [{"path": str(self.root), "scope": "explicit"}],
        }

    def test_candidate_pairs_rank_lexical_signals_not_semantics(self):
        skills = [
            self.make_skill("alert-summary", "Summarize service alerts"),
            self.make_skill("alert-review", "Review service alerts"),
            self.make_skill("recipe-helper", "Suggest dinner recipes"),
        ]

        pairs = inventory.candidate_pairs(skills)

        self.assertEqual(
            {pairs[0]["skill_a"], pairs[0]["skill_b"]},
            {skills[0]["path"], skills[1]["path"]},
        )
        self.assertGreater(pairs[0]["lexical_score"], 0)
        self.assertIn("alerts", pairs[0]["signals"])
        self.assertNotIn("overlap_score", pairs[0])

    def test_same_skill_names_at_different_paths_remain_distinct(self):
        first = self.make_skill("helper", "Manage skill inventory")
        second_dir = self.base / "other" / "helper"
        second_dir.mkdir(parents=True)
        (second_dir / "SKILL.md").write_text("---\nname: helper\n---\n")
        second = {
            **first,
            "path": str(second_dir.resolve()),
            "description": "Manage skill inventory",
        }

        pairs = inventory.candidate_pairs([first, second])

        self.assertEqual(len(pairs), 1)
        self.assertNotEqual(pairs[0]["skill_a"], pairs[0]["skill_b"])

    def test_cli_json_schema_and_pair_omission_diagnostic(self):
        for i in range(3):
            self.make_skill(f"skill-{i}", "shared inventory audit")
        output = io.StringIO()
        with mock.patch.object(inventory, "MAX_CANDIDATE_PAIRS", 1):
            with contextlib.redirect_stdout(output):
                result = inventory.main([
                    "--root", str(self.root),
                    "--home", str(self.home),
                    "--cwd", str(self.cwd),
                ])

        self.assertEqual(result, 0)
        parsed = json.loads(output.getvalue())
        self.assertEqual(
            set(parsed),
            {"schema_version", "roots", "skills", "candidate_pairs", "diagnostics"},
        )
        self.assertEqual(len(parsed["skills"]), 3)
        self.assertEqual(len(parsed["candidate_pairs"]), 1)
        self.assertTrue(any("2 candidate pairs omitted" in d["message"]
                            for d in parsed["diagnostics"]))

    def test_output_file_refuses_overwrite_unless_force(self):
        self.make_skill("one", "inventory skills")
        output_path = self.base / "inventory.json"
        output_path.write_text("keep")

        with contextlib.redirect_stderr(io.StringIO()):
            result = inventory.main([
                "--root", str(self.root), "--home", str(self.home),
                "--cwd", str(self.cwd), "--output", str(output_path)])
        self.assertEqual(result, 1)
        self.assertEqual(output_path.read_text(), "keep")

        result = inventory.main([
            "--root", str(self.root), "--home", str(self.home),
            "--cwd", str(self.cwd), "--output", str(output_path), "--force"])
        self.assertEqual(result, 0)
        parsed = json.loads(output_path.read_text())
        self.assertEqual(len(parsed["skills"]), 1)

    def test_end_to_end_inventory_covers_sources_and_does_not_execute_or_write(self):
        personal_root = self.home / ".agents" / "skills"
        project_root = self.cwd / ".claude" / "skills"
        extra_root = self.base / "extra-skills"
        personal_root.mkdir(parents=True)
        project_root.mkdir(parents=True)
        extra_root.mkdir()

        writer = personal_root / "doc-writer"
        writer.mkdir()
        (writer / "SKILL.md").write_text(
            "---\nname: doc-writer\n"
            "description: Use when writing user-facing technical documentation.\n"
            "---\n"
            "[guide](references/guide.md)\n"
        )
        (writer / "references").mkdir()
        (writer / "references" / "guide.md").write_text("Write with evidence.\n")
        marker = self.base / "script-ran"
        (writer / "scripts").mkdir()
        (writer / "scripts" / "side-effect.py").write_text(
            f"from pathlib import Path\nPath({str(marker)!r}).touch()\n"
        )

        report = project_root / "report-writer"
        report.mkdir()
        (report / "SKILL.md").write_text(
            "---\nname: report-writer\n"
            "description: Use when writing reports or technical documentation.\n"
            "---\n"
        )
        api = extra_root / "api-reference"
        api.mkdir()
        (api / "SKILL.md").write_text(
            "---\nname: api-reference\n"
            "description: Use when documenting public APIs.\n"
            "---\n"
        )
        before = {
            str(path.relative_to(self.base))
            for path in self.base.rglob("*")
            if path.is_file()
        }
        output_path = self.base / "inventory.json"
        script = Path(__file__).resolve().with_name("inventory.py")

        result = subprocess.run(
            [
                sys.executable, str(script),
                "--home", str(self.home),
                "--cwd", str(self.cwd),
                "--root", str(extra_root),
                "--output", str(output_path),
            ],
            capture_output=True,
            text=True,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertFalse(marker.exists())
        payload = json.loads(output_path.read_text())
        by_name = {skill["name"]: skill for skill in payload["skills"]}
        self.assertEqual(set(by_name), {"doc-writer", "report-writer", "api-reference"})
        self.assertIn(
            {"path": str(writer.resolve()), "scope": "user"},
            by_name["doc-writer"]["sources"],
        )
        self.assertIn(
            "references/guide.md",
            {file["relative_path"] for file in by_name["doc-writer"]["files"]},
        )
        self.assertTrue(any(
            {pair["skill_a"], pair["skill_b"]}
            == {by_name["doc-writer"]["path"], by_name["report-writer"]["path"]}
            for pair in payload["candidate_pairs"]
        ))
        self.assertEqual(payload["diagnostics"], [])
        after = {
            str(path.relative_to(self.base))
            for path in self.base.rglob("*")
            if path.is_file()
        }
        self.assertEqual(after - before, {"inventory.json"})
        self.assertEqual(before - after, set())


if __name__ == "__main__":
    unittest.main()
