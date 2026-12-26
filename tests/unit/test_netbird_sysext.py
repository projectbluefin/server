"""Contracts for the NetBird opt-in sysext (elements/oci/netbird-sysext.bst)."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_netbird_sysext_element_and_files() -> None:
    element = (ROOT / "elements" / "oci" / "netbird-sysext.bst").read_text(encoding="utf-8")
    assert 'sysext-name: "netbird"' in element
    assert "netbird.service" in element
    assert "80-netbird.preset" in element

    preset = (ROOT / "files" / "netbird" / "sysext" / "80-netbird.preset").read_text(encoding="utf-8")
    assert "disable netbird.service" in preset

    service = (ROOT / "files" / "netbird" / "sysext" / "netbird.service").read_text(encoding="utf-8")
    assert "ExecStart=/usr/bin/netbird service run" in service


def test_netbird_sysupdate_transfer_and_feature() -> None:
    transfer = (ROOT / "files" / "os" / "sysupdate.d" / "45-netbird.transfer").read_text(encoding="utf-8")
    assert "Features=netbird" in transfer
    assert "MatchPattern=netbird_@v.raw.zst" in transfer
    assert "Path=/var/lib/extensions" in transfer

    feature = (ROOT / "files" / "os" / "sysupdate.d" / "netbird.feature").read_text(encoding="utf-8")
    assert "Description=" in feature


def test_netbird_is_bundled_on_installer_esp_and_image() -> None:
    image = (ROOT / "elements" / "oci" / "bluefin-server-image.bst").read_text(encoding="utf-8")
    assert "oci/netbird-sysext.bst" in image
    assert "/sysext/netbird/netbird_%{image-version}.raw.zst" in image
