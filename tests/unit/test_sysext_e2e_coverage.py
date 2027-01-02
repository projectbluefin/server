"""Every shipped sysext must have active E2E coverage wired into CI."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
IMAGE_BST = ROOT / "elements" / "oci" / "bluefin-server-image.bst"
BOOT_TEST = ROOT / "scripts" / "ci" / "boot-test.sh"
E2E_OPT_IN = ROOT / "scripts" / "ci" / "e2e-opt-in.sh"

# Canonical map: sysext prefix -> dogfood script that exercises it live in QEMU.
SYSEXT_E2E = {
    "zfs": "scripts/dogfood-install.sh",
    "nvidia-open-595": "scripts/dogfood-nvidia.sh",
    "nvidia-open-620": "scripts/dogfood-nvidia.sh",
    "nvidia-container-toolkit": "scripts/dogfood-nvidia.sh",
    "kubeadm": "scripts/dogfood-kubeadm.sh",
    "homelab": "scripts/dogfood-homelab-templates.sh",
    "argo-workflows": "scripts/dogfood-homelab-templates.sh",
    "mcp": "scripts/dogfood-homelab-templates.sh",
    "kubestellar": "scripts/dogfood-homelab-templates.sh",
    "k0s": "scripts/dogfood-k0s.sh",
    "podman": "scripts/dogfood-sysexts.sh",
    "docker": "scripts/dogfood-sysexts.sh",
    "nspawn-org": "scripts/dogfood-sysexts.sh",
    "tailscale": "scripts/dogfood-sysexts.sh",
    "netbird": "scripts/dogfood-sysexts.sh",
    "amd-gpu": "scripts/dogfood-hardware.sh",
    "firmware-server-nic": "scripts/dogfood-hardware.sh",
    "intel-gpu": "scripts/dogfood-hardware.sh",
    "drbd": "scripts/dogfood-hardware.sh",
}


def shipped_sysexts() -> set[str]:
    text = IMAGE_BST.read_text(encoding="utf-8")
    # Every sysext staged by bluefin-server-image.bst comes from /sysext/<name>/*.raw.zst.
    found = set(re.findall(r"/sysext/([a-z0-9-]+)/", text))
    assert found, "no sysexts parsed from bluefin-server-image.bst"
    return found


def test_every_shipped_sysext_has_an_e2e_script_wired_in_ci() -> None:
    shipped = shipped_sysexts()
    missing = shipped - set(SYSEXT_E2E)
    stale = set(SYSEXT_E2E) - shipped
    assert not missing, f"shipped sysexts without E2E coverage mapping: {sorted(missing)}"
    assert not stale, f"stale sysext E2E coverage mappings: {sorted(stale)}"

    boot_text = BOOT_TEST.read_text(encoding="utf-8")
    opt_in_text = E2E_OPT_IN.read_text(encoding="utf-8")
    opt_in_scenarios = set(
        re.search(r"^scenarios=\(([^)]+)\)", opt_in_text, re.M).group(1).split()
    )
    wired_scripts = set(re.findall(r"scripts/dogfood-[a-z0-9-]+\.sh", boot_text))
    wired_scripts |= {f"scripts/dogfood-{name}.sh" for name in opt_in_scenarios}

    for sysext, script_rel in sorted(SYSEXT_E2E.items()):
        script_path = ROOT / script_rel
        assert script_path.is_file(), f"{sysext}: missing {script_rel}"
        assert script_rel in wired_scripts, f"{sysext}: {script_rel} is not wired into CI"
        needle = "nvidia" if sysext.startswith("nvidia-open-") else sysext
        assert needle in script_path.read_text(encoding="utf-8"), (
            f"{sysext}: {script_rel} does not reference {needle!r}"
        )
