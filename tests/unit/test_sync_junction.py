"""Unit tests for .github/scripts/sync-junction.py."""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / ".github" / "scripts" / "sync-junction.py"


def _load():
    spec = importlib.util.spec_from_file_location("sync_junction", SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["sync_junction"] = mod
    spec.loader.exec_module(mod)
    return mod


def _init_repo(tmp_path: Path, ref: str, installer: str = "26.08.6") -> None:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=tmp_path, check=True)
    (tmp_path / "elements").mkdir(parents=True)
    (tmp_path / "elements" / "freedesktop-sdk.bst").write_text(
        f"kind: junction\nsources:\n- kind: git_repo\n  track: freedesktop-sdk-26.08*\n  ref: {ref}\n",
        encoding="utf-8",
    )
    (tmp_path / "project.conf").write_text(f'  installer-version: "{installer}"\n', encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "-c", "commit.gpgsign=false", "commit", "--no-verify", "-q", "-m", "chore: init"], cwd=tmp_path, check=True)


def test_resolves_bare_tag_to_describe_form(tmp_path: Path) -> None:
    mod = _load()
    old_sha = "a" * 40
    new_sha = "b" * 40
    _init_repo(tmp_path, f"freedesktop-sdk-26.08.6-0-g{old_sha}")
    junction = tmp_path / "elements" / "freedesktop-sdk.bst"
    junction.write_text(junction.read_text().replace(f"freedesktop-sdk-26.08.6-0-g{old_sha}", "freedesktop-sdk-26.08.7"))
    rc = mod.sync_junction(tmp_path, resolve_commit=lambda _tag: new_sha)
    assert rc == 0
    assert f"ref: freedesktop-sdk-26.08.7-0-g{new_sha}" in junction.read_text()


def test_keeps_newer_head_when_bare_tag_is_older(tmp_path: Path) -> None:
    mod = _load()
    head_ref = f"freedesktop-sdk-26.08.6-122-g{'a' * 40}"
    _init_repo(tmp_path, head_ref)
    junction = tmp_path / "elements" / "freedesktop-sdk.bst"
    junction.write_text(junction.read_text().replace(head_ref, "freedesktop-sdk-26.08.6"))
    rc = mod.sync_junction(tmp_path, resolve_commit=lambda _tag: "b" * 40)
    assert rc == 0
    assert f"ref: {head_ref}" in junction.read_text()
