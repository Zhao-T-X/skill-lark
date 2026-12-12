"""Black-box tests for the POSIX shell multi-worktree CLI.

Python is used only as a test harness; the shipped skill needs git + sqlite3.
"""

import os
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path

MWT = Path(__file__).resolve().parent / "mwt.sh"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mwt-test-"))
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.cfg = str(self.tmp / "gitconfig")
        self.ws = self.tmp / "ws"
        self.code = self.tmp / "code"

    def env(self):
        env = os.environ.copy()
        env["GIT_CONFIG_GLOBAL"] = self.cfg
        env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@e",
                   GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@e")
        return env

    def run_mwt(self, *args, check=False):
        r = subprocess.run(["sh", str(MWT), *map(str, args)],
                           capture_output=True, text=True, env=self.env())
        if check:
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def make_repo(self, parent, name, branch="main"):
        repo = Path(parent) / name
        repo.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", "-b", branch, str(repo)],
                       check=True, env=self.env())
        (repo / "README.md").write_text("x\n")
        subprocess.run(["git", "-C", str(repo), "add", "."], check=True, env=self.env())
        subprocess.run(["git", "-C", str(repo), "commit", "-qm", "init"],
                       check=True, env=self.env())
        return repo

    def init(self, ws=None, code=None, template="feat/{req}", extra=(), check=False):
        ws = ws or self.ws
        code = code or self.code
        return self.run_mwt("init", "--workspace-root", ws,
                            "--code-root", code,
                            "--branch-template", template, *extra,
                            check=check)

    def setup_ws(self, repos=("api", "web")):
        for name in repos:
            self.make_repo(self.code, name)
        self.init(check=True)

    def db(self):
        return sqlite3.connect(self.ws / ".multi-worktree.db")

    def rows(self, sql, params=()):
        conn = self.db()
        try:
            return conn.execute(sql, params).fetchall()
        finally:
            conn.close()


class InitTest(Base):
    def test_registers_services_and_template(self):
        self.setup_ws()
        self.assertEqual(self.rows("SELECT name, default_branch FROM services ORDER BY name"),
                         [("api", "main"), ("web", "main")])
        self.assertEqual(self.rows("SELECT value FROM config WHERE key='branch_template'"),
                         [("feat/{req}",)])

    def test_rerun_is_idempotent(self):
        self.setup_ws()
        self.init(check=True)
        self.assertEqual(self.rows("SELECT count(*) FROM services"), [(2,)])

    def test_invalid_template_fails_before_writing_state(self):
        self.make_repo(self.code, "api")
        r = self.init(template="feat")
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse((self.ws / ".multi-worktree.db").exists())
        cfg = subprocess.run(["git", "config", "--global", "--get",
                              "multi-worktree.root"], capture_output=True,
                             text=True, env=self.env())
        self.assertNotEqual(cfg.returncode, 0)

    def test_ghost_code_root_fails(self):
        r = self.init(code=self.tmp / "ghost")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not an existing directory", r.stderr)

    def test_zero_repos_warns(self):
        empty = self.tmp / "empty"
        empty.mkdir()
        r = self.init(code=empty)
        self.assertEqual(r.returncode, 0)
        self.assertIn("no git repos found", r.stderr)

    def test_collision_lists_both_paths(self):
        a = self.tmp / "one"
        b = self.tmp / "two"
        a.mkdir(); b.mkdir()
        first = self.make_repo(a, "api")
        second = self.make_repo(b, "api")
        r = self.run_mwt("init", "--workspace-root", self.ws,
                         "--code-root", a, "--code-root", b,
                         "--branch-template", "feat/{req}")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(str(first), r.stderr)
        self.assertIn(str(second), r.stderr)

    def test_invalid_name_can_be_registered_manually(self):
        cn = self.tmp / "cn"
        repo = self.make_repo(cn, "订单服务")
        r = self.init(code=cn)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("invalid service name", r.stderr)
        r = self.run_mwt("register", "--name", "orders", "--path", repo)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.rows("SELECT name FROM services"), [("orders",)])

    def test_existing_populated_db_refused_without_force(self):
        self.setup_ws()
        other = self.tmp / "other-ws"
        r = self.init(ws=other)
        self.assertNotEqual(r.returncode, 0)
        r = self.init(ws=other, extra=("--force",))
        self.assertEqual(r.returncode, 0, r.stderr)


class RegisterListTest(Base):
    def setUp(self):
        super().setUp()
        self.setup_ws()

    def test_register_and_list(self):
        extra = self.make_repo(self.code, "billing")
        self.assertEqual(self.run_mwt("register", "--name", "billing",
                                      "--path", extra).returncode, 0)
        r = self.run_mwt("list")
        self.assertIn(f"billing\t{extra}", r.stdout)
        self.assertIn("yes", r.stdout)

    def test_duplicate_path_refused(self):
        r = self.run_mwt("register", "--name", "other", "--path", self.code / "api")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("already registered as api", r.stderr)

    def test_unsafe_name_refused(self):
        r = self.run_mwt("register", "--name", "../escape", "--path", self.code / "api")
        self.assertNotEqual(r.returncode, 0)

    def test_bad_path_refused(self):
        r = self.run_mwt("register", "--name", "x", "--path", self.tmp / "ghost")
        self.assertNotEqual(r.returncode, 0)

    def test_list_missing_repo(self):
        shutil.rmtree(self.code / "api")
        self.assertIn("missing", self.run_mwt("list").stdout)

    def test_list_uninitialized_is_clean(self):
        other = self.tmp / "x"
        self.run_mwt("init", "--workspace-root", other,
                     "--code-root", self.code,
                     "--branch-template", "feat/{req}", "--force", check=True)
        (other / ".multi-worktree.db").unlink()
        r = self.run_mwt("list")
        self.assertEqual(r.returncode, 1)
        self.assertIn("not initialized", r.stderr)
        self.assertNotIn("Traceback", r.stderr)


class StartTest(Base):
    REQ = "20261212-order-refund"

    def setUp(self):
        super().setUp()
        self.setup_ws()

    def start(self, req=None, services="api,web", check=False):
        return self.run_mwt("start", req or self.REQ, "--services", services,
                            check=check)

    def test_creates_worktrees_branches_and_rows(self):
        r = self.start(check=True)
        api = self.ws / self.REQ / "api"
        web = self.ws / self.REQ / "web"
        self.assertTrue((api / ".git").exists())
        self.assertTrue((web / ".git").exists())
        for repo in (self.code / "api", self.code / "web"):
            out = subprocess.run(["git", "-C", str(repo), "rev-parse", "--verify",
                                  f"feat/{self.REQ}"], capture_output=True)
            self.assertEqual(out.returncode, 0)
        self.assertEqual(self.rows("SELECT status FROM requests"), [("active",)])
        self.assertEqual(self.rows("SELECT count(*) FROM relations"), [(2,)])
        self.assertIn(f"request dir: {self.ws.resolve() / self.REQ}", r.stdout)

    def test_rerun_reuses_worktrees(self):
        self.start(check=True)
        before = subprocess.run(["git", "-C", str(self.code / "api"),
                                 "worktree", "list"], capture_output=True, text=True).stdout
        self.start(check=True)
        after = subprocess.run(["git", "-C", str(self.code / "api"),
                                "worktree", "list"], capture_output=True, text=True).stdout
        self.assertEqual(before, after)
        self.assertEqual(self.rows("SELECT count(*) FROM relations"), [(2,)])

    def test_unsafe_name_refused(self):
        r = self.start(req="../evil")
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse((self.tmp / "evil").exists())

    def test_unknown_service_lists_known(self):
        r = self.start(services="api,nope")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("api", r.stderr)
        self.assertIn("web", r.stderr)

    def test_unowned_branch_refused(self):
        subprocess.run(["git", "-C", str(self.code / "api"), "branch",
                        f"feat/{self.REQ}"], check=True)
        r = self.start()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(f"feat/{self.REQ}", r.stderr)
        self.assertEqual(self.rows(
            "SELECT count(*) FROM relations r JOIN services s ON s.id=r.service_id "
            "WHERE s.name='api'"), [(0,)])

    def test_occupied_path_refused(self):
        occupied = self.ws / self.REQ / "api"
        occupied.mkdir(parents=True)
        keep = occupied / "user.txt"
        keep.write_text("keep\n")
        r = self.start()
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(keep.read_text(), "keep\n")

    def test_partial_failure_resumes(self):
        (self.code / "web").rename(self.tmp / "web-hidden")
        self.assertNotEqual(self.start().returncode, 0)
        (self.tmp / "web-hidden").rename(self.code / "web")
        self.start(check=True)
        self.assertEqual(self.rows("SELECT count(*) FROM relations"), [(2,)])

    def test_archived_request_refused(self):
        self.start(check=True)
        self.run_mwt("archive", self.REQ, check=True)
        r = self.start()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("restore", r.stderr)

    def test_request_path_is_a_file(self):
        (self.ws / self.REQ).write_text("blocker")
        r = self.start()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not a directory", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_workspace_with_spaces(self):
        ws = self.tmp / "ws with space"
        r = self.run_mwt("init", "--workspace-root", ws,
                         "--code-root", self.code,
                         "--branch-template", "feat/{req}", "--force")
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.run_mwt("start", "space-req", "--services", "api")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((ws / "space-req" / "api" / ".git").exists())

    def test_concurrent_start_has_no_traceback(self):
        env = self.env()
        procs = [subprocess.Popen(["sh", str(MWT), "start", "req-c",
                                   "--services", "api,web"],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  text=True, env=env) for _ in range(2)]
        results = [p.communicate() for p in procs]
        self.assertTrue(any(p.returncode == 0 for p in procs))
        for _, err in results:
            self.assertNotIn("Traceback", err)
        self.assertEqual(self.rows("SELECT count(*) FROM relations"), [(2,)])


class ArchiveRestoreTest(Base):
    REQ = "req-a"

    def setUp(self):
        super().setUp()
        self.setup_ws()
        self.run_mwt("start", self.REQ, "--services", "api,web", check=True)

    def test_clean_archive_removes_worktrees_keeps_dir(self):
        r = self.run_mwt("archive", self.REQ, check=True)
        self.assertFalse((self.ws / self.REQ / "api").exists())
        self.assertFalse((self.ws / self.REQ / "web").exists())
        self.assertTrue((self.ws / self.REQ).exists())
        self.assertEqual(self.rows("SELECT status FROM requests"), [("archived",)])
        self.assertEqual(self.rows("SELECT count(*) FROM relations WHERE removed_at IS NOT NULL"),
                         [(2,)])

    def test_dirty_refused_without_force(self):
        wt = self.ws / self.REQ / "api"
        (wt / "README.md").write_text("modified\n")
        r = self.run_mwt("archive", self.REQ)
        self.assertNotEqual(r.returncode, 0)
        self.assertTrue(wt.exists())
        self.assertEqual(self.rows("SELECT status FROM requests"), [("active",)])

    def test_force_quarantines_untracked(self):
        wt = self.ws / self.REQ / "api"
        (wt / "notes.txt").write_text("scratch\n")
        (wt / "sub" / "dir").mkdir(parents=True)
        (wt / "sub" / "dir" / "deep.txt").write_text("deep\n")
        self.run_mwt("archive", self.REQ, "--force", check=True)
        q = self.ws / self.REQ / "untracked-api"
        self.assertEqual((q / "notes.txt").read_text(), "scratch\n")
        self.assertEqual((q / "sub" / "dir" / "deep.txt").read_text(), "deep\n")
        self.assertFalse(wt.exists())

    def test_quarantine_keeps_previous_backup(self):
        wt = self.ws / self.REQ / "api"
        (wt / "notes.txt").write_text("round1\n")
        self.run_mwt("archive", self.REQ, "--force", check=True)
        self.run_mwt("restore", self.REQ, check=True)
        wt = self.ws / self.REQ / "api"
        (wt / "notes.txt").write_text("round2\n")
        self.run_mwt("archive", self.REQ, "--force", check=True)
        q = self.ws / self.REQ / "untracked-api"
        backups = sorted(p.read_text() for p in q.glob("notes*.*"))
        self.assertEqual(backups, ["round1\n", "round2\n"])

    def test_user_file_survives(self):
        notes = self.ws / self.REQ / "my-notes.md"
        notes.write_text("design notes\n")
        self.run_mwt("archive", self.REQ, check=True)
        self.assertEqual(notes.read_text(), "design notes\n")

    def test_archive_missing_worktree_is_recorded(self):
        shutil.rmtree(self.ws / self.REQ / "api")
        r = self.run_mwt("archive", self.REQ, check=True)
        self.assertIn("missing", r.stdout)
        self.assertEqual(self.rows("SELECT count(*) FROM relations WHERE removed_at IS NOT NULL"),
                         [(2,)])

    def test_restore_round_trip(self):
        self.run_mwt("archive", self.REQ, check=True)
        self.run_mwt("restore", self.REQ, check=True)
        self.assertTrue((self.ws / self.REQ / "api" / ".git").exists())
        self.assertTrue((self.ws / self.REQ / "web" / ".git").exists())
        self.assertEqual(self.rows("SELECT status FROM requests"), [("active",)])
        self.assertEqual(self.rows("SELECT count(*) FROM relations WHERE removed_at IS NULL"),
                         [(2,)])

    def test_restore_partial_resumes(self):
        self.run_mwt("archive", self.REQ, check=True)
        occupied = self.ws / self.REQ / "api"
        occupied.mkdir(parents=True)
        (occupied / "u.txt").write_text("x\n")
        self.assertNotEqual(self.run_mwt("restore", self.REQ).returncode, 0)
        (occupied / "u.txt").unlink()
        occupied.rmdir()
        self.run_mwt("restore", self.REQ, check=True)
        self.assertTrue((self.ws / self.REQ / "api" / ".git").exists())
        self.assertEqual(self.rows("SELECT status FROM requests"), [("active",)])

    def test_restore_occupied_path_not_clobbered(self):
        self.run_mwt("archive", self.REQ, check=True)
        occupied = self.ws / self.REQ / "api"
        occupied.mkdir(parents=True)
        keep = occupied / "user.txt"
        keep.write_text("keep\n")
        r = self.run_mwt("restore", self.REQ)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(keep.read_text(), "keep\n")
        self.assertTrue((self.ws / self.REQ / "web" / ".git").exists())

    def test_restore_active_request_refused(self):
        self.assertNotEqual(self.run_mwt("restore", self.REQ).returncode, 0)

    def test_status_reports_dirty(self):
        (self.ws / self.REQ / "api" / "README.md").write_text("modified\n")
        out = self.run_mwt("status", self.REQ).stdout
        self.assertIn("dirty: yes", out)
        self.assertIn("api", out)


class StatusTest(Base):
    def test_overview_and_detail(self):
        self.setup_ws()
        self.run_mwt("start", "req-s", "--services", "api", check=True)
        out = self.run_mwt("status").stdout
        self.assertIn("req-s", out)
        self.assertIn("active", out)
        out = self.run_mwt("status", "req-s").stdout
        self.assertIn("api", out)
        self.assertIn("dirty: no", out)


class MissingWorkspaceTest(Base):
    def test_deleted_workspace_is_clean_error(self):
        self.setup_ws()
        shutil.rmtree(self.ws)
        r = self.run_mwt("list")
        self.assertEqual(r.returncode, 1)
        self.assertIn("workspace root not found", r.stderr)
        self.assertNotIn("Traceback", r.stderr)


if __name__ == "__main__":
    unittest.main()
