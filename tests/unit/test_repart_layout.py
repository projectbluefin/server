"""Invariants of the installed-disk partition layout (files/os/repart.d).

The same definitions serve three consumers:

* ``systemd-sysinstall`` (via the UUID-pinned copy bluefin-server-boot.bst
  exports) writes the ESP and usr slot A from the running image,
* the installed system's initrd ``systemd-repart`` (reading
  /sysusr/usr/lib/repart.d) creates slot B and root on first boot,
* ``systemd-sysupdate`` later fills slot B, matching the labels below.

Pure static checks: no BuildStream, no block devices.
"""


from pathlib import Path

import pytest

from _systemd import SystemdFile

REPO_ROOT = Path(__file__).resolve().parents[2]
REPART_DIR = REPO_ROOT / "files" / "os" / "repart.d"
SYSUPDATE_DIR = REPO_ROOT / "files" / "os" / "sysupdate.d"
BOOT_ELEMENT = REPO_ROOT / "elements" / "oci" / "bluefin-server-boot.bst"
IMAGE_ELEMENT = REPO_ROOT / "elements" / "oci" / "bluefin-server-image.bst"

EXPECTED = {
    "10-esp.conf": "esp",
    "20-usr-a.conf": "usr",
    "21-usr-verity-a.conf": "usr-verity",
    "30-usr-b.conf": "usr",
    "31-usr-verity-b.conf": "usr-verity",
    "50-root.conf": "root",
}


def load(path: Path) -> dict[str, str]:
    return {key: values[-1] for key, values in SystemdFile(path).sections["Partition"].items()}


def transfer_target(name: str) -> dict[str, str]:
    return {key: values[-1] for key, values in SystemdFile(SYSUPDATE_DIR / name).sections["Target"].items()}


def test_layout_files_and_types():
    found = {p.name: load(p)["Type"] for p in sorted(REPART_DIR.glob("*.conf"))}
    assert found == EXPECTED


@pytest.mark.parametrize(
    "a,b",
    [("20-usr-a.conf", "30-usr-b.conf"), ("21-usr-verity-a.conf", "31-usr-verity-b.conf")],
)
def test_ab_slots_are_declared_alike(a: str, b: str):
    slot_a, slot_b = load(REPART_DIR / a), load(REPART_DIR / b)
    assert slot_a["SizeMinBytes"] == slot_b["SizeMinBytes"]
    assert slot_a["SizeMaxBytes"] == slot_b["SizeMaxBytes"]


def test_usr_slots_have_room_to_grow_but_never_shrink_below_the_installed_size():
    # systemd-repart cannot resize a partition that exists, and refuses a
    # layout whose minimum no longer fits the free space: raising SizeMinBytes
    # would fail the first-boot repart of every disk installed with 2G
    # slots ("Can't fit requested partitions", verified with systemd 259).
    # A range lets new installs take more while those disks see "No changes".
    for name in ("20-usr-a.conf", "30-usr-b.conf"):
        slot = load(REPART_DIR / name)
        assert slot["SizeMinBytes"] == "2G", "disks installed with 2G slots must keep matching"
        assert slot["SizeMaxBytes"] == "4G"


def test_verity_slots_stay_fixed():
    for name in ("21-usr-verity-a.conf", "31-usr-verity-b.conf"):
        slot = load(REPART_DIR / name)
        assert slot["SizeMinBytes"] == slot["SizeMaxBytes"]


def test_slot_a_is_copied_from_the_running_image():
    for name in ("20-usr-a.conf", "21-usr-verity-a.conf"):
        assert load(REPART_DIR / name)["CopyBlocks"] == "auto"


def test_slot_b_starts_empty_for_sysupdate():
    for name in ("30-usr-b.conf", "31-usr-verity-b.conf"):
        part = load(REPART_DIR / name)
        assert part["Label"] == "_empty"
        assert "CopyBlocks" not in part


def test_an_interrupted_update_does_not_fail_repart():
    # systemd-sysupdate gives a slot it is filling a temporary partition type.
    # If the update is interrupted, repart sees no slot B, cannot fit a new one
    # and fails on every boot, unless both halves of the slot may be left out.
    priorities = {p.name: int(load(p).get("Priority", "0")) for p in REPART_DIR.glob("*.conf")}
    usr, verity = priorities.pop("30-usr-b.conf"), priorities.pop("31-usr-verity-b.conf")
    assert usr == verity > 0
    assert set(priorities.values()) == {0}, "only slot B may be left out"


def test_installer_definitions_never_leave_out_slot_b():
    # With Priority= the installer would accept a disk that has no room for
    # slot B, and that machine could never update.
    text = BOOT_ELEMENT.read_text(encoding="utf-8")
    copied = text.index("cp /repart/usr/lib/repart.d/*.conf")
    strip = """sed -i '/^Priority=/d' "${d}/30-usr-b.conf" "${d}/31-usr-verity-b.conf\""""
    assert text.index(strip) > copied
    assert text.index("if grep -H '^Priority=' \"${d}\"/*.conf; then") > text.index(strip)


@pytest.mark.parametrize(
    "repart,transfer",
    [("20-usr-a.conf", "10-usr.transfer"), ("21-usr-verity-a.conf", "11-usr-verity.transfer")],
)
def test_slot_labels_match_the_sysupdate_target_pattern(repart: str, transfer: str):
    part = load(REPART_DIR / repart)
    target = transfer_target(transfer)
    assert part["Label"].replace("%A", "@v") == target["MatchPattern"]
    assert part["Type"] == target["MatchPartitionType"]


def test_root_is_persistent_xfs_with_mount_points():
    root = load(REPART_DIR / "50-root.conf")
    assert root["Format"] == "xfs"
    assert root["FactoryReset"] == "yes"
    directories = SystemdFile(REPART_DIR / "50-root.conf").words("Partition", "MakeDirectories")
    for directory in ("/usr", "/etc", "/efi", "/var"):
        assert directory in directories


def test_boot_element_pins_slot_a_uuids_for_sysinstall():
    text = BOOT_ELEMENT.read_text(encoding="utf-8")
    assert "cp /repart/usr/lib/repart.d/*.conf" in text
    assert '>> "${d}/20-usr-a.conf"' in text
    assert '>> "${d}/21-usr-verity-a.conf"' in text


def test_netboot_does_not_automount_the_in_ram_esp():
    # On a diskless boot the gpt-auto generator finds the ESP through the
    # block device backing /usr. After systemd-sysext merges an extension
    # /usr is an overlay, the regenerated boot.mount disappears, and the
    # orphaned boot.automount hangs systemd-boot-update.service (seen on
    # legacy BIOS netboot, where no EFI loader variable names the ESP).
    netboot = BOOT_ELEMENT.read_text(encoding="utf-8").split("netboot-cmdline:")[1]
    netboot = netboot.split("disk-cmdline:")[0]
    assert "systemd.mask=boot.automount" in netboot
    assert "systemd.mask=boot.mount" in netboot


def test_image_element_pins_ddi_esp_repart_to_loop_ref_partitions():
    text = IMAGE_ELEMENT.read_text(encoding="utf-8")
    assert "CopyBlocks=/dev/disk/by-loop-ref/rootdisk.raw-part1" in text
    assert "CopyBlocks=/dev/disk/by-loop-ref/rootdisk.raw-part2" in text
    assert "grep -q '^CopyBlocks=/dev/disk/by-loop-ref/rootdisk.raw-part1$' \"${esp}/bluefin/repart.d/20-usr-a.conf\"" in text
    assert "grep -q '^CopyBlocks=/dev/disk/by-loop-ref/rootdisk.raw-part2$' \"${esp}/bluefin/repart.d/21-usr-verity-a.conf\"" in text


def test_slot_a_source_definitions_use_copyblocks_auto():
    assert load(REPART_DIR / "20-usr-a.conf")["CopyBlocks"] == "auto"
    assert load(REPART_DIR / "21-usr-verity-a.conf")["CopyBlocks"] == "auto"

