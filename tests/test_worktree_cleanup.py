"""Black-box tests: the real CLI against real git repositories in a temporary HOME."""
import fcntl
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "mac" / "worktree-cleanup" / "worktree_cleanup.py"


@unittest.skipUnless(shutil.which("lsof"), "lsof not installed")
class CleanupTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.home, True)
        self.env = {**os.environ, "HOME": str(self.home), "GIT_CONFIG_NOSYSTEM": "1",
                    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
                    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
        self.origin = self.home / "origin.git"
        self.projects = self.home / "Projects"
        self.repo = self.projects / "repo"
        self.git(self.home, "init", "-q", "--bare", "-b", "main", str(self.origin))
        self.git(self.home, "clone", "-q", str(self.origin), str(self.repo))
        self.write(self.repo / ".gitignore", "target/\n.tool/\n.env\n__pycache__/\n")
        self.write(self.repo / "Cargo.toml", "[package]\n")
        self.commit(self.repo, "base")
        self.git(self.repo, "push", "-q", "origin", "HEAD:main")

    def git(self, cwd, *args):
        return subprocess.run(["git", "-C", str(cwd), *args], env=self.env, check=True,
                              capture_output=True, text=True).stdout.strip()

    def write(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def commit(self, cwd, message):
        self.git(cwd, "add", "-A")
        self.git(cwd, "commit", "-q", "--allow-empty", "-m", message)

    def worktree(self, name):
        path = self.projects / name
        self.git(self.repo, "worktree", "add", "-q", "--no-track", "-b", name, str(path), "origin/main")
        return path

    def target(self, checkout):
        self.write(checkout / "target" / "CACHEDIR.TAG", "Signature: 8a477f597d28d172789f06886806bc55\n")
        self.write(checkout / "target" / "debug" / "bin", "x" * 4096)
        return checkout / "target"

    def age(self, days, root=None):
        stamp = time.time() - days * 86400
        for top in [root] if root else [self.projects]:
            for folder, dirs, files in os.walk(top, topdown=False):
                for name in dirs + files:
                    os.utime(os.path.join(folder, name), (stamp, stamp), follow_symlinks=False)
            os.utime(top, (stamp, stamp))

    def run_cli(self, *args):
        result = subprocess.run([sys.executable, str(SCRIPT), "--verbose", *args], env=self.env,
                                capture_output=True, text=True, timeout=120)
        result.text = result.stdout + result.stderr
        return result

    def apply(self):
        result = self.run_cli("--apply")
        self.assertEqual(result.returncode, 0, result.text)
        return result

    def test_removes_old_clean_merged_worktree_and_keeps_its_branch(self):
        wt = self.worktree("done")
        self.age(8)
        self.apply()
        self.assertFalse(wt.exists())
        self.assertTrue(self.git(self.repo, "rev-parse", "refs/heads/done"))
        self.assertTrue(self.repo.exists())

    def test_dry_run_is_the_default_and_changes_nothing(self):
        wt = self.worktree("done")
        target = self.target(self.repo)
        self.age(8)
        result = self.run_cli()
        self.assertEqual(result.returncode, 0, result.text)
        self.assertIn("would remove worktree", result.text)
        self.assertTrue(wt.exists())
        self.assertTrue(target.exists())

    def test_squash_merged_counts_as_merged(self):
        wt = self.worktree("squashed")
        self.write(wt / "a.txt", "a\n")
        self.commit(wt, "a")
        self.write(self.repo / "a.txt", "a\n")
        self.commit(self.repo, "squash of a")
        self.git(self.repo, "push", "-q", "origin", "HEAD:main")
        self.age(8)
        self.apply()
        self.assertFalse(wt.exists())

    def test_keeps_recent_unmerged_dirty_and_untracked(self):
        unmerged = self.worktree("unmerged")
        self.write(unmerged / "new.txt", "n\n")
        self.commit(unmerged, "new")
        self.git(unmerged, "push", "-q", "origin", "HEAD:unmerged")
        dirty = self.worktree("dirty")
        self.write(dirty / "Cargo.toml", "changed\n")
        untracked = self.worktree("untracked")
        self.write(untracked / "notes.md", "n\n")
        hidden = self.worktree("hidden")
        self.git(hidden, "update-index", "--skip-worktree", "Cargo.toml")
        self.write(hidden / "Cargo.toml", "local only\n")
        self.age(8)
        recent = self.worktree("recent")
        self.apply()
        for wt in (unmerged, dirty, untracked, hidden, recent):
            self.assertTrue(wt.exists(), wt.name)

    def test_keeps_unknown_ignored_state_and_secrets_but_not_caches(self):
        tool = self.worktree("tool")
        self.write(tool / ".tool" / "state.json", "{}")
        env = self.worktree("env")
        self.write(env / ".env", "A=1\n")
        buried = self.worktree("buried")
        self.write(self.target(buried) / "data.sqlite", "x")
        cache = self.worktree("cache")
        self.write(cache / "__pycache__" / "credentials.cpython-39.pyc", "x")
        self.age(8)
        self.apply()
        self.assertTrue(tool.exists())
        self.assertTrue(env.exists())
        self.assertTrue(buried.exists())
        self.assertTrue((buried / "target" / "data.sqlite").exists())
        self.assertFalse(cache.exists())

    def test_keeps_referenced_listed_and_busy_worktrees(self):
        referenced = self.worktree("referenced")
        self.write(self.home / ".codex" / "config.toml", f'[projects."{referenced}"]\n')
        listed = self.worktree("listed")
        self.target(listed)
        self.write(self.home / ".config" / "worktree-cleanup" / "keep.txt", f"# kept\n{listed}\n")
        busy = self.worktree("busy")
        self.target(busy)
        self.age(8)
        sleeper = subprocess.Popen(["sleep", "60"], cwd=busy)
        self.addCleanup(sleeper.wait)
        self.addCleanup(sleeper.kill)
        self.apply()
        self.assertTrue(referenced.exists())
        self.assertTrue((listed / "target").exists())
        self.assertTrue((busy / "target").exists())

    def test_removes_stale_target_from_a_main_checkout_only_after_three_days(self):
        target = self.target(self.repo)
        self.age(2)
        self.apply()
        self.assertTrue(target.exists())
        self.age(4)
        self.apply()
        self.assertFalse(target.exists())

    def test_keeps_target_that_is_not_cargo_output(self):
        self.write(self.repo / "target" / "keep.txt", "mine")
        self.age(8)
        self.apply()
        self.assertTrue((self.repo / "target" / "keep.txt").exists())

    def test_skips_repository_when_the_remote_cannot_be_verified(self):
        wt = self.worktree("done")
        target = self.target(self.repo)
        self.age(8)
        self.origin.rename(self.home / "gone.git")
        result = self.apply()
        self.assertIn("remote verification failed", result.text)
        self.assertTrue(wt.exists())
        self.assertTrue(target.exists())

    def test_refuses_to_run_twice_at_once(self):
        wt = self.worktree("done")
        self.age(8)
        lock = self.home / ".local" / "state" / "worktree-cleanup" / "lock"
        lock.parent.mkdir(parents=True)
        with lock.open("w") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            result = self.run_cli("--apply")
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(wt.exists())

    def test_processes_each_folder_once_whatever_its_capitalisation(self):
        wt = self.worktree("Done")
        if not (self.projects / "done").exists():
            self.skipTest("case-sensitive filesystem")
        self.age(8)
        result = self.run_cli("--root", str(self.projects), "--root", str(self.home / "projects"))
        self.assertEqual(result.text.count("would remove worktree"), 1, result.text)
        self.assertTrue(wt.exists())

    def test_never_deletes_a_checkout_nested_in_a_regenerable_folder(self):
        target = self.target(self.repo)
        self.git(self.home, "clone", "-q", str(self.origin), str(target / "clone"))
        wt = self.worktree("done")
        self.git(self.home, "clone", "-q", str(self.origin), str(wt / "__pycache__" / "vendored"))
        self.age(8)
        self.apply()
        self.assertTrue((target / "clone" / "Cargo.toml").exists())
        self.assertTrue(wt.exists())

    def test_fetching_never_deletes_refs(self):
        self.git(self.repo, "push", "-q", "origin", "HEAD:feature")
        self.git(self.repo, "fetch", "-q")
        self.git(self.origin, "branch", "-D", "feature")
        self.git(self.repo, "config", "fetch.prune", "true")
        mirror = self.projects / "mirror"
        self.git(self.home, "clone", "-q", "--mirror", str(self.origin), str(mirror / ".git"))
        self.git(mirror / ".git", "config", "core.bare", "false")
        self.git(mirror / ".git", "branch", "localonly", "main")
        before = [self.git(r, "for-each-ref", "--format=%(refname)") for r in (self.repo, mirror)]
        self.run_cli()
        after = [self.git(r, "for-each-ref", "--format=%(refname)") for r in (self.repo, mirror)]
        for old, new in zip(before, after):
            self.assertLessEqual(set(old.split()), set(new.split()))

    def test_keep_list_covers_parents_children_and_any_capitalisation(self):
        grouped = self.worktree("group/a")
        child = self.worktree("child")
        target = self.target(child)
        self.write(self.home / ".config" / "worktree-cleanup" / "keep.txt",
                   f"{self.projects / 'group'}\n{target}\n{self.projects / 'nope'}\n")
        self.age(8)
        result = self.apply()
        self.assertTrue(grouped.exists())
        self.assertTrue(target.exists())
        self.assertIn("keep list entry does not exist", result.text)

    def test_keeps_locked_worktree_without_failing(self):
        wt = self.worktree("locked")
        self.git(self.repo, "worktree", "lock", str(wt))
        self.age(8)
        result = self.apply()
        self.assertTrue(wt.exists())
        self.assertNotIn("ERROR", result.text)

    def test_counts_hard_linked_files_once(self):
        target = self.target(self.repo)
        (target / "big").write_bytes(b"x" * 20_000_000)
        os.link(target / "big", target / "debug" / "big")
        self.age(8)
        result = self.apply()
        self.assertIn("(20 MB)", result.text)

    def test_keeps_worktree_named_in_code_machine_repos(self):
        wt = self.worktree("indexed")
        self.write(self.home / ".config" / "code-machine" / "repos", f"{wt}\n")
        self.age(8)
        self.apply()
        self.assertTrue(wt.exists())

    def test_folder_deleted_by_someone_else_during_the_run_is_not_an_error(self):
        wt = self.worktree("temporary")
        # The fetch runs between discovery and checking, so this deletes the folder in that window.
        hook = self.home / "upload-pack"
        self.write(hook, f'#!/bin/sh\nrm -rf "{wt}"\nexec git-upload-pack "$@"\n')
        hook.chmod(0o755)
        self.git(self.repo, "config", "remote.origin.uploadpack", str(hook))
        result = self.apply()
        self.assertFalse(wt.exists())
        self.assertNotIn("ERROR", result.text)

    def test_folder_deleted_while_being_discovered_does_not_stop_the_run(self):
        vanishing, other = self.worktree("temporary"), self.worktree("done")
        self.age(8)
        # A git that deletes the folder just after answering where its repository is.
        real = shutil.which("git")
        wrapper = self.home / "bin" / "git"
        self.write(wrapper, f'#!/bin/sh\n"{real}" "$@"; code=$?\n'
                            f'case "$*" in *"{vanishing} rev-parse"*--git-common-dir*) rm -rf "{vanishing}";; esac\n'
                            'exit $code\n')
        wrapper.chmod(0o755)
        self.env["PATH"] = f"{wrapper.parent}{os.pathsep}{self.env['PATH']}"
        self.apply()
        self.assertFalse(other.exists())

    def test_logs_to_a_file(self):
        self.worktree("done")
        self.age(8)
        self.apply()
        log = (self.home / "Library" / "Logs" / "worktree-cleanup.log").read_text()
        self.assertIn("removed worktree", log)
        self.assertIn("reclaimed", log)


if __name__ == "__main__":
    unittest.main()
