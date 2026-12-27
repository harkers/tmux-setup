"""End to end on a throwaway repository. Run a test by name: python3 -m unittest test_worktree_cleanup.BuildFolders.<test>"""
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

import worktree_cleanup as wc

IGNORE = "node_modules/\nbuild/\n"


def git(path, *args):
    subprocess.run(["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                   check=True, capture_output=True)


def age(top, days):
    then = time.time() - days * 86400
    for folder, dirs, files in os.walk(top):
        for name in dirs + files + ["."]:
            os.utime(os.path.join(folder, name), (then, then), follow_symlinks=False)


class BuildFolders(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.top = Path(os.path.realpath(temp.name))
        self.repo = self.top / "projects" / "app"
        origin = self.top / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.repo)], check=True)
        for name, text in {".gitignore": IGNORE, "web/package.json": "{}", "android/build.gradle.kts": "",
                           "docs/readme": "x"}.items():
            (self.repo / name).parent.mkdir(exist_ok=True)
            (self.repo / name).write_text(text)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "one")
        git(self.repo, "remote", "add", "origin", str(origin))
        git(self.repo, "push", "-q", "origin", "main")
        # build/ beside no Gradle file is somebody's folder, not Gradle output
        self.builds = [self.repo / "web/node_modules", self.repo / "android/build"]
        self.other = self.repo / "docs/build"
        for folder in [*self.builds, self.other]:
            folder.mkdir()
            (folder / ("credentials.js" if folder.name == "node_modules" else "out")).write_text("x")

    def clean(self):
        self.assertEqual(wc.clean([str(self.top / "projects")], self.top / "keep.txt", True), 0)

    def test_idle_build_folders_go_and_others_stay(self):
        age(self.repo, 30)
        self.clean()
        self.assertEqual([f.exists() for f in self.builds], [False, False])
        self.assertTrue(self.other.exists())

    def test_recent_build_folders_stay(self):
        self.clean()
        self.assertEqual([f.exists() for f in self.builds], [True, True])

    def test_node_modules_stays_while_the_checkout_is_in_use(self):
        age(self.repo, 30)
        os.utime(self.repo / ".git/index")
        self.clean()
        self.assertTrue(self.builds[0].exists())

    def test_build_folders_stay_while_something_runs_in_the_checkout(self):
        age(self.repo, 30)
        server = subprocess.Popen(["sleep", "300"], cwd=self.repo)
        self.addCleanup(server.wait)
        self.addCleanup(server.kill)
        self.clean()
        self.assertEqual([f.exists() for f in self.builds], [True, True])

    def test_node_modules_another_checkout_links_to_stays(self):
        link = self.top / "projects" / "wt" / ".claude" / "feature" / "web" / "node_modules"
        link.parent.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(self.top / "projects" / "wt")], check=True)
        link.symlink_to(self.builds[0])
        age(self.repo, 30)
        self.clean()
        self.assertTrue(self.builds[0].exists())

    def test_build_folder_that_is_a_repository_stays(self):
        subprocess.run(["git", "init", "-q", str(self.builds[1])], check=True)
        age(self.repo, 30)
        self.clean()
        self.assertTrue(self.builds[1].exists())
