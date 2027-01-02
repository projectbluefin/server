"""Contracts for the Linux 7.3 LTS default kernel element and pin."""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
PIN = ROOT / "include" / "linux-lts.yml"
ELEMENT = ROOT / "elements" / "kernel" / "linux-lts.bst"
CONFIG = ROOT / "files" / "kernel-lts" / "fdsdk-config.sh"
UTILS = ROOT / "files" / "kernel-lts" / "config-utils.sh"


def test_linux_lts_pin_has_consistent_version_and_sha256() -> None:
    vars_ = yaml.safe_load(PIN.read_text(encoding="utf-8"))["variables"]
    version = vars_["linux-lts-version"]
    sha = vars_["linux-lts-sha256"]
    assert version.startswith("7.3.")
    assert re.fullmatch(r"[0-9a-f]{64}", sha)


def test_linux_lts_element_is_reproducible_and_uses_module_cert() -> None:
    data = yaml.safe_load(ELEMENT.read_text(encoding="utf-8"))
    assert data["kind"] == "manual"
    assert "include/linux-lts.yml" in data["(@)"]
    assert data["environment"]["KBUILD_BUILD_TIMESTAMP"] == "Thu Nov 10 15:00:00 UTC 2011"
    assert data["environment"]["KBUILD_BUILD_USER"] == "tomjon"
    assert data["environment"]["KBUILD_BUILD_HOST"] == "buildstream"
    deps = [d if isinstance(d, str) else d["filename"] for d in data["build-depends"]]
    assert "base/base-stack.bst" in deps
    assert "freedesktop-sdk.bst:public-stacks/buildsystem-make.bst" in deps
    assert "bluefin-server/keys/linux-module-cert.bst" in deps
    sources = data["sources"]
    assert any(s.get("kind") == "local" and s.get("path") == "files/kernel-lts" for s in sources)


def test_linux_lts_config_carries_localversion_and_server_settings() -> None:
    assert UTILS.is_file()
    text = CONFIG.read_text(encoding="utf-8")
    for line in (
        'value_str LOCALVERSION "-lts"',
        "value_str SYSTEM_TRUSTED_KEYS /keys/linux-module-cert.crt",
        "module VXLAN",
        "enable WATCHDOG_CORE",
        "remove CFG80211",
        "enable KERNEL_ZSTD",
    ):
        assert line in text, f"missing {line!r} in {CONFIG}"


def test_kmod_sysexts_build_against_lts_kernel() -> None:
    for rel in (
        "elements/zfs/openzfs.bst",
        "elements/nvidia/nvidia-open-595.bst",
        "elements/nvidia/nvidia-open-620.bst",
        "elements/amd/amd-gpu-modules-signed.bst",
        "elements/intel/intel-gpu-modules-signed.bst",
        "elements/drbd/drbd.bst",
    ):
        deps = [
            d if isinstance(d, str) else d["filename"]
            for d in yaml.safe_load((ROOT / rel).read_text(encoding="utf-8"))["build-depends"]
        ]
        assert "kernel/linux-lts.bst" in deps, rel
        assert "freedesktop-sdk.bst:components/linux.bst" not in deps, rel


def test_linux_lts_config_matches_fsdk_server_patches() -> None:
    """Every option added by patches 0006, 0007, 0009, and 0010 must appear in the
    LTS config snapshot, with x86_64 guards preserved for x86-only symbols."""
    config_lines = [line.strip() for line in CONFIG.read_text(encoding="utf-8").splitlines()]
    patches = (
        ROOT / "patches" / "freedesktop-sdk" / "0006-linux-kubernetes-cilium-networking.patch",
        ROOT / "patches" / "freedesktop-sdk" / "0007-linux-watchdog.patch",
        ROOT / "patches" / "freedesktop-sdk" / "0009-linux-server-no-firmware-hw.patch",
        ROOT / "patches" / "freedesktop-sdk" / "0010-linux-server-kernel-hwe.patch",
    )
    for patch in patches:
        for raw in patch.read_text(encoding="utf-8").splitlines():
            if not raw.startswith("+") or raw.startswith("+++"):
                continue
            stmt = raw[1:].strip()
            if not stmt or stmt.startswith("#"):
                continue
            assert stmt in config_lines, f"{patch.name}: missing {stmt!r} in {CONFIG}"

    # Verify x86_64 guards surround x86-only watchdogs, kexec/SEV, and KERNEL_ZSTD.
    text = CONFIG.read_text(encoding="utf-8")
    tail = text[text.index("enable WATCHDOG") :]
    assert 'case "$arch" in\n    x86_64)\n        module I6300ESB_WDT' in tail
    assert 'case "$arch" in\n    x86_64)\n        enable INTEL_IDLE\n        module ISCSI_IBFT\n        module VMWARE_VMCI_VSOCKETS\n        enable KEXEC_BZIMAGE_VERIFY_SIG\n        enable AMD_MEM_ENCRYPT\n        module SEV_GUEST' in tail
    assert 'case "$arch" in\n    x86_64)\n        remove KERNEL_GZIP\n        enable KERNEL_ZSTD' in tail
