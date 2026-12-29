"""Unit tests for .github/scripts/sync-junction.py."""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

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


def test_describe_ref_runs_check_release_version(tmp_path: Path) -> None:
    mod = _load()
    ref = f"freedesktop-sdk-26.08.7-0-g{'c' * 40}"
    _init_repo(tmp_path, ref, installer="26.08.6")
    scripts = tmp_path / ".github" / "scripts"
    scripts.mkdir(parents=True)
    (scripts / "check-release-version.py").write_text(
        (ROOT / ".github" / "scripts" / "check-release-version.py").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    assert mod.sync_junction(tmp_path) == 0
    assert 'installer-version: "26.08.7"' in (tmp_path / "project.conf").read_text(encoding="utf-8")


def test_resolve_tag_commit_and_errors(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    mod = _load()
    sha1 = "a" * 40
    sha2 = "b" * 40
    monkeypatch.setattr(
        mod.subprocess,
        "run",
        lambda *_a, **_kw: subprocess.CompletedProcess(
            [], 0, stdout=f"{sha1}\trefs/tags/freedesktop-sdk-26.08.7\n{sha2}\trefs/tags/freedesktop-sdk-26.08.7^{{}}\n"
        ),
    )
    assert mod._resolve_tag_commit("freedesktop-sdk-26.08.7") == sha2

    monkeypatch.setattr(mod.subprocess, "run", lambda *_a, **_kw: subprocess.CompletedProcess([], 0, stdout=""))
    with pytest.raises(SystemExit, match="no valid commit"):
        mod._resolve_tag_commit("freedesktop-sdk-26.08.7")

    def fake_fail(*_a: Any, **_kw: Any) -> subprocess.CompletedProcess[str]:
        raise subprocess.CalledProcessError(128, ["git"], stderr="network error")

    monkeypatch.setattr(mod.subprocess, "run", fake_fail)
    with pytest.raises(SystemExit, match="network error"):
        mod._resolve_tag_commit("freedesktop-sdk-26.08.7")

    # _head_ref returns None outside a git repo.
    monkeypatch.undo()
    assert mod._head_ref(tmp_path) is None
    assert mod._parse_version_tuple("not-a-describe-ref") is None

    # sync_junction error exits.
    with pytest.raises(SystemExit, match="not found"):
        mod.sync_junction(tmp_path)
    (tmp_path / "elements").mkdir()
    (tmp_path / "elements" / "freedesktop-sdk.bst").write_text("kind: junction\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="no ref: line"):
        mod.sync_junction(tmp_path)
    (tmp_path / "elements" / "freedesktop-sdk.bst").write_text("  ref: weird-ref\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="cannot parse"):
        mod.sync_junction(tmp_path)

    # main() calls sync_junction and exits with its code.
    monkeypatch.setattr(mod, "sync_junction", lambda: 0)
    with pytest.raises(SystemExit) as exc:
        mod.main()
    assert exc.value.code == 0
