"""Contracts for the nspawn.org opt-in sysext (elements/oci/nspawn-org-sysext.bst)."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_nspawn_org_sysext_element() -> None:
    element = (ROOT / "elements" / "oci" / "nspawn-org-sysext.bst").read_text(encoding="utf-8")
    assert 'sysext-name: "nspawn-org"' in element
    assert 'sysext-image: "nspawn-org_%{image-version}"' in element
    assert "install -m0755 /runtime%{bindir}/nspawn sysext%{bindir}/nspawn" in element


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
