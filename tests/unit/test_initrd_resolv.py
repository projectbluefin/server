"""The initrd ships systemd-resolved but, without this symlink, no /etc/resolv.conf,
so libc (and importd/curl) cannot resolve a hostname: only IP-literal pull URLs
worked. Found booting the netboot UKI on Akamai Cloud, where the pull URL is
github.com. tmpfiles.d rules for it exist but are not applied in the initrd,
so the link is shipped directly."""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LINK = ROOT / "files" / "initrd" / "etc" / "resolv.conf"


def test_initrd_points_libc_at_the_resolved_stub() -> None:
    assert LINK.is_symlink()
    assert os.readlink(LINK) == "../run/systemd/resolve/stub-resolv.conf"


def test_the_initrd_config_element_ships_files_initrd_and_is_in_the_initrd_stack() -> None:
    import yaml

    elements = ROOT / "elements" / "bluefin-server" / "initrd"
    config = yaml.safe_load((elements / "initrd-config.bst").read_text(encoding="utf-8"))
    assert {"kind": "local", "path": "files/initrd"} in config["sources"]
    stack = yaml.safe_load((elements / "initrd-stack.bst").read_text(encoding="utf-8"))["depends"]
    assert "bluefin-server/initrd/initrd-config.bst" in stack
