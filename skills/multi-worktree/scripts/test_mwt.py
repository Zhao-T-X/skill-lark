"""Integration tests for the multi-worktree CLI (mwt.py)."""

import os
import shutil
import subprocess
import sys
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


class ValidReqNameTest(unittest.TestCase):
    def test_accepts_standard_names(self):
        for name in ("20261212-order-refund", "REQ-001", "fix_1"):
            self.assertTrue(mwt.valid_req_name(name), name)

    def test_rejects_unsafe_names(self):
        for name in ("../x", "a/b", ".hidden", "x..y", ""):
            self.assertFalse(mwt.valid_req_name(name), name)


class RenderBranchTest(unittest.TestCase):
    def test_replaces_placeholder(self):
        self.assertEqual(mwt.render_branch("feat/{req}", "20261212-x"),
                         "feat/20261212-x")

    def test_template_without_placeholder_raises(self):
        with self.assertRaises(ValueError):
            mwt.render_branch("feat", "20261212-x")


class ValidBranchNameTest(unittest.TestCase):
    def test_accepts_templates_with_placeholder(self):
        self.assertTrue(mwt.valid_branch_name("feat/{req}"))
        self.assertTrue(mwt.valid_branch_name("{req}"))

    def test_rejects_templates_without_or_broken(self):
        self.assertFalse(mwt.valid_branch_name("feat"))
        self.assertFalse(mwt.valid_branch_name("feat//{req}"))


class ProbeDefaultBranchTest(TempRootTestCase):
    def test_no_remote_uses_current_branch(self):
        repo = self.tmp / "trunk-repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-b", "trunk", str(repo)], check=True,
                       capture_output=True)
        env = os.environ.copy()
        env.update({"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
                    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"})
        (repo / "f.txt").write_text("x\n")
        subprocess.run(["git", "-C", str(repo), "add", "f.txt"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-m", "i"], check=True,
                       capture_output=True, env=env)
        self.assertEqual(mwt.probe_default_branch(repo), "trunk")

    def test_remote_head_wins(self):
        origin = self.tmp / "origin.git"
        subprocess.run(["git", "init", "--bare", str(origin)], check=True,
                       capture_output=True)
        repo = make_repo(self.tmp, "api")
        subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", str(origin)],
                       check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo), "push", "origin", "HEAD:prod"],
                       check=True, capture_output=True)
        subprocess.run(
            ["git", "-C", str(repo), "symbolic-ref",
             "refs/remotes/origin/HEAD", "refs/remotes/origin/prod"],
            check=True, capture_output=True)
        self.assertEqual(mwt.probe_default_branch(repo), "prod")


class ScanCodeRootTest(TempRootTestCase):
    def test_finds_repos_no_descend(self):
        a = make_repo(self.tmp, "a")
        (self.tmp / "b").mkdir()
        c = make_repo(self.tmp / "b", "c")
        make_repo(a, "vendor")            # inside repo a: must be skipped
        (self.tmp / "d" / "node_modules").mkdir(parents=True)
        make_repo(self.tmp / "d" / "node_modules", "e")  # skipped
        self.assertEqual(mwt.scan_code_root(self.tmp), [a, c])


MWT = Path(__file__).parent / "mwt.py"


def run_mwt(argv, cfg: str):
    """Run the CLI as a subprocess with an isolated global git config."""
    env = os.environ.copy()
    env["GIT_CONFIG_GLOBAL"] = cfg
    env["GIT_AUTHOR_NAME"] = "t"
    env["GIT_AUTHOR_EMAIL"] = "t@example.com"
    env["GIT_COMMITTER_NAME"] = "t"
    env["GIT_COMMITTER_EMAIL"] = "t@example.com"
    return subprocess.run(
        [sys.executable, str(MWT)] + [str(a) for a in argv],
        capture_output=True, text=True, env=env)


def git_global_config(key: str, cfg: str):
    env = os.environ.copy()
    env["GIT_CONFIG_GLOBAL"] = cfg
    r = subprocess.run(["git", "config", "--global", "--get", key],
                       capture_output=True, text=True, env=env)
    return r.stdout.strip() if r.returncode == 0 else None


class InitTest(TempRootTestCase):
    def setUp(self):
        super().setUp()
        self.cfg = tempfile.mkstemp(prefix="mwt-gitconfig-")[1]
        self.ws = self.tmp / "ws"
        self.api = make_repo(self.tmp, "api")
        self.r2 = self.tmp / "r2"
        self.r2.mkdir()
        self.web = make_repo(self.r2, "web")

    def run_mwt(self, argv):
        return run_mwt(argv, cfg=self.cfg)

    def init_args(self, ws=None):
        return ["init", "--workspace-root", ws or self.ws,
                "--code-root", self.tmp, "--code-root", self.r2,
                "--branch-template", "feat/{req}"]


class InitHappyPathTest(InitTest):
    def test_registers_services_and_writes_config(self):
        r = self.run_mwt(self.init_args())
        self.assertEqual(r.returncode, 0, r.stderr)
        conn = mwt.open_db(self.ws)
        svc = dict((n, p) for n, p in conn.execute("SELECT name, path FROM services"))
        self.assertEqual(svc, {"api": str(self.api), "web": str(self.web)})
        for name, repo in (("api", self.api), ("web", self.web)):
            expected = subprocess.run(
                ["git", "-C", str(repo), "symbolic-ref", "--short", "HEAD"],
                capture_output=True, text=True).stdout.strip()
            row = conn.execute(
                "SELECT default_branch FROM services WHERE name=?", (name,)).fetchone()
            self.assertEqual(row[0], expected)
        cfg = conn.execute(
            "SELECT value FROM config WHERE key='branch_template'").fetchone()
        self.assertEqual(cfg[0], "feat/{req}")
        conn.close()
        self.assertEqual(git_global_config(mwt.GIT_CONFIG_KEY, self.cfg), str(self.ws))

    def test_template_without_placeholder_fails(self):
        ws = self.tmp / "ws2"
        r = self.run_mwt(["init", "--workspace-root", ws,
                          "--code-root", self.tmp,
                          "--branch-template", "feat"])
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(mwt.db_path(ws).exists())

    def test_rerun_does_not_duplicate(self):
        self.run_mwt(self.init_args())
        r = self.run_mwt(self.init_args())
        self.assertEqual(r.returncode, 0, r.stderr)
        conn = mwt.open_db(self.ws)
        count = conn.execute("SELECT count(*) FROM services").fetchone()[0]
        self.assertEqual(count, 2)

    def test_existing_populated_db_elsewhere_refused(self):
        self.run_mwt(self.init_args())
        ws2 = self.tmp / "ws-other"
        r = self.run_mwt(["init", "--workspace-root", ws2,
                          "--code-root", self.tmp,
                          "--branch-template", "feat/{req}"])
        self.assertNotEqual(r.returncode, 0, r.stderr)
        r = self.run_mwt(["init", "--workspace-root", ws2,
                          "--code-root", self.tmp,
                          "--branch-template", "feat/{req}", "--force"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(git_global_config(mwt.GIT_CONFIG_KEY, self.cfg), str(ws2))

    def test_name_collision_refused(self):
        make_repo(self.r2, "api")  # second repo named api under r2
        r = self.run_mwt(self.init_args())
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(str(self.api), r.stderr)
        self.assertIn(str(self.r2 / "api"), r.stderr)
        self.assertFalse(mwt.db_path(self.ws).exists())

    def test_nonexistent_code_root_refused_before_config(self):
        ghost = self.tmp / "ghost-root"
        r = self.run_mwt(["init", "--workspace-root", self.ws,
                          "--code-root", ghost,
                          "--branch-template", "feat/{req}"])
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(str(ghost), r.stderr)
        self.assertIsNone(git_global_config(mwt.GIT_CONFIG_KEY, self.cfg))
        self.assertFalse(mwt.db_path(self.ws).exists())

    def test_zero_repos_warns(self):
        empty = self.tmp / "empty-root"
        empty.mkdir()
        r = self.run_mwt(["init", "--workspace-root", self.ws,
                          "--code-root", empty,
                          "--branch-template", "feat/{req}"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("no git repos", r.stderr)


class RegisterListTest(InitTest):
    def test_register_round_trips(self):
        self.run_mwt(self.init_args())
        extra = make_repo(self.tmp / "r2", "billing")
        r = self.run_mwt(["register", "--name", "billing", "--path", extra])
        self.assertEqual(r.returncode, 0, r.stderr)
        conn = mwt.open_db(self.ws)
        row = conn.execute(
            "SELECT path, default_branch FROM services WHERE name='billing'"
        ).fetchone()
        self.assertEqual(row[0], str(extra))

    def test_register_bad_path_fails(self):
        self.run_mwt(self.init_args())
        r = self.run_mwt(["register", "--name", "nope", "--path", self.tmp / "ghost"])
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(
            mwt.open_db(self.ws).execute(
                "SELECT 1 FROM services WHERE name='nope'").fetchone())

    def test_register_duplicate_path_refused(self):
        self.run_mwt(self.init_args())
        r = self.run_mwt(["register", "--name", "other", "--path", self.api])
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("api", r.stderr)  # already registered as api
        self.assertFalse(
            mwt.open_db(self.ws).execute(
                "SELECT 1 FROM services WHERE name='other'").fetchone())

    def test_register_rejects_unsafe_name(self):
        self.run_mwt(self.init_args())
        other = make_repo(self.tmp / "r2", "other")
        for name in ("a/b", "../escape"):
            r = self.run_mwt(["register", "--name", name, "--path", other])
            self.assertNotEqual(r.returncode, 0, name)
        self.assertFalse(
            mwt.open_db(self.ws).execute(
                "SELECT 1 FROM services WHERE name='escape'").fetchone())

    def test_list_uninitialized_clean_error(self):
        r = run_mwt(["list"], cfg=self.cfg)
        self.assertEqual(r.returncode, 1)
        self.assertIn("init", r.stderr)
        self.assertNotIn("Traceback", r.stderr + r.stdout)

    def test_register_duplicate_name_fails(self):
        self.run_mwt(self.init_args())
        other = make_repo(self.tmp / "r2", "other-api")
        r = self.run_mwt(["register", "--name", "api", "--path", other])
        self.assertNotEqual(r.returncode, 0)

    def test_list_shows_yes_and_missing(self):
        self.run_mwt(self.init_args())
        r = self.run_mwt(["list"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"api\t{self.api}", r.stdout)
        self.assertIn("yes", r.stdout)
        shutil.rmtree(self.api)
        r = self.run_mwt(["list"])
        self.assertIn("missing", r.stdout)


class StartTest(InitTest):
    REQ = "20261212-order-refund"

    def start(self, req=None, services="api,web"):
        args = ["start", req or self.REQ, "--services", services]
        return self.run_mwt(args)

    def assert_is_worktree(self, path):
        out = subprocess.run(
            ["git", "-C", str(path), "rev-parse", "--is-inside-work-tree"],
            capture_output=True, text=True)
        self.assertEqual(out.stdout.strip(), "true", path)

    def test_start_creates_worktrees_branches_and_rows(self):
        self.run_mwt(self.init_args())
        r = self.start()
        self.assertEqual(r.returncode, 0, r.stderr)
        wt_api = self.ws / self.REQ / "api"
        wt_web = self.ws / self.REQ / "web"
        self.assertTrue(wt_api.is_dir())
        self.assertTrue(wt_web.is_dir())
        self.assert_is_worktree(wt_api)
        self.assert_is_worktree(wt_web)
        for repo in (self.api, self.web):
            out = subprocess.run(
                ["git", "-C", str(repo), "rev-parse", "--verify",
                 f"feat/{self.REQ}"], capture_output=True, text=True)
            self.assertEqual(out.returncode, 0, out.stderr)
        conn = mwt.open_db(self.ws)
        req_row = conn.execute(
            "SELECT status FROM requests WHERE name=?", (self.REQ,)).fetchone()
        self.assertEqual(req_row[0], "active")
        rows = conn.execute(
            "SELECT s.name, r.branch, r.worktree_path FROM relations r "
            "JOIN services s ON s.id = r.service_id").fetchall()
        self.assertEqual(
            sorted(tuple(r) for r in rows),
            sorted([("api", f"feat/{self.REQ}", str(wt_api)),
                    ("web", f"feat/{self.REQ}", str(wt_web))]))
        conn.close()
        self.assertIn("api", r.stdout)
        self.assertIn("web", r.stdout)
        self.assertIn(f"request dir: {self.ws / self.REQ}", r.stdout)

    def test_start_rejects_unsafe_name_before_fs_touch(self):
        self.run_mwt(self.init_args())
        self.assertEqual(self.start(req="safe-one").returncode, 0)
        r = self.start(req="../evil")
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse((self.tmp / "evil").exists())
        conn = mwt.open_db(self.ws)
        self.assertIsNone(conn.execute(
            "SELECT 1 FROM requests WHERE name='../evil'").fetchone())
        conn.close()

    def test_start_unknown_service_lists_known(self):
        self.run_mwt(self.init_args())
        r = self.start(services="api,nope")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("api", r.stderr)
        self.assertIn("web", r.stderr)


class StartResumeConflictTest(StartTest):
    def test_a_rerun_is_idempotent(self):
        self.run_mwt(self.init_args())
        first = self.start()
        self.assertEqual(first.returncode, 0, first.stderr)
        before = subprocess.run(
            ["git", "-C", str(self.api), "worktree", "list"],
            capture_output=True, text=True).stdout
        second = self.start()
        self.assertEqual(second.returncode, 0, second.stderr)
        after = subprocess.run(
            ["git", "-C", str(self.api), "worktree", "list"],
            capture_output=True, text=True).stdout
        self.assertEqual(before, after)
        conn = mwt.open_db(self.ws)
        self.assertEqual(conn.execute(
            "SELECT count(*) FROM relations").fetchone()[0], 2)

    def test_b_partial_failure_resume(self):
        self.run_mwt(self.init_args())
        self.web.rename(self.tmp / "web-hidden")  # break repo b
        first = self.start()
        self.assertNotEqual(first.returncode, 0)
        (self.tmp / "web-hidden").rename(self.web)  # fix repo b
        second = self.start()
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assert_is_worktree(self.ws / self.REQ / "web")
        conn = mwt.open_db(self.ws)
        self.assertEqual(conn.execute(
            "SELECT count(*) FROM relations").fetchone()[0], 2)

    def test_c_unowned_branch_refused(self):
        self.run_mwt(self.init_args())
        env = subprocess.run(["git", "-C", str(self.api), "branch",
                              f"feat/{self.REQ}"], capture_output=True)
        self.assertEqual(env.returncode, 0, env.stderr)
        r = self.start()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(f"feat/{self.REQ}", r.stderr)
        self.assertIn(str(self.api), r.stderr)
        conn = mwt.open_db(self.ws)
        self.assertIsNone(conn.execute(
            "SELECT 1 FROM relations r JOIN services s ON s.id=r.service_id "
            "WHERE s.name='api'").fetchone())
        conn.close()

    def test_d_occupied_path_refused_and_untouched(self):
        self.run_mwt(self.init_args())
        occupied = self.ws / self.REQ / "api"
        occupied.mkdir(parents=True)
        user_file = occupied / "user-file.txt"
        user_file.write_text("keep me\n")
        r = self.start()
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(user_file.read_text(), "keep me\n")

    def test_e_archived_request_rejected(self):
        self.run_mwt(self.init_args())
        self.assertEqual(self.start().returncode, 0)
        conn = mwt.open_db(self.ws)
        conn.execute(
            "UPDATE requests SET status='archived', archived_at=? WHERE name=?",
            ("now", self.REQ))
        conn.commit()
        conn.close()
        r = self.start()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("restore", r.stderr)


class ArchiveTest(StartTest):
    def archive(self, req=None, force=False):
        args = ["archive", req or self.REQ]
        if force:
            args.append("--force")
        return self.run_mwt(args)

    def test_a_clean_archive_removes_worktrees_keeps_dir(self):
        self.run_mwt(self.init_args())
        self.assertEqual(self.start().returncode, 0)
        r = self.archive()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((self.ws / self.REQ / "api").exists())
        self.assertFalse((self.ws / self.REQ / "web").exists())
        self.assertTrue((self.ws / self.REQ).exists())
        out = subprocess.run(["git", "-C", str(self.api), "worktree", "list"],
                             capture_output=True, text=True).stdout
        self.assertNotIn(str(self.ws / self.REQ / "api"), out)
        conn = mwt.open_db(self.ws)
        self.assertEqual(conn.execute(
            "SELECT status FROM requests WHERE name=?", (self.REQ,)
        ).fetchone()[0], "archived")
        self.assertEqual(conn.execute(
            "SELECT count(*) FROM relations WHERE removed_at IS NOT NULL"
        ).fetchone()[0], 2)
        conn.close()

    def test_b_dirty_refused_without_force(self):
        self.run_mwt(self.init_args())
        self.assertEqual(self.start().returncode, 0)
        wt = self.ws / self.REQ / "api"
        (wt / "README.md").write_text("modified\n")
        r = self.archive()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("api", r.stderr)
        self.assertTrue(wt.exists())
        conn = mwt.open_db(self.ws)
        self.assertEqual(conn.execute(
            "SELECT status FROM requests WHERE name=?", (self.REQ,)
        ).fetchone()[0], "active")
        conn.close()

    def test_c_force_quarantines_untracked(self):
        self.run_mwt(self.init_args())
        self.assertEqual(self.start().returncode, 0)
        wt = self.ws / self.REQ / "api"
        (wt / "notes.txt").write_text("scratch\n")
        (wt / "sub" / "dir").mkdir(parents=True)
        (wt / "sub" / "dir" / "deep.txt").write_text("deep\n")
        r = self.archive(force=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(wt.exists())
        q = self.ws / self.REQ / "untracked-api"
        self.assertEqual((q / "notes.txt").read_text(), "scratch\n")
        self.assertEqual((q / "sub" / "dir" / "deep.txt").read_text(), "deep\n")

    def test_d_user_files_in_req_dir_survive(self):
        self.run_mwt(self.init_args())
        self.assertEqual(self.start().returncode, 0)
        notes = self.ws / self.REQ / "my-notes.md"
        notes.write_text("design notes\n")
        r = self.archive()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(notes.read_text(), "design notes\n")

    def test_e_force_quarantine_never_overwrites_previous_backup(self):
        self.run_mwt(self.init_args())
        self.assertEqual(self.start().returncode, 0)
        wt = self.ws / self.REQ / "api"
        (wt / "notes.txt").write_text("round1\n")
        self.assertEqual(self.archive(force=True).returncode, 0)
        self.assertEqual(
            (self.ws / self.REQ / "untracked-api" / "notes.txt").read_text(),
            "round1\n")
        # restore, re-create the same file, archive again
        self.assertEqual(self.run_mwt(["restore", self.REQ]).returncode, 0)
        wt = self.ws / self.REQ / "api"
        (wt / "notes.txt").write_text("round2\n")
        r = self.archive(force=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        q = self.ws / self.REQ / "untracked-api"
        self.assertEqual((q / "notes.txt").read_text(), "round1\n")  # untouched
        backup2 = list(q.glob("notes*.*"))
        self.assertEqual(len(backup2), 2, backup2)
        contents = sorted(p.read_text() for p in backup2)
        self.assertEqual(contents, ["round1\n", "round2\n"])


class RestoreStatusTest(StartTest):
    def archive(self):
        return self.run_mwt(["archive", self.REQ])

    def test_a_archive_then_restore(self):
        self.run_mwt(self.init_args())
        self.assertEqual(self.start().returncode, 0)
        self.assertEqual(self.archive().returncode, 0)
        r = self.run_mwt(["restore", self.REQ])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assert_is_worktree(self.ws / self.REQ / "api")
        self.assert_is_worktree(self.ws / self.REQ / "web")
        out = subprocess.run(
            ["git", "-C", str(self.api), "rev-parse", "--verify",
             f"feat/{self.REQ}"], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0)
        conn = mwt.open_db(self.ws)
        self.assertEqual(conn.execute(
            "SELECT status FROM requests WHERE name=?", (self.REQ,)
        ).fetchone()[0], "active")
        self.assertEqual(conn.execute(
            "SELECT count(*) FROM relations WHERE removed_at IS NULL"
        ).fetchone()[0], 2)
        conn.close()

    def test_b_restore_with_occupied_path(self):
        self.run_mwt(self.init_args())
        self.assertEqual(self.start().returncode, 0)
        self.assertEqual(self.archive().returncode, 0)
        occupied = self.ws / self.REQ / "api"
        occupied.mkdir(parents=True)
        user_file = occupied / "user-file.txt"
        user_file.write_text("keep me\n")
        r = self.run_mwt(["restore", self.REQ])
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("api", r.stderr)
        self.assertEqual(user_file.read_text(), "keep me\n")
        self.assert_is_worktree(self.ws / self.REQ / "web")  # web restored

    def test_c_restore_active_request_fails(self):
        self.run_mwt(self.init_args())
        self.assertEqual(self.start().returncode, 0)
        r = self.run_mwt(["restore", self.REQ])
        self.assertNotEqual(r.returncode, 0)

    def test_e_restore_resumes_after_partial(self):
        self.run_mwt(self.init_args())
        self.assertEqual(self.start().returncode, 0)
        self.assertEqual(self.archive().returncode, 0)
        occupied = self.ws / self.REQ / "api"
        occupied.mkdir(parents=True)
        (occupied / "u.txt").write_text("x\n")
        r1 = self.run_mwt(["restore", self.REQ])
        self.assertNotEqual(r1.returncode, 0)
        (occupied / "u.txt").unlink()
        occupied.rmdir()
        r2 = self.run_mwt(["restore", self.REQ])
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assert_is_worktree(self.ws / self.REQ / "api")
        self.assert_is_worktree(self.ws / self.REQ / "web")
        conn = mwt.open_db(self.ws)
        self.assertEqual(conn.execute(
            "SELECT status FROM requests WHERE name=?", (self.REQ,)
        ).fetchone()[0], "active")
        conn.close()

    def test_d_status_overview_and_detail(self):
        self.run_mwt(self.init_args())
        self.assertEqual(self.start().returncode, 0)
        r = self.run_mwt(["status"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(self.REQ, r.stdout)
        self.assertIn("active", r.stdout)
        r = self.run_mwt(["status", self.REQ])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("api", r.stdout)
        self.assertIn("dirty: no", r.stdout)
        wt = self.ws / self.REQ / "api"
        (wt / "README.md").write_text("modified\n")
        r = self.run_mwt(["status", self.REQ])
        self.assertIn("dirty: yes", r.stdout)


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
