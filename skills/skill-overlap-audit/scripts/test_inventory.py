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


if __name__ == "__main__":
    unittest.main()
