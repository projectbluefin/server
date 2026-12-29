"""Behaviour of .github/scripts/track-binaries.py.

No external network: except for the dropped-connection tests, which use a
loopback server, urllib.request.urlopen is replaced by a fake upstream serving the
release listings, checksum files and assets each test registers. The fixture
repository mirrors the layout of the real include/, elements/, Justfile and
workflow files; the last tests read the real files, without network, so a
reformat that the tracker cannot follow fails here instead of in the scheduled
run.
"""

import hashlib
import http.client
import importlib.util
import io
import json
import re
import select
import socket
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from contextlib import contextmanager
from email.message import Message
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / ".github" / "scripts" / "track-binaries.py"

_spec = importlib.util.spec_from_file_location("track_binaries", SCRIPT)
assert _spec is not None and _spec.loader is not None
track = importlib.util.module_from_spec(_spec)
sys.modules["track_binaries"] = track
_spec.loader.exec_module(track)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


OLD = {name: sha(name.encode()) for name in ("kubelet", "kubeadm", "kubectl", "crictl", "containerd", "runc", "cni", "k0s", "oras", "oras-image")}

FILES = {
    "include/aliases.yml": "aliases:\n  github: https://github.com/\n  k8s_dl: https://dl.k8s.io/\n",
    "include/kubeadm.yml": """variables:
  # kubelet, kubeadm, kubectl
  kubernetes-version: "1.34.3"
  # crictl
  crictl-version: "1.34.0"
  # containerd
  containerd-version: "2.1.5"
  # runc
  runc-version: "1.3.3"
  # CNI plugins
  cni-plugins-version: "1.1.1"
  # sandbox
  pause-image: "registry.k8s.io/pause:3.10.1"
""",
    "elements/kubeadm/kubeadm-bin.bst": f"""kind: manual

(@):
- include/kubeadm.yml

sources:
- kind: remote
  url: k8s_dl:release/v%{{kubernetes-version}}/bin/linux/amd64/kubelet
  ref: {OLD['kubelet']}
  directory: k8s
- kind: remote
  url: k8s_dl:release/v%{{kubernetes-version}}/bin/linux/amd64/kubeadm
  ref: {OLD['kubeadm']}
  directory: k8s
- kind: remote
  url: k8s_dl:release/v%{{kubernetes-version}}/bin/linux/amd64/kubectl
  ref: {OLD['kubectl']}
  directory: k8s
- kind: tar
  url: github:kubernetes-sigs/cri-tools/releases/download/v%{{crictl-version}}/crictl-v%{{crictl-version}}-linux-amd64.tar.gz
  ref: {OLD['crictl']}
  base-dir: ''
- kind: tar
  url: github:containerd/containerd/releases/download/v%{{containerd-version}}/containerd-static-%{{containerd-version}}-linux-amd64.tar.gz
  ref: {OLD['containerd']}
  base-dir: bin
- kind: remote
  url: github:opencontainers/runc/releases/download/v%{{runc-version}}/runc.amd64
  ref: {OLD['runc']}
  directory: runc
- kind: tar
  url: github:containernetworking/plugins/releases/download/v%{{cni-plugins-version}}/cni-plugins-linux-amd64-v%{{cni-plugins-version}}.tgz
  ref: {OLD['cni']}
  base-dir: ''

config:
  install-commands:
  - install -m 0755 runc/runc.amd64 "%{{install-root}}%{{bindir}}/runc"
""",
    "include/k0s.yml": """variables:
  k0s-k8s-version: "1.36.4"
  k0s-patch: "0"

  k0s-upstream-tag: "v%{k0s-k8s-version}%2Bk0s.%{k0s-patch}"
  k0s-version: "%{k0s-k8s-version}-k0s.%{k0s-patch}"
""",
    "elements/k0s/k0s-bin.bst": f"""kind: manual
(@): include/k0s.yml

sources:
  - kind: remote
    url: github:k0sproject/k0s/releases/download/%{{k0s-upstream-tag}}/k0s-%{{k0s-upstream-tag}}-amd64
    ref: {OLD['k0s']}

config:
  install-commands:
    - install -D -m 0755 k0s-%{{k0s-upstream-tag}}-amd64 "%{{install-root}}/usr/bin/k0s"
""",
    "Justfile": f'export oras_image := env("ORAS_IMAGE", "ghcr.io/oras-project/oras:v1.3.4@sha256:{OLD["oras-image"]}")\n',
    ".github/workflows/build.yml": f"""jobs:
  release:
    steps:
      # pin 1.3.4 (matching the Justfile's oras_image) by URL and checksum.
      - name: Set up oras
        uses: oras-project/setup-oras@1d808f7d7f6995cc68b7bf507bfe5c5446e1dc9d # v2.0.1
        with:
          url: https://github.com/oras-project/oras/releases/download/v1.3.4/oras_1.3.4_linux_amd64.tar.gz
          checksum: {OLD['oras']}

      - name: Push
        run: oras push
  release-dry-run:
    steps:
      - name: Set up oras
        uses: oras-project/setup-oras@1d808f7d7f6995cc68b7bf507bfe5c5446e1dc9d # v2.0.1
        with:
          url: https://github.com/oras-project/oras/releases/download/v1.3.4/oras_1.3.4_linux_amd64.tar.gz
          checksum: {OLD['oras']}
""",
}


class Upstream:
    """Serves registered URLs; `status` forces an HTTP error, anything else is a 404.

    `flaky` fails a URL with each listed status (0: a dropped connection) once,
    in order, before serving it.
    """

    def __init__(self):
        self.files: dict[str, bytes] = {}
        self.status: dict[str, int] = {}
        self.flaky: dict[str, list[int]] = {}
        self.headers: dict[str, dict[str, str]] = {}
        self.requests: list[urllib.request.Request] = []

    def urlopen(self, request, timeout=None):
        self.requests.append(request)
        if self.flaky.get(request.full_url):
            code = self.flaky[request.full_url].pop(0)
            if not code:
                raise urllib.error.URLError("Connection reset by peer")
            raise urllib.error.HTTPError(request.full_url, code, "Error", Message(), None)
        if request.full_url in self.status:
            raise urllib.error.HTTPError(request.full_url, self.status[request.full_url], "Error", Message(), None)
        if request.full_url not in self.files:
            raise urllib.error.HTTPError(request.full_url, 404, "Not Found", Message(), None)
        response = io.BytesIO(self.files[request.full_url])
        response.headers = self.headers.get(request.full_url, {})  # type: ignore[attr-defined]
        return response

    def asset(self, url: str, sums_url: str | None = None, name: str | None = None) -> str:
        data = f"payload of {url}".encode()
        self.files[url] = data
        if sums_url:
            self.files[sums_url] = f"{sha(data)}  {name or url.rsplit('/', 1)[1]}\n".encode()
        return sha(data)

    def releases(self, repo: str, *pages: list[dict]) -> None:
        for number, page in enumerate(pages, 1):
            url = f"https://api.github.com/repos/{repo}/releases?per_page=100&page={number}"
            self.files[url] = json.dumps(page).encode()


def release(tag: str, *assets: str, prerelease: bool = False, draft: bool = False) -> dict:
    return {"tag_name": tag, "prerelease": prerelease, "draft": draft, "assets": [{"name": a} for a in assets]}


def containerd(version: str) -> dict:
    name = f"containerd-static-{version}-linux-amd64.tar.gz"
    return release(f"v{version}", name, f"{name}.sha256sum")


CONTAINERD = "https://github.com/containerd/containerd/releases/download/v2.1.9/containerd-static-2.1.9-linux-amd64.tar.gz"


@pytest.fixture
def upstream(monkeypatch):
    fake = Upstream()
    monkeypatch.setattr(urllib.request, "urlopen", fake.urlopen)
    monkeypatch.setattr(track, "RETRY_DELAY", 0)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    return fake


@pytest.fixture
def repo(tmp_path):
    for path, text in FILES.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text, encoding="utf-8")
    return tmp_path


def snapshot(root: Path, extra=()) -> dict[str, str]:
    paths = list(FILES) + list(extra)
    return {path: (root / path).read_text(encoding="utf-8") for path in paths}


def changed_lines(before: dict[str, str], root: Path) -> dict[str, list[tuple[str, str]]]:
    diff = {}
    for path, text in before.items():
        pairs = [(a, b) for a, b in zip(text.splitlines(), (root / path).read_text(encoding="utf-8").splitlines(), strict=False) if a != b]
        if pairs:
            diff[path] = pairs
    return diff


def newest(name: str, repo: Path) -> str:
    return track.newest(track.COMPONENTS[name], track.Tree(repo))


def test_newest_stays_inside_the_pinned_minor_and_skips_unreleased(repo, upstream):
    upstream.releases("containerd/containerd", [
        containerd("2.2.0"),
        {**containerd("2.1.11"), "prerelease": True},
        containerd("2.1.10-rc.1"),
        {**containerd("2.1.9"), "draft": True},
        containerd("2.1.8"),
        containerd("2.1.5"),
        containerd("1.7.30"),
        release("api/v1.9.0"),
    ])
    assert newest("containerd", repo) == "2.1.8"


def test_release_still_missing_its_assets_is_not_a_candidate(repo, upstream):
    upstream.releases("containerd/containerd", [
        release("v2.1.9", "containerd-static-2.1.9-linux-amd64.tar.gz"),
        containerd("2.1.8"),
    ])
    assert newest("containerd", repo) == "2.1.8"


def test_release_listing_is_paginated(repo, upstream):
    upstream.releases("containerd/containerd", [containerd(f"1.7.{n}") for n in range(100)], [containerd("2.1.9")])
    assert newest("containerd", repo) == "2.1.9"


def test_kubernetes_follows_the_dl_k8s_io_stable_channel(repo, upstream):
    upstream.files["https://dl.k8s.io/release/stable-1.34.txt"] = b"v1.34.12\n"
    assert newest("kubernetes", repo) == "1.34.12"
    upstream.files["https://dl.k8s.io/release/stable-1.34.txt"] = b"v1.35.0\n"
    with pytest.raises(track.TrackError, match="not a 1.34.x release"):
        newest("kubernetes", repo)


def test_k0s_orders_by_kubernetes_patch_then_k0s_suffix(repo, upstream):
    def k0s(tag: str) -> dict:
        return release(tag, f"k0s-{tag}-amd64", "sha256sums.txt")

    upstream.releases("k0sproject/k0s", [k0s("v1.37.0+k0s.0"), k0s("v1.36.4+k0s.1"), k0s("v1.36.3+k0s.2"), k0s("v1.36.4+k0s.0")])
    assert newest("k0s", repo) == "1.36.4+k0s.1"
    upstream.releases("k0sproject/k0s", [k0s("v1.36.5+k0s.0"), k0s("v1.36.4+k0s.1")])
    assert newest("k0s", repo) == "1.36.5+k0s.0"


def test_check_json_lists_pending_updates_and_still_reports_errors(repo, upstream, monkeypatch, capsys):
    monkeypatch.setattr(track, "COMPONENTS", {n: track.COMPONENTS[n] for n in ("containerd", "runc", "cni-plugins")})
    upstream.releases("containerd/containerd", [containerd("2.1.9"), containerd("2.1.5")])
    upstream.releases("opencontainers/runc", [release("v1.3.3", "runc.amd64", "runc.sha256sum")])
    assert track.main(["check", "--json"], root=repo) == 1
    out, err = capsys.readouterr()
    assert json.loads(out) == [{"component": "containerd", "series": "2.1", "current": "2.1.5", "latest": "2.1.9"}]
    assert "runc         1.3    1.3.3          1.3.3          current" in err
    assert "ERROR: cni-plugins: GET https://api.github.com/repos/containernetworking/plugins/releases" in err


def test_apply_moves_the_version_and_only_its_own_ref(repo, upstream, tmp_path, capsys):
    upstream.releases("containerd/containerd", [containerd("2.1.9"), containerd("2.1.5")])
    new = upstream.asset(CONTAINERD, CONTAINERD + ".sha256sum")
    before = snapshot(repo)
    body = tmp_path / "body.md"

    assert track.main(["apply", "containerd", "--summary", str(body)], root=repo) == 0

    assert changed_lines(before, repo) == {
        "include/kubeadm.yml": [('  containerd-version: "2.1.5"', '  containerd-version: "2.1.9"')],
        "elements/kubeadm/kubeadm-bin.bst": [(f"  ref: {OLD['containerd']}", f"  ref: {new}")],
    }
    assert capsys.readouterr().out.split() == ["elements/kubeadm/kubeadm-bin.bst", "include/kubeadm.yml"]
    text = body.read_text()
    assert "Patch release of **containerd** in the pinned `2.1` series: `2.1.5` → `2.1.9`." in text
    assert f"`{new}` (was `{OLD['containerd']}`)" in text
    assert f"- {CONTAINERD}.sha256sum" in text
    assert "https://github.com/containerd/containerd/releases/tag/v2.1.9" in text


def test_apply_kubernetes_rewrites_all_three_binaries_from_bare_digests(repo, upstream):
    upstream.files["https://dl.k8s.io/release/stable-1.34.txt"] = b"v1.34.12"
    new = {}
    for binary in ("kubelet", "kubeadm", "kubectl"):
        url = f"https://dl.k8s.io/release/v1.34.12/bin/linux/amd64/{binary}"
        upstream.files[url] = binary.encode() * 3
        upstream.files[url + ".sha256"] = sha(binary.encode() * 3).encode()
        new[binary] = sha(binary.encode() * 3)
    before = snapshot(repo)

    assert track.main(["apply", "kubernetes"], root=repo) == 0

    assert changed_lines(before, repo) == {
        "include/kubeadm.yml": [('  kubernetes-version: "1.34.3"', '  kubernetes-version: "1.34.12"')],
        "elements/kubeadm/kubeadm-bin.bst": [(f"  ref: {OLD[b]}", f"  ref: {new[b]}") for b in ("kubelet", "kubeadm", "kubectl")],
    }


def test_apply_runc_reads_its_pgp_signed_sums_file(repo, upstream):
    url = "https://github.com/opencontainers/runc/releases/download/v1.3.6/runc.amd64"
    new = upstream.asset(url)
    upstream.files[url.rsplit("/", 1)[0] + "/runc.sha256sum"] = (
        "-----BEGIN PGP SIGNED MESSAGE-----\nHash: SHA512\n\n"
        f"{sha(b'arm64')}  runc.arm64\n{new}  runc.amd64\n{sha(b'tar')}  runc.tar.xz\n"
        "-----BEGIN PGP SIGNATURE-----\n\niQIzBAEBCgAdFiEE\n-----END PGP SIGNATURE-----\n"
    ).encode()

    assert track.main(["apply", "runc", "--version", "1.3.6"], root=repo) == 0

    assert f"ref: {new}" in (repo / "elements/kubeadm/kubeadm-bin.bst").read_text()


def test_apply_k0s_moves_both_atoms_and_downloads_the_escaped_tag(repo, upstream):
    url = "https://github.com/k0sproject/k0s/releases/download/v1.36.4%2Bk0s.1/k0s-v1.36.4%2Bk0s.1-amd64"
    new = upstream.asset(url)
    upstream.files[url.rsplit("/", 1)[0] + "/sha256sums.txt"] = (
        f"{sha(b'airgap')} *k0s-airgap-bundle-v1.36.4+k0s.1-linux-amd64.tar\n{new} *k0s-v1.36.4+k0s.1-amd64\n"
    ).encode()
    before = snapshot(repo)

    assert track.main(["apply", "k0s", "--version", "1.36.4+k0s.1"], root=repo) == 0

    assert changed_lines(before, repo) == {
        "include/k0s.yml": [('  k0s-patch: "0"', '  k0s-patch: "1"')],
        "elements/k0s/k0s-bin.bst": [(f"    ref: {OLD['k0s']}", f"    ref: {new}")],
    }
    assert url in [r.full_url for r in upstream.requests]


ORAS_TOKEN = "https://ghcr.io/token?scope=repository%3Aoras-project%2Foras%3Apull&service=ghcr.io"
ORAS_INDEX = "https://ghcr.io/v2/oras-project/oras/manifests/v1.3.5"


def oras_image(upstream, media_type="application/vnd.oci.image.index.v1+json") -> str:
    """Serve ghcr.io's anonymous token and the v1.3.5 index; return the index digest."""
    upstream.files[ORAS_TOKEN] = json.dumps({"token": "anonymous-pull"}).encode()
    upstream.files[ORAS_INDEX] = json.dumps({"schemaVersion": 2, "mediaType": media_type, "manifests": []}).encode()
    return sha(upstream.files[ORAS_INDEX])


def test_apply_oras_moves_the_justfile_tag_and_every_setup_oras_pin(repo, upstream, tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "secret-token")
    url = "https://github.com/oras-project/oras/releases/download/v1.3.5/oras_1.3.5_linux_amd64.tar.gz"
    new = upstream.asset(url, url.rsplit("/", 1)[0] + "/oras_1.3.5_checksums.txt")
    digest = oras_image(upstream)
    body = tmp_path / "body.md"

    assert track.main(["apply", "oras", "--version", "1.3.5", "--summary", str(body)], root=repo) == 0

    assert f"ghcr.io/oras-project/oras:v1.3.5@sha256:{digest}\"" in (repo / "Justfile").read_text()
    assert OLD["oras-image"] not in (repo / "Justfile").read_text()
    # The registry gets its own anonymous pull token, never the GitHub one.
    auth = {r.full_url: r.get_header("Authorization") for r in upstream.requests if "ghcr.io" in r.full_url}
    assert auth == {ORAS_TOKEN: None, ORAS_INDEX: "Bearer anonymous-pull"}
    assert f"`{digest}` (was `{OLD['oras-image']}`)" in body.read_text()
    workflow = (repo / ".github/workflows/build.yml").read_text()
    assert workflow.count(f"url: {url}") == 2
    assert workflow.count(f"checksum: {new}") == 2
    assert "1.3.4" in workflow.split("\n")[3]
    assert "`.github/workflows/build.yml:4: # pin 1.3.4 (matching the Justfile's oras_image) by URL and checksum.`" in body.read_text()


def test_oras_image_that_is_not_an_index_writes_nothing(repo, upstream):
    url = "https://github.com/oras-project/oras/releases/download/v1.3.5/oras_1.3.5_linux_amd64.tar.gz"
    upstream.asset(url, url.rsplit("/", 1)[0] + "/oras_1.3.5_checksums.txt")
    oras_image(upstream, media_type="application/vnd.oci.image.manifest.v1+json")
    before = snapshot(repo)

    with pytest.raises(track.TrackError, match="not a multi-arch index"):
        track.apply(repo, "oras", "1.3.5")

    assert snapshot(repo) == before


def test_oras_index_served_under_a_different_digest_writes_nothing(repo, upstream):
    url = "https://github.com/oras-project/oras/releases/download/v1.3.5/oras_1.3.5_linux_amd64.tar.gz"
    upstream.asset(url, url.rsplit("/", 1)[0] + "/oras_1.3.5_checksums.txt")
    digest = oras_image(upstream)
    upstream.headers[ORAS_INDEX] = {"Docker-Content-Digest": f"sha256:{sha(b'another index')}"}
    before = snapshot(repo)

    with pytest.raises(track.TrackError, match=f"Docker-Content-Digest sha256:{sha(b'another index')}, but the manifest hashes to sha256:{digest}"):
        track.apply(repo, "oras", "1.3.5")

    assert snapshot(repo) == before


def test_oras_index_served_under_its_own_digest_is_pinned(repo, upstream):
    url = "https://github.com/oras-project/oras/releases/download/v1.3.5/oras_1.3.5_linux_amd64.tar.gz"
    upstream.asset(url, url.rsplit("/", 1)[0] + "/oras_1.3.5_checksums.txt")
    digest = oras_image(upstream)
    upstream.headers[ORAS_INDEX] = {"Docker-Content-Digest": f"sha256:{digest}"}

    track.apply(repo, "oras", "1.3.5")

    assert f"ghcr.io/oras-project/oras:v1.3.5@sha256:{digest}\"" in (repo / "Justfile").read_text()


def test_oras_registry_without_an_anonymous_token_writes_nothing(repo, upstream):
    url = "https://github.com/oras-project/oras/releases/download/v1.3.5/oras_1.3.5_linux_amd64.tar.gz"
    upstream.asset(url, url.rsplit("/", 1)[0] + "/oras_1.3.5_checksums.txt")
    oras_image(upstream)
    upstream.files[ORAS_TOKEN] = json.dumps({"errors": [{"code": "DENIED"}]}).encode()
    before = snapshot(repo)

    with pytest.raises(track.TrackError, match="no anonymous pull token for oras-project/oras"):
        track.apply(repo, "oras", "1.3.5")

    assert snapshot(repo) == before
    assert ORAS_INDEX not in [r.full_url for r in upstream.requests]


def test_oras_pins_that_disagree_are_refused(repo, upstream):
    (repo / "Justfile").write_text(
        f'export oras_image := env("ORAS_IMAGE", "ghcr.io/oras-project/oras:v1.3.3@sha256:{OLD["oras-image"]}")\n'
    )
    with pytest.raises(track.TrackError, match=r"ORAS pins disagree \(\.github/workflows/build\.yml: 1\.3\.4, Justfile: 1\.3\.3\)"):
        track.apply(repo, "oras", "1.3.5")


def test_asset_that_does_not_match_its_published_checksum_writes_nothing(repo, upstream, capsys):
    upstream.releases("containerd/containerd", [containerd("2.1.9")])
    upstream.asset(CONTAINERD, CONTAINERD + ".sha256sum")
    upstream.files[CONTAINERD] = b"tampered"
    before = snapshot(repo)

    assert track.main(["apply", "containerd"], root=repo) == 1

    assert snapshot(repo) == before
    assert f"{CONTAINERD} hashes to {sha(b'tampered')}" in capsys.readouterr().err


def test_checksum_file_that_omits_the_asset_is_refused(repo, upstream):
    upstream.asset(CONTAINERD)
    upstream.files[CONTAINERD + ".sha256sum"] = f"{sha(b'x')}  containerd-2.1.9-linux-amd64.tar.gz\n".encode()
    with pytest.raises(track.TrackError, match="lists 0 sha256 for containerd-static-2.1.9-linux-amd64.tar.gz"):
        track.apply(repo, "containerd", "2.1.9")


@pytest.mark.parametrize(
    "sums",
    [
        "<html><body>Release asset not found</body></html>\n",
        f"{sha(b'a')}\n{sha(b'b')}\n",
    ],
    ids=["no-digest", "two-bare-digests"],
)
def test_checksum_file_without_one_digest_writes_nothing(repo, upstream, sums):
    upstream.asset(CONTAINERD)
    upstream.files[CONTAINERD + ".sha256sum"] = sums.encode()
    before = snapshot(repo)

    with pytest.raises(track.TrackError, match="is not a sha256 checksum file for containerd-static-2.1.9-linux-amd64.tar.gz"):
        track.apply(repo, "containerd", "2.1.9")

    assert snapshot(repo) == before


def test_apply_is_a_no_op_when_the_pin_is_already_newest(repo, upstream, capsys):
    upstream.releases("containerd/containerd", [containerd("2.1.5"), containerd("2.1.4")])
    before = snapshot(repo)
    assert track.main(["apply", "containerd"], root=repo) == 0
    assert snapshot(repo) == before
    assert capsys.readouterr().out == ""


def test_manual_minor_bump_uses_the_same_verification(repo, upstream, tmp_path):
    for binary in ("kubelet", "kubeadm", "kubectl"):
        url = f"https://dl.k8s.io/release/v1.35.2/bin/linux/amd64/{binary}"
        upstream.files[url] = binary.encode()
        upstream.files[url + ".sha256"] = sha(binary.encode()).encode()
    body = tmp_path / "body.md"

    assert track.main(["apply", "kubernetes", "--version", "1.35.2", "--summary", str(body)], root=repo) == 0

    assert 'kubernetes-version: "1.35.2"' in (repo / "include/kubeadm.yml").read_text()
    assert "a series change" in body.read_text()
    assert not any("stable-" in r.full_url for r in upstream.requests)


def test_malformed_version_is_refused_before_any_download(repo, upstream):
    with pytest.raises(track.TrackError, match="does not match"):
        track.apply(repo, "k0s", "1.36.5")
    assert upstream.requests == []


def test_source_without_its_own_ref_does_not_borrow_the_next_one(repo, upstream):
    bst = repo / "elements/kubeadm/kubeadm-bin.bst"
    bst.write_text(bst.read_text().replace(f"  ref: {OLD['containerd']}\n", ""))
    upstream.asset(CONTAINERD, CONTAINERD + ".sha256sum")
    with pytest.raises(track.TrackError, match="no `ref:` in the mapping of `url: github:containerd/"):
        track.apply(repo, "containerd", "2.1.9")
    assert f"ref: {OLD['runc']}" in bst.read_text()


def test_github_token_is_sent_to_the_api_and_never_to_downloads(repo, upstream, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "secret-token")
    upstream.releases("containerd/containerd", [containerd("2.1.9")])
    upstream.asset(CONTAINERD, CONTAINERD + ".sha256sum")

    track.apply(repo, "containerd")

    auth = {r.full_url.split("?")[0]: r.get_header("Authorization") for r in upstream.requests}
    assert auth == {
        "https://api.github.com/repos/containerd/containerd/releases": "Bearer secret-token",
        CONTAINERD + ".sha256sum": None,
        CONTAINERD: None,
    }


CONTAINERD_RELEASES = "https://api.github.com/repos/containerd/containerd/releases?per_page=100&page=1"


def test_a_passing_server_error_or_dropped_connection_is_retried(repo, upstream):
    upstream.releases("containerd/containerd", [containerd("2.1.9")])
    upstream.flaky[CONTAINERD_RELEASES] = [502, 0]
    upstream.asset(CONTAINERD, CONTAINERD + ".sha256sum")

    track.apply(repo, "containerd")

    assert [r.full_url for r in upstream.requests].count(CONTAINERD_RELEASES) == 3


def test_a_lasting_server_error_fails_after_the_retries(repo, upstream):
    upstream.status[CONTAINERD_RELEASES] = 502
    with pytest.raises(track.TrackError, match="releases.*: HTTP 502"):
        track.apply(repo, "containerd")
    assert [r.full_url for r in upstream.requests].count(CONTAINERD_RELEASES) == track.RETRIES + 1


def test_a_client_error_is_not_retried(repo, upstream):
    upstream.status[CONTAINERD_RELEASES] = 403
    with pytest.raises(track.TrackError, match="releases.*: HTTP 403"):
        track.apply(repo, "containerd")
    assert [r.full_url for r in upstream.requests].count(CONTAINERD_RELEASES) == 1


@contextmanager
def local_server(handler):
    """Serve raw TCP responses on 127.0.0.1 so real urllib/http.client errors run."""
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(8)
    port = srv.getsockname()[1]
    stop = threading.Event()
    requests: list[bytes] = []
    threads: list[threading.Thread] = []

    def handle(conn: socket.socket, index: int) -> None:
        try:
            conn.settimeout(2.0)
            requests.append(conn.recv(4096))
            handler(conn, index, stop)
        except OSError:
            pass
        finally:
            conn.close()

    def accept_loop() -> None:
        index = 0
        while not stop.is_set():
            ready, _, _ = select.select([srv], [], [], 0.01)
            if not ready:
                continue
            try:
                conn, _ = srv.accept()
            except OSError:
                break
            t = threading.Thread(target=handle, args=(conn, index), daemon=True)
            t.start()
            threads.append(t)
            index += 1

    accepter = threading.Thread(target=accept_loop, daemon=True)
    accepter.start()
    try:
        yield f"http://127.0.0.1:{port}/", requests
    finally:
        stop.set()
        accepter.join(timeout=2.0)
        for t in threads:
            t.join(timeout=2.0)
        srv.close()


def _drop_mode(mode: str, conn: socket.socket, stop: threading.Event) -> None:
    if mode == "close":
        return
    if mode == "stall":
        stop.wait(2.0)
        return
    if mode == "incomplete":
        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\nhello")
        return
    raise AssertionError(f"unknown drop mode: {mode}")


@pytest.fixture
def real_http(monkeypatch):
    monkeypatch.setattr(track, "RETRY_DELAY", 0)
    monkeypatch.setattr(track, "TIMEOUT", 0.2)
    monkeypatch.delenv("http_proxy", raising=False)
    monkeypatch.delenv("HTTP_PROXY", raising=False)


@pytest.mark.parametrize("mode", ["close", "stall", "incomplete"])
def test_real_connection_drops_are_retried_and_end_as_track_error(real_http, mode):
    with local_server(lambda conn, _idx, stop: _drop_mode(mode, conn, stop)) as (url, requests):
        with pytest.raises(track.TrackError, match=re.escape(f"GET {url}:")):
            track._get(url)
    assert len(requests) == track.RETRIES + 1


@pytest.mark.parametrize("mode", ["close", "stall", "incomplete"])
def test_a_passing_real_connection_drop_recovers_on_retry(real_http, mode):
    def serve(conn: socket.socket, index: int, stop: threading.Event) -> None:
        if index == 0:
            _drop_mode(mode, conn, stop)
        else:
            conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")

    with local_server(serve) as (url, requests):
        assert track._get(url) == b"ok"
    assert len(requests) == 2


@pytest.mark.parametrize("mode", ["content-length", "chunked"])
def test_download_sha256_retries_truncated_body_and_restarts_hash(real_http, mode):
    payload = b"real-binary"

    def serve(conn: socket.socket, index: int, _stop: threading.Event) -> None:
        if index == 0:
            if mode == "content-length":
                conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\npartial-garbage")
            else:
                conn.sendall(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nhello\r\n")
        else:
            conn.sendall(f"HTTP/1.1 200 OK\r\nContent-Length: {len(payload)}\r\n\r\n".encode() + payload)

    with local_server(serve) as (url, requests):
        assert track._download_sha256(url) == sha(payload)
    assert len(requests) == 2


def test_download_sha256_lasting_truncation_raises_track_error(real_http):
    def serve(conn: socket.socket, _index: int, _stop: threading.Event) -> None:
        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\npartial")

    with local_server(serve) as (url, requests):
        with pytest.raises(track.TrackError, match=re.escape(f"GET {url}:")):
            track._download_sha256(url)
    assert len(requests) == track.RETRIES + 1


def test_published_head_retries_connection_drop(real_http):
    def serve(conn: socket.socket, index: int, _stop: threading.Event) -> None:
        if index == 0:
            return
        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n")

    with local_server(serve) as (url, requests):
        assert track._published(url) is True
    assert len(requests) == 2


def test_oras_registry_manifest_read_drop_is_retried_and_bounded(repo, upstream, monkeypatch):
    url = "https://github.com/oras-project/oras/releases/download/v1.3.5/oras_1.3.5_linux_amd64.tar.gz"
    upstream.asset(url, url.rsplit("/", 1)[0] + "/oras_1.3.5_checksums.txt")
    digest = oras_image(upstream)

    class DroppingBody:
        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def read(self, _amt=-1):
            raise http.client.IncompleteRead(b"partial", 10)

    drops_left = [track.RETRIES + 5]
    real_stub = upstream.urlopen

    def flaky_index(request, timeout=None):
        if request.full_url == ORAS_INDEX and drops_left[0] > 0:
            upstream.requests.append(request)
            drops_left[0] -= 1
            return DroppingBody()
        return real_stub(request, timeout=timeout)

    monkeypatch.setattr(urllib.request, "urlopen", flaky_index)

    # A lasting drop on the manifest body read fails as TrackError after the retries and writes nothing.
    before = snapshot(repo)
    with pytest.raises(track.TrackError, match=re.escape(f"GET {ORAS_INDEX}:")):
        track.apply(repo, "oras", "1.3.5")
    assert [r.full_url for r in upstream.requests].count(ORAS_INDEX) == track.RETRIES + 1
    assert snapshot(repo) == before

    # A passing drop on the manifest body read recovers on retry and updates the Justfile digest.
    upstream.requests.clear()
    drops_left[0] = 1
    track.apply(repo, "oras", "1.3.5")
    assert f"ghcr.io/oras-project/oras:v1.3.5@sha256:{digest}\"" in (repo / "Justfile").read_text()
    assert [r.full_url for r in upstream.requests].count(ORAS_INDEX) == 2


@pytest.mark.parametrize("mode", ["close", "stall", "incomplete"])
def test_check_json_keeps_other_components_when_one_connection_drops(repo, real_http, monkeypatch, capsys, mode):
    fake = Upstream()
    fake.releases("containerd/containerd", [containerd("2.1.9"), containerd("2.1.5")])
    fake.releases("opencontainers/runc", [release("v1.3.3", "runc.amd64", "runc.sha256sum")])
    real_urlopen = urllib.request.urlopen

    def route(request, timeout=None):
        if request.full_url.startswith("http://127.0.0.1:"):
            return real_urlopen(request, timeout=timeout)
        return fake.urlopen(request, timeout=timeout)

    monkeypatch.setattr(urllib.request, "urlopen", route)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)

    with local_server(lambda conn, _idx, stop: _drop_mode(mode, conn, stop)) as (url, requests):
        monkeypatch.setattr(track.COMPONENTS["kubernetes"], "stable_channel", url)
        monkeypatch.setattr(
            track, "COMPONENTS", {n: track.COMPONENTS[n] for n in ("kubernetes", "containerd", "runc")}
        )
        assert track.main(["check", "--json"], root=repo) == 1

    out, err = capsys.readouterr()
    assert json.loads(out) == [{"component": "containerd", "series": "2.1", "current": "2.1.5", "latest": "2.1.9"}]
    assert "runc         1.3    1.3.3          1.3.3          current" in err
    assert f"ERROR: kubernetes: GET {url}:" in err
    assert len(requests) == track.RETRIES + 1


ARM64_OLD = {name: sha(f"{name} arm64".encode()) for name in ("runc", "k0s")}


def add_arm64(repo: Path) -> None:
    """Give the fixture the real layout's `(?): arch == "aarch64"` sources."""
    bst = repo / "elements/kubeadm/kubeadm-bin.bst"
    bst.write_text(bst.read_text().replace("\nconfig:", f"""
(?):
- arch == "aarch64":
    sources:
    - kind: remote
      url: github:opencontainers/runc/releases/download/v%{{runc-version}}/runc.arm64
      ref: {ARM64_OLD['runc']}
      directory: runc

config:""", 1))
    k0s = repo / "elements/k0s/k0s-bin.bst"
    k0s.write_text(k0s.read_text().replace("\nconfig:", f"""
(?):
  - arch == "aarch64":
      sources:
        - kind: remote
          url: github:k0sproject/k0s/releases/download/%{{k0s-upstream-tag}}/k0s-%{{k0s-upstream-tag}}-arm64
          ref: {ARM64_OLD['k0s']}

config:""", 1))


RUNC = "https://github.com/opencontainers/runc/releases/download/v1.3.6/"


def runc_release(upstream: Upstream, *arches: str) -> dict[str, str]:
    new = {}
    for arch in arches:
        upstream.files[RUNC + f"runc.{arch}"] = f"runc {arch} 1.3.6".encode()
        new[arch] = sha(f"runc {arch} 1.3.6".encode())
    upstream.files[RUNC + "runc.sha256sum"] = "".join(f"{d}  runc.{a}\n" for a, d in new.items()).encode()
    upstream.releases("opencontainers/runc", [
        release("v1.3.6", *(f"runc.{a}" for a in arches), "runc.sha256sum"),
        release("v1.3.3", "runc.amd64", "runc.arm64", "runc.sha256sum"),
    ])
    return new


def test_bump_refreshes_every_architecture_together(repo, upstream):
    add_arm64(repo)
    new = runc_release(upstream, "amd64", "arm64")
    before = snapshot(repo)

    assert track.main(["apply", "runc"], root=repo) == 0

    assert changed_lines(before, repo) == {
        "include/kubeadm.yml": [('  runc-version: "1.3.3"', '  runc-version: "1.3.6"')],
        "elements/kubeadm/kubeadm-bin.bst": [
            (f"  ref: {OLD['runc']}", f"  ref: {new['amd64']}"),
            (f"      ref: {ARM64_OLD['runc']}", f"      ref: {new['arm64']}"),
        ],
    }
    fetched = [r.full_url for r in upstream.requests]
    assert RUNC + "runc.amd64" in fetched and RUNC + "runc.arm64" in fetched


def test_k0s_bump_refreshes_the_arm64_binary_too(repo, upstream):
    add_arm64(repo)
    base = "https://github.com/k0sproject/k0s/releases/download/v1.36.4%2Bk0s.1/"
    new = {a: upstream.asset(base + f"k0s-v1.36.4%2Bk0s.1-{a}") for a in ("amd64", "arm64")}
    upstream.files[base + "sha256sums.txt"] = "".join(
        f"{d} *k0s-v1.36.4+k0s.1-{a}\n" for a, d in new.items()).encode()
    before = snapshot(repo)

    assert track.main(["apply", "k0s", "--version", "1.36.4+k0s.1"], root=repo) == 0

    assert changed_lines(before, repo)["elements/k0s/k0s-bin.bst"] == [
        (f"    ref: {OLD['k0s']}", f"    ref: {new['amd64']}"),
        (f"          ref: {ARM64_OLD['k0s']}", f"          ref: {new['arm64']}"),
    ]


def test_release_without_its_arm64_asset_is_not_proposed(repo, upstream):
    add_arm64(repo)
    runc_release(upstream, "amd64")
    assert newest("runc", repo) == "1.3.3"


def test_missing_arm64_checksum_fails_the_component_and_writes_nothing(repo, upstream, capsys):
    add_arm64(repo)
    runc_release(upstream, "amd64")
    upstream.asset(RUNC + "runc.arm64")  # asset exists, but the sums file omits it
    before = snapshot(repo)

    assert track.main(["apply", "runc", "--version", "1.3.6"], root=repo) == 1

    assert snapshot(repo) == before
    assert "lists 0 sha256 for runc.arm64" in capsys.readouterr().err


def test_missing_arm64_asset_fails_the_component_and_writes_nothing(repo, upstream, capsys):
    add_arm64(repo)
    new = runc_release(upstream, "amd64", "arm64")
    del upstream.files[RUNC + "runc.arm64"]
    before = snapshot(repo)

    assert track.main(["apply", "runc", "--version", "1.3.6"], root=repo) == 1

    assert snapshot(repo) == before
    assert new["arm64"] not in (repo / "elements/kubeadm/kubeadm-bin.bst").read_text()
    assert f"GET {RUNC}runc.arm64: HTTP 404" in capsys.readouterr().err


def test_no_op_run_leaves_multi_arch_files_byte_identical(repo, upstream, capsys):
    add_arm64(repo)
    upstream.releases("opencontainers/runc", [release("v1.3.3", "runc.amd64", "runc.arm64", "runc.sha256sum")])
    before = {p: (repo / p).read_bytes() for p in FILES}

    assert track.main(["apply", "runc"], root=repo) == 0

    assert {p: (repo / p).read_bytes() for p in FILES} == before
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("name", [n for n, c in track.COMPONENTS.items() if isinstance(c, track.BstComponent) and c.multi_arch])
def test_real_elements_pin_amd64_and_arm64_alike(name):
    pins = track.COMPONENTS[name].pins(track.Tree(ROOT))
    def norm(url: str, tokens: tuple[str, ...]) -> str | None:
        for tok in tokens:
            if tok in url:
                return url.replace(tok, "ARCH")
        return None
    x86 = sorted(u for p in pins if (u := norm(p.url, ("amd64", "x86_64"))) is not None)
    arm = sorted(u for p in pins if (u := norm(p.url, ("arm64", "aarch64"))) is not None)
    assert x86 and x86 == arm
    assert len(pins) == len(x86) * 2


@pytest.mark.parametrize("name", list(track.COMPONENTS))
def test_real_pins_are_readable(name):
    tree = track.Tree(ROOT)
    component = track.COMPONENTS[name]
    component.parse(component.current(tree))
    pins = component.pins(tree)
    assert pins
    for pin in pins:
        assert pin.url.startswith("https://") and "%{" not in pin.url
        # Tagged archives without a checksum file are hashed directly.
        assert pin.sums.startswith("https://"), pin
        assert (pin.sums == pin.url) == isinstance(component, track.ArchiveTagComponent), pin
        value = track.read_pin(tree, pin)
        if isinstance(component, track.GitTagComponent):
            assert component.COMMIT_RE.fullmatch(value), pin
        else:
            assert track.SUMS_LINE_RE.match(value), pin


def test_every_pinned_source_belongs_to_exactly_one_component():
    tree = track.Tree(ROOT)
    elements = {c.element for c in track.COMPONENTS.values() if isinstance(c, track.BstComponent)}
    for element in sorted(elements):
        for line in tree[element].splitlines():
            match = track.URL_LINE_RE.match(line)
            if match:
                owners = [
                    c.name
                    for c in track.COMPONENTS.values()
                    if isinstance(c, track.BstComponent) and c.element == element and c.marker in match["url"]
                ]
                assert len(owners) == 1, f"{element}: {match['url']} is tracked by {owners}"


NVIDIA_INDEX = "https://download.nvidia.com/XFree86/Linux-x86_64/"
NVIDIA_ARM64_INDEX = "https://download.nvidia.com/XFree86/Linux-aarch64/"
NVIDIA_PIN = "e421c202e4c79f58c3c7f3161bbe71454ebb3d88936f88205a0e327cd04c59ca"
NVIDIA_ARM64_PIN = "4e838b1796db0e453185bbf17f0d2a733b4753fef624a6cd1e75b67387d6be33"
NVIDIA_FILES = {
    "include/aliases.yml": FILES["include/aliases.yml"] + "  nvidia_download: https://download.nvidia.com/\n",
    "include/nvidia.yml": f"""variables:
  # nvidia-open-595: production branch 595
  nvidia-open-595-version: "595.104.02"
  nvidia-open-595-x86-64-sha256: "{NVIDIA_PIN}"
  nvidia-open-595-arm64-sha256: "{NVIDIA_ARM64_PIN}"
""",
    "elements/nvidia/nvidia-open-595.bst": """kind: manual

(@):
- include/nvidia.yml

sources:
- kind: remote
  url: nvidia_download:XFree86/Linux-x86_64/%{nvidia-version}/NVIDIA-Linux-x86_64-%{nvidia-version}.run
  ref: "%{nvidia-open-595-x86-64-sha256}"

(?):
- arch == "aarch64":
    sources:
    - kind: remote
      url: nvidia_download:XFree86/Linux-aarch64/%{nvidia-version}/NVIDIA-Linux-aarch64-%{nvidia-version}.run
      ref: "%{nvidia-open-595-arm64-sha256}"

variables:
  nvidia-version: "%{nvidia-open-595-version}"
""",
}


@pytest.fixture
def nvidia(repo, upstream, monkeypatch):
    for path, text in NVIDIA_FILES.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text, encoding="utf-8")
    monkeypatch.setattr(track, "COMPONENTS", {"nvidia-open-595": track.COMPONENTS["nvidia-open-595"]})
    return upstream


def nvidia_index(*versions: str) -> bytes:
    """download.nvidia.com's listing: version directories among other entries."""
    entries = ["..", "../../style/directory_listing.css", "1.0-4499/", *(f"{v}/" for v in versions), "latest.txt"]
    links = "\n".join(f"<li><span class='dir'><a href='{e}'>{e}</a></span></li>" for e in entries)
    return f"<!doctype html><ul class='directorycontents'>\n{links}\n</ul>".encode()


def nvidia_release(
    upstream: Upstream, version: str, run: bool = True, sums: bool = True, arm_run: bool = True, arm_sums: bool = True,
) -> tuple[str, str]:
    digests = []
    for index, arch, has_run, has_sums in (
        (NVIDIA_INDEX, "x86_64", run, sums),
        (NVIDIA_ARM64_INDEX, "aarch64", arm_run, arm_sums),
    ):
        run_url = f"{index}{version}/NVIDIA-Linux-{arch}-{version}.run"
        data = f"payload of {run_url}".encode()
        if has_run:
            upstream.files[run_url] = data
        if has_sums:
            upstream.files[run_url + ".sha256sum"] = f"{sha(data)}  NVIDIA-Linux-{arch}-{version}.run\n".encode()
        digests.append(sha(data))
    return digests[0], digests[1]


def test_nvidia_driver_proposes_the_newest_uploaded_release_of_its_branch(repo, nvidia):
    nvidia.files[NVIDIA_INDEX] = nvidia_index(
        "595.99.02", "595.104.02", "595.105.00", "595.110.03", "595.115.00", "595.120.01", "595.125.00", "610.43.02")
    nvidia_release(nvidia, "595.105.00")
    nvidia_release(nvidia, "595.110.03")
    nvidia_release(nvidia, "595.115.00", sums=False)
    nvidia_release(nvidia, "595.120.01", run=False)
    nvidia_release(nvidia, "595.125.00", arm_sums=False)
    nvidia_release(nvidia, "610.43.02")

    assert newest("nvidia-open-595", repo) == "595.110.03"

    probes = [
        (r.get_method(), r.full_url.removeprefix(NVIDIA_INDEX).removeprefix(NVIDIA_ARM64_INDEX))
        for r in nvidia.requests if r.full_url != NVIDIA_INDEX
    ]
    assert {method for method, _ in probes} == {"HEAD"}, "check never downloads a .run"
    assert {url.split("/")[0] for _, url in probes} == {"595.105.00", "595.110.03", "595.115.00", "595.120.01", "595.125.00"}


def test_nvidia_driver_outage_is_an_error_not_up_to_date(repo, nvidia):
    nvidia.files[NVIDIA_INDEX] = nvidia_index("595.104.02", "595.105.00")
    nvidia_release(nvidia, "595.105.00")
    nvidia.status[f"{NVIDIA_INDEX}595.105.00/NVIDIA-Linux-x86_64-595.105.00.run"] = 503
    with pytest.raises(track.TrackError, match="HEAD .*595.105.00.run: HTTP 503"):
        newest("nvidia-open-595", repo)


def test_check_reports_an_index_that_no_longer_lists_the_pin(repo, nvidia, capsys):
    nvidia.files[NVIDIA_INDEX] = b"<ul><li><a href=\"595.105.00\">595.105.00</a></li></ul>"
    assert track.main(["check"], root=repo) == 1
    assert f"ERROR: nvidia-open-595: {NVIDIA_INDEX} does not list the pinned 595.104.02" in capsys.readouterr().err


def test_check_reports_the_driver_branch_as_the_series(repo, nvidia, capsys):
    nvidia.files[NVIDIA_INDEX] = nvidia_index("595.104.02", "595.105.00")
    nvidia_release(nvidia, "595.105.00")
    assert track.main(["check", "--json"], root=repo) == 0
    out, err = capsys.readouterr()
    assert json.loads(out) == [{"component": "nvidia-open-595", "series": "595", "current": "595.104.02", "latest": "595.105.00"}]
    assert "nvidia-open-595 595    595.104.02     595.105.00     update" in err


def test_nvidia_driver_bump_writes_the_include_sha256_atom(repo, nvidia, tmp_path):
    new = "595.105.00"
    nvidia.files[NVIDIA_INDEX] = nvidia_index("595.104.02", new)
    new_x86, new_arm = nvidia_release(nvidia, new)
    body = tmp_path / "body.md"
    before = snapshot(repo, NVIDIA_FILES)

    assert track.main(["apply", "nvidia-open-595", "--summary", str(body)], root=repo) == 0

    assert changed_lines(before, repo) == {
        "include/nvidia.yml": [
            ('  nvidia-open-595-version: "595.104.02"', f'  nvidia-open-595-version: "{new}"'),
            (f'  nvidia-open-595-x86-64-sha256: "{NVIDIA_PIN}"', f'  nvidia-open-595-x86-64-sha256: "{new_x86}"'),
            (f'  nvidia-open-595-arm64-sha256: "{NVIDIA_ARM64_PIN}"', f'  nvidia-open-595-arm64-sha256: "{new_arm}"'),
        ],
    }
    text = body.read_text()
    assert f"Patch release of **nvidia-open-595** in the pinned `595` series: `595.104.02` → `{new}`." in text
    assert f"Release notes: {NVIDIA_INDEX}{new}/" in text
    assert f"- {NVIDIA_INDEX}{new}/NVIDIA-Linux-x86_64-{new}.run.sha256sum" in text
    assert f"- {NVIDIA_ARM64_INDEX}{new}/NVIDIA-Linux-aarch64-{new}.run.sha256sum" in text
    assert "a new driver branch is a new flavour (docs/skills/nvidia-sysext.md)." in text
    assert "apply nvidia-open-595 --version" not in text


def test_nvidia_driver_refuses_to_write_a_tampered_run(repo, nvidia, capsys):
    new = "595.105.00"
    nvidia.files[NVIDIA_INDEX] = nvidia_index("595.104.02", new)
    nvidia_release(nvidia, new)
    nvidia.files[f"{NVIDIA_INDEX}{new}/NVIDIA-Linux-x86_64-{new}.run"] = b"tampered"
    before = snapshot(repo, NVIDIA_FILES)

    assert track.main(["apply", "nvidia-open-595"], root=repo) == 1

    assert snapshot(repo, NVIDIA_FILES) == before
    assert f"{NVIDIA_INDEX}{new}/NVIDIA-Linux-x86_64-{new}.run hashes to {sha(b'tampered')}" in capsys.readouterr().err


def test_nvidia_driver_never_leaves_its_branch(repo, nvidia):
    before = snapshot(repo, NVIDIA_FILES)
    with pytest.raises(track.TrackError, match="`610.43.02` does not match"):
        track.apply(repo, "nvidia-open-595", "610.43.02")
    assert nvidia.requests == []
    assert snapshot(repo, NVIDIA_FILES) == before


def test_every_nvidia_flavour_is_tracked():
    flavours = re.findall(r"^\s+(nvidia-open-\d+)-version:", (ROOT / "include/nvidia.yml").read_text(encoding="utf-8"), re.M)
    tracked = [n for n, c in track.COMPONENTS.items() if isinstance(c, track.NvidiaDriverComponent)]
    assert flavours and sorted(flavours) == sorted(tracked)


CTK_REPO = "NVIDIA/nvidia-container-toolkit"
CTK_GIT = f"https://github.com/{CTK_REPO}.git"
CTK_PIN = "dffc40b4f820ce5c512633bac9e0418d0e05a2ee"
CTK_FILES = {
    "include/nvidia-container-toolkit.yml": f"""variables:
  # NVIDIA/nvidia-container-toolkit release tag, without the leading "v".
  nvidia-container-toolkit-version: "1.20.1"
  # The commit that tag points to.
  nvidia-container-toolkit-commit: "{CTK_PIN}"
""",
    "elements/nvidia/nvidia-container-toolkit.bst": """kind: manual

(@):
- include/nvidia-container-toolkit.yml

sources:
- kind: git_repo
  url: github:NVIDIA/nvidia-container-toolkit.git
  ref: "v%{nvidia-container-toolkit-version}-0-g%{nvidia-container-toolkit-commit}"
""",
}


class Remote:
    """Stands in for `git ls-remote`: serves the refs each test registers per URL."""

    def __init__(self):
        self.refs: dict[str, dict[str, str]] = {}
        self.commands: list[list[str]] = []

    def run(self, command, **kwargs):
        self.commands.append(command)
        assert command[:2] == ["git", "ls-remote"] and kwargs.get("check"), command
        url, *patterns = command[2:]
        if url not in self.refs:
            raise subprocess.CalledProcessError(128, command, "", f"fatal: repository '{url}' not found\n")
        listing = "".join(f"{sha}\t{name}\n" for name, sha in self.refs[url].items() if name in patterns)
        return subprocess.CompletedProcess(command, 0, listing, "")

    def tag(self, tag: str, commit: str, annotated: bool = True) -> None:
        refs = self.refs.setdefault(CTK_GIT, {})
        if annotated:
            refs[f"refs/tags/{tag}"] = sha(tag.encode())[:40]
            refs[f"refs/tags/{tag}^{{}}"] = commit
        else:
            refs[f"refs/tags/{tag}"] = commit


@pytest.fixture
def ctk(repo, upstream, monkeypatch):
    for path, text in CTK_FILES.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text, encoding="utf-8")
    monkeypatch.setattr(track, "COMPONENTS", {"nvidia-container-toolkit": track.COMPONENTS["nvidia-container-toolkit"]})
    remote = Remote()
    monkeypatch.setattr(subprocess, "run", remote.run)
    return remote


def ctk_api(upstream: Upstream, tag: str, commit: str) -> str:
    url = f"https://api.github.com/repos/{CTK_REPO}/commits/refs/tags/{tag}"
    upstream.files[url] = json.dumps({"sha": commit, "commit": {"message": tag}}).encode()
    return url


def commit(n: int) -> str:
    return sha(str(n).encode())[:40]


def test_toolkit_proposes_the_newest_stable_release_of_its_series(repo, upstream, ctk):
    upstream.releases(CTK_REPO, [
        release("v1.21.0", "nvidia-container-toolkit_1.21.0_rpm_x86_64.tar.gz"),
        release("v1.21.0-rc.1", prerelease=True),
        release("v1.20.4", prerelease=True),
        release("v1.20.3", draft=True),
        release("v1.20.3-rc.1", prerelease=True),
        release("v1.20.2"),
        release("v1.20.1"),
        release("v1.19.9"),
    ])
    assert newest("nvidia-container-toolkit", repo) == "1.20.2"
    assert ctk.commands == [], "check never asks the git remote"


def test_toolkit_apply_writes_the_tags_commit_and_version(repo, upstream, ctk, tmp_path, capsys):
    upstream.releases(CTK_REPO, [release("v1.20.2"), release("v1.20.1")])
    api = ctk_api(upstream, "v1.20.2", commit(2))
    ctk.tag("v1.20.2", commit(2))
    before = snapshot(repo, CTK_FILES)
    body = tmp_path / "body.md"

    assert track.main(["apply", "nvidia-container-toolkit", "--summary", str(body)], root=repo) == 0

    assert changed_lines(before, repo) == {
        "include/nvidia-container-toolkit.yml": [
            ('  nvidia-container-toolkit-version: "1.20.1"', '  nvidia-container-toolkit-version: "1.20.2"'),
            (f'  nvidia-container-toolkit-commit: "{CTK_PIN}"', f'  nvidia-container-toolkit-commit: "{commit(2)}"'),
        ],
    }
    assert capsys.readouterr().out.split() == ["include/nvidia-container-toolkit.yml"]
    assert ctk.commands == [["git", "ls-remote", CTK_GIT, "refs/tags/v1.20.2", "refs/tags/v1.20.2^{}"]]
    text = body.read_text()
    assert "Patch release of **nvidia-container-toolkit** in the pinned `1.20` series: `1.20.1` → `1.20.2`." in text
    assert "| File | Asset | commit |" in text
    assert f"`{commit(2)}` (was `{CTK_PIN}`)" in text
    assert f"- the GitHub API: {api}" in text
    assert f"- the git remote: `git ls-remote {CTK_GIT} refs/tags/v1.20.2 'refs/tags/v1.20.2^{{}}'`" in text
    assert "https://github.com/NVIDIA/nvidia-container-toolkit/releases/tag/v1.20.2" in text


def test_toolkit_lightweight_tag_is_its_own_commit(repo, upstream, ctk):
    ctk_api(upstream, "v1.20.2", commit(2))
    ctk.tag("v1.20.2", commit(2), annotated=False)
    track.apply(repo, "nvidia-container-toolkit", "1.20.2")
    assert f'nvidia-container-toolkit-commit: "{commit(2)}"' in (repo / "include/nvidia-container-toolkit.yml").read_text()


@pytest.mark.parametrize("annotated", [True, False])
def test_toolkit_api_and_git_remote_that_disagree_write_nothing(repo, upstream, ctk, capsys, annotated):
    upstream.releases(CTK_REPO, [release("v1.20.2")])
    api = ctk_api(upstream, "v1.20.2", commit(2))
    ctk.tag("v1.20.2", commit(3), annotated=annotated)
    before = {p: (repo / p).read_bytes() for p in CTK_FILES}

    assert track.main(["apply", "nvidia-container-toolkit"], root=repo) == 1

    assert {p: (repo / p).read_bytes() for p in CTK_FILES} == before
    assert f"ERROR: {api} says v1.20.2 is {commit(2)}, but the git remote {CTK_GIT} says {commit(3)}" in capsys.readouterr().err


def test_toolkit_tag_missing_from_the_git_remote_writes_nothing(repo, upstream, ctk, capsys):
    ctk_api(upstream, "v1.20.2", commit(2))
    ctk.tag("v1.20.1", CTK_PIN)
    before = {p: (repo / p).read_bytes() for p in CTK_FILES}

    assert track.main(["apply", "nvidia-container-toolkit", "--version", "1.20.2"], root=repo) == 1

    assert {p: (repo / p).read_bytes() for p in CTK_FILES} == before
    assert f"ERROR: {CTK_GIT} has no refs/tags/v1.20.2" in capsys.readouterr().err


def test_toolkit_api_without_a_commit_id_writes_nothing(repo, upstream, ctk):
    url = f"https://api.github.com/repos/{CTK_REPO}/commits/refs/tags/v1.20.2"
    upstream.files[url] = json.dumps({"message": "No commit found for SHA: refs/tags/v1.20.2"}).encode()
    ctk.tag("v1.20.2", commit(2))
    before = snapshot(repo, CTK_FILES)
    with pytest.raises(track.TrackError, match="gives no commit id for v1.20.2"):
        track.apply(repo, "nvidia-container-toolkit", "1.20.2")
    assert snapshot(repo, CTK_FILES) == before


def test_toolkit_no_op_leaves_files_byte_identical(repo, upstream, ctk, capsys):
    upstream.releases(CTK_REPO, [release("v1.20.1"), release("v1.20.1-rc.1", prerelease=True)])
    before = {p: (repo / p).read_bytes() for p in CTK_FILES}

    assert track.main(["apply", "nvidia-container-toolkit"], root=repo) == 0

    assert {p: (repo / p).read_bytes() for p in CTK_FILES} == before
    assert capsys.readouterr().out == ""
    assert ctk.commands == []


def test_toolkit_refuses_an_element_ref_that_does_not_read_both_atoms(repo, upstream, ctk):
    bst = repo / "elements/nvidia/nvidia-container-toolkit.bst"
    bst.write_text(bst.read_text().replace("%{nvidia-container-toolkit-commit}", CTK_PIN))
    with pytest.raises(track.TrackError, match="not `v%{nvidia-container-toolkit-version}-0-g%{nvidia-container-toolkit-commit}`"):
        track.apply(repo, "nvidia-container-toolkit", "1.20.2")
    assert upstream.requests == [] and ctk.commands == []


def test_real_toolkit_element_pins_the_include_atoms():
    tree = track.Tree(ROOT)
    component = track.COMPONENTS["nvidia-container-toolkit"]
    (pin,) = component.pins(tree)
    assert (pin.path, pin.key, pin.url) == ("include/nvidia-container-toolkit.yml", "nvidia-container-toolkit-commit", CTK_GIT)
    assert pin.sums == f"https://api.github.com/repos/{CTK_REPO}/commits/refs/tags/v{component.current(tree)}"


IANA_REPO = "Mic92/iana-etc"
IANA_ELEMENT = "elements/bluefin-server/iana-etc.bst"
IANA_OLD = sha(b"iana-etc-20260911")


def iana_url(version: str) -> str:
    return f"https://github.com/{IANA_REPO}/releases/download/{version}/iana-etc-{version}.tar.gz"


def iana(version: str, *, sums: bool = True) -> dict:
    name = f"iana-etc-{version}.tar.gz"
    return release(version, name, *([f"{name}.sha256"] if sums else []))


@pytest.fixture
def iana_etc(repo, upstream, monkeypatch):
    (repo / IANA_ELEMENT).parent.mkdir(parents=True, exist_ok=True)
    (repo / IANA_ELEMENT).write_text(f"""kind: manual

variables:
  # Mic92/iana-etc release tag (YYYYMMDD).
  iana-etc-version: "20260911"
  strip-binaries: ''

sources:
- kind: tar
  url: github:{IANA_REPO}/releases/download/%{{iana-etc-version}}/iana-etc-%{{iana-etc-version}}.tar.gz
  ref: {IANA_OLD}
""", encoding="utf-8")
    monkeypatch.setattr(track, "COMPONENTS", {"iana-etc": track.COMPONENTS["iana-etc"]})
    return upstream


def test_iana_etc_proposes_the_newest_dated_snapshot_with_its_assets(repo, iana_etc):
    iana_etc.releases(IANA_REPO, [
        # Tagged, but the tarball is not attached (yet): not a candidate.
        release("20261007"),
        iana("20261001", sums=False),
        {**iana("20260930"), "prerelease": True},
        {**iana("20260929"), "draft": True},
        iana("20260920"),
        release("untagged-d4eaed72f8799fc3c9a0", "iana-etc-x.tar.gz"),
        iana("20260911"),
        iana("20190716"),
    ])
    assert newest("iana-etc", repo) == "20260920"


def test_iana_etc_with_no_newer_snapshot_is_current(repo, iana_etc, capsys):
    iana_etc.releases(IANA_REPO, [iana("20260911"), iana("20260904")])
    assert track.main(["check", "--json"], root=repo) == 0
    out, err = capsys.readouterr()
    assert json.loads(out) == []
    assert "iana-etc     date   20260911       20260911       current" in err


def test_iana_etc_apply_moves_the_date_and_the_ref_together(repo, iana_etc, tmp_path, capsys):
    iana_etc.releases(IANA_REPO, [iana("20260930"), iana("20260911")])
    new = iana_etc.asset(iana_url("20260930"))
    # Mic92 publishes a bare digest next to the tarball.
    iana_etc.files[iana_url("20260930") + ".sha256"] = new.encode()
    before = snapshot(repo, [IANA_ELEMENT])
    body = tmp_path / "body.md"

    assert track.main(["apply", "iana-etc", "--summary", str(body)], root=repo) == 0

    assert changed_lines(before, repo) == {
        IANA_ELEMENT: [
            ('  iana-etc-version: "20260911"', '  iana-etc-version: "20260930"'),
            (f"  ref: {IANA_OLD}", f"  ref: {new}"),
        ],
    }
    assert capsys.readouterr().out.split() == [IANA_ELEMENT]
    text = body.read_text()
    assert "New **iana-etc** snapshot: `20260911` → `20260930`." in text
    assert "https://github.com/Mic92/iana-etc/releases/tag/20260930" in text
    assert f"- {iana_url('20260930')}.sha256" in text
    assert "Every newer iana-etc snapshot is proposed" in text
    assert "series" not in text.split("\n", 1)[0]


def test_iana_etc_tampered_tarball_writes_nothing(repo, iana_etc, capsys):
    iana_etc.releases(IANA_REPO, [iana("20260930")])
    iana_etc.asset(iana_url("20260930"), iana_url("20260930") + ".sha256")
    iana_etc.files[iana_url("20260930")] = b"tampered"
    before = snapshot(repo, [IANA_ELEMENT])

    assert track.main(["apply", "iana-etc"], root=repo) == 1

    assert snapshot(repo, [IANA_ELEMENT]) == before
    assert f"{iana_url('20260930')} hashes to {sha(b'tampered')}" in capsys.readouterr().err


def test_iana_etc_refuses_a_version_that_is_not_a_date(repo, iana_etc):
    with pytest.raises(track.TrackError, match=r"`v1.0` does not match"):
        track.apply(repo, "iana-etc", "v1.0")
    assert iana_etc.requests == []


def test_real_iana_etc_element_pins_its_tarball_in_the_element():
    tree = track.Tree(ROOT)
    component = track.COMPONENTS["iana-etc"]
    (pin,) = component.pins(tree)
    version = component.current(tree)
    assert (pin.path, pin.key) == (IANA_ELEMENT, "ref")
    assert pin.url == iana_url(version)
    assert pin.sums == iana_url(version) + ".sha256"


TS_REPO = "tailscale/tailscale"
TS_PKGS = "https://pkgs.tailscale.com/stable/"
TS_INCLUDE = "include/tailscale.yml"
TS_ELEMENT = "elements/runtimes/tailscale-bin.bst"
TS_OLD = {arch: sha(f"tailscale-1.104.2-{arch}".encode()) for arch in ("amd64", "arm64")}
TS_FILES = {
    "include/aliases.yml": FILES["include/aliases.yml"] + f"  tailscale_pkgs: {TS_PKGS}\n",
    TS_INCLUDE: f"""# Single source of truth for the Tailscale version axis.
variables:
  tailscale-version: "1.104.2"
  tailscale-x86-64-sha256: "{TS_OLD['amd64']}"
  tailscale-arm64-sha256: "{TS_OLD['arm64']}"
""",
    TS_ELEMENT: """kind: manual

(@):
- include/arch.yml
- include/tailscale.yml

sources:
- kind: tar
  url: tailscale_pkgs:tailscale_%{tailscale-version}_amd64.tgz
  ref: "%{tailscale-x86-64-sha256}"
  base-dir: "tailscale_%{tailscale-version}_amd64"
  directory: dist

(?):
- arch == "aarch64":
    sources:
    - kind: tar
      url: tailscale_pkgs:tailscale_%{tailscale-version}_arm64.tgz
      ref: "%{tailscale-arm64-sha256}"
      base-dir: "tailscale_%{tailscale-version}_arm64"
      directory: dist
""",
}


def ts_url(version: str, arch: str) -> str:
    return f"{TS_PKGS}tailscale_{version}_{arch}.tgz"


def ts_release(upstream: Upstream, version: str, *, sums: bool = True) -> dict[str, str]:
    """Serve both tarballs of `version` with pkgs.tailscale.com's bare-digest .sha256 files."""
    pins = {}
    for arch in ("amd64", "arm64"):
        pins[arch] = upstream.asset(ts_url(version, arch))
        if sums:
            upstream.files[ts_url(version, arch) + ".sha256"] = pins[arch].encode()
    return pins


@pytest.fixture
def tailscale(repo, upstream, monkeypatch):
    for path, text in TS_FILES.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text, encoding="utf-8")
    monkeypatch.setattr(track, "COMPONENTS", {"tailscale": track.COMPONENTS["tailscale"]})
    return upstream


def test_tailscale_proposes_the_newest_stable_release_of_its_series(repo, tailscale):
    # Tailscale tags releases on GitHub without assets; the tarballs live on pkgs.tailscale.com.
    tailscale.releases(TS_REPO, [
        release("v1.106.0"),
        release("v1.105.20", prerelease=True),
        release("v1.104.4"),
        release("v1.104.3", draft=True),
        release("v1.104.2"),
        release("v1.104.1"),
    ])
    assert newest("tailscale", repo) == "1.104.4"


def test_tailscale_apply_moves_the_version_and_both_include_atoms(repo, tailscale, tmp_path, capsys):
    tailscale.releases(TS_REPO, [release("v1.104.4"), release("v1.104.2")])
    new = ts_release(tailscale, "1.104.4")
    before = snapshot(repo, TS_FILES)
    body = tmp_path / "body.md"

    assert track.main(["apply", "tailscale", "--summary", str(body)], root=repo) == 0

    assert changed_lines(before, repo) == {
        TS_INCLUDE: [
            ('  tailscale-version: "1.104.2"', '  tailscale-version: "1.104.4"'),
            (f'  tailscale-x86-64-sha256: "{TS_OLD["amd64"]}"', f'  tailscale-x86-64-sha256: "{new["amd64"]}"'),
            (f'  tailscale-arm64-sha256: "{TS_OLD["arm64"]}"', f'  tailscale-arm64-sha256: "{new["arm64"]}"'),
        ],
    }
    assert capsys.readouterr().out.split() == [TS_INCLUDE]
    text = body.read_text()
    assert "Patch release of **tailscale** in the pinned `1.104` series: `1.104.2` → `1.104.4`." in text
    assert f"https://github.com/{TS_REPO}/releases/tag/v1.104.4" in text
    for arch in ("amd64", "arm64"):
        assert f"- {ts_url('1.104.4', arch)}.sha256" in text


def test_tailscale_missing_arm64_checksum_writes_nothing(repo, tailscale, capsys):
    tailscale.releases(TS_REPO, [release("v1.104.4")])
    ts_release(tailscale, "1.104.4")
    del tailscale.files[ts_url("1.104.4", "arm64") + ".sha256"]
    before = snapshot(repo, TS_FILES)

    assert track.main(["apply", "tailscale"], root=repo) == 1

    assert snapshot(repo, TS_FILES) == before
    assert f"{ts_url('1.104.4', 'arm64')}.sha256: HTTP 404" in capsys.readouterr().err


def test_tailscale_tampered_tarball_writes_nothing(repo, tailscale, capsys):
    tailscale.releases(TS_REPO, [release("v1.104.4")])
    ts_release(tailscale, "1.104.4")
    tailscale.files[ts_url("1.104.4", "amd64")] = b"tampered"
    before = snapshot(repo, TS_FILES)

    assert track.main(["apply", "tailscale"], root=repo) == 1

    assert snapshot(repo, TS_FILES) == before
    assert f"{ts_url('1.104.4', 'amd64')} hashes to {sha(b'tampered')}" in capsys.readouterr().err


def test_real_tailscale_element_pins_the_include_atoms():
    tree = track.Tree(ROOT)
    component = track.COMPONENTS["tailscale"]
    version = component.current(tree)
    pins = {pin.key: pin for pin in component.pins(tree)}
    assert set(pins) == {"tailscale-x86-64-sha256", "tailscale-arm64-sha256"}
    for arch, key in (("amd64", "tailscale-x86-64-sha256"), ("arm64", "tailscale-arm64-sha256")):
        assert (pins[key].path, pins[key].url) == (TS_INCLUDE, ts_url(version, arch))
        assert pins[key].sums == ts_url(version, arch) + ".sha256"
        assert f'"%{{{key}}}"' in tree[TS_ELEMENT]


NB_REPO = "netbirdio/netbird"
NB_INCLUDE = "include/netbird.yml"
NB_ELEMENT = "elements/runtimes/netbird-bin.bst"
NB_OLD = {arch: sha(f"netbird-0.81.3-{arch}".encode()) for arch in ("amd64", "arm64")}
NB_FILES = {
    NB_INCLUDE: f"""# Single source of truth for the NetBird version axis.
variables:
  netbird-version: "0.81.3"
  netbird-x86-64-sha256: "{NB_OLD['amd64']}"
  netbird-arm64-sha256: "{NB_OLD['arm64']}"
""",
    NB_ELEMENT: """kind: manual

(@):
- include/arch.yml
- include/netbird.yml

sources:
- kind: tar
  url: github:netbirdio/netbird/releases/download/v%{netbird-version}/netbird_%{netbird-version}_linux_amd64.tar.gz
  ref: "%{netbird-x86-64-sha256}"
  directory: dist
  base-dir: ""

(?):
- arch == "aarch64":
    sources:
    - kind: tar
      url: github:netbirdio/netbird/releases/download/v%{netbird-version}/netbird_%{netbird-version}_linux_arm64.tar.gz
      ref: "%{netbird-arm64-sha256}"
      directory: dist
      base-dir: ""
""",
}


def nb_url(version: str, arch: str) -> str:
    return f"https://github.com/{NB_REPO}/releases/download/v{version}/netbird_{version}_linux_{arch}.tar.gz"


def nb_sums_url(version: str) -> str:
    return f"https://github.com/{NB_REPO}/releases/download/v{version}/netbird_{version}_checksums.txt"


def nb_release(version: str, *, prerelease: bool = False, draft: bool = False) -> dict:
    """A GitHub release of NetBird with both Linux tarballs and the checksums file attached."""
    return release(f"v{version}", f"netbird_{version}_linux_amd64.tar.gz", f"netbird_{version}_linux_arm64.tar.gz",
                   f"netbird_{version}_checksums.txt", prerelease=prerelease, draft=draft)


def nb_serve(upstream: Upstream, version: str) -> dict[str, str]:
    """Serve both tarballs of `version` plus one sha256sum-format checksums file listing every asset."""
    pins = {}
    lines = []
    for arch in ("amd64", "arm64"):
        pins[arch] = upstream.asset(nb_url(version, arch))
        lines.append(f"{pins[arch]}  netbird_{version}_linux_{arch}.tar.gz")
    # Upstream's file also lists the other tools of the release (nblink, the migrate helpers).
    lines.insert(0, f"{sha(b'nblink')}  nblink_{version}_linux_amd64.tar.gz")
    upstream.files[nb_sums_url(version)] = ("\n".join(lines) + "\n").encode()
    return pins


@pytest.fixture
def netbird(repo, upstream, monkeypatch):
    for path, text in NB_FILES.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text, encoding="utf-8")
    monkeypatch.setattr(track, "COMPONENTS", {"netbird": track.COMPONENTS["netbird"]})
    return upstream


def test_netbird_proposes_the_newest_stable_release_of_its_series(repo, netbird):
    netbird.releases(NB_REPO, [
        nb_release("0.82.0"),
        nb_release("0.81.6", prerelease=True),
        nb_release("0.81.5"),
        nb_release("0.81.4", draft=True),
        nb_release("0.81.3"),
        nb_release("0.81.2"),
    ])
    assert newest("netbird", repo) == "0.81.5"


def test_netbird_release_without_its_assets_does_not_count(repo, netbird):
    # A release can be published while its assets are still uploading.
    netbird.releases(NB_REPO, [
        release("v0.81.5", "netbird_0.81.5_linux_amd64.tar.gz", "netbird_0.81.5_checksums.txt"),
        nb_release("0.81.4"),
        nb_release("0.81.3"),
    ])
    assert newest("netbird", repo) == "0.81.4"


def test_netbird_apply_moves_the_version_and_both_include_atoms(repo, netbird, tmp_path, capsys):
    netbird.releases(NB_REPO, [nb_release("0.81.5"), nb_release("0.81.3")])
    new = nb_serve(netbird, "0.81.5")
    before = snapshot(repo, NB_FILES)
    body = tmp_path / "body.md"

    assert track.main(["apply", "netbird", "--summary", str(body)], root=repo) == 0

    assert changed_lines(before, repo) == {
        NB_INCLUDE: [
            ('  netbird-version: "0.81.3"', '  netbird-version: "0.81.5"'),
            (f'  netbird-x86-64-sha256: "{NB_OLD["amd64"]}"', f'  netbird-x86-64-sha256: "{new["amd64"]}"'),
            (f'  netbird-arm64-sha256: "{NB_OLD["arm64"]}"', f'  netbird-arm64-sha256: "{new["arm64"]}"'),
        ],
    }
    assert capsys.readouterr().out.split() == [NB_INCLUDE]
    text = body.read_text()
    assert "Patch release of **netbird** in the pinned `0.81` series: `0.81.3` → `0.81.5`." in text
    assert f"https://github.com/{NB_REPO}/releases/tag/v0.81.5" in text
    assert f"- {nb_sums_url('0.81.5')}" in text


def test_netbird_missing_checksums_file_writes_nothing(repo, netbird, capsys):
    netbird.releases(NB_REPO, [nb_release("0.81.5")])
    nb_serve(netbird, "0.81.5")
    del netbird.files[nb_sums_url("0.81.5")]
    before = snapshot(repo, NB_FILES)

    assert track.main(["apply", "netbird"], root=repo) == 1

    assert snapshot(repo, NB_FILES) == before
    assert f"{nb_sums_url('0.81.5')}: HTTP 404" in capsys.readouterr().err


def test_netbird_tampered_tarball_writes_nothing(repo, netbird, capsys):
    netbird.releases(NB_REPO, [nb_release("0.81.5")])
    nb_serve(netbird, "0.81.5")
    netbird.files[nb_url("0.81.5", "arm64")] = b"tampered"
    before = snapshot(repo, NB_FILES)

    assert track.main(["apply", "netbird"], root=repo) == 1

    assert snapshot(repo, NB_FILES) == before
    assert f"{nb_url('0.81.5', 'arm64')} hashes to {sha(b'tampered')}" in capsys.readouterr().err


def test_real_netbird_element_pins_the_include_atoms():
    tree = track.Tree(ROOT)
    component = track.COMPONENTS["netbird"]
    version = component.current(tree)
    pins = {pin.key: pin for pin in component.pins(tree)}
    assert set(pins) == {"netbird-x86-64-sha256", "netbird-arm64-sha256"}
    for arch, key in (("amd64", "netbird-x86-64-sha256"), ("arm64", "netbird-arm64-sha256")):
        assert (pins[key].path, pins[key].url) == (NB_INCLUDE, nb_url(version, arch))
        assert pins[key].sums == nb_sums_url(version)
        assert f'"%{{{key}}}"' in tree[NB_ELEMENT]


def test_select_newest_enforces_min_age_days_fail_closed(repo, netbird):
    from datetime import UTC, datetime

    now = datetime(2026, 12, 23, 12, 0, 0, tzinfo=UTC)
    r_new = nb_release("0.81.6")
    r_new["published_at"] = "2026-12-21T12:00:00Z"  # 2 days old (cooling)
    r_missing = nb_release("0.81.5")  # no published_at (fail closed)
    r_old = nb_release("0.81.4")
    r_old["published_at"] = "2026-12-15T12:00:00Z"  # 8 days old (eligible)
    netbird.releases(NB_REPO, [r_new, r_missing, r_old])

    latest, cooling = track.select_newest(
        track.COMPONENTS["netbird"], track.Tree(repo), min_age_days=5, now=now
    )
    assert latest == "0.81.4"
    assert cooling == [("0.81.5", None), ("0.81.6", 2.0)]


def test_check_rejects_negative_min_age_days(repo, capsys):
    assert track.main(["check", "--min-age-days", "-1"], root=repo) == 2
    assert "non-negative" in capsys.readouterr().err


def test_timestamp_parsers_reject_malformed_and_naive_values():
    assert track._parse_iso_utc(None) is None
    assert track._parse_iso_utc("not a date") is None
    assert track._parse_iso_utc("2026-12-21T12:00:00") is None  # naive: no zone, fail closed
    assert track._parse_iso_utc("2026-12-21T14:00:00+02:00").hour == 12
    assert track._parse_http_date(None) is None
    assert track._parse_http_date("garbage") is None
    assert track._parse_http_date("Mon, 21 Dec 2026 12:00:00 GMT").hour == 12
    assert track._parse_http_date("Mon, 21 Dec 2026 12:00:00 -0000").tzinfo is not None


def test_head_last_modified_reports_presence_and_timestamp(upstream):
    url = "https://example.test/a"
    assert track._head_last_modified(url) == (False, None)
    upstream.files[url] = b"x"
    exists, modified = track._head_last_modified(url)
    assert exists and modified is None
    upstream.headers[url] = {"Last-Modified": "Mon, 21 Dec 2026 12:00:00 GMT"}
    exists, modified = track._head_last_modified(url)
    assert exists and modified.day == 21


def test_kubernetes_cooldown_reads_the_release_date_from_github(repo, upstream):
    from datetime import UTC, datetime

    now = datetime(2026, 12, 23, 12, 0, 0, tzinfo=UTC)
    upstream.files["https://dl.k8s.io/release/stable-1.34.txt"] = b"v1.34.12\n"
    component = track.COMPONENTS["kubernetes"]
    api = "https://api.github.com/repos/kubernetes/kubernetes/releases/tags/v1.34.12"

    assert component.release_date("1.34.12") is None  # 404
    upstream.files[api] = b"not json"
    assert component.release_date("1.34.12") is None

    upstream.files[api] = json.dumps({"published_at": "2026-12-22T12:00:00Z"}).encode()
    latest, cooling = track.select_newest(component, track.Tree(repo), min_age_days=3, now=now)
    assert latest == "1.34.3" and cooling == [("1.34.12", 1.0)]

    upstream.files[api] = json.dumps({"published_at": "2026-12-01T12:00:00Z"}).encode()
    latest, cooling = track.select_newest(component, track.Tree(repo), min_age_days=3, now=now)
    assert latest == "1.34.12" and cooling == []

    del upstream.files[api]
    latest, cooling = track.select_newest(component, track.Tree(repo), min_age_days=3, now=now)
    assert latest == "1.34.3" and cooling == [("1.34.12", None)]


def test_release_date_without_a_repo_is_unknown(repo):
    component = track.COMPONENTS["nvidia-open-595"]
    assert component.release_date("595.105.00") is None


def test_nvidia_cooldown_uses_the_last_modified_header(repo, nvidia):
    from datetime import UTC, datetime

    nvidia.files[NVIDIA_INDEX] = nvidia_index("595.104.02", "595.105.00")
    nvidia_release(nvidia, "595.105.00")
    run_url = f"{NVIDIA_INDEX}595.105.00/NVIDIA-Linux-x86_64-595.105.00.run"
    arm_url = f"{NVIDIA_ARM64_INDEX}595.105.00/NVIDIA-Linux-aarch64-595.105.00.run"
    nvidia.headers[run_url] = {"Last-Modified": "Sat, 19 Dec 2026 12:00:00 GMT"}
    nvidia.headers[arm_url] = {"Last-Modified": "Mon, 21 Dec 2026 12:00:00 GMT"}
    now = datetime(2026, 12, 23, 12, 0, 0, tzinfo=UTC)
    latest, cooling = track.select_newest(track.COMPONENTS["nvidia-open-595"], track.Tree(repo), min_age_days=5, now=now)
    assert latest == "595.104.02" and cooling == [("595.105.00", 2.0)]


def test_check_reports_cooling_state_without_leaking_it_into_json(repo, nvidia, capsys):
    nvidia.files[NVIDIA_INDEX] = nvidia_index("595.104.02", "595.105.00")
    nvidia_release(nvidia, "595.105.00")  # no Last-Modified: fail closed

    assert track.main(["check", "--json", "--min-age-days", "5"], root=repo) == 0
    out, err = capsys.readouterr()
    assert json.loads(out) == []
    assert "cooling (595.105.00: no timestamp)" in err

    row = {"latest": "1", "current": "1", "cooling": [{"version": "2", "age_days": 1.5}]}
    assert track._format_state(row, 5) == "cooling (2: 1.5d/5d)"
    assert track._format_state({"latest": "2", "current": "1"}, 5) == "update"
    assert track._format_state({"latest": "1", "current": "1"}, 5) == "current"


LINUX_LTS_DIR = "https://www.kernel.org/pub/linux/kernel/v7.x/"
LINUX_LTS_SUMS = f"{LINUX_LTS_DIR}sha256sums.asc"
LINUX_LTS_PIN = "8113b22d40f3b971283e134e5c666b3ad7f3874d9c1e9bbc0356ca3ff6cfc65e"
LINUX_LTS_INCLUDE = "include/linux-lts.yml"
LINUX_LTS_ELEMENT = "elements/kernel/linux-lts.bst"
LINUX_LTS_FILES = {
    "include/aliases.yml": FILES["include/aliases.yml"] + "  kernel_pub: https://www.kernel.org/pub/\n",
    LINUX_LTS_INCLUDE: f"""variables:
  linux-lts-version: "7.3.11"
  linux-lts-sha256: "{LINUX_LTS_PIN}"
""",
    LINUX_LTS_ELEMENT: """kind: manual

(@):
- include/linux-lts.yml

sources:
- kind: tar
  url: kernel_pub:linux/kernel/v7.x/linux-%{linux-lts-version}.tar.xz
  ref: "%{linux-lts-sha256}"
""",
}


def linux_lts_url(version: str) -> str:
    major = version.split(".", 1)[0]
    return f"https://www.kernel.org/pub/linux/kernel/v{major}.x/linux-{version}.tar.xz"


def linux_lts_sums(entries: list[tuple[str, str]]) -> bytes:
    lines = [f"{digest}  {name}" for digest, name in entries]
    return ("\n".join(lines) + "\n").encode()


@pytest.fixture
def linux_lts(repo, upstream, monkeypatch):
    for path, text in LINUX_LTS_FILES.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text, encoding="utf-8")
    monkeypatch.setattr(track, "COMPONENTS", {"linux-lts": track.COMPONENTS["linux-lts"]})
    return upstream


def test_linux_lts_proposes_newest_in_pinned_series(repo, linux_lts):
    tar_12 = linux_lts_url("7.3.12")
    tar_13 = linux_lts_url("7.3.13")
    tar_14 = linux_lts_url("7.3.14")
    sha_12 = linux_lts.asset(tar_12)
    sha_13 = linux_lts.asset(tar_13)
    # 7.3.14 listed in sums but tarball returns 404 on HEAD; 7.4.1 is another series.
    linux_lts.files[LINUX_LTS_SUMS] = linux_lts_sums([
        (sha(b"old"), "linux-7.3.10.tar.xz"),
        (LINUX_LTS_PIN, "linux-7.3.11.tar.xz"),
        (sha_12, "linux-7.3.12.tar.xz"),
        (sha_13, "linux-7.3.13.tar.xz"),
        (sha(b"missing"), "linux-7.3.14.tar.xz"),
        (sha(b"other"), "linux-7.4.1.tar.xz"),
        (sha(b"patch"), "patch-7.3.15.xz"),
    ])

    assert newest("linux-lts", repo) == "7.3.13"

    probes = [(r.get_method(), r.full_url) for r in linux_lts.requests if r.full_url != LINUX_LTS_SUMS]
    assert {method for method, _ in probes} == {"HEAD"}
    assert {url for _, url in probes} == {tar_12, tar_13, tar_14}


def test_linux_lts_errors_when_sums_omits_pinned_version(repo, linux_lts):
    linux_lts.files[LINUX_LTS_SUMS] = linux_lts_sums([
        (sha(b"12"), "linux-7.3.12.tar.xz"),
    ])
    with pytest.raises(track.TrackError, match="does not list the pinned 7.3.11"):
        newest("linux-lts", repo)


def test_linux_lts_cooldown_uses_last_modified_header(repo, linux_lts):
    from datetime import UTC, datetime

    tar_12 = linux_lts_url("7.3.12")
    sha_12 = linux_lts.asset(tar_12)
    linux_lts.headers[tar_12] = {"Last-Modified": "Mon, 21 Dec 2026 12:00:00 GMT"}
    linux_lts.files[LINUX_LTS_SUMS] = linux_lts_sums([
        (LINUX_LTS_PIN, "linux-7.3.11.tar.xz"),
        (sha_12, "linux-7.3.12.tar.xz"),
    ])
    now = datetime(2026, 12, 23, 12, 0, 0, tzinfo=UTC)
    latest, cooling = track.select_newest(track.COMPONENTS["linux-lts"], track.Tree(repo), min_age_days=5, now=now)
    assert latest == "7.3.11" and cooling == [("7.3.12", 2.0)]


def test_linux_lts_apply_updates_version_and_sha256_in_include(repo, linux_lts, tmp_path):
    tar_12 = linux_lts_url("7.3.12")
    sha_12 = linux_lts.asset(tar_12)
    linux_lts.files[LINUX_LTS_SUMS] = linux_lts_sums([
        (LINUX_LTS_PIN, "linux-7.3.11.tar.xz"),
        (sha_12, "linux-7.3.12.tar.xz"),
    ])
    body = tmp_path / "body.md"
    before = snapshot(repo, LINUX_LTS_FILES)

    assert track.main(["apply", "linux-lts", "--summary", str(body)], root=repo) == 0

    assert changed_lines(before, repo) == {
        LINUX_LTS_INCLUDE: [
            ('  linux-lts-version: "7.3.11"', '  linux-lts-version: "7.3.12"'),
            (f'  linux-lts-sha256: "{LINUX_LTS_PIN}"', f'  linux-lts-sha256: "{sha_12}"'),
        ],
    }
    text = body.read_text(encoding="utf-8")
    assert "Patch release of **linux-lts** in the pinned `7.3` series: `7.3.11` → `7.3.12`." in text
    assert f"Release notes: {LINUX_LTS_DIR}ChangeLog-7.3.12" in text
    assert f"- {LINUX_LTS_SUMS}" in text
    assert "a new LTS branch is a deliberate decision." in text


def test_linux_lts_tampered_tarball_writes_nothing(repo, linux_lts, capsys):
    tar_12 = linux_lts_url("7.3.12")
    sha_12 = linux_lts.asset(tar_12)
    linux_lts.files[tar_12] = b"tampered"
    linux_lts.files[LINUX_LTS_SUMS] = linux_lts_sums([
        (LINUX_LTS_PIN, "linux-7.3.11.tar.xz"),
        (sha_12, "linux-7.3.12.tar.xz"),
    ])
    before = snapshot(repo, LINUX_LTS_FILES)

    assert track.main(["apply", "linux-lts"], root=repo) == 1

    assert snapshot(repo, LINUX_LTS_FILES) == before
    assert f"{tar_12} hashes to {sha(b'tampered')}" in capsys.readouterr().err


def test_linux_lts_pins_requires_one_matching_source(repo, linux_lts):
    bst = repo / LINUX_LTS_ELEMENT
    bst.write_text(bst.read_text(encoding="utf-8") + """- kind: tar
  url: kernel_pub:linux/kernel/v7.x/linux-%{linux-lts-version}.tar.xz
  ref: "%{linux-lts-sha256}"
""", encoding="utf-8")
    with pytest.raises(track.TrackError, match="expected one source url with %{linux-lts-version}, found 2"):
        track.COMPONENTS["linux-lts"].pins(track.Tree(repo))


def test_real_linux_lts_element_pins_include_atom():
    tree = track.Tree(ROOT)
    component = track.COMPONENTS["linux-lts"]
    version = component.current(tree)
    (pin,) = component.pins(tree)
    assert pin.path == LINUX_LTS_INCLUDE
    assert pin.key == "linux-lts-sha256"
    assert pin.url == linux_lts_url(version)
    major = version.split(".", 1)[0]
    assert pin.sums == f"https://www.kernel.org/pub/linux/kernel/v{major}.x/sha256sums.asc"
    assert "%{linux-lts-sha256}" in tree[LINUX_LTS_ELEMENT]


@pytest.mark.parametrize(("name", "tags", "expected"), [
    ("intel-ucode", ["microcode-20990101", "microcode-20990102-rev1", "microcode-20990103a"], "20990101"),
    ("amd-smi", ["rocm-7.2.99", "rocm-7.2.100", "rocm-7.3.0", "rocm-test-09212024", "therock-7.2.101"], "7.2.100"),
    ("libdrm-amdgpu", ["libdrm-2.4.999", "libdrm-2.4.1000-rc1", "libdrm-2.5.0", "drm-2.4.1001"], "2.4.999"),
])
def test_archive_tags_filter_releases_and_respect_cooldown(monkeypatch, name, tags, expected):
    from datetime import UTC, datetime

    component = track.COMPONENTS[name]
    tree = track.Tree(ROOT)
    # Keep the test series independent of future pin bumps.
    component.set_version(tree, {"intel-ucode": "20981231", "amd-smi": "7.2.4", "libdrm-amdgpu": "2.4.134"}[name])
    refs = {f"refs/tags/{tag}": "a" * 40 for tag in tags}
    monkeypatch.setattr(track, "_remote_refs", lambda url, pattern: refs)
    published = datetime(2099, 1, 1, tzinfo=UTC)
    monkeypatch.setattr(track, "_head_last_modified", lambda url: (True, published if not component.repo else None))
    monkeypatch.setattr(component, "release_date", lambda version: published)

    assert track.newest(component, tree) == expected
    latest, cooling = track.select_newest(component, tree, 5, datetime(2099, 1, 3, tzinfo=UTC))
    assert latest == component.current(tree)
    assert (expected, 2.0) in cooling
    latest, _ = track.select_newest(component, tree, 5, datetime(2099, 1, 6, tzinfo=UTC))
    assert latest == expected


def test_archive_updates_hash_buildstream_urls_and_preserve_shared_include(tmp_path, monkeypatch):
    updates = {
        "intel-ucode": ("20990101", "https://github.com/intel/Intel-Linux-Processor-Microcode-Data-Files/"
                                    "archive/refs/tags/microcode-20990101.tar.gz"),
        "amd-smi": ("7.2.99", "https://github.com/ROCm/amdsmi/archive/refs/tags/rocm-7.2.99.tar.gz"),
        "libdrm-amdgpu": ("2.4.999", "https://dri.freedesktop.org/libdrm/libdrm-2.4.999.tar.xz"),
    }
    for name in updates:
        component = track.COMPONENTS[name]
        for path in ("include/aliases.yml", component.include, component.element):
            (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / path).write_bytes((ROOT / path).read_bytes())

    monkeypatch.setattr(track, "_remote_refs", lambda url, ref, peeled: {ref: "a" * 40})
    monkeypatch.setattr(track, "_download_sha256", lambda url: sha(url.encode()))
    for name, (version, _url) in updates.items():
        result = track.apply(tmp_path, name, version)
        assert result.files == [track.COMPONENTS[name].include]
        assert "no separate checksum" in track.summary(result)

    tree = track.Tree(tmp_path)
    for name, (version, url) in updates.items():
        component = track.COMPONENTS[name]
        assert component.current(tree) == version
        (pin,) = component.pins(tree)
        assert pin.url == url
        assert track.read_pin(tree, pin) == sha(url.encode())
        assert f"ref: '%{{{pin.key}}}'" in tree[component.element]

    def unavailable(url):
        raise track.NotFound(url)

    monkeypatch.setattr(track, "_download_sha256", unavailable)
    before = (tmp_path / component.include).read_bytes()
    with pytest.raises(track.NotFound):
        track.apply(tmp_path, "libdrm-amdgpu", "2.4.1000")
    assert (tmp_path / component.include).read_bytes() == before
