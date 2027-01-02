"""Unit tests for .github/scripts/sync-pins.py."""
from __future__ import annotations

import hashlib
import http.client
import importlib.util
import io
import json
import re
import subprocess
import sys
import urllib.error
from pathlib import Path
from typing import Any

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


class _FakeResponse:
    def __init__(self, body: bytes, headers: dict[str, str] | None = None, remaining: int = 0) -> None:
        self._buf = io.BytesIO(body)
        self.headers = headers or {}
        self.length = remaining

    def read(self, amt: int = -1) -> bytes:
        return self._buf.read(amt)

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *_exc: object) -> bool:
        return False


def test_request_auth_retries_and_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load()
    monkeypatch.setenv("GITHUB_TOKEN", "secret-tok")
    monkeypatch.setattr(mod.time, "sleep", lambda _s: None)

    seen_headers: list[dict[str, str]] = []

    def fake_urlopen_ok(req: Any, timeout: int = 0) -> _FakeResponse:
        seen_headers.append(dict(req.header_items()))
        return _FakeResponse(b"ok")

    monkeypatch.setattr(mod.urllib.request, "urlopen", fake_urlopen_ok)
    assert mod._get("https://api.github.com/repos/foo/bar") == b"ok"
    assert seen_headers[-1]["Authorization"] == "Bearer secret-tok"
    assert mod._get("https://example.com/asset") == b"ok"
    assert "Authorization" not in seen_headers[-1]

    # 404 fails immediately without retrying.
    calls = 0

    def fake_404(req: Any, timeout: int = 0) -> _FakeResponse:
        nonlocal calls
        calls += 1
        raise urllib.error.HTTPError(req.full_url, 404, "not found", None, None)

    monkeypatch.setattr(mod.urllib.request, "urlopen", fake_404)
    with pytest.raises(mod.SyncError, match="HTTP 404"):
        mod._get("https://example.com/missing")
    assert calls == 1

    # 500 retries then succeeds.
    calls = 0

    def fake_500_then_ok(req: Any, timeout: int = 0) -> _FakeResponse:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise urllib.error.HTTPError(req.full_url, 503, "unavailable", None, None)
        return _FakeResponse(b"recovered")

    monkeypatch.setattr(mod.urllib.request, "urlopen", fake_500_then_ok)
    assert mod._get("https://example.com/flaky") == b"recovered"
    assert calls == 2

    # URLError retries and fails after RETRIES.
    calls = 0

    def fake_urlerror(req: Any, timeout: int = 0) -> _FakeResponse:
        nonlocal calls
        calls += 1
        raise urllib.error.URLError("down")

    monkeypatch.setattr(mod.urllib.request, "urlopen", fake_urlerror)
    with pytest.raises(mod.SyncError, match="down"):
        mod._get("https://example.com/down")
    assert calls == mod.RETRIES + 1

    # OSError / HTTPException retries and raises.
    def fake_oserror(req: Any, timeout: int = 0) -> _FakeResponse:
        raise http.client.HTTPException("reset")

    monkeypatch.setattr(mod.urllib.request, "urlopen", fake_oserror)
    with pytest.raises(mod.SyncError, match="reset"):
        mod._get("https://example.com/reset")


def test_download_sha256_complete_and_truncated(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load()
    data = b"hello world"
    monkeypatch.setattr(mod.urllib.request, "urlopen", lambda _req, timeout=0: _FakeResponse(data))
    assert mod._download_sha256("https://example.com/a") == hashlib.sha256(data).hexdigest()

    monkeypatch.setattr(mod.urllib.request, "urlopen", lambda _req, timeout=0: _FakeResponse(data, remaining=5))
    monkeypatch.setattr(mod.time, "sleep", lambda _s: None)
    with pytest.raises(mod.SyncError, match="incomplete read"):
        mod._download_sha256("https://example.com/b")


def test_tree_pin_and_expand_error_branches(tmp_path: Path) -> None:
    mod = _load()
    tree = mod.Tree(tmp_path)
    with pytest.raises(mod.SyncError, match="file not found"):
        _ = tree["nope.yml"]

    bst = tmp_path / "a.bst"
    bst.write_text(
        "sources:\n"
        "- kind: remote\n"
        "  url: https://example.com/x\n"
        "  # comment\n"
        "  ref: " + "a" * 64 + "\n"
        "- kind: remote\n"
        "  url: https://example.com/no-ref\n"
        "- kind: remote\n"
        "  url: https://example.com/dup\n"
        "  ref: " + "1" * 64 + "\n"
        "- kind: remote\n"
        "  url: https://example.com/dup\n"
        "  ref: " + "2" * 64 + "\n",
        encoding="utf-8",
    )
    assert mod.read_pin(tree, mod.Pin("a.bst", "https://example.com/x", "ref", "", "")) == "a" * 64
    with pytest.raises(mod.SyncError, match="expected exactly one"):
        mod.read_pin(tree, mod.Pin("a.bst", "", "missing-key", "", "", standalone_key=True))
    with pytest.raises(mod.SyncError, match="no `ref:`"):
        mod.read_pin(tree, mod.Pin("a.bst", "https://example.com/no-ref", "ref", "", ""))
    with pytest.raises(mod.SyncError, match="no `url:"):
        mod.read_pin(tree, mod.Pin("a.bst", "https://example.com/absent", "ref", "", ""))
    with pytest.raises(mod.SyncError, match="different checksums"):
        mod.read_pin(tree, mod.Pin("a.bst", "https://example.com/dup", "ref", "", ""))

    with pytest.raises(mod.SyncError, match="expected exactly one"):
        mod._variable(tree, "a.bst", "missing-var")

    with pytest.raises(mod.SyncError, match="undefined variable"):
        mod._expand("https://example.com/%{undef}", {}, {}, "a.bst")
    with pytest.raises(mod.SyncError, match="circular variable"):
        mod._expand("%{a}", {"a": "%{b}", "b": "%{a}"}, {}, "a.bst")
    with pytest.raises(mod.SyncError, match="https://"):
        mod._expand("http://insecure.example/x", {}, {}, "a.bst")


def test_remote_refs_and_git_tag_commit(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load()
    sha_tag = "a" * 40
    sha_peeled = "b" * 40

    def fake_run_ok(*_args: Any, **_kw: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            [], 0, stdout=f"{sha_tag}\trefs/tags/v1.0.0\n{sha_peeled}\trefs/tags/v1.0.0^{{}}\n"
        )

    monkeypatch.setattr(mod.subprocess, "run", fake_run_ok)
    assert mod._git_tag_commit("https://example.com/r.git", "v1.0.0") == sha_peeled

    monkeypatch.setattr(mod.subprocess, "run", lambda *_a, **_kw: subprocess.CompletedProcess([], 0, stdout=""))
    with pytest.raises(mod.SyncError, match="has no refs/tags/v1.0.0"):
        mod._git_tag_commit("https://example.com/r.git", "v1.0.0")

    monkeypatch.setattr(
        mod.subprocess,
        "run",
        lambda *_a, **_kw: subprocess.CompletedProcess([], 0, stdout="not-a-sha\trefs/tags/v1.0.0\n"),
    )
    with pytest.raises(mod.SyncError, match="not a commit id"):
        mod._git_tag_commit("https://example.com/r.git", "v1.0.0")

    def fake_fail(*_a: Any, **_kw: Any) -> subprocess.CompletedProcess[str]:
        raise subprocess.CalledProcessError(128, ["git"], stderr="fatal: boom")

    monkeypatch.setattr(mod.subprocess, "run", fake_fail)
    with pytest.raises(mod.SyncError, match="fatal: boom"):
        mod._remote_refs("https://example.com/r.git", "refs/tags/v1.0.0")


def test_all_registered_components_parse_set_and_resolve_pins() -> None:
    mod = _load()
    tree = mod.Tree(ROOT)
    for name, comp in mod.COMPONENTS.items():
        current = comp.current(tree)
        assert current, f"{name} returned empty current version"
        assert comp.parse(current), f"{name} version_re has no capture group"
        comp.set_version(tree, current)
        assert comp.current(tree) == current
        if hasattr(comp, "pins"):
            assert comp.pins(tree), f"{name} returned no pins"


def test_published_sha256_accepts_bare_and_named() -> None:
    mod = _load()
    digest = "a" * 64
    assert mod.published_sha256(f"{digest}\n", "foo.tar.gz", "https://example/sums") == digest
    assert mod.published_sha256(f"{digest}  foo.tar.gz\n{'b' * 64}  bar.tar.gz\n", "foo.tar.gz", "https://example/sums") == digest
    with pytest.raises(mod.SyncError):
        mod.published_sha256(f"{'b' * 64}  bar.tar.gz\n", "foo.tar.gz", "https://example/sums")
    with pytest.raises(mod.SyncError):
        mod.published_sha256("not a checksum file\n", "foo.tar.gz", "https://example/sums")


def test_base_component_and_parse_errors() -> None:
    mod = _load()
    base = mod.Component()
    tree = mod.Tree(ROOT)
    assert base.version_changed(tree, lambda _p: None) is False
    with pytest.raises(NotImplementedError):
        base.current(tree)
    with pytest.raises(NotImplementedError):
        base.set_version(tree, "1.0.0")
    with pytest.raises(NotImplementedError):
        base.verify(tree)
    with pytest.raises(mod.SyncError, match="does not match"):
        mod.COMPONENTS["tailscale"].parse("bad")


def test_bst_component_errors_and_download_only_verify(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load()
    comp = mod.COMPONENTS["docker"]
    tree = mod.Tree(ROOT)
    digest = "d" * 64
    monkeypatch.setattr(mod, "_download_sha256", lambda _url: digest)
    comp.verify(tree)
    assert digest in tree["elements/runtimes/docker-bin.bst"]

    assert comp.version_changed(tree, lambda _p: None) is False
    assert comp.version_changed(tree, lambda _p: "variables:\n") is True

    bad = mod.BstComponent("bad", "{url}.sha256", "include/tailscale.yml", ("tailscale-version",), "elements/runtimes/tailscale-bin.bst", "%{no-such-marker}")
    with pytest.raises(mod.SyncError, match="no source url contains"):
        bad.pins(tree)

    # StandaloneShaComponent mismatch errors.
    bad_ts = mod.StandaloneShaComponent(
        "tailscale", "{url}.sha256", "include/tailscale.yml", "tailscale-version",
        "elements/runtimes/tailscale-bin.bst", "%{tailscale-version}",
        {"_amd64.tgz": "a", "_arm64.tgz": "b", "_extra.tgz": "c"},
    )
    with pytest.raises(mod.SyncError, match="expected 3 pins"):
        bad_ts.pins(tree)

    bad_ts2 = mod.StandaloneShaComponent(
        "tailscale", "{url}.sha256", "include/tailscale.yml", "tailscale-version",
        "elements/runtimes/tailscale-bin.bst", "%{tailscale-version}",
        {"_nonexistent.tgz": "a", "_other.tgz": "b"},
    )
    with pytest.raises(mod.SyncError, match="cannot tell the architecture"):
        bad_ts2.pins(tree)


def test_k0s_component_splits_k0s_release(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load()
    comp = mod.COMPONENTS["k0s"]
    tree = mod.Tree(ROOT)
    assert re.fullmatch(r"\d+\.\d+\.\d+\+k0s\.\d+", comp.current(tree))
    assert comp.parse("1.36.9+k0s.1") == ("1.36.9", "1")
    assert comp.version_changed(tree, lambda _p: None) is False
    assert comp.version_changed(tree, lambda _p: tree["include/k0s.yml"]) is False
    comp.set_version(tree, "1.36.9+k0s.1")
    assert 'k0s-k8s-version: "1.36.9"' in tree["include/k0s.yml"]
    assert 'k0s-patch: "1"' in tree["include/k0s.yml"]

    sha = "e" * 64
    sums = f"{sha}  k0s-v1.36.9+k0s.1-amd64\n{sha}  k0s-v1.36.9+k0s.1-arm64\n".encode()
    monkeypatch.setattr(mod, "_get", lambda _url: sums)
    comp.verify(tree)
    assert sha in tree["elements/k0s/k0s-bin.bst"]


def test_archive_tag_verify(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load()
    comp = mod.COMPONENTS["intel-ucode"]
    tree = mod.Tree(ROOT)
    sha = "f" * 64
    monkeypatch.setattr(mod, "_git_tag_commit", lambda _u, _t: "a" * 40)
    monkeypatch.setattr(mod, "_download_sha256", lambda _u: sha)
    comp.verify(tree)
    assert sha in tree["include/microcode.yml"]


def test_kernel_lts_pin_error() -> None:
    mod = _load()
    comp = mod.COMPONENTS["linux-lts"]
    tree = mod.Tree(ROOT)
    tree["elements/kernel/linux-lts.bst"] = (
        "sources:\n"
        "- kind: tar\n  url: kernel_pub:linux/kernel/v7.x/linux-%{linux-lts-version}.tar.xz\n"
        "- kind: tar\n  url: kernel_pub:linux/kernel/v7.x/linux-%{linux-lts-version}.tar.gz\n"
    )
    with pytest.raises(mod.SyncError, match="expected one source url"):
        comp.pins(tree)


@pytest.mark.parametrize(
    ("name", "new_ver", "filename", "alt_filename"),
    [
        ("buildstream-plugins", "2.6.0", "buildstream_plugins-2.6.0.tar.gz", "buildstream-plugins-2.6.0.tar.gz"),
        (
            "buildstream-plugins-community",
            "2.4.0",
            "buildstream_plugins_community-2.4.0.tar.gz",
            "buildstream-plugins-community-2.4.0.tar.gz",
        ),
    ],
)
def test_pypi_junction_verify_and_errors(
    monkeypatch: pytest.MonkeyPatch, name: str, new_ver: str, filename: str, alt_filename: str
) -> None:
    mod = _load()
    comp = mod.COMPONENTS[name]
    tree = mod.Tree(ROOT)
    assert comp.version_changed(tree, lambda _p: None) is False
    assert comp.version_changed(tree, lambda _p: tree[comp.element]) is False
    expected_sha = "c" * 64
    comp.set_version(tree, new_ver)
    payload = {
        "urls": [
            {"filename": f"{name}-{new_ver}-py3-none-any.whl", "packagetype": "bdist_wheel", "digests": {"sha256": "0" * 64}},
            {"filename": filename, "packagetype": "sdist", "digests": {"sha256": expected_sha}},
        ]
    }
    monkeypatch.setattr(mod, "_get", lambda _url: json.dumps(payload).encode())
    comp.verify(tree)
    assert filename in tree[comp.element]
    assert expected_sha in tree[comp.element]

    # When PyPI changes sdist filename normalization (e.g. hyphen <-> underscore),
    # verify updates both the URL filename and the ref sha256.
    alt_sha = "d" * 64
    alt_payload = {
        "urls": [
            {"filename": f"{name}-{new_ver}.zip", "packagetype": "sdist", "digests": {"sha256": "1" * 64}},
            {"filename": filename.replace(new_ver, "9.9.9"), "packagetype": "sdist", "digests": {"sha256": "2" * 64}},
            {"filename": alt_filename, "packagetype": "sdist", "digests": {"sha256": alt_sha}},
        ]
    }
    monkeypatch.setattr(mod, "_get", lambda _url: json.dumps(alt_payload).encode())
    comp.verify(tree)
    assert alt_filename in tree[comp.element]
    assert filename not in tree[comp.element]
    assert alt_sha in tree[comp.element]

    # Re-normalizing back with verify_download=True hashes the updated URL.
    downloaded: list[str] = []

    def fake_download(url: str) -> str:
        downloaded.append(url)
        return expected_sha

    monkeypatch.setattr(mod, "_get", lambda _url: json.dumps(payload).encode())
    monkeypatch.setattr(mod, "_download_sha256", fake_download)
    comp.verify(tree, verify_download=True)
    assert filename in tree[comp.element]
    assert downloaded == [f"https://files.pythonhosted.org/packages/source/{name[0]}/{name}/{filename}"]

    # Download hash mismatch fails closed.
    monkeypatch.setattr(mod, "_download_sha256", lambda _url: "0" * 64)
    with pytest.raises(mod.SyncError, match="hashes to"):
        comp.verify(tree, verify_download=True)

    # Unrelated sdist filename fails closed instead of hiding a broken URL.
    bogus_payload = {"urls": [{"filename": "alt-sdist.tar.gz", "packagetype": "sdist", "digests": {"sha256": "e" * 64}}]}
    monkeypatch.setattr(mod, "_get", lambda _url: json.dumps(bogus_payload).encode())
    with pytest.raises(mod.SyncError, match="no sha256 digest"):
        comp.verify(tree)

    # Missing sha256 fails closed.
    monkeypatch.setattr(mod, "_get", lambda _url: json.dumps({"urls": []}).encode())
    with pytest.raises(mod.SyncError, match="no sha256 digest"):
        comp.verify(tree)

    tree[comp.element] = "sources:\n"
    with pytest.raises(mod.SyncError, match="no PyPI URL"):
        comp.current(tree)


def test_git_tag_verify_errors_and_version_changed(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load()
    comp = mod.COMPONENTS["nvidia-container-toolkit"]
    tree = mod.Tree(ROOT)
    assert comp.version_changed(tree, lambda _p: None) is False
    assert comp.version_changed(tree, lambda _p: tree[comp.include]) is False

    monkeypatch.setattr(mod, "_get", lambda _url: json.dumps({"sha": "bad"}).encode())
    with pytest.raises(mod.SyncError, match="no commit id"):
        comp.verify(tree)

    monkeypatch.setattr(mod, "_get", lambda _url: json.dumps({"sha": "a" * 40}).encode())
    monkeypatch.setattr(mod, "_git_tag_commit", lambda _url, _tag: "b" * 40)
    with pytest.raises(mod.SyncError, match="says"):
        comp.verify(tree)


def test_verify_download_pass_and_mismatch(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load()
    comp = mod.COMPONENTS["tailscale"]
    tree = mod.Tree(ROOT)
    monkeypatch.setattr(mod, "_get", lambda _url: ("a" * 64 + "\n").encode())
    monkeypatch.setattr(mod, "_download_sha256", lambda _url: "a" * 64)
    comp.verify(tree, verify_download=True)
    monkeypatch.setattr(mod, "_download_sha256", lambda _url: "b" * 64)
    with pytest.raises(mod.SyncError, match="hashes to"):
        comp.verify(tree, verify_download=True)


def test_homebrew_verify_and_errors(monkeypatch: pytest.MonkeyPatch) -> None:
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
            return f"ruby_TAG=x86_64_linux\nruby_SHA={x86_sha}\n".encode()
        if url.endswith("portable-ruby-arm64-linux"):
            return f"ruby_TAG=arm64_linux\nruby_SHA={arm_sha}\n".encode()
        raise AssertionError(url)

    monkeypatch.setattr(mod, "_get", fake_get)
    monkeypatch.setattr(mod, "_git_tag_commit", lambda _url, _tag: commit)
    comp.verify(tree)
    text = tree["include/homebrew.yml"]
    assert f'homebrew-commit: "{commit}"' in text
    assert 'homebrew-portable-ruby-version: "3.4.6"' in text
    assert f'homebrew-portable-ruby-x86-64-sha256: "{x86_sha}"' in text
    assert f'homebrew-portable-ruby-arm64-sha256: "{arm_sha}"' in text

    monkeypatch.setattr(
        mod,
        "_get",
        lambda u: json.dumps({"sha": commit}).encode() if "api.github.com" in u else b"not-a-ver\n",
    )
    with pytest.raises(mod.SyncError, match="unexpected portable-ruby-version"):
        comp.verify(tree)

    def bad_sha(u: str) -> bytes:
        if "api.github.com" in u:
            return json.dumps({"sha": commit}).encode()
        if u.endswith("portable-ruby-version"):
            return b"3.4.6\n"
        return b"bad\n"

    monkeypatch.setattr(mod, "_get", bad_sha)
    with pytest.raises(mod.SyncError, match="unexpected portable-ruby"):
        comp.verify(tree)


def test_oras_verify_and_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load()
    comp = mod.COMPONENTS["oras"]
    tree = mod.Tree(ROOT)
    assert comp.version_changed(tree, lambda _p: None) is False
    assert comp.version_changed(tree, lambda _p: tree["Justfile"]) is False
    assert comp.version_changed(tree, lambda _p: "no oras image") is True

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
    monkeypatch.setattr(mod, "_download_sha256", lambda _url: asset_sha)
    comp.verify(tree, verify_download=True)
    assert f"ghcr.io/oras-project/oras:v1.9.9@{expected_digest}" in tree["Justfile"]
    for wf in tree.glob(*comp.WORKFLOWS):
        if "oras_1.9.9_linux_amd64.tar.gz" in tree[wf]:
            assert f"checksum: {asset_sha}" in tree[wf]

    # Download hash mismatch.
    monkeypatch.setattr(mod, "_download_sha256", lambda _url: "0" * 64)
    with pytest.raises(mod.SyncError, match="hashes to"):
        comp.verify(tree, verify_download=True)

    # Missing pull token.
    monkeypatch.setattr(mod, "_download_sha256", lambda _url: asset_sha)
    monkeypatch.setattr(
        mod,
        "_get",
        lambda u: f"{asset_sha}  oras_1.9.9_linux_amd64.tar.gz\n".encode() if u.endswith("_checksums.txt") else b"{}",
    )
    with pytest.raises(mod.SyncError, match="no anonymous pull token"):
        comp.verify(tree)

    # Served digest mismatch.
    monkeypatch.setattr(mod, "_get", fake_get)
    monkeypatch.setattr(mod, "_request", lambda _url, _read, **_kw: (manifest, "sha256:" + "0" * 64))
    with pytest.raises(mod.SyncError, match="Docker-Content-Digest"):
        comp.verify(tree)

    # Non-index mediaType.
    bad_manifest = json.dumps({"mediaType": "application/vnd.oci.image.manifest.v1+json"}).encode()
    bad_digest = "sha256:" + hashlib.sha256(bad_manifest).hexdigest()
    monkeypatch.setattr(mod, "_request", lambda _url, _read, **_kw: (bad_manifest, bad_digest))
    with pytest.raises(mod.SyncError, match="not a multi-arch index"):
        comp.verify(tree)

    tree["Justfile"] = "no image here"
    with pytest.raises(mod.SyncError, match="expected exactly one"):
        comp.current(tree)


def test_sync_changed_apply_one_and_main(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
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

    # No changed files.
    assert mod.sync_changed(tmp_path) == []

    # Changed unrelated line in watched file -> no targets.
    ts = tmp_path / "include" / "tailscale.yml"
    ts.write_text(ts.read_text() + "# comment\n")
    assert mod.sync_changed(tmp_path) == []

    # Changed version -> syncs both sha256 atoms.
    ts.write_text(re.sub(r'tailscale-version:\s*"[^"]+"', 'tailscale-version: "9.9.9"', ts.read_text(), count=1))
    new_sha = "5" * 64
    monkeypatch.setattr(mod, "_get", lambda _url: f"{new_sha}\n".encode())
    assert mod.sync_changed(tmp_path) == ["include/tailscale.yml"]
    assert f'tailscale-x86-64-sha256: "{new_sha}"' in ts.read_text()
    assert f'tailscale-arm64-sha256: "{new_sha}"' in ts.read_text()

    # apply_one unknown and valid.
    with pytest.raises(mod.SyncError, match="unknown component"):
        mod.apply_one(tmp_path, "does-not-exist")
    other_sha = "6" * 64
    monkeypatch.setattr(mod, "_get", lambda _url: f"{other_sha}\n".encode())
    assert mod.apply_one(tmp_path, "tailscale", "1.104.9") == ["include/tailscale.yml"]

    # main() branches.
    monkeypatch.setattr(mod, "ROOT", tmp_path)
    mod.main(["apply", "tailscale", "--version", "1.104.10"])
    assert "include/tailscale.yml" in capsys.readouterr().out
    mod.main(["--changed"])
    with pytest.raises(SystemExit):
        mod.main([])
    monkeypatch.setattr(mod, "sync_changed", lambda *_a, **_kw: (_ for _ in ()).throw(mod.SyncError("boom")))
    with pytest.raises(SystemExit, match="boom"):
        mod.main(["--changed"])
