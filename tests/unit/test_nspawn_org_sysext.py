"""Contracts for the nspawn.org opt-in sysext (elements/oci/nspawn-org-sysext.bst)."""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def test_nspawn_org_sysext_element() -> None:
    element = (ROOT / "elements" / "oci" / "nspawn-org-sysext.bst").read_text(encoding="utf-8")
    assert 'sysext-name: "nspawn-org"' in element
    assert 'sysext-image: "nspawn-org_%{image-version}"' in element
    assert "install -m0755 /runtime%{bindir}/nspawn sysext%{bindir}/nspawn" in element


def test_nspawn_org_pins_both_architectures() -> None:
    atoms = yaml.safe_load((ROOT / "include" / "nspawn.yml").read_text(encoding="utf-8"))["variables"]
    assert re.fullmatch(r"\d+\.\d+\.\d+", atoms["nspawn-org-version"])
    for key in ("nspawn-org-x86-64-sha256", "nspawn-org-arm64-sha256"):
        assert re.fullmatch(r"[0-9a-f]{64}", atoms[key]), key

    bin_el = yaml.safe_load((ROOT / "elements" / "runtimes" / "nspawn-org-bin.bst").read_text(encoding="utf-8"))
    (x86_source,) = bin_el["sources"]
    assert x86_source["url"].endswith("-x86_64-linux.tar.gz")
    assert x86_source["ref"] == "%{nspawn-org-x86-64-sha256}"
    (arm_block,) = bin_el["(?)"]
    (arm_source,) = arm_block['arch == "aarch64"']["sources"]
    assert arm_source["url"].endswith("-aarch64-linux.tar.gz")
    assert arm_source["ref"] == "%{nspawn-org-arm64-sha256}"


def test_nspawn_org_sysupdate_transfer_and_feature() -> None:
    transfer = (ROOT / "files" / "os" / "sysupdate.d" / "43-nspawn-org.transfer").read_text(encoding="utf-8")
    assert "Features=nspawn-org" in transfer
    assert "MatchPattern=nspawn-org_@v.raw.zst" in transfer
    assert "Path=/var/lib/extensions" in transfer

    feature = (ROOT / "files" / "os" / "sysupdate.d" / "nspawn-org.feature").read_text(encoding="utf-8")
    assert "Description=" in feature


def test_nspawn_org_is_bundled_and_enabled_in_home_server() -> None:
    image = (ROOT / "elements" / "oci" / "bluefin-server-image.bst").read_text(encoding="utf-8")
    assert "oci/nspawn-org-sysext.bst" in image
    assert "/sysext/nspawn-org/nspawn-org_%{image-version}.raw.zst" in image

    home_bu = (ROOT / "files" / "homebrew" / "templates" / "home-server.bu").read_text(encoding="utf-8")
    assert "/etc/sysupdate.d/nspawn-org.feature.d/50-home-server.conf" in home_bu
    assert "Enabled=true" in home_bu
