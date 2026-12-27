# Worktree and build cleanup (Mac)

`worktree_cleanup.py` removes finished git worktrees and stale build folders (Cargo `target/`, Gradle `build/`, `node_modules`) under `~/Projects`
(and any worktree those repositories register elsewhere). The script's docstring and tests are the rules.

```sh
~/.local/bin/worktree-cleanup --dry-run --verbose   # report only; says why each folder is kept
~/.local/bin/worktree-cleanup --apply               # what the LaunchAgent runs, every 6 hours
```

- Keep a folder for good: add its path to `~/.config/worktree-cleanup/keep.txt`.
- Log: `~/Library/Logs/worktree-cleanup.log` (rotated, 4 x 500 kB). Crashes before logging: `worktree-cleanup.err`.
- Only repositories whose `origin` answers are touched. Branches are never deleted.

Install or update, then check:

```sh
install -m 755 worktree_cleanup.py ~/.local/bin/worktree-cleanup
cp systems.harker.worktree-cleanup.plist ~/Library/LaunchAgents/
launchctl bootout gui/$(id -u)/systems.harker.worktree-cleanup 2>/dev/null
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/systems.harker.worktree-cleanup.plist
launchctl print gui/$(id -u)/systems.harker.worktree-cleanup
```

Uninstall: `launchctl bootout` as above, then delete the two installed files.
