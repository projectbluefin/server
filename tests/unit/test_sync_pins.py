"""Unit tests for .github/scripts/sync-pins.py."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / ".github" / "scripts" / "sync-pins.py"


def _load():
    spec = importlib.util.spec_from_file_location("sync_pins", SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["sync_pins"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_all_registered_components_parse_set_and_resolve_pins() -> None:
    mod = _load()
    tree = mod.Tree(ROOT)
    for name, comp in mod.COMPONENTS.items():
        current = comp.current(tree)
        assert current, f"{name} returned empty current version"
        assert comp.parse(current), f"{name} version_re has no capture group"
        # Round-trip set_version in memory without saving to disk.
        comp.set_version(tree, current)
        assert comp.current(tree) == current
        if hasattr(comp, "pins"):
            pins = comp.pins(tree)
            assert pins, f"{name} returned no pins"


def test_published_sha256_accepts_bare_and_named() -> None:
    mod = _load()
    digest = "a" * 64
    assert mod.published_sha256(f"{digest}\n", "foo.tar.gz", "https://example/sums") == digest
    assert mod.published_sha256(f"{digest}  foo.tar.gz\n{'b' * 64}  bar.tar.gz\n", "foo.tar.gz", "https://example/sums") == digest
    with pytest.raises(mod.SyncError):
        mod.published_sha256(f"{'b' * 64}  bar.tar.gz\n", "foo.tar.gz", "https://example/sums")


def test_k0s_component_splits_k0s_release() -> None:
    mod = _load()
    comp = mod.COMPONENTS["k0s"]
    tree = mod.Tree(ROOT)
    assert comp.current(tree) == "1.36.8+k0s.0"
    assert comp.parse("1.36.9+k0s.1") == ("1.36.9", "1")
    comp.set_version(tree, "1.36.9+k0s.1")
    assert 'k0s-k8s-version: "1.36.9"' in tree["include/k0s.yml"]
    assert 'k0s-patch: "1"' in tree["include/k0s.yml"]


@pytest.mark.parametrize(
    ("name", "filename"),
    [
        ("buildstream-plugins", "buildstream-plugins-2.6.0.tar.gz"),
        ("buildstream-plugins-community", "buildstream_plugins_community-2.4.0.tar.gz"),
    ],
)
def test_pypi_junction_verify_handles_hyphen_and_underscore(monkeypatch: pytest.MonkeyPatch, name: str, filename: str) -> None:
    mod = _load()
    comp = mod.COMPONENTS[name]
    tree = mod.Tree(ROOT)
    new_ver = "2.6.0" if name == "buildstream-plugins" else "2.4.0"
    expected_sha = "c" * 64
    comp.set_version(tree, new_ver)
    payload = {"urls": [{"filename": filename, "packagetype": "sdist", "digests": {"sha256": expected_sha}}]}
    monkeypatch.setattr(mod, "_get", lambda _url: json.dumps(payload).encode())
    comp.verify(tree)
    assert expected_sha in tree[comp.element]


def test_git_tag_verify_rejects_api_vs_remote_mismatch(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load()
    comp = mod.COMPONENTS["nvidia-container-toolkit"]
    tree = mod.Tree(ROOT)
    monkeypatch.setattr(mod, "_get", lambda _url: json.dumps({"sha": "a" * 40}).encode())
    monkeypatch.setattr(mod, "_git_tag_commit", lambda _url, _tag: "b" * 40)
    with pytest.raises(mod.SyncError, match="says"):
        comp.verify(tree)


def test_verify_download_rejects_hash_mismatch(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load()
    comp = mod.COMPONENTS["tailscale"]
    tree = mod.Tree(ROOT)
    monkeypatch.setattr(mod, "_get", lambda _url: ("a" * 64 + "\n").encode())
    monkeypatch.setattr(mod, "_download_sha256", lambda _url: "b" * 64)
    with pytest.raises(mod.SyncError, match="hashes to"):
        comp.verify(tree, verify_download=True)


def test_homebrew_verify_updates_commit_and_portable_ruby(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load()
    comp = mod.COMPONENTS["homebrew"]
    tree = mod.Tree(ROOT)
    commit = "1" * 40
    x86_sha = "2" * 64
    arm_sha = "3" * 64

    def fake_get(url: str) -> bytes:
        if "api.github.com" in url:
            return json.dumps({"sha": commit}).encode()
        if url.endswith("portable-ruby-version"):
            return b"3.4.6\n"
        if url.endswith("portable-ruby-x86_64-linux"):
            return f"{x86_sha}  portable-ruby-3.4.6.x86_64_linux.bottle.tar.gz\n".encode()
        if url.endswith("portable-ruby-arm64-linux"):
            return f"{arm_sha}  portable-ruby-3.4.6.arm64_linux.bottle.tar.gz\n".encode()
        raise AssertionError(url)

    monkeypatch.setattr(mod, "_get", fake_get)
    monkeypatch.setattr(mod, "_git_tag_commit", lambda _url, _tag: commit)
    comp.verify(tree)
    text = tree["include/homebrew.yml"]
    assert f'homebrew-commit: "{commit}"' in text
    assert 'homebrew-portable-ruby-version: "3.4.6"' in text
    assert f'homebrew-portable-ruby-x86-64-sha256: "{x86_sha}"' in text
    assert f'homebrew-portable-ruby-arm64-sha256: "{arm_sha}"' in text


def test_oras_verify_updates_justfile_and_workflows(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load()
    comp = mod.COMPONENTS["oras"]
    tree = mod.Tree(ROOT)
    comp.set_version(tree, "1.9.9")
    asset_sha = "4" * 64
    manifest = json.dumps({"mediaType": "application/vnd.oci.image.index.v1+json"}).encode()
    expected_digest = "sha256:" + hashlib.sha256(manifest).hexdigest()

    def fake_get(url: str) -> bytes:
        if url.endswith("_checksums.txt"):
            return f"{asset_sha}  oras_1.9.9_linux_amd64.tar.gz\n".encode()
        if "/token?" in url:
            return json.dumps({"token": "tok"}).encode()
        raise AssertionError(url)

    monkeypatch.setattr(mod, "_get", fake_get)
    monkeypatch.setattr(mod, "_request", lambda _url, _read, **_kw: (manifest, expected_digest))
    comp.verify(tree)
    assert f"ghcr.io/oras-project/oras:v1.9.9@{expected_digest}" in tree["Justfile"]
    for wf in tree.glob(*comp.WORKFLOWS):
        if "oras_1.9.9_linux_amd64.tar.gz" in tree[wf]:
            assert f"checksum: {asset_sha}" in tree[wf]


def test_sync_changed_in_temp_git_repo(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    mod = _load()
    (tmp_path / "include").mkdir(parents=True)
    (tmp_path / "elements" / "runtimes").mkdir(parents=True)
    (tmp_path / "include" / "aliases.yml").write_text((ROOT / "include" / "aliases.yml").read_text())
    (tmp_path / "include" / "tailscale.yml").write_text((ROOT / "include" / "tailscale.yml").read_text())
    (tmp_path / "elements" / "runtimes" / "tailscale-bin.bst").write_text((ROOT / "elements" / "runtimes" / "tailscale-bin.bst").read_text())
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "-c", "commit.gpgsign=false", "commit", "--no-verify", "-q", "-m", "chore: init"], cwd=tmp_path, check=True)

    ts = tmp_path / "include" / "tailscale.yml"
    ts.write_text(ts.read_text().replace("1.104.7", "1.104.8"))
    new_sha = "5" * 64
    monkeypatch.setattr(mod, "_get", lambda _url: f"{new_sha}\n".encode())
    changed = mod.sync_changed(tmp_path)
    assert changed == ["include/tailscale.yml"]
    updated = ts.read_text()
    assert f'tailscale-x86-64-sha256: "{new_sha}"' in updated
    assert f'tailscale-arm64-sha256: "{new_sha}"' in updated
