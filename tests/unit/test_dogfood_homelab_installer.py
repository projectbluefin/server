"""Exercise the Homelab installer's host-side log checks without booting QEMU."""

import re
import shlex
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/dogfood-homelab-installer.sh"
VERSION = "26.09.2"
BASE = ("homelab", "kubeadm")
ALL = ("argo-workflows", "homelab", "kubeadm", "kubestellar", "mcp")
# The firmware console of a key enrollment boot whose reset hung, as QEMU
# writes it.
HUNG_ENROLLMENT = (
    "Enrolling secure boot keys from directory: \\loader\\keys\\auto\r\n"
    "Custom Secure Boot keys successfully enrolled, rebooting the system now!\r\n"
)


def check_logs(tmp_path, *, cp=ALL, node=BASE, seed=ALL):
    for role, merged in (("cp", cp), ("node", node)):
        creds = "ignition.config.cred"
        if role == "node":
            creds = "bluefin-cluster.passphrase.cred " + creds
        (tmp_path / f"{role}-2-install.ttyS1.log").write_text(
            "PROBE sysinstall=success 0 homelab-install=success\n"
            "PROBE esp-seed=SHA256SUMS "
            + " ".join(f"{name}_{VERSION}.raw.zst" for name in seed)
            + f" \nPROBE esp-creds={creds}\n"
        )
        extra = (
            "PROBE conf role=control-plane passphrase-lines=0\n"
            "PROBE cp-init=active apply=active/success\n"
            "PROBE cp-nodes-ready=2 nodes=2\n"
            if role == "cp"
            else "PROBE conf role=node passphrase-lines=0\n"
            "PROBE node-joined=yes kubelet=active\n"
            "PROBE node-ready=True\n"
        )
        (tmp_path / f"{role}-3-disk.ttyS1.log").write_text(
            f"PROBE os=bluefin-server {VERSION} secureboot=enabled tpm=tpm0\n"
            "PROBE root=xfs ignition=applied\n"
            f"PROBE fetch=success {'-'.join(merged)}-via-seed seed-left=0\n"
            "PROBE merged="
            + " ".join(f"{name}_{VERSION}" for name in merged)
            + " \nPROBE failed=0\n"
            + extra
        )
    checks = SCRIPT.read_text().split("check() {", 1)[1]
    return subprocess.run(
        ["bash", "-c", 'set -euo pipefail; state="$1"; ver="$2"; '
         'installer=fixture.raw; rc=0; fail() { echo "$*" >&2; exit 1; }; '
         "check() {" + checks, "checks", str(tmp_path), VERSION],
        capture_output=True,
        text=True,
    )


def test_control_plane_addons_and_base_only_node_pass(tmp_path):
    result = check_logs(tmp_path)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("change", [{"cp": BASE}, {"node": ALL}, {"seed": BASE}])
def test_incorrect_role_or_seed_sets_fail(tmp_path, change):
    result = check_logs(tmp_path, **change)
    assert result.returncode != 0
    assert "FAIL:" in result.stderr


def enroll_finish():
    """The done-regex, timeout and serial install() hands finish for the key
    enrollment boot."""
    call = re.search(r'^ *if finish "\$\{role\}-1-enroll" "\$\{VM_PID\}" (.+?); then', SCRIPT.read_text(), re.M)
    assert call
    return shlex.split(call[1])


def finish(tmp_path, *args, name="cp-1-enroll", ttyS0=HUNG_ENROLLMENT, ttyS1="", ttyS2=""):
    """finish <args> against a stand-in QEMU that never exits;
    prints finish's status and whether QEMU still runs once it returns."""
    for serial, text in (("ttyS0", ttyS0), ("ttyS1", ttyS1), ("ttyS2", ttyS2)):
        (tmp_path / f"{name}.{serial}").write_text(text)
    body = re.search(r"^finish\(\) \{\n.*?^\}\n", SCRIPT.read_text(), re.M | re.S)[0]
    return subprocess.run(
        ["bash", "-c", 'set -euo pipefail; state="$1"; name="$2"; shift 2\n' + body
         + "sleep 300 </dev/null >/dev/null 2>&1 &\npid=$!\n"
         "trap 'kill \"${pid}\" 2>/dev/null || true' EXIT\n"
         'rc=0; finish "${name}" "${pid}" "$@" || rc=$?\n'
         'if kill -0 "${pid}" 2>/dev/null; then echo "rc=${rc} qemu running"; else echo "rc=${rc} qemu stopped"; fi\n',
         "finish", str(tmp_path), name, *args],
        capture_output=True,
        text=True,
        timeout=120,
    )


def install_finish():
    """The done-regex, timeout, serial and journal fail-regex install() hands
    finish for the install boot."""
    text = SCRIPT.read_text().replace("\\\n", " ")
    call = re.search(r'^ *finish "\$\{role\}-2-install" "\$\{VM_PID\}" (.+?) \|\| fail', text, re.M)
    assert call
    return shlex.split(call[1])


def test_the_enrollment_marker_ends_a_boot_whose_reset_hangs(tmp_path):
    marker, _, serial = enroll_finish()
    result = finish(tmp_path, marker, "20", serial)
    assert result.stdout.splitlines()[-1] == "rc=0 qemu stopped", result.stderr
    assert marker in (tmp_path / f"cp-1-enroll.{serial}.log").read_text()


def test_without_a_serial_only_the_probe_console_ends_a_boot(tmp_path):
    # The install and disk boots end on their probe's ttyS1 lines.
    marker, _, _ = enroll_finish()
    result = finish(tmp_path, marker, "2")
    assert result.stdout.splitlines()[-1] == "rc=1 qemu stopped"


def test_the_enrollment_checks_the_marker_it_waits_for_on_the_firmware_console():
    marker, _, serial = enroll_finish()
    assert serial == "ttyS0"
    assert f"grep -aq '{marker}' \"${{state}}/${{role}}-1-enroll.{serial}.log\" || fail" in SCRIPT.read_text()


@pytest.mark.parametrize(
    "journal_line",
    [
        "[   12.998492] bluefin systemd[1]: Failed to start Prepare a Homelab install (USB installer).\n",
        "[   12.998859] bluefin systemd[1]: systemd-sysinstall.service: Job systemd-sysinstall.service/start failed with result 'dependency'.\n",
    ],
)
def test_prepare_failure_on_journal_console_stops_install_boot_early(tmp_path, journal_line):
    done_re, _, serial, fail_re = install_finish()
    result = finish(
        tmp_path,
        done_re,
        "20",
        serial,
        fail_re,
        name="node-2-install",
        ttyS0="",
        ttyS1="",
        ttyS2=journal_line,
    )
    assert result.stdout.splitlines()[-1] == "rc=0 qemu stopped", result.stderr
    assert journal_line.strip() in (tmp_path / "node-2-install.ttyS2.log").read_text()


def test_normal_journal_lines_do_not_end_install_boot_early(tmp_path):
    done_re, _, serial, fail_re = install_finish()
    result = finish(
        tmp_path,
        done_re,
        "2",
        serial,
        fail_re,
        name="node-2-install",
        ttyS0="",
        ttyS1="",
        ttyS2="[   12.805919] bluefin systemd[1]: Starting Prepare a Homelab install (USB installer)...\n",
    )
    assert result.stdout.splitlines()[-1] == "rc=1 qemu stopped"


def test_install_protects_stick_and_stops_prior_tpm_and_waits_for_userspace():
    text = SCRIPT.read_text()
    assert 'if=none,id=stick,format=raw,snapshot=on,file=${stick}' in text
    assert 'stop_tpm "${machine}"' in text
    assert '[ -s "${state}/${role}-2-install.ttyS2" ]' in text


def test_stalled_install_attempt_preserves_serial_logs_before_retry(tmp_path):
    text = SCRIPT.read_text()
    finish_body = re.search(r"^finish\(\) \{\n.*?^\}\n", text, re.M | re.S)[0]
    retry_block = re.search(
        r'echo "==> \$\{role\}: installer boot stalled before userspace, retrying"\n(.*?)\n    done\n',
        text,
        re.S,
    )
    assert retry_block is not None
    (tmp_path / "cp-2-install.ttyS0").write_text("[    3.141592] tpm_crb MSFT0101:00: probe failed with -62\r\n")
    (tmp_path / "cp-2-install.ttyS1").write_text("")
    (tmp_path / "cp-2-install.ttyS2").write_text("")
    result = subprocess.run(
        [
            "bash",
            "-c",
            'set -euo pipefail; state="$1"; role=cp; attempt=1\n'
            + finish_body
            + "sleep 300 </dev/null >/dev/null 2>&1 &\nVM_PID=$!\n"
            "trap 'kill \"${VM_PID}\" 2>/dev/null || true' EXIT\n"
            + retry_block[1]
            + '\nif kill -0 "${VM_PID}" 2>/dev/null; then echo "qemu running"; else echo "qemu stopped"; fi\n',
            "stalled",
            str(tmp_path),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[-1] == "qemu stopped"
    assert "probe failed with -62" in (tmp_path / "cp-2-install.stalled1.ttyS0.log").read_text()
    assert (tmp_path / "cp-2-install.stalled1.ttyS1.log").exists()
    assert (tmp_path / "cp-2-install.stalled1.ttyS2.log").exists()
