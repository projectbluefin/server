"""Contracts for automatic updates on installed nodes and the boot health gate.

Installed nodes run systemd-sysupdate.timer and systemd-sysupdate-reboot.timer
by vendor preset; Kubernetes nodes leave the reboot to kured; diskless and USB
installer boots keep every update unit inert; operator lock files hold the
local reboot; boot-complete.target requires that no unit failed before
systemd-bless-boot marks a counted UKI good.
"""


import configparser
import os
import shlex
import stat
import subprocess
from pathlib import Path

import pytest
import yaml

from _systemd import SystemdFile

ROOT = Path(__file__).resolve().parents[2]
UNITS = ROOT / "files" / "os" / "systemd" / "system"
PRESETS = ROOT / "files" / "os" / "systemd" / "system-preset"
PRESET = PRESETS / "80-bluefin-updates.preset"
ELEMENTS = ROOT / "elements" / "bluefin-server"
KURED = UNITS / "systemd-sysupdate.service.d" / "20-kured.conf"
INTERLOCK = UNITS / "systemd-sysupdate-reboot.service.d" / "20-interlock.conf"
BOOT_COMPLETE_HOOK = UNITS / "systemd-sysupdate.service.d" / "30-boot-complete.conf"
DISKLESS_ONLY = "/run/machines/rootdisk.raw"


def ini(path: Path) -> configparser.ConfigParser:
    parser = configparser.ConfigParser(strict=False, interpolation=None)
    parser.optionxform = str
    parser.read_string(path.read_text(encoding="utf-8"))
    return parser


def values(path: Path, key: str) -> list[str]:
    """Every value of <key> in order; configparser keeps only the last one."""
    return [
        line.split("=", 1)[1]
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.startswith(f"{key}=")
    ]


def conditions(path: Path) -> list[str]:
    return [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.startswith("Condition")
    ]


def preset_lines() -> list[list[str]]:
    return [
        line.split()
        for line in PRESET.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]


def test_preset_enables_the_update_timers_and_the_health_gate() -> None:
    assert preset_lines() == [
        ["enable", "systemd-sysupdate.timer"],
        ["enable", "systemd-sysupdate-reboot.timer"],
        ["enable", "systemd-boot-check-no-failures.service"],
        ["enable", "bluefin-boot-deadline.timer"],
    ]


@pytest.mark.parametrize(
    "name",
    [
        "bluefin-boot-deadline.service",
        "bluefin-boot-deadline.timer",
        "systemd-sysupdate-reboot.service.d/10-diskless.conf",
        "systemd-sysupdate-reboot.timer.d/10-diskless.conf",
        "systemd-sysupdate.service.d/10-diskless.conf",
        "systemd-sysupdate.timer.d/10-diskless.conf",
    ],
)
def test_update_units_are_inert_on_diskless_and_installer_boots(name: str) -> None:
    unit = SystemdFile(UNITS / name)
    assert f"!{DISKLESS_ONLY}" in unit.values("Unit", "ConditionPathExists")
    assert unit.values("Unit", "ConditionKernelCommandLine") == ["!root=tmpfs"]


@pytest.mark.parametrize("diskless", [True, False])
def test_sysupdated_masks_the_uki_transfer_only_on_diskless_boots(tmp_path: Path, host_bin: Path, diskless: bool) -> None:
    # Without $BOOT, a transfer relative to it fails every sysupdate verb and
    # leaves sysupdated with no host target (#375); the UKI is the only one.
    needs_boot = [
        p.name
        for p in sorted((ROOT / "files" / "os" / "sysupdate.d").glob("*.transfer"))
        if ini(p)["Target"].get("PathRelativeTo", "root") != "root"
    ]
    assert needs_boot == ["20-uki.transfer", "21-uki-mainline.transfer"]

    argv = shlex.split(ini(UNITS / "systemd-sysupdated.service.d" / "10-diskless.conf")["Service"]["ExecStartPre"])
    assert argv == ["/usr/libexec/bluefin-host", "mask-uki-transfer"]
    if diskless:
        (tmp_path / "run" / "machines").mkdir(parents=True)
        (tmp_path / "run" / "machines" / "rootdisk.raw").touch()
    for _ in range(2):
        subprocess.run([str(host_bin / "bluefin-host"), argv[1], f"--root={tmp_path}"], check=True)

    for name in needs_boot:
        mask = tmp_path / "run" / "sysupdate.d" / name
        if diskless:
            assert mask.is_symlink() and os.readlink(mask) == "/dev/null"
        else:
            assert not mask.is_symlink() and not mask.exists()

def test_kured_flag_is_set_only_when_an_update_is_pending() -> None:
    service = ini(KURED)["Service"]
    assert "ExecStartPost" not in service, "Type=simple: ExecStartPost runs before the update"
    cmd = service["ExecStopPost"]
    # bluefin-update-pending wraps `systemd-sysupdate pending` and says no
    # when that version already failed its boot tries (test_update_pending.py).
    # `bluefin-host kured-flag` touches /run/reboot-required when
    # bluefin-update-pending reports an update (test_update_pending.py runs it).
    assert cmd == "/usr/libexec/bluefin-host kured-flag"
    for dropin in (UNITS / "systemd-sysupdate.service.d").iterdir():
        keys = {key for section in ini(dropin).values() for key in section}
        assert "ExecStartPost" not in keys, dropin
        assert "ExecStart" not in keys, dropin


def test_reboot_is_held_by_the_operator_lock_files() -> None:
    # From projectbluefin/server#182: a failed condition skips the unit.
    assert conditions(INTERLOCK) == [
        "ConditionPathExists=!/run/reboot-lock",
        "ConditionPathExists=!/etc/reboot-lock",
    ]
    # One interlock drop-in: #182's reboot-coordination.conf must not come back.
    assert sorted(p.name for p in INTERLOCK.parent.iterdir()) == ["10-diskless.conf", "20-interlock.conf"]


def test_reboot_skips_an_update_that_already_failed_its_tries() -> None:
    conds = values(INTERLOCK, "ExecCondition")
    assert len(conds) == 2
    assert conds[0] == "/usr/libexec/bluefin-update-pending"


def _run_interlock(
    tmp_path: Path, host_bin: Path, states: dict[str, str], substates: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    argv = shlex.split(values(INTERLOCK, "ExecCondition")[1])
    assert argv == ["/usr/libexec/bluefin-host", "kube-interlock"], argv
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    fake = bindir / "systemctl"
    lines = ["#!/bin/sh", 'if [ "$1 $2 $3" = "show -P SubState" ]; then', '  case "$4" in']
    for unit, sub in (substates or {}).items():
        lines.append(f"    {unit}) echo {sub} ;;")
    lines += ["  esac", "  exit 0", "fi", '[ "$1" = is-active ] || exit 99', 'case "$2" in']
    for unit, state in states.items():
        lines.append(f'  {unit}) echo {state}; [ {state} = active ]; exit $? ;;')
    lines += ["esac", "echo inactive", "exit 3"]
    fake.write_text("\n".join(lines) + "\n", encoding="utf-8")
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    env = dict(os.environ, PATH=f"{bindir}:{os.environ['PATH']}")
    return subprocess.run([str(host_bin / "bluefin-host"), argv[1]], capture_output=True, text=True, env=env)


def test_reboot_proceeds_without_kubernetes(tmp_path: Path, host_bin: Path) -> None:
    result = _run_interlock(tmp_path, host_bin, {})
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    "unit,state",
    [
        ("kubelet.service", "active"),
        ("k0scontroller.service", "active"),
        ("k0sworker.service", "active"),
        ("kubelet.service", "activating"),
        ("k0sworker.service", "deactivating"),
    ],
)
def test_reboot_stands_down_while_kubernetes_runs(tmp_path: Path, host_bin: Path, unit: str, state: str) -> None:
    result = _run_interlock(tmp_path, host_bin, {unit: state})
    # 1..254 makes systemd skip the unit instead of failing it.
    assert result.returncode == 1, result.stdout + result.stderr
    assert f"{unit} is {state}: leaving the reboot to kured" in result.stdout


def test_reboot_proceeds_when_kubernetes_is_stopped_or_failed(tmp_path: Path, host_bin: Path) -> None:
    result = _run_interlock(tmp_path, host_bin, {"kubelet.service": "failed", "k0sworker.service": "inactive"})
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("unit", ["kubelet.service", "k0sworker.service"])
def test_reboot_proceeds_when_kubernetes_crash_loops(tmp_path: Path, host_bin: Path, unit: str) -> None:
    # Waiting to restart (a kubeadm kubelet before `kubeadm join`, or a broken
    # one): NotReady, so kured cannot reboot it and nothing needs draining.
    result = _run_interlock(tmp_path, host_bin, {unit: "activating"}, {unit: "auto-restart"})
    assert result.returncode == 0, result.stdout + result.stderr


def test_kured_hook_moved_into_the_unit_directory() -> None:
    stack = yaml.safe_load((ELEMENTS / "os-stack.bst").read_text(encoding="utf-8"))["depends"]
    assert "bluefin-server/os-kured-hook.bst" not in stack
    assert not (ROOT / "files" / "os" / "systemd" / "systemd-sysupdate.service.d").exists()


def test_update_checks_wait_for_a_counted_boot_to_be_judged() -> None:
    # An unreachable update source must never fail a unit before
    # systemd-boot-check-no-failures has blessed a boot-counted image.
    assert ini(BOOT_COMPLETE_HOOK)["Unit"]["After"] == "boot-complete.target"
