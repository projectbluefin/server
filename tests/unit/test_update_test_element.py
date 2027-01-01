"""Contract checks for the slim CI update-test element and option."""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def test_update_test_only_defaults_to_false() -> None:
    option = yaml.safe_load((ROOT / "project.conf").read_text(encoding="utf-8"))["options"]["update_test_only"]
    assert option["type"] == "bool"
    assert option["default"] is False


def test_update_test_element_stages_only_required_update_sysexts() -> None:
    element = yaml.safe_load(
        (ROOT / "elements" / "oci" / "bluefin-server-update-test.bst").read_text(encoding="utf-8")
    )
    deps = {d if isinstance(d, str) else d["filename"] for d in element["build-depends"]}
    sysexts = {d for d in deps if d.endswith("-sysext.bst")}
    assert sysexts == {
        "oci/zfs-sysext.bst",
        "oci/nvidia-open-595-sysext.bst",
        "oci/nvidia-container-toolkit-sysext.bst",
    }
    assert "oci/bluefin-server-sbom.bst" not in deps
    assert "homelab/homelab-templates.bst" not in deps
    assert "homebrew/templates.bst" not in deps
