"""scripts/ci/install-qemu-ovmf.sh keeps /dev/kvm usable via a udev rule, not a one-off chmod.

- A transient `chmod 666 /dev/kvm` is undone when a later `apt-get` triggers
  `needrestart` to restart `systemd-udevd` (#781).
- The script installs the 99-kvm4all udev rule, reloads/triggers/settles udev,
  and fails with an error annotation if /dev/kvm is not read-writable.
"""

import os
import re
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "ci" / "install-qemu-ovmf.sh"
BASH = shutil.which("bash") or "/bin/bash"
EXPECTED_RULE = 'KERNEL=="kvm", GROUP="kvm", MODE="0666", OPTIONS+="static_node=kvm"'


def make_runner(tmp_path: Path, *, kvm_present: bool = True) -> tuple[dict[str, str], Path, Path, Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "calls.log"
    for name, body in (
        ("sudo", '#!/bin/sh\nexec "$@"\n'),
        ("apt-get", f'#!/bin/sh\necho "apt-get $*" >> "{calls}"\n'),
        ("udevadm", f'#!/bin/sh\necho "udevadm $*" >> "{calls}"\n'),
        ("curl", f'#!/bin/sh\necho "curl $*" >> "{calls}"\n'),
        # Read stdin like the real tool: a stub that exits first kills the piping
        # `echo` with SIGPIPE, and pipefail turns that into exit 141.
        ("sha256sum", f'#!/bin/sh\necho "sha256sum $* < $(cat)" >> "{calls}"\n'),
        ("bsdtar", f'#!/bin/sh\necho "bsdtar $*" >> "{calls}"\n'),
    ):
        tool = bin_dir / name
        tool.write_text(body, encoding="utf-8")
        tool.chmod(0o755)
    rule = tmp_path / "99-kvm4all.rules"
    kvm = tmp_path / "kvm"
    if kvm_present:
        kvm.touch()
        kvm.chmod(0o666)
    runner_temp = tmp_path / "runner-temp"
    runner_temp.mkdir()
    github_env = tmp_path / "github.env"
    github_env.touch()
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "RUNNER_TEMP": str(runner_temp),
        "GITHUB_ENV": str(github_env),
        "KVM_UDEV_RULE": str(rule),
        "KVM_DEVICE": str(kvm),
    }
    return env, rule, calls, github_env


def test_install_script_writes_kvm_udev_rule_instead_of_chmod(tmp_path: Path) -> None:
    code_lines = [
        line for line in SCRIPT.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("#")
    ]
    code = "\n".join(code_lines)
    assert "chmod " not in code
    assert "/etc/udev/rules.d/99-kvm4all.rules" in code

    env, rule, calls, github_env = make_runner(tmp_path)
    out = subprocess.run([BASH, str(SCRIPT)], env=env, capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stdout + out.stderr
    assert rule.read_text(encoding="utf-8").strip() == EXPECTED_RULE

    call_lines = calls.read_text(encoding="utf-8").splitlines()
    checksum_calls = [line for line in call_lines if line.startswith("sha256sum ")]
    assert len(checksum_calls) == 1
    rpm = re.escape(f"{env['RUNNER_TEMP']}/edk2-ovmf.rpm")
    assert re.fullmatch(rf"sha256sum -c - < [0-9a-f]{{64}}  {rpm}", checksum_calls[0])
    udev_calls = [line for line in call_lines if line.startswith("udevadm ")]
    assert udev_calls == [
        "udevadm control --reload-rules",
        "udevadm trigger --name-match=kvm",
        "udevadm settle",
    ]
    exported = dict(line.split("=", 1) for line in github_env.read_text(encoding="utf-8").splitlines())
    assert set(exported) == {"OVMF_CODE", "OVMF_CODE_INSECURE", "OVMF_VARS", "OVMF_VARS_FOREIGN"}


def test_install_script_fails_when_kvm_is_not_read_writable(tmp_path: Path) -> None:
    env, _rule, _calls, _github_env = make_runner(tmp_path, kvm_present=False)
    out = subprocess.run([BASH, str(SCRIPT)], env=env, capture_output=True, text=True, check=False)
    assert out.returncode == 1
    assert "::error::" in out.stdout
    assert "is not read-writable" in out.stdout
