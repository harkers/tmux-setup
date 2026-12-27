#!/usr/bin/env python3
"""Remove finished git worktrees and stale build folders. Dry run unless --apply.

A worktree goes only if it is clean, merged into the remote default branch, idle for 7 days, not in
use or referenced, and holds nothing ignored that is not known to be regenerable. Branches are kept.
Build folders are Cargo target/ and Gradle build/ idle for 3 days, and node_modules idle for 7 days
in a checkout with no git activity for 7 days.
When anything cannot be established, the folder stays.
"""
import argparse
import fcntl
import glob
import logging
import os
import re
import shutil
import subprocess
import sys
import time
from collections import Counter
from logging.handlers import RotatingFileHandler
from pathlib import Path

WORKTREE_DAYS, BUILD_DAYS, NODE_DAYS = 7, 3, 7
HOME = Path.home()
LOG = logging.getLogger("worktree-cleanup")

REGENERABLE_DIRS = {"node_modules", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache",
                    ".venv", "venv", ".gradle", ".kotlin", ".dart_tool"}
REGENERABLE_PATHS = re.compile(r"(^|/)(web/dist|app/build|buildSrc/build|clients/shield/build)/$")
SENSITIVE = re.compile(r"^\.env($|\.)|\.(pem|key|p12|pfx|jks|keystore|db|sqlite3?|kdbx)$"
                       r"|secrets?\.(json|ya?ml|toml|env)$|credentials", re.I)
REFERENCE_FILES = ("Library/LaunchAgents/*.plist", ".claude/settings.json", ".claude/settings.local.json",
                   ".claude/plugins/known_marketplaces.json", ".codex/config.toml", ".cargo/config.toml",
                   ".config/code-machine/repos", ".config/qmd/index.yml", ".gitconfig",
                   ".zshrc", ".zprofile", ".zshenv")
IN_PROGRESS = ("rebase-merge", "rebase-apply", "MERGE_HEAD", "CHERRY_PICK_HEAD", "BISECT_LOG", "sequencer", "locked")
CARGO_TAG = "Signature: 8a477f597d28d172789f06886806bc55"


def run(*args, timeout=300):
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0",
           "GIT_SSH_COMMAND": "ssh -o BatchMode=yes -o ConnectTimeout=20"}
    try:
        done = subprocess.run(args, capture_output=True, text=True, errors="replace", env=env, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as error:
        return 127, "", str(error)
    return done.returncode, done.stdout.rstrip("\n"), done.stderr.strip()


def git(path, *args):
    return run("git", "-C", path, *args)


def must(path, *args):
    """git output, or an exception: a failed check must never read as 'nothing found'."""
    code, out, err = git(path, *args)
    if code:
        raise RuntimeError(f"git {args[0]} failed: {err[:200]}")
    return out


def ident(path):
    """Identity of a folder whatever the spelling: macOS filesystems ignore case."""
    stat = os.stat(path)
    return stat.st_dev, stat.st_ino


def gone(path):
    """True only when the folder no longer exists, not when it merely cannot be read."""
    try:
        os.stat(path)
    except FileNotFoundError:
        return True
    except OSError:
        pass
    return False


def discover(roots):
    """{common git dir identity: (common git dir, {folder identity: path})}"""
    found = []
    for root in roots:
        base = os.path.abspath(root)
        for folder, dirs, files in os.walk(base):
            depth = 0 if folder == base else os.path.relpath(folder, base).count(os.sep) + 1
            if ".git" in dirs or ".git" in files:
                found.append(folder)
            dirs[:] = [] if depth >= 3 else [d for d in dirs if d not in (".git", "node_modules", "target")]
    repos = {}

    def add(path, registered):
        code, common, err = git(path, "rev-parse", "--path-format=absolute", "--git-common-dir")
        if code:
            LOG.warning("cannot read %s: %s", path, err[:200])
            return None
        try:
            entry = repos.setdefault(ident(common), (common, {}))
            if registered or ident(path) not in entry[1]:
                entry[1][ident(path)] = path
        except FileNotFoundError:
            LOG.debug("gone during the run: %s", path)
            return None
        return entry

    for path in found:
        add(path, False)
    for common, checkouts in list(repos.values()):
        code, listing, err = run("git", "--git-dir", common, "worktree", "list", "--porcelain")
        if code:
            LOG.warning("cannot list worktrees of %s: %s", common, err[:200])
            continue
        for block in listing.split("\n\n"):
            lines = block.split("\n")
            if lines[0].startswith("worktree ") and "bare" not in lines and os.path.isdir(lines[0][9:]):
                add(lines[0][9:], True)  # git only accepts the spelling it registered
    return repos


def verify_remote(common):
    """The remote default branch after a fresh fetch, or None."""
    code, out, err = run("git", "--git-dir", common, "ls-remote", "--symref", "origin", "HEAD")
    head = re.search(r"^ref: refs/heads/(\S+)\s+HEAD$", out, re.M)
    if not code and head:
        ref = f"refs/remotes/origin/{head[1]}"
        # One branch, no pruning, no configured refspecs: a fetch must never delete a ref.
        code, _, err = run("git", "--git-dir", common, "fetch", "--quiet", "--no-tags", "--no-prune",
                           "--refmap=", "origin", f"+refs/heads/{head[1]}:{ref}")
        if not code and not run("git", "--git-dir", common, "rev-parse", "--verify", "-q", ref)[0]:
            return ref
    LOG.warning("skipped repository %s: remote verification failed: %s", common, err[:200] or "no default branch")
    return None


def scan(path):
    """(newest mtime, bytes on disk, holds a nested checkout) of a tree; links are not followed."""
    newest, size, seen, nested = os.lstat(path).st_mtime, 0, set(), False
    for folder, dirs, files in os.walk(path, onerror=_raise):
        if ".git" in dirs or ".git" in files:
            nested = nested or folder != path
        if ".git" in dirs:
            dirs.remove(".git")
        for name in dirs + files:
            stat = os.lstat(os.path.join(folder, name))
            newest = max(newest, stat.st_mtime)
            if (stat.st_dev, stat.st_ino) not in seen:  # Cargo hard-links its outputs
                seen.add((stat.st_dev, stat.st_ino))
                size += stat.st_blocks * 512
    return newest, size, nested


def _raise(error):
    raise error


def idle_days(newest):
    return (time.time() - newest) / 86400


def references():
    """Everything on this Mac that may point into a checkout, lower-cased."""
    text = []
    files = [f for pattern in REFERENCE_FILES for f in glob.glob(str(HOME / pattern))]
    for name in files + glob.glob("/Library/LaunchDaemons/*.plist"):
        try:
            text.append(Path(name).read_text(errors="replace"))
        except PermissionError:
            LOG.debug("cannot read %s", name)
    text.append(run("crontab", "-l")[1])
    joined = "\n".join(text)
    for short in ("${HOME}", "$HOME", "~"):
        joined = joined.replace(short + "/", f"{HOME}/")
    return joined.casefold()


def symlinks(roots):
    links = []
    for top in [*roots, HOME / ".claude", HOME / ".codex" / "skills", HOME / ".local" / "bin", HOME / "bin"]:
        for pattern in ("*", "*/*", "*/*/*"):
            links += [p for p in glob.glob(os.path.join(glob.escape(str(top)), pattern)) if os.path.islink(p)]
    return [(link.casefold(), os.path.realpath(link).casefold()) for link in links]


def module_links(checkouts):
    """node_modules symlinks at any depth: worktrees borrow each other's installs."""
    links = []
    for checkout in checkouts:
        for folder, dirs, _ in os.walk(checkout):
            path = os.path.join(folder, "node_modules")
            if "node_modules" in dirs and os.path.islink(path):
                links.append((path.casefold(), os.path.realpath(path).casefold()))
            dirs[:] = [d for d in dirs if d not in (".git", "node_modules", "target")]
    return links


class Guard:
    def __init__(self, roots, keep_file):
        self.refs, self.links = references(), symlinks(roots)
        self.kept = set()
        if keep_file.exists():
            for line in keep_file.read_text().splitlines():
                line = os.path.expanduser(line.strip())
                if not line or line.startswith("#"):
                    continue
                if not os.path.exists(line):
                    LOG.warning("keep list entry does not exist: %s", line)
                self.kept.add(os.path.realpath(line).casefold())

    def blocked(self, path):
        """Why this checkout must be left alone, or None. Reads the process table afresh each time."""
        real = os.path.realpath(path).casefold()
        if any(real == k or real.startswith(k + os.sep) or k.startswith(real + os.sep) for k in self.kept):
            return "on the keep list"
        low = path.casefold()
        inside = low + os.sep
        if re.search(re.escape(low) + r"(?![\w.-])", self.refs):
            return "referenced by configuration"
        if any(t == low or t.startswith(inside) for link, t in self.links if not link.startswith(inside)):
            return "symlinked from elsewhere"
        opened = run("lsof", "-u", str(os.getuid()), "-Fn")[1].casefold().split("\n")
        commands = run("ps", "-axww", "-o", "command=")[1].casefold()
        if len(opened) < 2 or not commands:
            raise RuntimeError("cannot read the process table")
        if any(n[1:] == low or n[1:].startswith(inside) for n in opened if n.startswith("n")):
            return "in use"
        if re.search(re.escape(low) + r"(?![\w.-])", commands):
            return "in use"
        return None


def is_cargo_target(path):
    if os.path.islink(path) or not os.path.isfile(os.path.join(os.path.dirname(path), "Cargo.toml")):
        return False
    if os.path.isfile(os.path.join(path, ".rustc_info.json")):
        return True
    try:
        return CARGO_TAG in Path(path, "CACHEDIR.TAG").read_text(errors="replace")
    except OSError:
        return False


def sensitive_file(checkout, top):
    """An untracked file under top that looks like a credential or database."""
    tracked = {t.casefold() for t in must(checkout, "ls-files", "-z").split("\0")}
    for folder, dirs, files in os.walk(top, onerror=_raise):
        dirs[:] = [d for d in dirs if d not in (".git", "node_modules", ".venv", "venv")]
        for name in files:
            relative = os.path.relpath(os.path.join(folder, name), checkout)
            if not name.endswith(".pyc") and SENSITIVE.search(name) and relative.casefold() not in tracked:
                return relative
    return None


def unknown_ignored(path):
    listing = must(path, "ls-files", "-z", "-o", "-i", "--exclude-standard", "--directory")
    for entry in filter(None, listing.split("\0")):
        parts = entry.rstrip("/").split("/")
        if (REGENERABLE_DIRS & set(parts) or parts[-1] == ".DS_Store" or entry.endswith(".pyc")
                or parts[-1].endswith(".egg-info") or REGENERABLE_PATHS.search(entry)):
            continue
        if any(p == "target" and is_cargo_target(os.path.join(path, *parts[:i + 1])) for i, p in enumerate(parts)):
            continue
        return entry
    return None


def is_merged(path, base):
    if not git(path, "merge-base", "--is-ancestor", "HEAD", base)[0]:
        return True
    # Rebased or cherry-picked. Merge commits can carry changes that `cherry` does not see.
    if must(path, "rev-list", "--count", "--merges", f"{base}..HEAD") == "0":
        picked = must(path, "cherry", base, "HEAD").splitlines()
        if picked and all(line.startswith("-") for line in picked):
            return True
    code, tree, _ = git(path, "merge-tree", "--write-tree", base, "HEAD")  # squash-merged
    return not code and tree == must(path, "rev-parse", f"{base}^{{tree}}")


def git_activity(git_dir):
    """When git last did something in the checkout that owns git_dir."""
    stamps = (os.path.join(git_dir, n) for n in ("HEAD", "index", "logs/HEAD"))
    return max((os.path.getmtime(p) for p in stamps if os.path.exists(p)), default=0)


def keep_reason(path, base, others, guard):
    """(why the worktree stays, extra detail, bytes). Reason None means remove it."""
    low = path.casefold() + os.sep
    if any(o.casefold().startswith(low) for o in others):
        return "contains another checkout", "", 0
    git_dir = must(path, "rev-parse", "--path-format=absolute", "--git-dir")
    if any(os.path.exists(os.path.join(git_dir, n)) for n in IN_PROGRESS):
        return "locked or git operation in progress", "", 0
    if must(path, "status", "--porcelain", "--untracked-files=normal"):
        return "uncommitted or untracked files", "", 0
    if any(line[0] == "S" or line[0].islower() for line in must(path, "ls-files", "-v").splitlines()):
        return "files hidden from git status", "", 0
    if git(path, "symbolic-ref", "-q", "HEAD")[0] and not must(
            path, "for-each-ref", "--contains", "HEAD", "--count=1", "refs/heads", "refs/remotes"):
        return "detached commit on no branch", "", 0
    if not is_merged(path, base):
        return "not merged", "", 0
    newest, size, nested = scan(path)
    if nested:
        return "contains another checkout", "", 0
    if idle_days(max(newest, git_activity(git_dir))) < WORKTREE_DAYS:
        return f"used in the last {WORKTREE_DAYS} days", "", 0
    entry = unknown_ignored(path)
    if entry:
        return "unidentified ignored files", entry, 0
    found = sensitive_file(path, path)
    if found:
        return "untracked credential or database", found, 0
    reason = guard.blocked(path)
    return reason, "", size


def build_dirs(checkout):
    """Folders under a checkout that a build tool will recreate."""
    for folder, dirs, files in os.walk(checkout):
        found = []
        for name in dirs:
            path = os.path.join(folder, name)
            if os.path.islink(path) or os.path.exists(os.path.join(path, ".git")):
                continue
            if (name == "target" and is_cargo_target(path)
                    or name == "node_modules" and "package.json" in files
                    or name == "build" and {"build.gradle", "build.gradle.kts"} & set(files)):
                found.append(name)
                yield path
        dirs[:] = [d for d in dirs if d not in (".git", "node_modules", "target", *found)
                   and not os.path.exists(os.path.join(folder, d, ".git"))]


def clean(roots, keep_file, apply):
    guard = Guard(roots, keep_file)
    repos = discover(roots)
    every = [p for _, checkouts in repos.values() for p in checkouts.values()]
    guard.links += module_links(every)
    kept, removed, reclaimed, errors = Counter(), Counter(), 0, 0
    verb = "removed" if apply else "would remove"

    def keep(path, reason, detail=""):
        kept[reason] += 1
        level = logging.INFO if detail or reason == "referenced by configuration" else logging.DEBUG
        LOG.log(level, "kept %s: %s %s", path, reason, detail)

    for common, checkouts in repos.values():
        base = verify_remote(common)
        if not base:
            kept["remote not verified"] += len(checkouts)
            continue
        for path in sorted(checkouts.values()):
            try:
                git_dir = must(path, "rev-parse", "--path-format=absolute", "--git-dir")
                if ident(git_dir) != ident(common):  # a linked worktree
                    reason, detail, size = keep_reason(path, base, every, guard)
                    if reason is None:
                        if apply:
                            code, _, err = run("git", "--git-dir", common, "worktree", "remove", path, timeout=None)
                            if code:
                                raise RuntimeError(f"git worktree remove refused: {err[:200]}")
                        LOG.info("%s worktree %s (%.0f MB)", verb, path, size / 1e6)
                        removed["worktrees"] += 1
                        reclaimed += size
                        continue
                    keep(path, reason, detail)
                for build in build_dirs(path):
                    node = os.path.basename(build) == "node_modules"
                    days = NODE_DAYS if node else BUILD_DAYS
                    newest, size, nested = scan(build)
                    if node:  # its own dates only show the last install, not the last use
                        newest = max(newest, git_activity(git_dir))
                    if nested:
                        keep(build, "contains another checkout", "in build folder")
                    elif idle_days(newest) < days:
                        keep(build, f"used in the last {days} days")
                    elif git(path, "check-ignore", "-q", build)[0] or must(path, "ls-files", "--", build):
                        keep(build, "build folder not ignored by git")
                    # packages ship files named like credentials, so node_modules is not searched
                    elif not node and (found := sensitive_file(path, build)):
                        keep(build, "untracked credential or database", found)
                    # anything using the checkout may need any of its build output
                    elif reason := guard.blocked(path):
                        keep(build, reason)
                    else:
                        if apply:
                            shutil.rmtree(build)
                        LOG.info("%s build folder %s (%.0f MB)", verb, build, size / 1e6)
                        removed["builds"] += 1
                        reclaimed += size
            except (OSError, RuntimeError) as error:
                if gone(path):  # a temporary worktree its owner deleted while we ran
                    LOG.debug("gone during the run: %s", path)
                    continue
                errors += 1
                LOG.error("kept %s: %s", path, error)

    LOG.info("%s %d worktrees and %d build folders; %s %.2f GB; %.1f GB free; errors %d; kept: %s",
             verb, removed["worktrees"], removed["builds"], "reclaimed" if apply else "would have reclaimed",
             reclaimed / 1e9, shutil.disk_usage(HOME).free / 1e9, errors,
             ", ".join(f"{n} {r}" for r, n in kept.most_common()) or "none")
    return 1 if errors else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="delete; without this nothing is changed")
    mode.add_argument("--dry-run", action="store_true", help="report only (the default)")
    parser.add_argument("--root", action="append", help="folder to search (default ~/Projects); worktrees its repositories register elsewhere count too")
    parser.add_argument("--keep-file", type=Path, default=HOME / ".config/worktree-cleanup/keep.txt")
    parser.add_argument("--verbose", action="store_true", help="debug logging, also to the terminal")
    args = parser.parse_args()

    log_file = HOME / "Library/Logs/worktree-cleanup.log"
    log_file.parent.mkdir(parents=True, exist_ok=True)
    handlers = [RotatingFileHandler(log_file, maxBytes=500_000, backupCount=3)]
    if args.verbose or sys.stderr.isatty():
        handlers.append(logging.StreamHandler())
    logging.basicConfig(format="%(asctime)s %(levelname)s %(message)s", handlers=handlers)
    LOG.setLevel("DEBUG" if args.verbose else os.environ.get("LOG_LEVEL", "INFO").upper())

    state = HOME / ".local/state/worktree-cleanup"
    state.mkdir(parents=True, exist_ok=True)
    with open(state / "lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            LOG.warning("another cleanup is running; nothing done")
            return 2
        LOG.info("start (%s)", "apply" if args.apply else "dry run")
        try:
            return clean(args.root or [str(HOME / "Projects")], args.keep_file, args.apply)
        except Exception:
            LOG.exception("cleanup stopped")
            return 1


if __name__ == "__main__":
    sys.exit(main())
