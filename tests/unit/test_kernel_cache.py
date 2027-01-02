"""scripts/kernel-cache.sh: the kernel cache in the project CAS.

The CAS is publicly readable, so `seed` must refuse whenever the graph it
builds reaches the element that stages private keys, before it writes the
client credentials anywhere; remote metadata alone must not count as a successful
seed; and the push config it hands BuildStream must authenticate with the
client certificate and leave no credential behind. `just` is stubbed.

Each variant stages exactly one committed certificate as the only file of
files/boot-keys/modules/ (whose import is pushed with the kernel): release
the release certificate, which must not be the dev one; dev the public
INSECURE dev certificate, never its private key.
"""

import argparse
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "kernel-cache.sh"

# Records each build with the config its --config flag names, as BuildStream
# would read it from /src (the checkout).
JUST = """#!/bin/sh
case "$*" in
  "bst show --deps all"*)
    printf '%s\\n' $GRAPH
    i=0; while [ "$i" -lt "${GRAPH_TAIL:-0}" ]; do echo "freedesktop-sdk.bst:components/filler-$i.bst"; i=$((i + 1)); done
    exit "${GRAPH_STATUS:-0}" ;;
  "bst artifact show"*) printf '%s\\n' "$STATES"; [ -z "$UNREACHABLE" ] || echo "$UNREACHABLE" >&2 ;;
  "bst artifact push"*) echo "$*" > "$LOG/pushed"; exit "${PUSH_STATUS:-0}" ;;
  "bst build"*)
    echo "$*" >> "$LOG/built"
    conf="${BST_FLAGS##*--config /src/}"
    cp "$conf" "$LOG/buildstream.conf"
    cp "$(dirname "$conf")/client.key" "$LOG/client.key"
    ls -ld "$(dirname "$conf")" > "$LOG/auth-dir"
    exit "${BUILD_STATUS:-0}" ;;
esac
"""


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    # A copy of the scripts and committed certificates in an otherwise empty
    # checkout, which the script cds into.
    (tmp_path / "scripts").mkdir()
    for name in ("kernel-cache.sh", "check-release-keys.sh"):
        shutil.copy(ROOT / "scripts" / name, tmp_path / "scripts" / name)
    for d in ("release-keys", "dev-keys"):
        shutil.copytree(ROOT / "files" / d, tmp_path / "files" / d)
    return tmp_path


@pytest.fixture
def env(tmp_path: Path) -> dict[str, str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "just").write_text(JUST, encoding="utf-8")
    (bin_dir / "just").chmod(0o755)
    (tmp_path / "log").mkdir()
    return {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "LOG": str(tmp_path / "log"),
        "GRAPH": "freedesktop-sdk.bst:components/linux.bst bluefin-server/keys/linux-module-cert.bst",
        "STATES": (
            "  not cached freedesktop-sdk.bst:components/linux.bst\n"
            "   available freedesktop-sdk.bst:components/go.bst\n"
            "   available freedesktop-sdk.bst:bootstrap/build/gcc-stage2.bst"
        ),
        "CASD_CLIENT_CERT": "-----BEGIN CERTIFICATE-----\ncert\n-----END CERTIFICATE-----",
        "CASD_CLIENT_KEY": "-----BEGIN PRIVATE KEY-----\nkey\n-----END PRIVATE KEY-----",
        "BST_FLAGS": "",
        "UNREACHABLE": "",
    }


def run(
    checkout: Path, env: dict[str, str], variant: str = "release", kernel: str | None = None
) -> subprocess.CompletedProcess:
    args = ["bash", str(checkout / "scripts" / "kernel-cache.sh"), "seed", variant]
    if kernel is not None:
        args.append(kernel)
    return subprocess.run(args, env=env, capture_output=True, text=True)


def staged(checkout: Path) -> dict[str, bytes]:
    modules = checkout / "files" / "boot-keys" / "modules"
    return {str(f.relative_to(modules)): f.read_bytes() for f in modules.rglob("*") if f.is_file()}


def leftovers(checkout: Path) -> list[Path]:
    return list(checkout.glob(".casd.*"))


KEY_ELEMENTS = [
    "bluefin-server/keys/module-signing-key.bst",
    "bluefin-server/keys/secure-boot-keys.bst",
    "bluefin-server/keys/image-signing-keys.bst",
]


@pytest.mark.parametrize("key_element", KEY_ELEMENTS)
@pytest.mark.parametrize("variant", ["shared", "release", "dev"])
def test_seed_refuses_a_graph_that_reaches_the_keys(checkout: Path, env: dict[str, str], variant: str, key_element: str) -> None:
    env["GRAPH"] += f" {key_element}"
    result = run(checkout, env, variant)
    assert result.returncode != 0
    assert key_element in result.stderr
    assert not (Path(env["LOG"]) / "built").exists()
    assert not leftovers(checkout)


def test_shared_seed_refuses_a_certificate_dependent_graph(checkout: Path, env: dict[str, str]) -> None:
    result = run(checkout, env, "shared")
    assert result.returncode != 0
    assert "shared outputs depend on the variant certificate" in result.stderr
    assert not (Path(env["LOG"]) / "built").exists()
    assert not leftovers(checkout)
    assert not staged(checkout)


def test_seed_refuses_the_keys_early_in_a_long_graph(checkout: Path, env: dict[str, str]) -> None:
    # grep -q stops reading at the match; the rest of the listing must not
    # turn that match into a pass.
    env["GRAPH"] = KEY_ELEMENTS[0]
    env["GRAPH_TAIL"] = "20000"
    result = run(checkout, env)
    assert result.returncode != 0
    assert "refusing to publish" in result.stderr
    assert not (Path(env["LOG"]) / "built").exists()
    assert not leftovers(checkout)


def test_seed_refuses_when_the_graph_cannot_be_listed(checkout: Path, env: dict[str, str]) -> None:
    env["GRAPH_STATUS"] = "1"
    result = run(checkout, env)
    assert result.returncode != 0
    assert "cannot list the graph" in result.stderr
    assert not (Path(env["LOG"]) / "built").exists()
    assert not leftovers(checkout)


@pytest.mark.parametrize("missing", ["CASD_CLIENT_CERT", "CASD_CLIENT_KEY"])
def test_seed_needs_both_credentials(checkout: Path, env: dict[str, str], missing: str) -> None:
    del env[missing]
    result = run(checkout, env)
    assert result.returncode != 0
    assert missing in result.stderr
    assert not (Path(env["LOG"]) / "built").exists()


def test_seed_refuses_to_build_when_the_push_remote_is_unreachable(checkout: Path, env: dict[str, str]) -> None:
    # BuildStream only warns, then would build for an hour and push nothing.
    env["UNREACHABLE"] = (
        "WARNING Failed to initialize remote https://cache.projectbluefin.io:11002: "
        "Remote initialisation failed with status UNAVAILABLE"
    )
    result = run(checkout, env)
    assert result.returncode != 0
    assert "refusing to build without pushing" in result.stderr
    assert not (Path(env["LOG"]) / "built").exists()
    assert not leftovers(checkout)


def test_seed_does_not_accept_metadata_when_payload_build_fails(checkout: Path, env: dict[str, str]) -> None:
    env["STATES"] = env["STATES"].replace("not cached", " available")
    env["BUILD_STATUS"] = "19"
    result = run(checkout, env)
    assert result.returncode == 19
    assert "pushed" not in result.stdout
    assert not leftovers(checkout)


def test_seed_does_not_report_success_when_replication_fails(checkout: Path, env: dict[str, str]) -> None:
    env["PUSH_STATUS"] = "23"
    result = run(checkout, env)
    assert result.returncode == 23
    assert "pushed" not in result.stdout
    assert not leftovers(checkout)


def test_seed_builds_elements_only_cached_locally(checkout: Path, env: dict[str, str]) -> None:
    # A local artifact may never have been pushed; `bst build` pushes it.
    env["STATES"] = env["STATES"].replace("not cached", "    cached")
    assert run(checkout, env).returncode == 0
    assert (Path(env["LOG"]) / "built").exists()


@pytest.mark.parametrize(
    ("variant", "kernel", "targets"),
    [
        ("release", None, {
            "kernel/linux-lts.bst",
            "freedesktop-sdk.bst:components/linux.bst",
            "zfs/openzfs.bst",
            "drbd/drbd.bst",
            "nvidia/nvidia-open-595.bst",
            "nvidia/nvidia-open-620.bst",
        }),
        ("release", "lts", {
            "kernel/linux-lts.bst",
            "zfs/openzfs.bst",
            "drbd/drbd.bst",
            "nvidia/nvidia-open-595.bst",
            "nvidia/nvidia-open-620.bst",
        }),
        ("release", "mainline", {
            "freedesktop-sdk.bst:components/linux.bst",
        }),
        ("dev", "lts", {
            "kernel/linux-lts.bst",
            "zfs/openzfs.bst",
            "drbd/drbd.bst",
            "nvidia/nvidia-open-595.bst",
            "nvidia/nvidia-open-620.bst",
        }),
        ("dev", "mainline", {
            "freedesktop-sdk.bst:components/linux.bst",
        }),
        ("shared", None, {
            "base/base-stack.bst",
            "freedesktop-sdk.bst:components/go.bst",
            "freedesktop-sdk.bst:bootstrap/build/gcc-stage2.bst",
            "freedesktop-sdk.bst:components/ruby.bst",
            "freedesktop-sdk.bst:components/_private/systemd-base.bst",
            "freedesktop-sdk.bst:components/systemd.bst",
            "freedesktop-sdk.bst:components/dbus.bst",
            "freedesktop-sdk.bst:components/dbus-broker.bst",
            "freedesktop-sdk.bst:components/openssh-systemd.bst",
            "freedesktop-sdk.bst:components/cryptsetup.bst",
            "freedesktop-sdk.bst:components/lvm2.bst",
            "freedesktop-sdk.bst:components/tpm2-tss.bst",
            "freedesktop-sdk.bst:components/open-iscsi.bst",
            "freedesktop-sdk.bst:components/sudo.bst",
            "freedesktop-sdk.bst:components/xfsprogs.bst",
            "freedesktop-sdk.bst:components/e2fsprogs.bst",
            "freedesktop-sdk.bst:components/dosfstools.bst",
            "freedesktop-sdk.bst:components/erofs-utils.bst",
            "freedesktop-sdk.bst:components/fakecap.bst",
            "freedesktop-sdk.bst:components/gnupg.bst",
            "freedesktop-sdk.bst:components/jq.bst",
            "freedesktop-sdk.bst:components/git.bst",
            "freedesktop-sdk.bst:components/util-linux-full.bst",
            "freedesktop-sdk.bst:components/iproute2.bst",
            "freedesktop-sdk.bst:components/curl.bst",
            "freedesktop-sdk.bst:components/libarchive.bst",
            "freedesktop-sdk.bst:components/mtools.bst",
            "bluefin-server/nfs-utils.bst",
            "bluefin-server/rpcbind.bst",
            "bluefin-server/iana-etc.bst",
            "bluefin-server/os-host.bst",
            "ignition/gptfdisk.bst",
            "ignition/ignition.bst",
            "homelab/bluefin-cluster.bst",
            "homebrew/seed.bst",
            "runtimes/podman-runtime.bst",
            "runtimes/docker-bin.bst",
            "runtimes/nspawn-org-bin.bst",
            "runtimes/tailscale-bin.bst",
            "runtimes/netbird-bin.bst",
            "kubeadm/kubeadm-bin.bst",
            "k0s/k0s-bin.bst",
            "nvidia/nvidia-container-toolkit.bst",
            "oci/k0s-sysext.bst",
            "oci/nvidia-container-toolkit-sysext.bst",
            "bluefin-server/initrd/initrd-microcode.bst",
            "amd/libdrm-amdgpu.bst",
            "amd/amd-smi.bst",
            "amd/amd-ctk.bst",
            "amd/amdgpu-top.bst",
        }),
    ],
)
def test_seed_pushes_with_the_client_certificate(
    checkout: Path, env: dict[str, str], variant: str, kernel: str | None, targets: set[str]
) -> None:
    if variant == "shared":
        env["GRAPH"] = "freedesktop-sdk/components/go.bst"
    result = run(checkout, env, variant, kernel)
    assert result.returncode == 0, result.stderr
    log = Path(env["LOG"])
    parser = argparse.ArgumentParser()
    parser.add_argument("--deps")
    parser.add_argument("elements", nargs="+")
    build = parser.parse_args((log / "built").read_text().split()[2:])
    assert build.deps is None, "normal builds must reuse cached parents, not reconstruct bootstrap ancestors"
    assert set(build.elements) == targets
    push = parser.parse_args((log / "pushed").read_text().split()[3:])
    assert push.deps == "run", "runtime dependencies are mirrored without requiring absent build-only ancestors"
    assert set(push.elements) == targets
    if variant == "shared":
        assert not staged(checkout)
    conf = (log / "buildstream.conf").read_text()
    for kind in ("artifacts:", "source-caches:"):
        section = conf.split(kind, 1)[1]
        assert "url: https://cache.projectbluefin.io:11002" in section
        assert "push: true" in section
        assert "client-cert: /src/.casd." in section and "client-key: /src/.casd." in section
    assert (log / "client.key").read_text() == env["CASD_CLIENT_KEY"] + "\n"
    assert (log / "auth-dir").read_text().startswith("drwx------")
    assert not leftovers(checkout)


def test_fsdk_junction_patch_includes_bluefin_cas() -> None:
    patch = (ROOT / "patches" / "freedesktop-sdk" / "0001-project.conf-Add-GNOME-CAS-servers.patch").read_text()
    assert "+- url: https://cache.projectbluefin.io:11001" in patch
    assert patch.count("https://cache.projectbluefin.io:11001") == 2


@pytest.mark.parametrize(
    ("variant", "cert"),
    [("release", "release-keys/linux-module-cert.crt"), ("dev", "dev-keys/INSECURE-dev-module-key.crt")],
)
def test_seed_stages_only_the_variant_certificate(checkout: Path, env: dict[str, str], variant: str, cert: str) -> None:
    result = run(checkout, env, variant)
    assert result.returncode == 0, result.stderr
    assert staged(checkout) == {"linux-module-cert.crt": (ROOT / "files" / cert).read_bytes()}
    assert b"PRIVATE KEY" not in staged(checkout)["linux-module-cert.crt"]
    assert f"kernel-cache: {variant}: pushed" in result.stdout


@pytest.mark.parametrize("variant", ["release", "dev"])
def test_seed_refuses_anything_else_in_the_pushed_modules_import(
    checkout: Path, env: dict[str, str], variant: str
) -> None:
    modules = checkout / "files" / "boot-keys" / "modules"
    modules.mkdir(parents=True)
    shutil.copy(ROOT / "files" / "dev-keys" / "INSECURE-dev-module-key.pem", modules / "linux-module-cert.key")
    result = run(checkout, env, variant)
    assert result.returncode != 0
    assert "must hold only the certificate; refusing to publish" in result.stderr
    assert not (Path(env["LOG"]) / "built").exists()
    assert not leftovers(checkout)


def test_seed_release_refuses_the_dev_certificate(checkout: Path, env: dict[str, str]) -> None:
    shutil.copy(
        checkout / "files" / "dev-keys" / "INSECURE-dev-module-key.crt",
        checkout / "files" / "release-keys" / "linux-module-cert.crt",
    )
    result = run(checkout, env, "release")
    assert result.returncode != 0
    assert "INSECURE dev module certificate" in result.stderr
    assert not (Path(env["LOG"]) / "built").exists()


@pytest.mark.parametrize(
    "args",
    [
        ["seed"],
        ["seed", "prod"],
        ["seed", "shared", "lts"],
        ["seed", "release", "unknown"],
        ["seed", "dev", "lts", "extra"],
        ["build", "dev"],
        [],
    ],
)
def test_seed_needs_a_known_variant(checkout: Path, env: dict[str, str], args: list[str]) -> None:
    result = subprocess.run(
        ["bash", str(checkout / "scripts" / "kernel-cache.sh"), *args], env=env, capture_output=True, text=True
    )
    assert result.returncode == 2
    assert "usage" in result.stderr
    assert not (Path(env["LOG"]) / "built").exists()


def test_seed_aarch64_includes_nvidia_drivers(
    checkout: Path, env: dict[str, str]
) -> None:
    nvidia_dir = checkout / "elements" / "nvidia"
    nvidia_dir.mkdir(parents=True)
    for flavour in ("nvidia-open-595", "nvidia-open-620"):
        (nvidia_dir / f"{flavour}.bst").write_text(
            'kind: manual\n(?):\n- arch == "aarch64":\n    sources: []\n',
            encoding="utf-8",
        )
    env["BST_FLAGS"] = "-o arch aarch64"
    result = run(checkout, env, "dev", "lts")
    assert result.returncode == 0, result.stderr
    built = (Path(env["LOG"]) / "built").read_text()
    assert set(built.split()[2:]) == {
        "kernel/linux-lts.bst",
        "zfs/openzfs.bst",
        "drbd/drbd.bst",
        "nvidia/nvidia-open-595.bst",
        "nvidia/nvidia-open-620.bst",
    }


def test_seed_shared_aarch64_excludes_x86_only_elements(
    checkout: Path, env: dict[str, str]
) -> None:
    env["GRAPH"] = "freedesktop-sdk/components/go.bst"
    env["BST_FLAGS"] = "-o arch aarch64"
    result = run(checkout, env, "shared")
    assert result.returncode == 0, result.stderr
    built = set((Path(env["LOG"]) / "built").read_text().split()[2:])
    assert {
        "bluefin-server/initrd/initrd-microcode.bst",
        "amd/libdrm-amdgpu.bst",
        "amd/amd-smi.bst",
        "amd/amd-ctk.bst",
        "amd/amdgpu-top.bst",
    }.isdisjoint(built)
    assert {
        "ignition/ignition.bst",
        "homelab/bluefin-cluster.bst",
        "nvidia/nvidia-container-toolkit.bst",
    } <= built
