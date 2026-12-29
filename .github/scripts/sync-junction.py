#!/usr/bin/env python3
"""Resolve elements/freedesktop-sdk.bst after a Renovate tag bump.

Renovate's `git-tags` manager rewrites `ref:` to a bare tag such as
`freedesktop-sdk-26.08.7`. BuildStream expects the `git-describe` form
`freedesktop-sdk-26.08.7-0-g<commit>`, and `project.conf`'s `installer-version`
must match the point release.

This script:
  1. Resolves a bare tag ref via `git ls-remote` (preferring the peeled `^{}`
     commit of annotated tags) and rewrites `ref:` to `<tag>-0-g<commit>`.
  2. Guards against downgrades vs `HEAD` (e.g., if `HEAD` is on a post-tag
     commit `26.08.6-122-g...` and Renovate resolved `26.08.6`). If `HEAD` is
     newer, restores `elements/freedesktop-sdk.bst` from `HEAD` and exits 0.
  3. Runs `check-release-version.py --fix` so `project.conf`'s
     `installer-version` stays in sync.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FSDK_REL = "elements/freedesktop-sdk.bst"
FSDK_URL = "https://gitlab.com/freedesktop-sdk/freedesktop-sdk.git"
TIMEOUT = 60

REF_LINE_RE = re.compile(r"^([ \t]*ref:[ \t]*)(\S+)([ \t]*)$", re.MULTILINE)
BARE_TAG_RE = re.compile(r"^freedesktop-sdk-([0-9]+\.[0-9]+\.[0-9]+)$")
DESCRIBE_RE = re.compile(r"^freedesktop-sdk-([0-9]+\.[0-9]+\.[0-9]+)-([0-9]+)-g([0-9a-f]{40})$")


def _parse_version_tuple(ref: str) -> tuple[int, ...] | None:
    match = DESCRIBE_RE.fullmatch(ref)
    if not match:
        return None
    major, minor, patch = (int(x) for x in match.group(1).split("."))
    distance = int(match.group(2))
    return (major, minor, patch, distance)


def _resolve_tag_commit(tag: str) -> str:
    ref = f"refs/tags/{tag}"
    cmd = ["git", "ls-remote", "--tags", FSDK_URL, ref, ref + "^{}"]
    try:
        out = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=TIMEOUT,
            check=True,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        ).stdout
    except (OSError, subprocess.SubprocessError) as err:
        detail = getattr(err, "stderr", None) or err
        sys.exit(f"ERROR: {' '.join(cmd)}: {str(detail).strip()}")

    refs: dict[str, str] = {}
    for line in out.splitlines():
        oid, _, name = line.partition("\t")
        refs[name] = oid
    commit = refs.get(ref + "^{}") or refs.get(ref)
    if not commit or not re.fullmatch(r"[0-9a-f]{40}", commit):
        sys.exit(f"ERROR: {FSDK_URL} has no valid commit for {ref}")
    return commit


def _head_ref(root: Path) -> str | None:
    proc = subprocess.run(
        ["git", "show", f"HEAD:{FSDK_REL}"],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=TIMEOUT,
        check=False,
    )
    if proc.returncode != 0:
        return None
    match = REF_LINE_RE.search(proc.stdout)
    return match.group(2) if match else None


def sync_junction(root: Path = ROOT, *, resolve_commit: object = None) -> int:
    junction = root / FSDK_REL
    if not junction.is_file():
        sys.exit(f"ERROR: {FSDK_REL} not found")
    text = junction.read_text(encoding="utf-8")
    match = REF_LINE_RE.search(text)
    if not match:
        sys.exit(f"ERROR: {FSDK_REL} has no ref: line")
    current_ref = match.group(2)

    if BARE_TAG_RE.fullmatch(current_ref):
        resolver = resolve_commit if callable(resolve_commit) else _resolve_tag_commit
        commit = resolver(current_ref)
        resolved_ref = f"{current_ref}-0-g{commit}"
    elif DESCRIBE_RE.fullmatch(current_ref):
        resolved_ref = current_ref
    else:
        sys.exit(f"ERROR: cannot parse {FSDK_REL} ref {current_ref!r}")

    head = _head_ref(root)
    if head:
        head_ver = _parse_version_tuple(head)
        new_ver = _parse_version_tuple(resolved_ref)
        if head_ver and new_ver and new_ver < head_ver:
            head_full = subprocess.run(
                ["git", "show", f"HEAD:{FSDK_REL}"],
                cwd=root,
                capture_output=True,
                text=True,
                timeout=TIMEOUT,
                check=True,
            ).stdout
            junction.write_text(head_full, encoding="utf-8")
            print(f"Keeping freedesktop-sdk {head}: resolved tag {resolved_ref} is older.")
            return 0

    if resolved_ref != current_ref:
        updated = REF_LINE_RE.sub(lambda m: f"{m.group(1)}{resolved_ref}{m.group(3)}", text, count=1)
        junction.write_text(updated, encoding="utf-8")
        print(f"Resolved {current_ref} -> {resolved_ref}")

    check_script = root / ".github" / "scripts" / "check-release-version.py"
    if check_script.is_file():
        subprocess.run([sys.executable, str(check_script), "--fix"], cwd=root, check=True)
    return 0


def main() -> None:
    raise SystemExit(sync_junction())


if __name__ == "__main__":
    main()
