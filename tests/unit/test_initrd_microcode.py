"""Contracts for early x86_64 CPU microcode embedded in UKIs."""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
PIN = ROOT / "include" / "microcode.yml"
ELEMENT = ROOT / "elements" / "bluefin-server" / "initrd" / "initrd-microcode.bst"
BOOT = ROOT / "elements" / "oci" / "bluefin-server-boot.bst"
SBOM = ROOT / "elements" / "oci" / "bluefin-server-sbom.bst"


def test_microcode_pin_is_valid() -> None:
    vars_ = yaml.safe_load(PIN.read_text(encoding="utf-8"))["variables"]
    assert re.fullmatch(r"\d{8}", vars_["intel-ucode-version"])
    assert re.fullmatch(r"[0-9a-f]{64}", vars_["intel-ucode-sha256"])


def test_initrd_microcode_element_is_x86_guarded_and_reproducible() -> None:
    text = ELEMENT.read_text(encoding="utf-8")
    data = yaml.safe_load(text)
    assert data["kind"] == "manual"
    assert "include/microcode.yml" in data["(@)"]
    assert data["variables"]["strip-binaries"] == ""

    cond = data["(?)"][0]
    assert 'arch == "x86_64"' in cond
    x64 = cond['arch == "x86_64"']
    deps = [d["filename"] if isinstance(d, dict) else d for d in x64["build-depends"]["(>)"]]
    assert "freedesktop-sdk.bst:components/linux-firmware.bst" in deps
    assert any(s.get("kind") == "tar" and "%{intel-ucode-version}" in s.get("url", "") for s in x64["sources"])

    assert "cpio -o -H newc --reproducible" in text
    assert "find -L /linux-firmware/usr/lib/firmware/amd-ucode" in text
    assert "AuthenticAMD.bin" in text
    assert "GenuineIntel.bin" in text


def test_boot_and_sbom_wire_microcode_on_x86_64() -> None:
    boot = BOOT.read_text(encoding="utf-8")
    assert "bluefin-server/initrd/initrd-microcode.bst" in boot
    assert "set -- --microcode=/ucode/ucode.cpio \"$@\"" in boot

    sbom = SBOM.read_text(encoding="utf-8")
    assert "bluefin-server/initrd/initrd-microcode.bst" in sbom
    assert "freedesktop-sdk.bst:components/linux-firmware.bst" in sbom
