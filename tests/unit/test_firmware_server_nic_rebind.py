"""Unit tests for files/firmware-server-nic/sysext/firmware-server-nic-rebind."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "files" / "firmware-server-nic" / "sysext" / "firmware-server-nic-rebind"


def _make_dev(
    devices: Path,
    bdf: str,
    dev_class: str,
    *,
    bound: bool = False,
    vf: bool = False,
    driver_override: str | None = None,
) -> Path:
    dev = devices / bdf
    dev.mkdir(parents=True)
    (dev / "class").write_text(f"{dev_class}\n", encoding="utf-8")
    if bound:
        (dev / "driver").symlink_to("/sys/bus/pci/drivers/ice")
    if vf:
        (dev / "physfn").symlink_to("../0000:00:00.0")
    if driver_override is not None:
        (dev / "driver_override").write_text(f"{driver_override}\n", encoding="utf-8")
    return dev


def test_rebind_probes_only_unbound_non_vf_ethernet_without_override(tmp_path: Path) -> None:
    pci_root = tmp_path / "sys" / "bus" / "pci"
    devices = pci_root / "devices"
    devices.mkdir(parents=True)
    drivers_probe = pci_root / "drivers_probe"
    drivers_probe.write_text("", encoding="utf-8")

    # Should probe: unbound Ethernet with no override, and unbound Ethernet with "(null)".
    _make_dev(devices, "0000:01:00.0", "0x020000")
    _make_dev(devices, "0000:01:00.1", "0x020080", driver_override="(null)")

    # Should skip: already bound, SR-IOV VF, explicit override, AMD PSP, GPU.
    _make_dev(devices, "0000:02:00.0", "0x020000", bound=True)
    _make_dev(devices, "0000:03:00.0", "0x020000", vf=True)
    _make_dev(devices, "0000:04:00.0", "0x020000", driver_override="vfio-pci")
    _make_dev(devices, "0000:05:00.0", "0x108000")
    _make_dev(devices, "0000:06:00.0", "0x030000")

    # Capture every write (drivers_probe is a regular file here, so each write
    # overwrites it; wrap with a FIFO or check via a shell-free file redirect:
    # use O_APPEND? The script uses `>`, so test both individually and assert
    # via a recording script is not possible — instead assert each device class
    # in isolation, guaranteeing exact probe semantics.)
    result = subprocess.run(
        ["/bin/sh", str(SCRIPT)],
        env={"PATH": "/usr/bin:/bin", "SYSFS_PCI_ROOT": str(pci_root)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert drivers_probe.read_text(encoding="utf-8").strip() in {"0000:01:00.0", "0000:01:00.1"}

    # Verify every guard in isolation so none can mask another.
    cases = [
        ("0000:01:00.0", "0x020000", {}, True),
        ("0000:01:00.1", "0x020080", {"driver_override": "(null)"}, True),
        ("0000:02:00.0", "0x020000", {"bound": True}, False),
        ("0000:03:00.0", "0x020000", {"vf": True}, False),
        ("0000:04:00.0", "0x020000", {"driver_override": "vfio-pci"}, False),
        ("0000:05:00.0", "0x108000", {}, False),
        ("0000:06:00.0", "0x030000", {}, False),
    ]
    for bdf, dev_class, kwargs, should_probe in cases:
        case_root = tmp_path / f"case-{bdf.replace(':', '-')}"
        case_devs = case_root / "devices"
        case_devs.mkdir(parents=True)
        case_probe = case_root / "drivers_probe"
        case_probe.write_text("", encoding="utf-8")
        _make_dev(case_devs, bdf, dev_class, **kwargs)

        res = subprocess.run(
            ["/bin/sh", str(SCRIPT)],
            env={"PATH": "/usr/bin:/bin", "SYSFS_PCI_ROOT": str(case_root)},
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0, f"{bdf}: {res.stderr}"
        written = case_probe.read_text(encoding="utf-8").strip()
        expected = bdf if should_probe else ""
        assert written == expected, f"{bdf}: expected {expected!r}, got {written!r}"


def test_rebind_exits_zero_when_drivers_probe_missing_or_readonly(tmp_path: Path) -> None:
    missing_root = tmp_path / "missing"
    missing_root.mkdir()
    res_missing = subprocess.run(
        ["/bin/sh", str(SCRIPT)],
        env={"PATH": "/usr/bin:/bin", "SYSFS_PCI_ROOT": str(missing_root)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_missing.returncode == 0, res_missing.stderr

    if os.geteuid() != 0:
        ro_root = tmp_path / "ro"
        ro_root.mkdir()
        ro_probe = ro_root / "drivers_probe"
        ro_probe.write_text("", encoding="utf-8")
        ro_probe.chmod(0o444)
        res_ro = subprocess.run(
            ["/bin/sh", str(SCRIPT)],
            env={"PATH": "/usr/bin:/bin", "SYSFS_PCI_ROOT": str(ro_root)},
            capture_output=True,
            text=True,
            check=False,
        )
        assert res_ro.returncode == 0, res_ro.stderr
