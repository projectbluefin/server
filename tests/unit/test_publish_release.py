"""Behavior of scripts/publish-release.sh, the one publish path build.yml runs
on main (release) and on pull requests (release-dry-run)."""


import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "publish-release.sh"
IMAGE_SIZES = ROOT / "scripts" / "ci" / "image-sizes.py"
VERSION = "26.09.7"
SIZE_REPORT = f"bluefin-server_{VERSION}.size.json"
UUID_A = "d3107d37-a9da-32cf-3c19-49fa3b0cb1df"
UUID_B = "7c6a26c3-2990-8ab6-966f-1e38b85bcd4e"
SPDX = {
    "spdxVersion": "SPDX-2.3",
    "creationInfo": {"created": "2026-09-28T00:00:00Z"},
    "packages": [{"SPDXID": "SPDXRef-a-0", "name": "systemd", "versionInfo": "260"}],
}

pytestmark = pytest.mark.skipif(shutil.which("gpg") is None, reason="needs gpg")


def release_files(version: str) -> list[str]:
    return [
        f"bluefin-server_{version}.raw",
        f"bluefin-server_{version}_{UUID_A}.usr.raw",
        f"bluefin-server_{version}_{UUID_B}.usr-verity.raw",
        f"bluefin-server-{version}.efi",
        f"bluefin-server_mainline-{version}.efi",
        f"bluefin-server-netboot_{version}.efi",
        f"bluefin-server-netboot-mainline_{version}.efi",
        f"bluefin-server-netboot_{version}.esp.raw",
        f"bluefin-server-installer_{version}.raw",
        f"bluefin-server_{version}.spdx.json",
        f"zfs_{version}.raw.zst",
        f"drbd_{version}.raw.zst",
        f"kubestellar_{version}.raw.zst",
        f"kubeadm_{version}.raw.zst",
        f"homelab_{version}.raw.zst",
        f"argo-workflows_{version}.raw.zst",
        f"mcp_{version}.raw.zst",
        f"podman_{version}.raw.zst",
        f"docker_{version}.raw.zst",
        f"nspawn-org_{version}.raw.zst",
        f"tailscale_{version}.raw.zst",
        f"netbird_{version}.raw.zst",
        f"amd-gpu_{version}.raw.zst",
        f"firmware-server-nic_{version}.raw.zst",
        f"intel-gpu_{version}.raw.zst",
        "home-server.bu",
        "home-server-cluster.bu",
        f"nvidia-open-595_{version}.raw.zst",
        f"nvidia-open-620_{version}.raw.zst",
        "k0s-1.36.4-k0s.0.raw.zst",
        "nvidia-container-toolkit-1.20.1.raw.zst",
        *(f"{t}.{ext}" for t in HOMELAB_TEMPLATES for ext in ("bu", "ign")),
    ]


HOMELAB_TEMPLATES = (
    "homelab-control-plane",
    "homelab-node",
    "homelab-k0s-control-plane",
    "homelab-k0s-node",
)


class Signer:
    def __init__(self, home: Path) -> None:
        self.env = {**os.environ, "GNUPGHOME": str(home)}
        home.chmod(0o700)
        self.gpg("--quick-gen-key", "Test Release <release@example.invalid>", "ed25519", "sign", "never")
        self.keyring = home / "import-pubring.pgp"
        self.gpg("--output", str(self.keyring), "--export", "release@example.invalid")

    def gpg(self, *args: str) -> None:
        subprocess.run(
            ["gpg", "--batch", "--quiet", "--yes", "--pinentry-mode", "loopback", "--passphrase", "", *args],
            env=self.env,
            check=True,
            capture_output=True,
        )

    def sign(self, sums: Path) -> None:
        self.gpg("--detach-sign", "--output", f"{sums}.gpg", str(sums))

    def close(self) -> None:
        subprocess.run(["gpgconf", "--kill", "all"], env=self.env, check=False, capture_output=True)


@pytest.fixture(scope="module")
def signers():
    homes = [Path(tempfile.mkdtemp(prefix="gpg", dir="/tmp")) for _ in range(2)]
    made = [Signer(home) for home in homes]
    yield made
    for signer, home in zip(made, homes, strict=True):
        signer.close()
        shutil.rmtree(home, ignore_errors=True)


def write_sums(release: Path, names: list[str]) -> None:
    lines = [f"{hashlib.sha256((release / n).read_bytes()).hexdigest()} *{n}\n" for n in names]
    (release / "SHA256SUMS").write_text("".join(lines))


@pytest.fixture
def release(tmp_path: Path, signers) -> Path:
    out = tmp_path / "diskless"
    out.mkdir()
    names = release_files(VERSION)
    for name in names:
        (out / name).write_text(f"content of {name}\n")
    (out / f"bluefin-server_{VERSION}.spdx.json").write_text(json.dumps(SPDX))
    (out / "efi-keys").mkdir()
    (out / "efi-keys" / "db.auth").write_text("not published\n")
    write_sums(out, names)
    signers[0].sign(out / "SHA256SUMS")
    return out


def run(*args: str, cwd: Path | None = None, tmp: Path | None = None) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "GITHUB_SHA": "0" * 40}
    env.pop("GITHUB_OUTPUT", None)
    if tmp is not None:
        env["RUNNER_TEMP"] = str(tmp)
    return subprocess.run(["bash", str(SCRIPT), *args], cwd=cwd, env=env, capture_output=True, text=True)


def verify(release: Path, keyring: Path, version: str = VERSION) -> subprocess.CompletedProcess[str]:
    return run("verify", str(release), version, str(keyring), tmp=release.parent)


def test_complete_release_set_verifies(release: Path, signers) -> None:
    result = verify(release, signers[0].keyring)
    assert result.returncode == 0, result.stderr
    subjects = release.parent / f"release-subjects-{VERSION}.sha256"
    assert f"subjects={subjects}" in result.stdout
    names = sorted(line.split("  ", 1)[1] for line in subjects.read_text().splitlines())
    assert names == sorted([*release_files(VERSION), "SHA256SUMS", "SHA256SUMS.gpg"])


def test_missing_file_is_refused(release: Path, signers) -> None:
    (release / f"zfs_{VERSION}.raw.zst").unlink()
    result = verify(release, signers[0].keyring)
    assert result.returncode != 0
    assert f"listed in SHA256SUMS but missing: zfs_{VERSION}.raw.zst" in result.stderr


def test_bad_checksum_is_refused(release: Path, signers) -> None:
    (release / f"bluefin-server_{VERSION}.raw").write_text("tampered\n")
    result = verify(release, signers[0].keyring)
    assert result.returncode != 0
    assert "checksum mismatch" in result.stderr


def test_rehashed_unsigned_manifest_is_refused(release: Path, signers) -> None:
    (release / f"bluefin-server_{VERSION}.raw").write_text("tampered\n")
    write_sums(release, release_files(VERSION))
    result = verify(release, signers[0].keyring)
    assert result.returncode != 0
    assert "SHA256SUMS.gpg does not verify" in result.stderr


def test_signature_from_another_key_is_refused(release: Path, signers) -> None:
    signers[1].sign(release / "SHA256SUMS")
    result = verify(release, signers[0].keyring)
    assert result.returncode != 0
    assert "SHA256SUMS.gpg does not verify" in result.stderr


def test_version_mismatch_is_refused(release: Path, signers) -> None:
    result = verify(release, signers[0].keyring, version="26.09.8")
    assert result.returncode != 0
    assert "is not a file of release 26.09.8" in result.stderr


def test_file_of_another_version_is_refused(release: Path, signers) -> None:
    names = release_files(VERSION)
    old = f"kubeadm_{VERSION}.raw.zst"
    new = "kubeadm_26.09.6.raw.zst"
    (release / old).rename(release / new)
    write_sums(release, [new if n == old else n for n in names])
    signers[0].sign(release / "SHA256SUMS")
    result = verify(release, signers[0].keyring)
    assert result.returncode != 0
    assert f"{new} is not a file of release {VERSION}" in result.stderr


def test_missing_artifact_kind_is_refused(release: Path, signers) -> None:
    names = [n for n in release_files(VERSION) if not n.endswith(".spdx.json")]
    (release / f"bluefin-server_{VERSION}.spdx.json").unlink()
    write_sums(release, names)
    signers[0].sign(release / "SHA256SUMS")
    result = verify(release, signers[0].keyring)
    assert result.returncode != 0
    assert "needs exactly one file matching bluefin-server_26\\.09\\.7\\.spdx\\.json, found 0" in result.stderr


def test_missing_mainline_uki_is_refused_by_default(release: Path, signers) -> None:
    drop = f"bluefin-server_mainline-{VERSION}.efi"
    names = [n for n in release_files(VERSION) if n != drop]
    (release / drop).unlink()
    write_sums(release, names)
    signers[0].sign(release / "SHA256SUMS")
    result = verify(release, signers[0].keyring)
    assert result.returncode != 0
    assert "needs exactly one file matching bluefin-server_mainline-26\\.09\\.7\\.efi, found 0" in result.stderr


def test_existing_mode_accepts_previous_release_without_mainline_ukis(release: Path, signers) -> None:
    dropped = {
        f"bluefin-server_mainline-{VERSION}.efi",
        f"bluefin-server-netboot-mainline_{VERSION}.efi",
    }
    names = [n for n in release_files(VERSION) if n not in dropped]
    for name in dropped:
        (release / name).unlink()
    write_sums(release, names)
    signers[0].sign(release / "SHA256SUMS")
    result = run("verify", str(release), VERSION, str(signers[0].keyring), "--existing", tmp=release.parent)
    assert result.returncode == 0, result.stderr


def test_existing_mode_still_enforces_integrity_and_signature(release: Path, signers) -> None:
    # Bad signature
    signers[1].sign(release / "SHA256SUMS")
    res = run("verify", str(release), VERSION, str(signers[0].keyring), "--existing", tmp=release.parent)
    assert res.returncode != 0 and "SHA256SUMS.gpg does not verify" in res.stderr
    # Restore signature, test unsigned extra file
    signers[0].sign(release / "SHA256SUMS")
    extra = release / "extra.bin"
    extra.write_text("rogue\n")
    res = run("verify", str(release), VERSION, str(signers[0].keyring), "--existing", tmp=release.parent)
    assert res.returncode != 0 and "not covered by SHA256SUMS: extra.bin" in res.stderr
    extra.unlink()
    # Bad checksum
    raw = release / f"bluefin-server_{VERSION}.raw"
    orig = raw.read_bytes()
    raw.write_text("tampered\n")
    res = run("verify", str(release), VERSION, str(signers[0].keyring), "--existing", tmp=release.parent)
    assert res.returncode != 0 and "checksum mismatch" in res.stderr
    raw.write_bytes(orig)
    # Missing listed file
    zfs = release / f"zfs_{VERSION}.raw.zst"
    zfs.unlink()
    res = run("verify", str(release), VERSION, str(signers[0].keyring), "--existing", tmp=release.parent)
    assert res.returncode != 0 and f"listed in SHA256SUMS but missing: zfs_{VERSION}.raw.zst" in res.stderr


@pytest.mark.parametrize(
    "broken",
    [{"creationInfo": {}}, {"packages": [*SPDX["packages"], *SPDX["packages"]]}, {"spdxVersion": "SPDX-2.2"}],
    ids=["no-created", "duplicate-spdxid", "wrong-version"],
)
def test_invalid_sbom_is_refused(release: Path, signers, broken: dict) -> None:
    sbom = release / f"bluefin-server_{VERSION}.spdx.json"
    sbom.write_text(json.dumps({**SPDX, **broken}))
    write_sums(release, release_files(VERSION))
    signers[0].sign(release / "SHA256SUMS")
    result = verify(release, signers[0].keyring)
    assert result.returncode != 0
    assert "is not an SPDX 2.3 document" in result.stderr


def test_unsigned_top_level_file_is_refused(release: Path, signers) -> None:
    (release / "dogfood-serial.log").write_text("local leftovers\n")
    result = verify(release, signers[0].keyring)
    assert result.returncode != 0
    assert "not covered by SHA256SUMS: dogfood-serial.log" in result.stderr


def add_size_report(release: Path, version: str = VERSION) -> Path:
    """image-check's report, which release and release-dry-run download into the set."""
    report = release / SIZE_REPORT
    report.write_text(json.dumps({
        "baseline": "26.09.6",
        "commit": "0" * 40,
        "delta": {"usr_raw": 7 * 2**20},
        "image_version": version,
        "metrics": {"usr_raw": 107 * 2**20, "zfs_sysext_raw_zst": 3 * 2**20},
    }))
    return report


def test_size_report_is_published_unsigned(release: Path, signers) -> None:
    report = add_size_report(release)
    result = verify(release, signers[0].keyring)
    assert result.returncode == 0, result.stderr
    assert SIZE_REPORT not in (release / "SHA256SUMS").read_text()
    subjects = (release.parent / f"release-subjects-{VERSION}.sha256").read_text().splitlines()
    assert sorted(line.split("  ", 1)[1] for line in subjects) == sorted(
        [*release_files(VERSION), "SHA256SUMS", "SHA256SUMS.gpg", SIZE_REPORT]
    )
    assert f"{hashlib.sha256(report.read_bytes()).hexdigest()}  {SIZE_REPORT}" in subjects


def test_size_report_of_another_version_is_refused(release: Path, signers) -> None:
    add_size_report(release, version="26.09.6")
    result = verify(release, signers[0].keyring)
    assert result.returncode != 0
    assert f"{SIZE_REPORT} is not a size report of {VERSION}" in result.stderr


def test_size_report_named_for_another_version_is_refused(release: Path, signers) -> None:
    (release / "bluefin-server_26.09.6.size.json").write_text("{}")
    result = verify(release, signers[0].keyring)
    assert result.returncode != 0
    assert "not covered by SHA256SUMS: bluefin-server_26.09.6.size.json" in result.stderr


FAKE_GH_RELEASES = """#!/usr/bin/env python3
# A gh with GitHub's release state: $GH_STATE holds the releases (tag ->
# {draft, assets: {name: sha256}}), $GH_CALLS every call. $GH_TAGS are
# releases published before the test. Knobs: GH_LIST_FAILS, GH_UPLOAD_FAILS=N
# (the first N uploads fail), GH_UPLOAD_CORRUPT (an asset arrives altered),
# GH_PUBLISH_FAILS (publishing always fails).
import hashlib, json, os, re, sys
args = sys.argv[1:]
with open(os.environ["GH_CALLS"], "a") as calls:
    calls.write(json.dumps(args) + "\\n")
state_file = os.environ["GH_STATE"]
state = json.load(open(state_file)) if os.path.exists(state_file) else {"releases": {}, "uploads": 0}

def save():
    json.dump(state, open(state_file, "w"))

def flag(name):
    return args[args.index(name) + 1] if name in args else None

cmd = args[:2]
if cmd == ["release", "list"]:
    if os.environ.get("GH_LIST_FAILS"):
        sys.exit(1)
    jq = flag("--jq") or ""
    match = re.search(r'tagName == "([^"]+)"', jq)
    if match:
        rel = state["releases"].get(match.group(1))
        if rel:
            print("draft" if rel["draft"] else "published")
        elif match.group(1) in os.environ.get("GH_TAGS", "").split():
            print("published")
    else:
        tags = os.environ.get("GH_TAGS", "").split()
        tags += [t for t, r in state["releases"].items() if not r["draft"]]
        print("\\n".join(tags))
elif cmd == ["release", "create"]:
    tag = args[2]
    if tag in state["releases"] and not state["releases"][tag]["draft"]:
        sys.exit("a release with the same tag name already exists: " + tag)
    state["releases"][tag] = {"draft": "--draft" in args, "assets": {}}
    save()
    print("https://github.com/example/server/releases/tag/untagged-1")
elif cmd == ["release", "upload"]:
    tag = args[2]
    state["uploads"] += 1
    if state["uploads"] <= int(os.environ.get("GH_UPLOAD_FAILS", "0")):
        save()
        sys.exit("HTTP 502: Bad Gateway")
    rest = args[3:]
    names = []
    while rest:
        word = rest.pop(0)
        if word == "--repo":
            rest.pop(0)
        elif not word.startswith("--"):
            names.append(word)
    for name in names:
        data = open(name, "rb").read()
        if os.environ.get("GH_UPLOAD_CORRUPT") and name.endswith("SHA256SUMS.gpg"):
            data += b"x"
        state["releases"][tag]["assets"][os.path.basename(name)] = hashlib.sha256(data).hexdigest()
    save()
elif cmd == ["release", "view"]:
    for name, digest in state["releases"][args[2]]["assets"].items():
        print(digest + " " + name)
elif cmd == ["release", "edit"]:
    if "--draft=false" in args:
        if os.environ.get("GH_PUBLISH_FAILS"):
            sys.exit("HTTP 502: Bad Gateway")
        state["releases"][args[2]]["draft"] = False
    save()
elif cmd == ["release", "delete"]:
    state["releases"].pop(args[2], None)
    save()
elif args[0] == "api" and "/compare/" in args[1]:
    print(os.environ.get("GH_COMMITS", "[]"))
else:
    sys.exit("fake gh: unsupported " + repr(args))
"""


@pytest.fixture
def fake_gh(tmp_path: Path, monkeypatch) -> Path:
    """A gh with GitHub's release state; returns the file of recorded calls."""
    bin_dir = tmp_path / "gh-bin"
    bin_dir.mkdir()
    (bin_dir / "gh").write_text(FAKE_GH_RELEASES)
    (bin_dir / "gh").chmod(0o755)
    calls = tmp_path / "gh-calls"
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setenv("GH_CALLS", str(calls))
    monkeypatch.setenv("GH_STATE", str(tmp_path / "gh-state.json"))
    monkeypatch.setenv("GH_TAGS", "")
    monkeypatch.setenv("RETRY_DELAY", "0")
    monkeypatch.setenv("GITHUB_REPOSITORY", "example/server")
    monkeypatch.setenv("GITHUB_SERVER_URL", "https://github.com")
    for knob in ("GH_LIST_FAILS", "GH_UPLOAD_FAILS", "GH_UPLOAD_CORRUPT", "GH_PUBLISH_FAILS", "GH_COMMITS"):
        monkeypatch.delenv(knob, raising=False)
    return calls


@pytest.fixture
def gh_args(fake_gh: Path):
    """The arguments of `gh release create` and `gh release upload`, merged the
    way the single old create call had them: --notes then the asset paths."""
    def read() -> list[str]:
        create = release_calls(fake_gh, "create")[0]
        upload = release_calls(fake_gh, "upload")[0]
        return [*create, *[a for a in upload[3:] if a.startswith("/")]]
    return read


def gh_calls(calls: Path) -> list[list[str]]:
    return [json.loads(line) for line in calls.read_text().splitlines()] if calls.exists() else []


def release_calls(calls: Path, verb: str) -> list[list[str]]:
    return [c for c in gh_calls(calls) if c[:2] == ["release", verb]]


def test_dry_run_renders_the_three_gh_release_commands_for_top_level_files_only(release: Path, fake_gh: Path) -> None:
    result = run("release", str(release), VERSION, "--dry-run")
    assert result.returncode == 0, result.stderr
    create, upload, publish = result.stdout.splitlines()[-3:]
    assert create.startswith(f"gh release create v{VERSION} --repo example/server --draft --target {'0' * 40} ")
    assert upload.startswith(f"gh release upload v{VERSION} --repo example/server --clobber ")
    assert publish == f"gh release edit v{VERSION} --repo example/server --draft=false --latest "
    for name in [*release_files(VERSION), "SHA256SUMS", "SHA256SUMS.gpg"]:
        assert f"{release}/{name}" in upload
    assert "efi-keys" not in upload
    # Nothing was published, or even created.
    assert release_calls(fake_gh, "create") == [] and release_calls(fake_gh, "edit") == []


def test_release_notes_use_the_release_version_and_source(release: Path, tmp_path: Path, fake_gh: Path, gh_args) -> None:
    # Run outside the checkout to ensure the release text has no
    # working-directory dependency.
    result = run("release", str(release), VERSION, cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    args = gh_args()
    notes = args[args.index("--notes") + 1]
    assert notes.startswith("## Changelog\n")
    assert "## Resources\n" in notes
    assert "* **OCI**: `ghcr.io/example/bluefin-server:" + VERSION + "`" in notes
    assert f"`bluefin-server_{VERSION}.spdx.json` SBOM ([signature verification](https://github.com/example/server/blob/{'0' * 40}/docs/skills/systemd-sysupdate-verification.md))" in notes
    assert f"[USB installer](https://github.com/example/server/blob/{'0' * 40}/docs/skills/usb-installer.md)" in notes
    assert "## Install from a USB stick" not in notes
    assert "## Which asset do I need?" not in notes
    assert "<details>" not in notes
    assert "${" not in notes
    assert args[args.index("--notes") + 2:] == [
        str(release / name)
        for name in sorted([*release_files(VERSION), "SHA256SUMS", "SHA256SUMS.gpg"])
    ]


def test_release_notes_end_with_the_size_table(release: Path, tmp_path: Path, fake_gh: Path, gh_args) -> None:
    report = add_size_report(release)
    result = run("release", str(release), VERSION, cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    args = gh_args()
    notes = args[args.index("--notes") + 1]
    table = subprocess.run(
        ["python3", str(IMAGE_SIZES), "--render", str(report)], capture_output=True, text=True, check=True
    ).stdout
    assert "| `usr_raw` | 107.0 MiB | **+7.0 MiB (+7.0%)** |" in table
    assert "* **Image sizes**: /usr 107.0 MiB (+7.0 MiB (+7.0%))" in notes
    head, details = notes.split("\n\n<details>\n", 1)
    assert head.endswith("homelab-profile.md)")
    assert details == (
        "<summary>Image & sysext sizes (vs 26.09.6)</summary>\n\n"
        f"Measured by CI; `{SIZE_REPORT}` has the exact bytes (informational, not covered by `SHA256SUMS`).\n\n"
        f"{table.rstrip()}\n"
        "</details>"
    )
    assert str(report) in args[args.index("--notes") + 2:]


def test_release_notes_include_grouped_changelog_from_previous_tag(
    release: Path, tmp_path: Path, fake_gh: Path, gh_args, monkeypatch
) -> None:
    commits = [
        {"sha": "1111111aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "commit": {"message": "feat(boot): add thing\n\nbody"}},
        {"sha": "2222222bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", "commit": {"message": "chore(deps): bump foo (#12)"}},
    ]
    monkeypatch.setenv("GH_TAGS", "v26.09.6 v26.09.12")
    monkeypatch.setenv("GH_COMMITS", json.dumps(commits))
    result = run("release", str(release), VERSION, cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    args = gh_args()
    notes = args[args.index("--notes") + 1]
    assert "### Features\n* [`1111111`](https://github.com/example/server/commit/1111111aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa) feat(boot): add thing" in notes
    assert "### Dependencies\n* [`2222222`](https://github.com/example/server/commit/2222222bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb) chore(deps): bump foo (#12)" in notes
    assert f"**Full Changelog**: https://github.com/example/server/compare/v26.09.6...v{VERSION}" in notes


@pytest.mark.parametrize(
    ("published", "flag"),
    [
        ("", "--latest"),
        ("v26.09.6 v26.08.30 v0.9 not-a-version", "--latest"),
        # 26.09.12 is newer than 26.09.7 under sort -V (and strverscmp), not as text.
        ("v26.09.12 v26.09.6", "--latest=false"),
        ("v26.10.1", "--latest=false"),
    ],
    # "Same version" is not a case here: a published release of this very
    # version is refused before anything is created (test_a_published_version_is_never_touched).
    ids=["first", "newest", "older-by-run", "older-by-month"],
)
def test_release_is_marked_latest_only_when_newest(release: Path, fake_gh: Path, monkeypatch, published: str, flag: str) -> None:
    monkeypatch.setenv("GH_TAGS", published)
    result = run("release", str(release), VERSION)
    assert result.returncode == 0, result.stderr
    assert gh_calls(fake_gh)[0][:7] == ["release", "list", "--repo", "example/server", "--exclude-drafts", "--exclude-pre-releases", "--limit"]
    create = release_calls(fake_gh, "create")[0]
    assert create[:9] == ["release", "create", f"v{VERSION}", "--repo", "example/server", "--draft", "--target", "0" * 40, "--title"]
    # Published last, and that is where "Latest" is decided.
    assert release_calls(fake_gh, "edit") == [["release", "edit", f"v{VERSION}", "--repo", "example/server", "--draft=false", flag]]
    assert ("::notice title=Not the latest release::" in result.stdout) == (flag == "--latest=false")


def test_release_stops_when_the_releases_cannot_be_listed(release: Path, fake_gh: Path, monkeypatch) -> None:
    monkeypatch.setenv("GH_LIST_FAILS", "1")
    result = run("release", str(release), VERSION)
    assert result.returncode != 0
    assert "cannot list the releases of" in result.stderr
    assert [json.loads(line)[:2] for line in fake_gh.read_text().splitlines()] == [["release", "list"]]


def test_release_is_created_as_a_draft_and_published_only_after_the_assets_check_out(release: Path, fake_gh: Path) -> None:
    result = run("release", str(release), VERSION)
    assert result.returncode == 0, result.stderr
    verbs = [c[1] for c in gh_calls(fake_gh) if c[0] == "release"]
    assert verbs == ["list", "list", "create", "upload", "view", "edit"]
    state = json.loads((fake_gh.parent / "gh-state.json").read_text())
    assert state["releases"][f"v{VERSION}"]["draft"] is False


def test_a_failed_upload_is_retried_and_the_release_still_publishes(release: Path, fake_gh: Path, monkeypatch) -> None:
    monkeypatch.setenv("GH_UPLOAD_FAILS", "2")
    result = run("release", str(release), VERSION)
    assert result.returncode == 0, result.stderr
    assert len(release_calls(fake_gh, "upload")) == 3
    assert len(release_calls(fake_gh, "create")) == 1
    assert result.stderr.count("Retrying") == 2


def test_an_upload_that_keeps_failing_leaves_an_unpublished_draft(release: Path, fake_gh: Path, monkeypatch) -> None:
    monkeypatch.setenv("GH_UPLOAD_FAILS", "9")
    result = run("release", str(release), VERSION)
    assert result.returncode != 0
    assert "the draft is left unpublished" in result.stderr
    assert release_calls(fake_gh, "edit") == []
    state = json.loads((fake_gh.parent / "gh-state.json").read_text())
    assert state["releases"][f"v{VERSION}"]["draft"] is True


def test_an_asset_that_arrives_altered_is_never_published(release: Path, fake_gh: Path, monkeypatch) -> None:
    monkeypatch.setenv("GH_UPLOAD_CORRUPT", "1")
    result = run("release", str(release), VERSION)
    assert result.returncode != 0
    assert "do not match the verified release set" in result.stderr
    assert release_calls(fake_gh, "edit") == []


def test_a_rerun_replaces_the_draft_an_earlier_attempt_left(release: Path, fake_gh: Path, monkeypatch) -> None:
    monkeypatch.setenv("GH_UPLOAD_FAILS", "9")
    assert run("release", str(release), VERSION).returncode != 0
    monkeypatch.delenv("GH_UPLOAD_FAILS")
    result = run("release", str(release), VERSION)
    assert result.returncode == 0, result.stderr
    assert len(release_calls(fake_gh, "delete")) == 1
    state = json.loads((fake_gh.parent / "gh-state.json").read_text())
    assert state["releases"][f"v{VERSION}"]["draft"] is False


def test_a_published_version_is_never_touched(release: Path, fake_gh: Path, monkeypatch) -> None:
    monkeypatch.setenv("GH_TAGS", f"v{VERSION}")
    result = run("release", str(release), VERSION)
    assert result.returncode != 0
    assert "already published" in result.stderr
    for verb in ("create", "upload", "edit", "delete"):
        assert release_calls(fake_gh, verb) == [], verb


def test_a_failed_publish_step_is_retried(release: Path, fake_gh: Path, monkeypatch) -> None:
    monkeypatch.setenv("GH_PUBLISH_FAILS", "1")
    result = run("release", str(release), VERSION)
    assert result.returncode != 0
    assert len(release_calls(fake_gh, "edit")) == 3
    assert "publishing" in result.stderr and "left unpublished" in result.stderr


# An in-memory OCI registry: enough of `oras push`, `resolve` and
# `manifest fetch` for publish-release.sh oci.
FAKE_ORAS = r'''#!/usr/bin/env python3
import hashlib, json, os, sys
with open(os.environ["ORAS_CALLS"], "a") as calls:
    calls.write(" ".join(sys.argv[1:]) + "\n")
with open(os.environ["ORAS_STATE"]) as f:
    state = json.load(f)
args = [a for a in sys.argv[1:] if a != "--plain-http"]

def lookup(ref):
    if os.environ.get("ORAS_BROKEN"):
        sys.exit("Error: dial tcp: connection refused")
    digest = ref.split("@", 1)[1] if "@" in ref else state["tags"].get(ref.rsplit(":", 1)[1])
    if digest not in state["manifests"]:
        sys.exit(f'Error response from registry: failed to fetch the content of "{ref}": {ref}: not found')
    return digest

if args[0] == "push":
    i, annotations = 1, {}
    while args[i].startswith("--"):
        if args[i] == "--annotation":
            key, value = args[i + 1].split("=", 1)
            annotations[key] = value
        i += 2
    ref, files = args[i], args[i + 1:]
    layers = []
    for name in files:
        with open(name, "rb") as f:
            layers.append({"digest": "sha256:" + hashlib.sha256(f.read()).hexdigest(),
                           "annotations": {"org.opencontainers.image.title": name}})
    if os.environ.get("ORAS_CORRUPT"):
        layers[0]["digest"] = "sha256:" + "f" * 64
    manifest = {"annotations": annotations, "layers": layers}
    digest = "sha256:" + hashlib.sha256(json.dumps(manifest).encode()).hexdigest()
    state["manifests"][digest] = manifest
    for tag in ref.rsplit(":", 1)[1].split(","):
        state["tags"][tag] = digest
    with open(os.environ["ORAS_STATE"], "w") as f:
        json.dump(state, f)
elif args[0] == "resolve":
    if state.get("lag", 0) > 0:
        state["lag"] -= 1
        with open(os.environ["ORAS_STATE"], "w") as f:
            json.dump(state, f)
        sys.exit(f"Error response from registry: failed to resolve digest: {args[1]}: not found")
    print(lookup(args[1]))
elif args[:2] == ["manifest", "fetch"]:
    print(json.dumps(state["manifests"][lookup(args[2])]))
elif args[0] == "tag":
    state["tags"][args[2]] = lookup(args[1])
    with open(os.environ["ORAS_STATE"], "w") as f:
        json.dump(state, f)
else:
    sys.exit(f"fake oras: unsupported {args}")
'''

OCI_REF = "localhost:5000/bluefin-server"


def oci(release: Path, tmp_path: Path, latest: str | None, broken: bool = False, lag: int = 0, corrupt: bool = False) -> tuple[subprocess.CompletedProcess[str], dict, str]:
    bin_dir = tmp_path / "oras-bin"
    bin_dir.mkdir()
    (bin_dir / "oras").write_text(FAKE_ORAS)
    (bin_dir / "oras").chmod(0o755)
    state = {"tags": {}, "manifests": {}}
    if latest is not None:
        old = {"annotations": {"org.opencontainers.image.version": latest}, "layers": []}
        state = {"tags": {latest: "sha256:old", "latest": "sha256:old"}, "manifests": {"sha256:old": old}}
    files = {"state": tmp_path / "oras-state.json", "calls": tmp_path / "oras-calls"}
    state["lag"] = lag
    files["state"].write_text(json.dumps(state))
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "ORAS_STATE": str(files["state"]),
        "ORAS_CALLS": str(files["calls"]),
        "RETRY_DELAY": "0",
        "GITHUB_SHA": "0" * 40,
    }
    env.pop("GITHUB_OUTPUT", None)
    if broken:
        env["ORAS_BROKEN"] = "1"
    if corrupt:
        env["ORAS_CORRUPT"] = "1"
    result = subprocess.run(["bash", str(SCRIPT), "oci", str(release), VERSION, OCI_REF, "--plain-http"], env=env, capture_output=True, text=True)
    calls = files["calls"].read_text() if files["calls"].exists() else ""
    return result, json.loads(files["state"].read_text()), calls


@pytest.mark.parametrize("latest", [None, "26.09.6", "26.09.7", "26.08.30"], ids=["first", "older-by-run", "same", "older-by-month"])
def test_oci_moves_latest_to_a_newer_version(release: Path, tmp_path: Path, latest: str | None) -> None:
    result, state, _ = oci(release, tmp_path, latest)
    assert result.returncode == 0, result.stderr
    assert state["tags"]["latest"] == state["tags"][VERSION] != "sha256:old"
    assert "latest=true" in result.stdout.splitlines()


@pytest.mark.parametrize("latest", ["26.09.12", "26.10.1"], ids=["newer-by-run", "newer-by-month"])
def test_oci_never_moves_latest_backwards(release: Path, tmp_path: Path, latest: str) -> None:
    result, state, calls = oci(release, tmp_path, latest)
    assert result.returncode == 0, result.stderr
    assert state["tags"]["latest"] == "sha256:old"
    assert state["tags"][VERSION] not in ("sha256:old", None)
    assert f" {OCI_REF}:{VERSION} " in calls and f"{OCI_REF}:{VERSION},latest" not in calls
    assert f"::notice title=latest not moved::{OCI_REF}:latest stays at {latest}" in result.stdout
    assert "latest=false" in result.stdout.splitlines()


def test_oci_pushes_nothing_when_latest_cannot_be_read(release: Path, tmp_path: Path) -> None:
    result, state, calls = oci(release, tmp_path, "26.09.6", broken=True)
    assert result.returncode != 0
    assert f"cannot read {OCI_REF}:latest" in result.stderr
    assert "push" not in calls
    assert state["tags"]["latest"] == "sha256:old"


def test_oci_waits_for_a_pushed_tag_to_become_visible(release: Path, tmp_path: Path) -> None:
    result, state, calls = oci(release, tmp_path, None, lag=2)
    assert result.returncode == 0, result.stderr
    assert f"digest={state['tags'][VERSION]}" in result.stdout.splitlines()
    assert len([c for c in calls.splitlines() if c.startswith("push")]) == 1


def test_oci_fails_when_a_pushed_tag_never_becomes_visible(release: Path, tmp_path: Path) -> None:
    result, _, calls = oci(release, tmp_path, None, lag=99)
    assert result.returncode != 0
    assert f"{OCI_REF}:{VERSION} was pushed but cannot be resolved" in result.stderr
    assert len([c for c in calls.splitlines() if c.startswith("resolve")]) == 3


def test_oci_fails_when_the_registry_holds_an_altered_file(release: Path, tmp_path: Path) -> None:
    result, _, _ = oci(release, tmp_path, None, corrupt=True)
    assert result.returncode != 0
    assert f"does not match {release}" in result.stderr
    assert "digest=" not in result.stdout


def test_oci_carries_the_size_report(release: Path, tmp_path: Path) -> None:
    add_size_report(release)
    result, state, _ = oci(release, tmp_path, None)
    assert result.returncode == 0, result.stderr
    layers = state["manifests"][state["tags"][VERSION]]["layers"]
    assert SIZE_REPORT in {layer["annotations"]["org.opencontainers.image.title"] for layer in layers}


@pytest.mark.parametrize(("current", "moved"), [(None, True), ("26.09.6", True), ("26.09.12", False)])
def test_tag_channel_moves_only_forward(tmp_path: Path, current: str | None, moved: bool) -> None:
    (tmp_path / "oras").write_text(FAKE_ORAS)
    (tmp_path / "oras").chmod(0o755)
    versions = {"sha256:new": VERSION} | ({"sha256:old": current} if current else {})
    tags = {VERSION: "sha256:new"} | ({"testing": "sha256:old"} if current else {})
    manifests = {d: {"annotations": {"org.opencontainers.image.version": v}} for d, v in versions.items()}
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"tags": tags, "manifests": manifests}))
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "ORAS_STATE": str(state), "ORAS_CALLS": str(tmp_path / "calls")}
    env.pop("GITHUB_OUTPUT", None)
    result = subprocess.run(["bash", str(SCRIPT), "tag-channel", VERSION, OCI_REF, "testing", "--plain-http"], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert json.loads(state.read_text())["tags"]["testing"] == ("sha256:new" if moved else "sha256:old")
    assert f"moved={str(moved).lower()}" in result.stdout.splitlines()


def test_tag_channel_refuses_an_artifact_that_declares_another_version(tmp_path: Path) -> None:
    (tmp_path / "oras").write_text(FAKE_ORAS)
    (tmp_path / "oras").chmod(0o755)
    versions = {"sha256:new": "26.09.8", "sha256:old": "26.09.6"}
    manifests = {d: {"annotations": {"org.opencontainers.image.version": v}} for d, v in versions.items()}
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"tags": {VERSION: "sha256:new", "testing": "sha256:old"}, "manifests": manifests}))
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "ORAS_STATE": str(state), "ORAS_CALLS": str(tmp_path / "calls")}
    env.pop("GITHUB_OUTPUT", None)
    result = subprocess.run(["bash", str(SCRIPT), "tag-channel", VERSION, OCI_REF, "testing", "--plain-http"], env=env, capture_output=True, text=True)
    assert result.returncode != 0
    assert f"declares version '26.09.8', expected '{VERSION}'" in result.stderr
    assert json.loads(state.read_text())["tags"]["testing"] == "sha256:old"


WORKFLOW_REF = "projectbluefin/server/.github/workflows/build.yml@refs/heads/main"
FAKE_GH = """#!/bin/sh
printf '%s\\n' "$*" >> "$GH_CALLS"
[ -n "$GH_BLOB" ] || exit 1
echo "$GH_BLOB"
"""


@pytest.fixture
def checkout(tmp_path: Path) -> tuple[Path, str, str]:
    repo = tmp_path / "repo"
    (repo / ".github" / "workflows").mkdir(parents=True)
    (repo / ".github" / "workflows" / "build.yml").write_text("name: build\n")
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-qm", "build"], check=True)
    sha = subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    blob = subprocess.run([*git, "rev-parse", "HEAD:.github/workflows/build.yml"], check=True, capture_output=True, text=True).stdout.strip()
    return repo, sha, blob


def test_a_missing_homelab_template_is_refused(release: Path, signers) -> None:
    # The templates are release assets like the images: a set without one
    # must not publish, or releases/latest/download/<template> breaks.
    names = [n for n in release_files(VERSION) if n != "homelab-node.ign"]
    (release / "homelab-node.ign").unlink()
    write_sums(release, names)
    signers[0].sign(release / "SHA256SUMS")
    result = verify(release, signers[0].keyring)
    assert result.returncode != 0
    assert "homelab-node\\.ign" in result.stderr


def test_the_image_stages_and_signs_every_homelab_template() -> None:
    image = (ROOT / "elements" / "oci" / "bluefin-server-image.bst").read_text(encoding="utf-8")
    assert "location: /homelab-templates" in image
    assert 'install -m644 -t "%{install-root}" /homelab-templates/*.bu /homelab-templates/*.ign' in image
    assert re.search(r"sha256sum --binary .*\*\.bu \*\.ign > SHA256SUMS", image)
    templates = sorted(p.stem for p in (ROOT / "files" / "homelab" / "templates").glob("*.bu"))
    assert templates == sorted(HOMELAB_TEMPLATES)
    listed = re.search(r"for t in ([a-z0-9 -]+); do", SCRIPT.read_text(encoding="utf-8"))
    assert listed is not None and sorted(listed[1].split()) == templates


def test_promote_candidate_soak_avoids_starvation(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    out = tmp_path / "output"
    gh = bin_dir / "gh"
    gh.write_text(
        "#!/usr/bin/env bash\n"
        'case "$1 $2" in\n'
        '  "issue list") echo "${FAKE_ISSUES}" ;;\n'
        '  "release list")\n'
        '    if [[ "$*" == *"--exclude-pre-releases"* ]]; then echo "v26.12.90"; fi ;;\n'
        'esac\n'
    )
    gh.chmod(0o755)
    oras = bin_dir / "oras"
    # 26.12.100 is 72h old (eligible), 26.12.101 is 6h old (still soaking).
    oras.write_text(
        "#!/usr/bin/env bash\n"
        'case "$1 $2" in\n'
        '  "repo tags") printf "26.12.101\\n26.12.100\\n26.12.90\\ntesting\\nstable\\n" ;;\n'
        '  "manifest fetch")\n'
        '    case "$3" in\n'
        '      *:26.12.101) echo \'{"annotations":{"org.opencontainers.image.version":"26.12.101","org.opencontainers.image.created":"2026-12-23T15:00:00Z","org.opencontainers.image.revision":"1111111111111111111111111111111111111111"}}\' ;;\n'
        '      *:26.12.100) echo \'{"annotations":{"org.opencontainers.image.version":"26.12.100","org.opencontainers.image.created":"2026-12-20T21:00:00Z","org.opencontainers.image.revision":"2222222222222222222222222222222222222222"}}\' ;;\n'
        '    esac ;;\n'
        'esac\n'
    )
    oras.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "GH_REPO": "projectbluefin/server",
        "FAKE_ISSUES": "[]",
        # 2026-12-23T21:00:00Z
        "NOW_EPOCH": "1798059600",
        "GITHUB_OUTPUT": str(out),
    }
    res = subprocess.run(
        ["bash", str(SCRIPT), "promote-candidate", "--soak-hours", "48"],
        env=env, capture_output=True, text=True, check=False,
    )
    assert res.returncode == 0, res.stderr
    text = out.read_text()
    assert "promote=true\n" in text
    assert "version=26.12.100\n" in text
    assert "sha=2222222222222222222222222222222222222222\n" in text
    assert "previous_tag=v26.12.90\n" in text

    # Open promotion-hold issue blocks promotion.
    out.write_text("")
    env["FAKE_ISSUES"] = json.dumps([{"title": "Hold", "labels": [{"name": "promotion-hold"}]}])
    res = subprocess.run(
        ["bash", str(SCRIPT), "promote-candidate", "--soak-hours", "48"],
        env=env, capture_output=True, text=True, check=False,
    )
    assert res.returncode == 0, res.stderr
    assert out.read_text() == "promote=false\n"


def test_promote_candidate_reproducibility_hold_requires_workflow_author(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "gh.calls"
    out = tmp_path / "output"
    gh = bin_dir / "gh"
    gh.write_text(
        "#!/usr/bin/env bash\n"
        'echo "gh $*" >> "$CALLS"\n'
        'case "$1 $2" in\n'
        '  "issue list") echo "${FAKE_ISSUES}" ;;\n'
        '  "release list")\n'
        '    if [[ "$*" == *"--exclude-pre-releases"* ]]; then echo "v26.12.90"; fi ;;\n'
        'esac\n'
    )
    gh.chmod(0o755)
    oras = bin_dir / "oras"
    oras.write_text(
        "#!/usr/bin/env bash\n"
        'case "$1 $2" in\n'
        '  "repo tags") printf "26.12.100\\n26.12.90\\n" ;;\n'
        '  "manifest fetch") echo \'{"annotations":{"org.opencontainers.image.version":"26.12.100","org.opencontainers.image.created":"2026-12-20T21:00:00Z","org.opencontainers.image.revision":"2222222222222222222222222222222222222222"}}\' ;;\n'
        'esac\n'
    )
    oras.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "CALLS": str(calls),
        "GH_REPO": "projectbluefin/server",
        "NOW_EPOCH": "1798059600",
        "GITHUB_OUTPUT": str(out),
    }

    cases = [
        # Genuine workflow-opened tracking issue holds promotion.
        ({"title": "Reproducibility check failing", "labels": [], "author": {"login": "app/github-actions"}}, True),
        # Any other user opening the same title cannot pause promotion.
        ({"title": "Reproducibility check failing", "labels": [], "author": {"login": "someone"}}, False),
        # Deleted/null author also does not hold promotion.
        ({"title": "Reproducibility check failing", "labels": [], "author": None}, False),
        # Triager-applied promotion-hold label still holds regardless of author.
        ({"title": "Reproducibility check failing", "labels": [{"name": "promotion-hold"}], "author": {"login": "someone"}}, True),
    ]
    for issue, held in cases:
        out.write_text("")
        calls.write_text("")
        env["FAKE_ISSUES"] = json.dumps([issue])
        res = subprocess.run(
            ["bash", str(SCRIPT), "promote-candidate", "--soak-hours", "48"],
            env=env, capture_output=True, text=True, check=False,
        )
        assert res.returncode == 0, res.stderr
        assert "--json title,labels,author" in calls.read_text()
        if held:
            assert out.read_text() == "promote=false\n", (issue, out.read_text())
        else:
            assert "promote=true\n" in out.read_text(), (issue, out.read_text())
            assert "version=26.12.100\n" in out.read_text(), (issue, out.read_text())


def test_promote_stable_tags_digest_and_flips_release(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "calls"
    out = tmp_path / "output"
    digest = "sha256:" + "1" * 64
    (bin_dir / "gh").write_text(
        "#!/usr/bin/env bash\n"
        'echo "gh $*" >> "$CALLS"\n'
        'case "$1 $2" in\n'
        '  "release list")\n'
        '    if [[ "$*" == *"--exclude-pre-releases"* ]]; then echo "v26.12.90"; else echo "published"; fi ;;\n'
        'esac\n'
    )
    (bin_dir / "gh").chmod(0o755)
    (bin_dir / "oras").write_text(
        "#!/usr/bin/env bash\n"
        'echo "oras $*" >> "$CALLS"\n'
        'case "$1 $2" in\n'
        f'  "resolve "*) echo "{digest}" ;;\n'
        '  "manifest fetch")\n'
        '    if [[ "$*" == *"@sha256:"* ]]; then\n'
        '      echo \'{"annotations":{"org.opencontainers.image.version":"26.12.100"}}\'\n'
        '    else\n'
        '      echo \'{"annotations":{"org.opencontainers.image.version":"26.12.90"}}\'\n'
        '    fi ;;\n'
        'esac\n'
    )
    (bin_dir / "oras").chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "CALLS": str(calls),
        "GH_REPO": "projectbluefin/server",
        "GITHUB_OUTPUT": str(out),
    }
    res = subprocess.run(
        ["bash", str(SCRIPT), "promote-stable", "26.12.100", "ghcr.io/projectbluefin/bluefin-server"],
        env=env, capture_output=True, text=True, check=False,
    )
    assert res.returncode == 0, res.stderr
    lines = calls.read_text().splitlines()
    assert f"oras tag ghcr.io/projectbluefin/bluefin-server@{digest} stable" in lines
    assert f"oras tag ghcr.io/projectbluefin/bluefin-server@{digest} latest" in lines
    assert [line for line in lines if line.startswith("gh release edit ")] == [
        "gh release edit v26.12.100 --repo projectbluefin/server --prerelease=false --latest"
    ]
    assert out.read_text().splitlines() == [f"digest={digest}", "latest=--latest"]


def promote_stable(tmp_path: Path, channels: dict[str, str], declared: str = VERSION) -> tuple[subprocess.CompletedProcess[str], dict[str, str]]:
    """promote-stable VERSION, with each channel tag at its own older or newer
    version and the VERSION manifest declaring `declared`; returns the tags after it."""
    (tmp_path / "oras").write_text(FAKE_ORAS)
    (tmp_path / "oras").chmod(0o755)
    versions = {"sha256:new": declared} | {f"sha256:{tag}": version for tag, version in channels.items()}
    manifests = {d: {"annotations": {"org.opencontainers.image.version": v}} for d, v in versions.items()}
    tags = {VERSION: "sha256:new"} | {tag: f"sha256:{tag}" for tag in channels}
    state = tmp_path / "oras-state.json"
    state.write_text(json.dumps({"tags": tags, "manifests": manifests}))
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "ORAS_STATE": str(state), "ORAS_CALLS": str(tmp_path / "oras-calls")}
    for name in ("GH_REPO", "GITHUB_OUTPUT"):
        env.pop(name, None)
    result = subprocess.run(["bash", str(SCRIPT), "promote-stable", VERSION, OCI_REF, "--plain-http"], env=env, capture_output=True, text=True)
    return result, json.loads(state.read_text())["tags"]


@pytest.mark.parametrize(
    ("stable", "moved"),
    [("26.09.12", {"stable": False, "latest": False}), ("26.09.6", {"stable": True, "latest": False})],
    ids=["both-newer", "only-latest-newer"],
)
def test_promote_stable_never_moves_a_channel_backwards(
    tmp_path: Path, fake_gh: Path, monkeypatch, stable: str, moved: dict[str, bool]
) -> None:
    monkeypatch.setenv("GH_TAGS", f"v{VERSION} v26.09.12")
    result, tags = promote_stable(tmp_path, {"stable": stable, "latest": "26.09.12"})
    assert result.returncode == 0, result.stderr
    for channel, moves in moved.items():
        assert tags[channel] == ("sha256:new" if moves else f"sha256:{channel}"), channel
        assert (f"::notice title={channel} not moved::" in result.stdout) is not moves, channel
    (edit,) = release_calls(fake_gh, "edit")
    assert "--prerelease=false" in edit
    assert "--latest=false" in edit and "--latest" not in edit


@pytest.mark.parametrize("state", ["draft", "none"])
def test_promote_stable_creates_release_from_oci_when_missing(tmp_path: Path, fake_gh: Path, state: str) -> None:
    if state == "draft":
        releases = {f"v{VERSION}": {"draft": True, "assets": {}}}
        (tmp_path / "gh-state.json").write_text(json.dumps({"releases": releases, "uploads": 0}))
    # Verify promote-stable fails cleanly without an org.opencontainers.image.revision annotation
    # when the GitHub Release does not exist yet.
    result, tags = promote_stable(tmp_path, {"stable": "26.09.6", "latest": "26.09.6"})
    assert result.returncode != 0
    assert "has no org.opencontainers.image.revision annotation" in result.stderr
    assert (tags["stable"], tags["latest"]) == ("sha256:stable", "sha256:latest")
    assert release_calls(fake_gh, "edit") == []


def test_promote_stable_refuses_an_artifact_that_declares_another_version(tmp_path: Path, fake_gh: Path, monkeypatch) -> None:
    monkeypatch.setenv("GH_TAGS", f"v{VERSION}")
    result, tags = promote_stable(tmp_path, {"stable": "26.09.6", "latest": "26.09.6"}, declared="26.09.8")
    assert result.returncode != 0
    assert f"declares version '26.09.8', expected '{VERSION}'" in result.stderr
    assert (tags["stable"], tags["latest"]) == ("sha256:stable", "sha256:latest")
    assert release_calls(fake_gh, "edit") == []


def test_promote_candidate_finds_blockers_past_100_open_issues(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "calls"
    out = tmp_path / "output"
    (bin_dir / "gh").write_text(
        "#!/usr/bin/env bash\n"
        'echo "gh $*" >> "$CALLS"\n'
        'case "$1 $2" in\n'
        '  "release list")\n'
        '    if [[ "$*" == *"--exclude-pre-releases"* ]]; then echo "v26.12.90"; fi ;;\n'
        '  "issue list")\n'
        '    if [[ "$*" == *"--label promotion-hold"* ]]; then\n'
        '      if [ "${GH_SCENARIO:-hold}" = hold ]; then\n'
        '        echo \'[{"title":"Manual hold","labels":[{"name":"promotion-hold"}],"author":{"login":"maintainer"}}]\'\n'
        "      else\n"
        "        echo '[]'\n"
        "      fi\n"
        '    elif [[ "$*" == *"--author github-actions[bot]"* ]]; then\n'
        '      if [ "${GH_SCENARIO:-hold}" = reproducibility ]; then\n'
        '        echo \'[{"title":"Reproducibility check failing","labels":[],"author":{"login":"app/github-actions"}}]\'\n'
        "      else\n"
        "        echo '[]'\n"
        "      fi\n"
        '    else\n'
        "      echo '[]'\n"
        "    fi ;;\n"
        'esac\n'
    )
    (bin_dir / "gh").chmod(0o755)
    for scenario in ("hold", "reproducibility"):
        calls.unlink(missing_ok=True)
        out.unlink(missing_ok=True)
        env = {
            **os.environ,
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "CALLS": str(calls),
            "GH_REPO": "projectbluefin/server",
            "GH_SCENARIO": scenario,
            "GITHUB_OUTPUT": str(out),
            "NOW_EPOCH": "1767500000",
        }
        res = subprocess.run(
            ["bash", str(SCRIPT), "promote-candidate", "--soak-hours", "48"],
            env=env, capture_output=True, text=True, check=False,
        )
        assert res.returncode == 0, res.stderr
        assert out.read_text() == "promote=false\n", scenario
        log = calls.read_text()
        assert "--label promotion-hold" in log
        assert "--author github-actions[bot]" in log


@pytest.mark.parametrize("failing", ["--label promotion-hold", "--author github-actions[bot]"])
def test_promote_candidate_stops_when_the_holds_cannot_be_listed(tmp_path: Path, failing: str) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    out = tmp_path / "output"
    (bin_dir / "gh").write_text(
        "#!/usr/bin/env bash\n"
        'case "$1 $2" in\n'
        '  "release list") echo "v26.12.90" ;;\n'
        '  "issue list")\n'
        '    if [[ "$*" == *"$FAILING"* ]]; then exit 1; fi\n'
        "    echo '[]' ;;\n"
        'esac\n'
    )
    (bin_dir / "gh").chmod(0o755)
    # An eligible candidate: only the failed lookup stands in its way.
    annotations = {
        "org.opencontainers.image.version": "26.12.100",
        "org.opencontainers.image.created": "2026-12-20T21:00:00Z",
        "org.opencontainers.image.revision": "2" * 40,
    }
    (bin_dir / "oras").write_text(
        "#!/usr/bin/env bash\n"
        'case "$1 $2" in\n'
        '  "repo tags") echo 26.12.100 ;;\n'
        f"  \"manifest fetch\") echo '{json.dumps({'annotations': annotations})}' ;;\n"
        'esac\n'
    )
    (bin_dir / "oras").chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "FAILING": failing,
        "GH_REPO": "projectbluefin/server",
        "NOW_EPOCH": "1798059600",
        "GITHUB_OUTPUT": str(out),
    }
    res = subprocess.run(
        ["bash", str(SCRIPT), "promote-candidate", "--soak-hours", "48"],
        env=env, capture_output=True, text=True, check=False,
    )
    assert res.returncode != 0
    assert "cannot list open issues of projectbluefin/server" in res.stderr
    assert not out.exists()


@pytest.mark.parametrize("args", [
    ["--force"],
    ["--force", "--reason", "   "],
    ["--force", "--reason", "ok\nforced=false"],
])
def test_promote_candidate_rejects_bad_reason(args: list[str]) -> None:
    res = subprocess.run(
        ["bash", str(SCRIPT), "promote-candidate", *args],
        capture_output=True, text=True, check=False,
    )
    assert res.returncode == 1


def test_promote_candidate_blocks_on_reproducibility_issue(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    out = tmp_path / "output"
    (bin_dir / "gh").write_text(
        "#!/usr/bin/env bash\n"
        'case "$1 $2" in\n'
        '  "release list")\n'
        '    if [[ "$*" == *"--exclude-pre-releases"* ]]; then echo "v26.12.90"; fi ;;\n'
        '  "issue list")\n'
        '    if [[ "$*" == *"--author github-actions[bot]"* ]]; then\n'
        '      echo \'[{"title":"Reproducibility check failing","labels":[],"author":{"login":"app/github-actions"}}]\'\n'
        "    else echo '[]'; fi ;;\n"
        'esac\n'
    )
    (bin_dir / "gh").chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "GH_REPO": "projectbluefin/server",
        "GITHUB_OUTPUT": str(out),
        "NOW_EPOCH": "1767500000",
    }
    res = subprocess.run(
        ["bash", str(SCRIPT), "promote-candidate", "--soak-hours", "48"],
        env=env, capture_output=True, text=True, check=False,
    )
    assert res.returncode == 0, res.stderr
    assert out.read_text() == "promote=false\n"


def test_release_channel_uploads_manifest_last_and_cleans_stale(tmp_path: Path) -> None:
    rel = tmp_path / "rel"
    rel.mkdir()
    (rel / "bluefin-server_26.12.200.raw").write_bytes(b"img")
    (rel / "SHA256SUMS").write_text("0" * 64 + "  bluefin-server_26.12.200.raw\n")
    (rel / "SHA256SUMS.gpg").write_bytes(b"sig")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "gh.log"
    out = tmp_path / "output"
    (bin_dir / "gh").write_text(
        "#!/usr/bin/env bash\n"
        f'printf "%s\\n" "$*" >> "{log}"\n'
        'case "$1 $2" in\n'
        '  "release list")\n'
        '    echo \'published\' ;;\n'
        '  "release view")\n'
        '    echo \'bluefin-server_26.12.100.raw\'\n'
        '    echo \'SHA256SUMS\'\n'
        '    echo \'SHA256SUMS.gpg\' ;;\n'
        'esac\n'
    )
    (bin_dir / "gh").chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "GITHUB_REPOSITORY": "projectbluefin/server",
        "GITHUB_SHA": "deadbeef",
        "GITHUB_OUTPUT": str(out),
        "RETRY_DELAY": "0",
    }
    res = subprocess.run(
        ["bash", str(SCRIPT), "release-channel", str(rel), "26.12.200", "testing"],
        env=env, capture_output=True, text=True, check=False,
    )
    assert res.returncode == 0, res.stderr
    assert out.read_text() == "moved=true\n"
    calls = log.read_text().splitlines()
    assert not any(c.startswith("release create ") for c in calls)
    payload_idx = next(i for i, c in enumerate(calls) if "release upload testing " in c and "bluefin-server_26.12.200.raw" in c)
    manifest_idx = next(i for i, c in enumerate(calls) if "release upload testing " in c and "SHA256SUMS.gpg" in c)
    delete_idx = next(i for i, c in enumerate(calls) if "release delete-asset testing bluefin-server_26.12.100.raw" in c)
    assert payload_idx < manifest_idx < delete_idx


def test_release_channel_refuses_downgrade(tmp_path: Path) -> None:
    rel = tmp_path / "rel"
    rel.mkdir()
    (rel / "bluefin-server_26.12.90.raw").write_bytes(b"img")
    (rel / "SHA256SUMS").write_text("0" * 64 + "  bluefin-server_26.12.90.raw\n")
    (rel / "SHA256SUMS.gpg").write_bytes(b"sig")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "gh.log"
    out = tmp_path / "output"
    (bin_dir / "gh").write_text(
        "#!/usr/bin/env bash\n"
        f'printf "%s\\n" "$*" >> "{log}"\n'
        'case "$1 $2" in\n'
        '  "release list")\n'
        '    echo \'published\' ;;\n'
        '  "release view")\n'
        '    echo \'bluefin-server_26.12.100.raw\' ;;\n'
        'esac\n'
    )
    (bin_dir / "gh").chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "GITHUB_REPOSITORY": "projectbluefin/server",
        "GITHUB_SHA": "deadbeef",
        "GITHUB_OUTPUT": str(out),
        "RETRY_DELAY": "0",
    }
    res = subprocess.run(
        ["bash", str(SCRIPT), "release-channel", str(rel), "26.12.90", "testing"],
        env=env, capture_output=True, text=True, check=False,
    )
    assert res.returncode == 0, res.stderr
    assert out.read_text() == "moved=false\n"
    assert not any("upload" in c or "delete-asset" in c for c in log.read_text().splitlines())


def test_release_channel_stops_when_its_assets_cannot_be_listed(tmp_path: Path) -> None:
    rel = tmp_path / "rel"
    rel.mkdir()
    (rel / "bluefin-server_26.12.90.raw").write_bytes(b"img")
    (rel / "SHA256SUMS").write_text("0" * 64 + "  bluefin-server_26.12.90.raw\n")
    (rel / "SHA256SUMS.gpg").write_bytes(b"sig")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "gh.log"
    out = tmp_path / "output"
    (bin_dir / "gh").write_text(
        "#!/usr/bin/env bash\n"
        f'printf "%s\\n" "$*" >> "{log}"\n'
        'case "$1 $2" in\n'
        '  "release list")\n'
        '    echo \'published\' ;;\n'
        '  "release view")\n'
        '    exit 1 ;;\n'
        'esac\n'
    )
    (bin_dir / "gh").chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "GITHUB_REPOSITORY": "projectbluefin/server",
        "GITHUB_SHA": "deadbeef",
        "GITHUB_OUTPUT": str(out),
        "RETRY_DELAY": "0",
    }
    res = subprocess.run(
        ["bash", str(SCRIPT), "release-channel", str(rel), "26.12.90", "testing"],
        env=env, capture_output=True, text=True, check=False,
    )
    assert res.returncode != 0
    assert "cannot list assets of testing" in res.stderr
    assert not any("upload" in c or "delete-asset" in c for c in log.read_text().splitlines())


def test_release_channel_delete_asset_succeeds_when_retry_finds_asset_already_gone(tmp_path: Path) -> None:
    rel = tmp_path / "rel"
    rel.mkdir()
    (rel / "bluefin-server_26.12.200.raw").write_bytes(b"img")
    (rel / "SHA256SUMS").write_text("0" * 64 + "  bluefin-server_26.12.200.raw\n")
    (rel / "SHA256SUMS.gpg").write_bytes(b"sig")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "gh.log"
    out = tmp_path / "output"
    marker = tmp_path / "nspawn-deleted"
    (bin_dir / "gh").write_text(
        "#!/usr/bin/env bash\n"
        f'printf "%s\\n" "$*" >> "{log}"\n'
        'case "$1 $2" in\n'
        '  "release list")\n'
        "    echo 'published' ;;\n"
        '  "release view")\n'
        '    if [[ "$*" == *"--json body"* ]]; then\n'
        "      exit 0\n"
        "    fi\n"
        "    printf 'nspawn-org_26.12.100.raw.zst\\npodman_26.12.100.raw.zst\\nzfs_26.12.100.raw.zst\\nSHA256SUMS\\nSHA256SUMS.gpg\\n' ;;\n"
        '  "release delete-asset")\n'
        '    case "$4" in\n'
        '      nspawn-org_26.12.100.raw.zst)\n'
        f'        if [ ! -f "{marker}" ]; then\n'
        f'          : > "{marker}"\n'
        '          echo "HTTP 500 (https://api.github.com/repos/projectbluefin/server/releases/assets/987072938)" >&2\n'
        "          exit 1\n"
        "        fi\n"
        '        echo "asset nspawn-org_26.12.100.raw.zst not found in release testing" >&2\n'
        "        exit 1 ;;\n"
        '      podman_26.12.100.raw.zst)\n'
        '        echo "HTTP 404: Not Found (https://api.github.com/repos/projectbluefin/server/releases/assets/987072939)" >&2\n'
        "        exit 1 ;;\n"
        "    esac ;;\n"
        "esac\n"
    )
    (bin_dir / "gh").chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "GITHUB_REPOSITORY": "projectbluefin/server",
        "GITHUB_SHA": "deadbeef",
        "GITHUB_OUTPUT": str(out),
        "RETRY_DELAY": "0",
    }
    res = subprocess.run(
        ["bash", str(SCRIPT), "release-channel", str(rel), "26.12.200", "testing"],
        env=env, capture_output=True, text=True, check=False,
    )
    assert res.returncode == 0, res.stderr
    assert out.read_text() == "moved=true\n"
    deletes = [c for c in log.read_text().splitlines() if c.startswith("release delete-asset ")]
    assert len([c for c in deletes if "nspawn-org_26.12.100.raw.zst" in c]) == 2
    assert len([c for c in deletes if "podman_26.12.100.raw.zst" in c]) == 1
    assert len([c for c in deletes if "zfs_26.12.100.raw.zst" in c]) == 1


@pytest.mark.parametrize(
    "error",
    [
        "HTTP 500 (https://api.github.com/repos/projectbluefin/server/releases/assets/987072938)",
        "release not found",
        "HTTP 404: Not Found (https://api.github.com/repos/projectbluefin/server/releases/tags/testing)",
    ],
    ids=["http-500", "release-not-found", "release-endpoint-404"],
)
def test_release_channel_delete_asset_fails_on_persistent_or_release_errors(tmp_path: Path, error: str) -> None:
    rel = tmp_path / "rel"
    rel.mkdir()
    (rel / "bluefin-server_26.12.200.raw").write_bytes(b"img")
    (rel / "SHA256SUMS").write_text("0" * 64 + "  bluefin-server_26.12.200.raw\n")
    (rel / "SHA256SUMS.gpg").write_bytes(b"sig")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "gh.log"
    out = tmp_path / "output"
    (bin_dir / "gh").write_text(
        "#!/usr/bin/env bash\n"
        f'printf "%s\\n" "$*" >> "{log}"\n'
        'case "$1 $2" in\n'
        '  "release list")\n'
        "    echo 'published' ;;\n"
        '  "release view")\n'
        '    if [[ "$*" == *"--json body"* ]]; then\n'
        "      exit 0\n"
        "    fi\n"
        "    printf 'nspawn-org_26.12.100.raw.zst\\nSHA256SUMS\\nSHA256SUMS.gpg\\n' ;;\n"
        '  "release delete-asset")\n'
        '    printf "%s\\n" "$DELETE_ERROR" >&2\n'
        "    exit 1 ;;\n"
        "esac\n"
    )
    (bin_dir / "gh").chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "GITHUB_REPOSITORY": "projectbluefin/server",
        "GITHUB_SHA": "deadbeef",
        "GITHUB_OUTPUT": str(out),
        "DELETE_ERROR": error,
        "RETRY_DELAY": "0",
    }
    res = subprocess.run(
        ["bash", str(SCRIPT), "release-channel", str(rel), "26.12.200", "testing"],
        env=env, capture_output=True, text=True, check=False,
    )
    assert res.returncode != 0
    assert error in res.stderr
    assert not out.exists()
    deletes = [c for c in log.read_text().splitlines() if c.startswith("release delete-asset ")]
    assert len(deletes) == 3


X86_ONLY_SYSEXTS = ("amd-gpu", "intel-gpu")


def test_aarch64_release_set_verifies_without_x86_only_sysexts(tmp_path: Path, signers) -> None:
    out = tmp_path / "diskless"
    out.mkdir()
    x86_only = {f"{name}_{VERSION}.raw.zst" for name in X86_ONLY_SYSEXTS}
    names = [n for n in release_files(VERSION) if n not in x86_only]
    for name in names:
        (out / name).write_text(f"content of {name}\n")
    (out / f"bluefin-server_{VERSION}.spdx.json").write_text(json.dumps(SPDX))
    write_sums(out, names)
    signers[0].sign(out / "SHA256SUMS")

    ok = run("verify", str(out), VERSION, str(signers[0].keyring), "--arch", "aarch64", tmp=tmp_path)
    assert ok.returncode == 0, ok.stderr

    # Default (x86_64) rejects an aarch64 set missing the x86_64-only sysexts.
    as_x86 = verify(out, signers[0].keyring)
    assert as_x86.returncode != 0
    assert "needs exactly one file matching" in as_x86.stderr

    # Missing a required aarch64 file fails.
    (out / f"zfs_{VERSION}.raw.zst").unlink()
    missing = run("verify", str(out), VERSION, str(signers[0].keyring), "--arch", "aarch64", tmp=tmp_path)
    assert missing.returncode != 0


def test_aarch64_verify_rejects_x86_only_sysext_and_bad_arch(release: Path, signers) -> None:
    # Full x86_64 set carries the 2 x86_64-only sysexts, so --arch aarch64 rejects it.
    res = run("verify", str(release), VERSION, str(signers[0].keyring), "--arch", "aarch64", tmp=release.parent)
    assert res.returncode != 0
    assert "is not a file of release" in res.stderr

    bad_arch = run("verify", str(release), VERSION, str(signers[0].keyring), "--arch", "riscv64", tmp=release.parent)
    assert bad_arch.returncode != 0
    assert "unknown arch: riscv64" in bad_arch.stderr


MISSING_DIGEST = "sha256:" + "a" * 64


def promote_missing_release(tmp_path: Path, release: Path, keyring: Path) -> tuple[subprocess.CompletedProcess[str], str, str]:
    """promote-stable for a VERSION without a GitHub Release, whose OCI artifact
    holds `release`; returns the result, GITHUB_OUTPUT and the oras calls."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    out = tmp_path / "output"
    digest = MISSING_DIGEST
    sha = "b" * 40
    oras_calls = tmp_path / "oras.calls"
    (bin_dir / "oras").write_text(
        "#!/usr/bin/env bash\n"
        f'echo "$*" >> "{oras_calls}"\n'
        'case "$1 $2" in\n'
        f'  "resolve "*) echo "{digest}" ;;\n'
        '  "manifest fetch")\n'
        '    if [[ "$*" == *"@sha256:"* ]]; then\n'
        f'      echo \'{{"annotations":{{"org.opencontainers.image.version":"{VERSION}","org.opencontainers.image.revision":"{sha}","org.opencontainers.image.created":"2026-12-26T23:14:37Z"}}}}\'\n'
        '    else\n'
        '      echo \'{"annotations":{"org.opencontainers.image.version":"26.09.6"}}\'\n'
        '    fi ;;\n'
        '  "pull "*)\n'
        '    while [ $# -gt 0 ]; do\n'
        '      if [ "$1" = "-o" ]; then outdir="$2"; shift 2; else shift; fi\n'
        '    done\n'
        f'    cp -a "{release}/." "${{outdir}}/" ;;\n'
        '  "tag "*) exit 0 ;;\n'
        'esac\n'
    )
    (bin_dir / "oras").chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "GH_REPO": "projectbluefin/server",
        "GH_TAGS": "v26.09.6",
        "PROMOTED_AT": "2026-12-29T14:03:15Z",
        "GITHUB_OUTPUT": str(out),
        "RETRY_DELAY": "0",
    }
    res = subprocess.run(
        [
            "bash",
            str(SCRIPT),
            "promote-stable",
            VERSION,
            "ghcr.io/projectbluefin/bluefin-server",
            "--keyring",
            str(keyring),
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    return res, out.read_text() if out.exists() else "", oras_calls.read_text()


def test_promote_stable_refuses_a_release_signed_by_another_key(
    tmp_path: Path, release: Path, signers, fake_gh: Path,
) -> None:
    res, output_text, tags_log = promote_missing_release(tmp_path, release, signers[1].keyring)
    assert res.returncode != 0
    assert "SHA256SUMS.gpg does not verify against" in res.stderr
    assert output_text == ""
    assert release_calls(fake_gh, "create") == []
    assert not any(line.startswith("tag ") for line in tags_log.splitlines())


def test_promote_stable_creates_missing_release_from_oci_happy_path(
    tmp_path: Path, release: Path, signers, fake_gh: Path,
) -> None:
    digest = MISSING_DIGEST
    res, output_text, tags_log = promote_missing_release(tmp_path, release, signers[0].keyring)
    assert res.returncode == 0, res.stderr
    assert f"digest={digest}\n" in output_text
    assert "latest=--latest\n" in output_text
    assert "subjects=" not in output_text
    assert any(f"v{VERSION}" in c for c in release_calls(fake_gh, "create"))
    create_call = next(c for c in release_calls(fake_gh, "create") if f"v{VERSION}" in c)
    notes_val = create_call[create_call.index("--notes") + 1]
    assert "> **Promoted to `stable`:** 2026-12-29 14:03 UTC · **Built:** 2026-12-26 23:14 UTC (`bbbbbbb`, soaked 62h in `testing`)" in notes_val
    assert any("--draft=false" in c and "--latest" in c for c in release_calls(fake_gh, "edit"))
    assert f"tag ghcr.io/projectbluefin/bluefin-server@{digest} stable" in tags_log
    assert f"tag ghcr.io/projectbluefin/bluefin-server@{digest} latest" in tags_log


def test_release_channel_renders_per_build_changelog_with_marker(tmp_path: Path) -> None:
    rel = tmp_path / "rel"
    rel.mkdir()
    (rel / "bluefin-server_26.12.200.raw").write_bytes(b"img")
    (rel / "SHA256SUMS").write_text("0" * 64 + "  bluefin-server_26.12.200.raw\n")
    (rel / "SHA256SUMS.gpg").write_bytes(b"sig")

    prev_sha = "1" * 40
    new_sha = "2" * 40
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "gh.log"
    out = tmp_path / "output"
    (bin_dir / "gh").write_text(
        "#!/usr/bin/env bash\n"
        f'printf "%s\\n" "$*" >> "{log}"\n'
        'case "$1 $2" in\n'
        '  "release list") echo "published" ;;\n'
        '  "release view")\n'
        '    if [[ "$*" == *"--json body"* ]]; then\n'
        f'      printf "prev\\n<!-- channel-sha:{prev_sha} -->\\n"\n'
        '    else\n'
        '      printf "bluefin-server_26.12.100.raw\\nSHA256SUMS\\nSHA256SUMS.gpg\\n"\n'
        '    fi ;;\n'
        '  "api "*) printf \'[{"sha":"%s","commit":{"message":"fix: demo change"}}]\\n\' '
        f'"{new_sha}" ;;\n'
        'esac\n'
    )
    (bin_dir / "gh").chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "GITHUB_REPOSITORY": "projectbluefin/server",
        "GITHUB_SHA": new_sha,
        "BUILT_AT": "2026-12-29 06:12 UTC",
        "GITHUB_OUTPUT": str(out),
        "RETRY_DELAY": "0",
    }
    res = subprocess.run(
        ["bash", str(SCRIPT), "release-channel", str(rel), "26.12.200", "testing", "--dry-run"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    assert f"api repos/projectbluefin/server/compare/{prev_sha}...{new_sha}" in log.read_text()
    assert f"Rolling `testing` channel build `26.12.200` (`{new_sha[:7]}`, built 2026-12-29 06:12 UTC)." in res.stdout
    assert "## Changelog" in res.stdout
    assert f"**Full Changelog**: https://github.com/projectbluefin/server/compare/{prev_sha}...{new_sha}" in res.stdout
    assert f"<!-- channel-sha:{new_sha} -->" in res.stdout


def test_promote_candidate_explicit_release_and_skips_missing_revision(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    out = tmp_path / "output"
    sha = "3" * 40
    (bin_dir / "gh").write_text(
        "#!/usr/bin/env bash\n"
        'case "$1 $2" in\n'
        '  "issue list") echo "[]" ;;\n'
        '  "release list")\n'
        '    if [[ "$*" == *"--exclude-pre-releases"* ]]; then echo "v26.12.90"; fi ;;\n'
        'esac\n'
    )
    (bin_dir / "gh").chmod(0o755)
    (bin_dir / "oras").write_text(
        "#!/usr/bin/env bash\n"
        'case "$1 $2" in\n'
        '  "repo tags") printf "26.12.101\\n26.12.100\\n26.12.90\\n" ;;\n'
        '  "manifest fetch")\n'
        '    case "$3" in\n'
        '      *:26.12.101) echo \'{"annotations":{"org.opencontainers.image.version":"26.12.101","org.opencontainers.image.created":"2026-12-20T21:00:00Z"}}\' ;;\n'
        f'      *:26.12.100) echo \'{{"annotations":{{"org.opencontainers.image.version":"26.12.100","org.opencontainers.image.created":"2026-12-20T21:00:00Z","org.opencontainers.image.revision":"{sha}"}}}}\' ;;\n'
        '    esac ;;\n'
        'esac\n'
    )
    (bin_dir / "oras").chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "GH_REPO": "projectbluefin/server",
        "NOW_EPOCH": "1798059600",
        "GITHUB_OUTPUT": str(out),
    }

    auto = subprocess.run(
        ["bash", str(SCRIPT), "promote-candidate", "--soak-hours", "48", "--ref", "ghcr.io/projectbluefin/bluefin-server"],
        env=env, capture_output=True, text=True, check=False,
    )
    assert auto.returncode == 0, auto.stderr
    assert "version=26.12.100\n" in out.read_text()
    assert f"sha={sha}\n" in out.read_text()

    out.write_text("")
    explicit = subprocess.run(
        ["bash", str(SCRIPT), "promote-candidate", "--release", "v26.12.100", "--ref", "ghcr.io/projectbluefin/bluefin-server"],
        env=env, capture_output=True, text=True, check=False,
    )
    assert explicit.returncode == 0, explicit.stderr
    assert "version=26.12.100\n" in out.read_text()
    assert f"sha={sha}\n" in out.read_text()


def test_promote_stable_prepends_timeline_banner_to_existing_release_once(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "calls"
    out = tmp_path / "output"
    digest = "sha256:" + "1" * 64
    sha = "044b28811c37953c7304aaf2f40be36a70cf6c06"
    (bin_dir / "gh").write_text(
        "#!/usr/bin/env bash\n"
        'printf "%s\\n" "$*" >> "$CALLS"\n'
        'case "$1 $2" in\n'
        '  "release list")\n'
        '    if [[ "$*" == *"--exclude-pre-releases"* ]]; then echo "v26.12.90"; else echo "published"; fi ;;\n'
        '  "release view")\n'
        '    printf "%s" "$EXISTING_BODY" ;;\n'
        'esac\n'
    )
    (bin_dir / "gh").chmod(0o755)
    (bin_dir / "oras").write_text(
        "#!/usr/bin/env bash\n"
        'case "$1 $2" in\n'
        f'  "resolve "*) echo "{digest}" ;;\n'
        '  "manifest fetch")\n'
        '    if [[ "$*" == *"@sha256:"* ]]; then\n'
        f'      echo \'{{"annotations":{{"org.opencontainers.image.version":"26.12.100","org.opencontainers.image.revision":"{sha}","org.opencontainers.image.created":"2026-12-26T23:14:37Z"}}}}\'\n'
        '    else\n'
        '      echo \'{"annotations":{"org.opencontainers.image.version":"26.12.90"}}\'\n'
        '    fi ;;\n'
        '  "tag "*) exit 0 ;;\n'
        'esac\n'
    )
    (bin_dir / "oras").chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "CALLS": str(calls),
        "GH_REPO": "projectbluefin/server",
        "PROMOTED_AT": "2026-12-29T14:03:15Z",
        "EXISTING_BODY": "## Changelog\n\n* fix: example\n",
        "GITHUB_OUTPUT": str(out),
    }
    res = subprocess.run(
        ["bash", str(SCRIPT), "promote-stable", "26.12.100", "ghcr.io/projectbluefin/bluefin-server"],
        env=env, capture_output=True, text=True, check=False,
    )
    assert res.returncode == 0, res.stderr
    log = calls.read_text()
    assert "--notes > **Promoted to `stable`:** 2026-12-29 14:03 UTC · **Built:** 2026-12-26 23:14 UTC (`044b288`, soaked 62h in `testing`)" in log
    assert "## Changelog" in log

    calls.write_text("")
    env["EXISTING_BODY"] = "> **Promoted to `stable`:** already here\n\n## Changelog\n"
    res2 = subprocess.run(
        ["bash", str(SCRIPT), "promote-stable", "26.12.100", "ghcr.io/projectbluefin/bluefin-server"],
        env=env, capture_output=True, text=True, check=False,
    )
    assert res2.returncode == 0, res2.stderr
    assert "--notes" not in calls.read_text()
