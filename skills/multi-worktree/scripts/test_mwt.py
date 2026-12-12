"""Integration tests for the multi-worktree CLI (mwt.py)."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import mwt


def make_repo(parent: Path, name: str) -> Path:
    """Create a real git repo with one commit under parent/name."""
    repo = parent / name
    repo.mkdir(parents=True)
    env = os.environ.copy()
    env["GIT_AUTHOR_NAME"] = "t"
    env["GIT_AUTHOR_EMAIL"] = "t@example.com"
    env["GIT_COMMITTER_NAME"] = "t"
    env["GIT_COMMITTER_EMAIL"] = "t@example.com"
    subprocess.run(["git", "init", str(repo)], check=True, capture_output=True)
    (repo / "README.md").write_text("x\n")
    subprocess.run(["git", "-C", str(repo), "add", "README.md"], check=True,
                   capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True,
                   capture_output=True, env=env)
    return repo


class TempRootTestCase(unittest.TestCase):
    """Base: a temp dir per test, cleaned up."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="mwt-test-"))
        self.addCleanup(lambda: subprocess.run(
            ["chmod", "-R", "u+w", str(self.tmp)], capture_output=True))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, True))


class OpenDbTest(TempRootTestCase):
    def test_creates_all_four_tables(self):
        conn = mwt.open_db(self.tmp)
        names = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertEqual(names, {"services", "requests", "relations", "config"})

    def test_idempotent_when_called_twice(self):
        mwt.open_db(self.tmp).close()
        conn = mwt.open_db(self.tmp)  # must not raise
        names = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertEqual(names, {"services", "requests", "relations", "config"})

    def test_db_file_location(self):
        conn = mwt.open_db(self.tmp)
        self.assertTrue(mwt.db_path(self.tmp).exists())
        self.assertEqual(mwt.db_path(self.tmp), self.tmp / mwt.DB_NAME)
        conn.close()


class ConfigTest(TempRootTestCase):
    def test_round_trip(self):
        conn = mwt.open_db(self.tmp)
        mwt.set_config(conn, "branch_template", "feat/{req}")
        self.assertEqual(mwt.get_config(conn, "branch_template"), "feat/{req}")

    def test_missing_key_returns_none(self):
        conn = mwt.open_db(self.tmp)
        self.assertIsNone(mwt.get_config(conn, "nope"))


class MakeRepoTest(TempRootTestCase):
    def test_repo_has_git_dir_and_commit(self):
        repo = make_repo(self.tmp, "api")
        self.assertTrue((repo / ".git").exists())
        out = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            check=True, capture_output=True, text=True).stdout.strip()
        self.assertEqual(len(out), 40)


if __name__ == "__main__":
    unittest.main()
