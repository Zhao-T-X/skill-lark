import tempfile
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
