"""scripts/validate_policy.py enforces the policy of the configuration this repository ships (RS-SEC-005)."""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "validate_policy.py"
IGNORE = shutil.ignore_patterns(".git", "__pycache__")


def validate(root: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPT), "--root", str(root)], capture_output=True, text=True)


class ValidatePolicy(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp()) / "repo"
        self.addCleanup(shutil.rmtree, self.tmp.parent)
        shutil.copytree(ROOT, self.tmp, ignore=IGNORE)

    def mutate(self, name: str, old: str, new: str) -> None:
        path = self.tmp / name
        text = path.read_text(encoding="utf-8")
        self.assertIn(old, text, f"fixture drifted: {old!r} not in {name}")
        path.write_text(text.replace(old, new, 1), encoding="utf-8")

    def append(self, name: str, text: str) -> None:
        with (self.tmp / name).open("a", encoding="utf-8") as handle:
            handle.write(text)

    def assertRefused(self, needle: str) -> None:
        result = validate(self.tmp)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(needle, result.stdout)

    def test_this_repository_passes(self) -> None:
        result = validate(ROOT)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_unmodified_copy_passes(self) -> None:
        self.assertEqual(validate(self.tmp).returncode, 0)

    # Caddyfile
    def test_unbalanced_caddyfile_is_refused(self) -> None:
        self.append("caddy/Caddyfile", "\nhttp://extra.harker.systems {\n\treverse_proxy 127.0.0.1:1\n")
        self.assertRefused("unclosed brace")

    def test_caddy_automatic_https_must_stay_off(self) -> None:
        self.mutate("caddy/Caddyfile", "auto_https off", "auto_https on")
        self.assertRefused("auto_https off")

    def test_https_or_foreign_site_is_refused(self) -> None:
        self.mutate("caddy/Caddyfile", "http://posterizarr.harker.systems {", "https://posterizarr.harker.systems {")
        self.assertRefused("must be http://<name>.harker.systems")
        self.setUp()
        self.mutate("caddy/Caddyfile", "http://posterizarr.harker.systems {", "http://posterizarr.example.com {")
        self.assertRefused("must be http://<name>.harker.systems")

    def test_duplicate_site_is_refused(self) -> None:
        self.append("caddy/Caddyfile", "\nhttp://dozzle.harker.systems {\n\treverse_proxy 127.0.0.1:1\n}\n")
        self.assertRefused("is already defined")

    def test_public_upstream_is_refused(self) -> None:
        for public in ("8.8.8.8:8000", "203.0.113.7:8000", "100.64.0.1:8000"):  # global, documentation, CGNAT
            self.setUp()
            self.mutate("caddy/Caddyfile", "reverse_proxy 127.0.0.1:8000", f"reverse_proxy {public}")
            self.assertRefused("not loopback or RFC 1918")
        self.setUp()
        self.mutate("caddy/Caddyfile", "reverse_proxy 127.0.0.1:8000", "reverse_proxy https://example.com:443")
        self.assertRefused("not loopback or RFC 1918")

    def test_insecure_tls_outside_the_snippet_is_refused(self) -> None:
        self.mutate("caddy/Caddyfile", "import self_signed_https", "tls_insecure_skip_verify")
        self.assertRefused("belongs only in a snippet")

    def test_import_of_undefined_snippet_is_refused(self) -> None:
        self.mutate("caddy/Caddyfile", "import self_signed_https", "import self_signed")
        self.assertRefused("undefined snippet")

    # docker compose
    def test_compose_service_without_image_is_refused(self) -> None:
        self.mutate("posterizarr/docker-compose.yml", "image: ghcr.io/fscorrupt/posterizarr:latest", "restart: always")
        self.assertRefused("needs `image` or `build`")

    def test_undeclared_named_volume_is_refused(self) -> None:
        self.mutate("caddy/docker-compose.yml", "  caddy_config:\n", "")
        self.assertRefused("not declared under `volumes`")

    def test_malformed_compose_is_refused(self) -> None:
        (self.tmp / "caddy/docker-compose.yml").write_text("services: [\n", encoding="utf-8")
        self.assertRefused("not valid YAML")

    # scripts, python, json
    def test_shell_syntax_error_is_refused(self) -> None:
        self.append("tmux/bootstrap-host.sh", "\nif then\n")
        self.assertRefused("bash syntax error")
        self.setUp()
        self.append("claude/statusline-command.sh", "\ncase x in\n")
        self.assertRefused("sh syntax error")

    def test_script_without_shebang_is_refused(self) -> None:
        path = self.tmp / "travel-mode/travel-mode.sh"
        path.write_text("\n".join(path.read_text(encoding="utf-8").splitlines()[1:]) + "\n", encoding="utf-8")
        self.assertRefused("needs a `#!` line")

    def test_python_and_json_errors_are_refused(self) -> None:
        self.append("cloudflare/cf_common.py", "\ndef (:\n")
        self.assertRefused("does not compile")
        self.setUp()
        self.append("claude/settings.example.json", ",")
        self.assertRefused("not valid JSON")

    # launchd, systemd, cron, env example
    def test_plist_label_and_program_are_enforced(self) -> None:
        self.mutate("tmux/dev.harkers.tmux-sessions.plist", "<string>dev.harkers.tmux-sessions</string>", "<string>other</string>")
        self.assertRefused("`Label` must equal")
        self.setUp()
        self.mutate("tmux/dev.harkers.tmux-sessions.plist", "<string>/Users/stu/projects", "<string>Users/stu/projects")
        self.assertRefused("absolute path")

    def test_systemd_unit_is_enforced(self) -> None:
        self.mutate("vnc/vncserver.service", "ExecStart=/usr/bin/tigervncserver", "ExecStart=tigervncserver")
        self.assertRefused("needs `ExecStart=`")
        self.setUp()
        self.mutate("vnc/vncserver.service", "[Service]", "[Servic]")
        self.assertRefused("missing [Service]")

    def test_invalid_cron_entry_is_refused(self) -> None:
        self.mutate("cron/all-cron-entries.txt", "0 3 * * * ", "0 25 * * * ")
        self.assertRefused("not a valid cron entry")
        self.setUp()
        self.mutate("cron/all-cron-entries.txt", "15 * * * * ", "15 * * * ")
        self.assertRefused("not a valid cron entry")

    def test_real_value_in_env_example_is_refused(self) -> None:
        self.mutate("cloudflare/.env.example", "CF_API_TOKEN=<your-token-here>", "CF_API_TOKEN=changeme")
        self.assertRefused("carries only <placeholders>")

    # vacuity
    def test_nothing_to_check_is_a_failure_not_a_pass(self) -> None:
        empty = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, empty)
        (empty / "README.md").write_text("# nothing here\n", encoding="utf-8")
        result = validate(empty)
        self.assertEqual(result.returncode, 1)
        self.assertIn("no Caddyfile found", result.stdout)
        (self.tmp / "cron/all-cron-entries.txt").write_text("# none\n", encoding="utf-8")
        self.assertRefused("no cron entry")

    def test_removing_a_whole_artifact_class_is_refused(self) -> None:
        (self.tmp / "vnc/vncserver.service").unlink()
        self.assertRefused("no systemd unit found")


if __name__ == "__main__":
    unittest.main()
