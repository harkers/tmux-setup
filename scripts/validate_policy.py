#!/usr/bin/env python3
"""Validate the configuration this repository ships for titan and the Mac (the `policy_validation` control, RS-SEC-005).

What is checked, per artifact:

  caddy/Caddyfile   braces balance; the global block sets `auto_https off`; every site is `http://<name>.harker.systems`
                    (Caddy is HTTP-only behind the Cloudflare tunnel); no site is defined twice; every `import` names a
                    defined snippet; `tls_insecure_skip_verify` appears only inside a snippet; every `reverse_proxy`
                    upstream is loopback or RFC 1918, never a public address.
  docker-compose    parses; non-empty `services`; each service has `image` or `build`; each named volume a service
                    mounts is declared under top-level `volumes`.
  shell scripts     have a shebang and parse with that interpreter (`bash -n` or `sh -n`).
  python            compiles.
  json              parses.
  launchd plist     parses; `Label` matches the file name; `ProgramArguments` is a non-empty list starting with an
                    absolute path.
  systemd unit      has [Unit] and [Service]; `ExecStart` is an absolute path.
  crontab           each entry is a valid five-field schedule (or an @keyword) followed by a command.
  .env.example      carries no real value: every value is empty or a `<placeholder>`.

Files managed by repo-standards (tools/, schemas/, .repo-standards/, .githooks/, .forgejo/) are not this repository's
artifacts and are skipped. It fails rather than passes when there is nothing to check: every artifact class above
must be present at least once. Exit 0 when all hold, 1 with one line per violation. Reads files only; needs PyYAML.
"""
import argparse
import ipaddress
import json
import plistlib
import re
import subprocess
import sys
from pathlib import Path

import yaml

MANAGED = {"tools", "schemas", ".repo-standards", ".githooks", ".forgejo", ".github", ".git", "docs"}
RFC1918 = tuple(ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
SITE = re.compile(r"^http://[a-z0-9-]+\.harker\.systems$")
SNIPPET = re.compile(r"^\(([A-Za-z0-9_-]+)\)$")
CRON_KEYWORDS = {"@reboot", "@yearly", "@annually", "@monthly", "@weekly", "@daily", "@midnight", "@hourly"}
CRON_RANGES = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))
CRON_NAMES = {3: "jan feb mar apr may jun jul aug sep oct nov dec", 4: "sun mon tue wed thu fri sat"}
CLASSES = ("Caddyfile", "docker-compose file", "shell script", "python file", "json file", "launchd plist",
           "systemd unit", "crontab", ".env.example")


def own_files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*")
                  if p.is_file() and not set(p.relative_to(root).parts[:-1]) & MANAGED
                  and "__pycache__" not in p.parts)


def strip_comment(line: str) -> str:
    return re.sub(r"(^|\s)#.*$", "", line).rstrip()


def check_caddyfile(path: Path, name: str) -> list[str]:
    problems: list[str] = []
    depth, blocks, current = 0, [], None  # blocks: (header, depth-0 line number, lines)
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = strip_comment(raw).strip()
        if not line:
            continue
        if depth == 0:
            if not line.endswith("{"):
                problems.append(f"{name}:{number}: `{line}` is outside any block")
                continue
            current = (line[:-1].strip(), number, [])
            blocks.append(current)
        elif current is not None:
            current[2].append(line)
        depth += line.count("{") - line.count("}")
        if depth < 0:
            problems.append(f"{name}:{number}: closing brace without an opening one")
            depth = 0
    if depth:
        problems.append(f"{name}: {depth} unclosed brace(s)")
    if not blocks:
        return problems + [f"{name}: no block found: nothing was validated"]
    snippets = {SNIPPET.match(h).group(1) for h, _, _ in blocks if SNIPPET.match(h)}
    global_blocks = [body for header, _, body in blocks if header == ""]
    if not any("auto_https off" in body for body in global_blocks):
        problems.append(f"{name}: the global options block must set `auto_https off` (TLS ends at Cloudflare)")
    seen: dict[str, int] = {}
    sites = 0
    for header, number, body in blocks:
        if header == "" or SNIPPET.match(header):
            continue
        for address in header.replace(",", " ").split():
            sites += 1
            if not SITE.match(address):
                problems.append(f"{name}:{number}: site `{address}` must be http://<name>.harker.systems")
            if address in seen:
                problems.append(f"{name}:{number}: site `{address}` is already defined at line {seen[address]}")
            seen.setdefault(address, number)
        for line in body:
            words = line.split()
            if words[0] == "import" and (len(words) < 2 or words[1] not in snippets):
                problems.append(f"{name}:{number}: `{line}` imports an undefined snippet")
            if words[0] == "tls_insecure_skip_verify":
                problems.append(f"{name}:{number}: `tls_insecure_skip_verify` belongs only in a snippet")
            if words[0] == "reverse_proxy":
                for upstream in (w for w in words[1:] if w != "{"):
                    host = re.sub(r"^\w+://", "", upstream).rsplit(":", 1)[0]
                    try:
                        ip = ipaddress.ip_address(host)
                        address_ok = ip.is_loopback or any(ip in network for network in RFC1918)
                    except ValueError:
                        address_ok = host == "localhost"
                    if not address_ok:
                        problems.append(f"{name}:{number}: upstream `{upstream}` is not loopback or RFC 1918")
    if not sites:
        problems.append(f"{name}: no site block: nothing was validated")
    return problems


def check_compose(path: Path, name: str) -> list[str]:
    try:
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as error:
        return [f"{name}: not valid YAML ({str(error).splitlines()[0]})"]
    services = document.get("services") if isinstance(document, dict) else None
    if not isinstance(services, dict) or not services:
        return [f"{name}: needs a non-empty `services` mapping"]
    declared = set((document.get("volumes") or {}).keys())
    problems = []
    for service, spec in services.items():
        if not isinstance(spec, dict) or not ("image" in spec or "build" in spec):
            problems.append(f"{name}: service `{service}` needs `image` or `build`")
            continue
        for volume in spec.get("volumes") or []:
            source = volume.split(":", 1)[0] if isinstance(volume, str) else (volume or {}).get("source", "")
            if source and not source.startswith(("/", ".", "~", "$")) and source not in declared:
                problems.append(f"{name}: service `{service}` mounts named volume `{source}`, not declared under `volumes`")
    return problems


def check_shell(path: Path, name: str) -> list[str]:
    first = path.read_text(encoding="utf-8").splitlines()[:1]
    match = re.match(r"^#!\s*(?:/usr/bin/env\s+)?(?:\S*/)?(bash|sh)(?:\s|$)", first[0]) if first else None
    if not match:
        return [f"{name}: needs a `#!` line naming bash or sh"]
    syntax = subprocess.run([match.group(1), "-n", str(path)], capture_output=True, text=True)
    if syntax.returncode:
        detail = syntax.stderr.strip().splitlines()[-1] if syntax.stderr.strip() else "?"
        return [f"{name}: {match.group(1)} syntax error: {detail}"]
    return []


def check_python(path: Path, name: str) -> list[str]:
    try:
        compile(path.read_text(encoding="utf-8"), str(path), "exec")
    except SyntaxError as error:
        return [f"{name}: does not compile ({error.msg}, line {error.lineno})"]
    return []


def check_json(path: Path, name: str) -> list[str]:
    try:
        json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        return [f"{name}: not valid JSON ({error.msg}, line {error.lineno})"]
    return []


def check_plist(path: Path, name: str) -> list[str]:
    try:
        document = plistlib.loads(path.read_bytes())
    except Exception as error:  # plistlib raises several unrelated types for a malformed file
        return [f"{name}: not a valid plist ({error})"]
    problems = []
    if document.get("Label") != path.name.removesuffix(".plist"):
        problems.append(f"{name}: `Label` must equal the file name without .plist")
    arguments = document.get("ProgramArguments")
    if not isinstance(arguments, list) or not arguments or not str(arguments[0]).startswith("/"):
        problems.append(f"{name}: `ProgramArguments` must be a non-empty list starting with an absolute path")
    return problems


def check_unit(path: Path, name: str) -> list[str]:
    lines = [strip_comment(line).strip() for line in path.read_text(encoding="utf-8").splitlines()]
    problems = [f"{name}: missing [{section}] section" for section in ("Unit", "Service") if f"[{section}]" not in lines]
    starts = [line.split("=", 1)[1].strip().lstrip("-@:+!") for line in lines if line.startswith("ExecStart=")]
    if not starts or not all(start.startswith("/") for start in starts):
        problems.append(f"{name}: needs `ExecStart=` with an absolute path")
    return problems


def cron_field_ok(field: str, index: int) -> bool:
    low, high = CRON_RANGES[index]
    names = CRON_NAMES.get(index, "").split()
    for item in field.lower().split(","):
        base, _, step = item.partition("/")
        if step and not step.isdigit():
            return False
        if base == "*":
            continue
        for bound in base.split("-", 1):
            if bound in names:
                continue
            if not bound.isdigit() or not low <= int(bound) <= high:
                return False
    return True


def check_crontab(path: Path, name: str) -> list[str]:
    problems, entries = [], 0
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#") or re.match(r"^[A-Z_]+=", line):
            continue
        entries += 1
        fields = line.split()
        if fields[0] in CRON_KEYWORDS:
            ok = len(fields) > 1
        else:
            ok = len(fields) > 5 and all(cron_field_ok(f, i) for i, f in enumerate(fields[:5]))
        if not ok:
            problems.append(f"{name}:{number}: not a valid cron entry")
    if not entries:
        problems.append(f"{name}: no cron entry: nothing was validated")
    return problems


def check_env_example(path: Path, name: str) -> list[str]:
    problems = []
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        value = value.strip().strip("'\"")
        if not sep:
            problems.append(f"{name}:{number}: not a KEY=VALUE line")
        elif value and not re.fullmatch(r"<[^<>]+>", value):
            problems.append(f"{name}:{number}: `{key}` has a value; an example file carries only <placeholders>")
    return problems


def classify(path: Path) -> str | None:
    if path.name == "Caddyfile":
        return "Caddyfile"
    if re.fullmatch(r"(docker-)?compose(\.[\w-]+)?\.ya?ml", path.name):
        return "docker-compose file"
    if path.suffix == ".sh" or path.name == "xstartup":
        return "shell script"
    if path.suffix == ".py":
        return "python file"
    if path.suffix == ".json":
        return "json file"
    if path.suffix == ".plist":
        return "launchd plist"
    if path.suffix in {".service", ".timer"}:
        return "systemd unit"
    if path.parent.name == "cron" and path.suffix == ".txt":
        return "crontab"
    if path.name == ".env.example":
        return ".env.example"
    return None


CHECKS = {"Caddyfile": check_caddyfile, "docker-compose file": check_compose, "shell script": check_shell,
          "python file": check_python, "json file": check_json, "launchd plist": check_plist,
          "systemd unit": check_unit, "crontab": check_crontab, ".env.example": check_env_example}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", default=".", type=Path)
    root = parser.parse_args().root.resolve()
    problems: list[str] = []
    counts = dict.fromkeys(CLASSES, 0)
    for path in own_files(root):
        kind = classify(path)
        if kind is None:
            continue
        counts[kind] += 1
        problems += CHECKS[kind](path, path.relative_to(root).as_posix())
    problems += [f"no {kind} found: that class of artifact was not validated" for kind, n in counts.items() if not n]
    for problem in problems:
        print("POLICY VIOLATION: " + problem)
    checked = ", ".join(f"{n} {kind}" for kind, n in counts.items())
    print(f"policy_validation: checked {checked}; {len(problems)} violation(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
