"""Vendor drop-ins ship in /usr, so A/B updates reach installed nodes.

A disk install keeps /etc across A/B updates, and the factory /etc reaches it
through tmpfiles ``C``, which never overwrites. A drop-in shipped there stays
at the version the node first booted. The sysctl and journald drop-ins are
read from /usr/lib directly. sshd has no /usr config directory, so its
drop-in stays a regular file in /etc that ``bluefin-migrate-etc-vendor``
refreshes from /usr every boot while the copy is still a version an image
shipped, and removes the sysctl/journald copies older images left on the
same terms. A regular file, never a link into /usr: after systemd-boot
falls back to the previous UKI (three failed boots), a link would dangle
in the persistent /etc and sshd would refuse to start.
"""


import hashlib
import os
import subprocess
from pathlib import Path

import yaml

from _systemd import SystemdFile

ROOT = Path(__file__).resolve().parents[2]
ELEMENTS = ROOT / "elements"
USR_ELEMENT = (ELEMENTS / "oci" / "bluefin-server-usr.bst").read_text(encoding="utf-8")
SSHD_ELEMENT = yaml.safe_load((ELEMENTS / "bluefin-server" / "os-sshd-config.bst").read_text(encoding="utf-8"))
DROPIN = ROOT / "files" / "os" / "sshd_config.d" / "bluefin-server.conf"
TMPFILES = ROOT / "files" / "os" / "tmpfiles.d"
UNIT = ROOT / "files" / "os" / "systemd" / "system" / "bluefin-migrate-etc-vendor.service"
GO_SOURCE = ROOT / "files" / "homelab" / "cluster" / "internal" / "host" / "etcvendor" / "etcvendor.go"


def test_no_vendor_drop_in_is_written_to_the_factory_etc() -> None:
    assert "/sysroot/etc/sysctl.d" not in USR_ELEMENT
    assert "/sysroot/etc/systemd/journald.conf.d" not in USR_ELEMENT
    assert "> /sysroot/usr/lib/sysctl.d/10-console.conf" in USR_ELEMENT
    assert "> /sysroot/usr/lib/systemd/journald.conf.d/10-console.conf" in USR_ELEMENT
    install = "\n".join(SSHD_ELEMENT["config"]["install-commands"])
    assert '"%{install-root}/usr/lib/bluefin/sshd_config.d/"' in install
    # Only the main sshd_config, which just includes sshd_config.d, stays in /etc.
    assert '"%{install-root}/etc/ssh/sshd_config"' in install
    assert "sshd_config.d" not in install.split("/etc/ssh/sshd_config", 1)[1].split("\n", 1)[0]


def test_no_link_into_usr_leaves_the_sshd_drop_in_on_a_fallback_boot() -> None:
    # No tmpfiles rule may put a link to the /usr sshd drop-in in /etc: a
    # fallback to the previous UKI keeps that persistent /etc, the older
    # /usr has no /usr/lib/bluefin, and sshd exits on the dangling name its
    # Include glob still matches.
    assert not (TMPFILES / "50-bluefin-sshd.conf").exists()
    for rule in TMPFILES.glob("*.conf"):
        assert "bluefin-server.conf" not in rule.read_text(encoding="utf-8"), rule


def test_the_helper_runs_every_boot_after_tmpfiles_and_before_sshd() -> None:
    unit = SystemdFile(UNIT)
    text = UNIT.read_text(encoding="utf-8")
    assert unit.value("Service", "ExecStart") == "/usr/libexec/bluefin-migrate-etc-vendor"
    assert unit.value("Service", "RemainAfterExit") == "yes"
    # No stamp and no installed-only conditions: the refresh must run on
    # every boot, diskless nodes included, or their empty /etc never gets
    # the drop-in and updates never propagate past the first boot.
    assert unit.values("Unit", "ConditionPathExists") == []
    assert unit.values("Unit", "ConditionKernelCommandLine") == []
    assert "etc-vendor-migrate.stamp" not in text
    assert "systemd-tmpfiles-setup.service" in unit.words("Unit", "After")
    assert "local-fs.target" in unit.words("Unit", "After")
    assert "sysinit.target" in unit.words("Unit", "Before")
    assert "sshd.service" in unit.words("Unit", "Before")
    assert "sysinit.target.wants/bluefin-migrate-etc-vendor.service" in USR_ELEMENT


def test_the_current_drop_ins_are_among_the_shipped_hashes() -> None:
    # The current sshd content must be listed: the copy the helper writes
    # from this image is recognised as vendor-owned on a later boot only
    # by its hash, and with no hash the next release could not refresh it.
    go = GO_SOURCE.read_text(encoding="utf-8")
    assert hashlib.sha256(DROPIN.read_bytes()).hexdigest() in go
    printk = hashlib.sha256(b"kernel.printk = 3 4 1 3\n").hexdigest()
    journald = hashlib.sha256(b"[Journal]\nForwardToConsole=no\nMaxLevelConsole=warning\n").hexdigest()
    assert printk in go and journald in go


def run(host_bin: Path, etc: Path, usr: Path) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ, BLUEFIN_ETC=str(etc), BLUEFIN_USR=str(usr))
    return subprocess.run([str(host_bin / "bluefin-migrate-etc-vendor")], env=env, capture_output=True, text=True, check=False)


def make_usr(tmp_path: Path, content: bytes) -> Path:
    usr = tmp_path / "usr"
    src = usr / "lib" / "bluefin" / "sshd_config.d" / "bluefin-server.conf"
    src.parent.mkdir(parents=True)
    src.write_bytes(content)
    return usr


def test_the_helper_refreshes_the_sshd_copy_and_removes_unmodified_copies(tmp_path: Path, host_bin: Path) -> None:
    # The /etc copy holds the shipped drop-in (its hash is listed); the
    # fake /usr copy is a newer release of it.
    newer = DROPIN.read_bytes() + b"# newer\n"
    usr = make_usr(tmp_path, newer)
    etc = tmp_path / "etc"
    sshd = etc / "ssh" / "sshd_config.d" / "bluefin-server.conf"
    sysctl = etc / "sysctl.d" / "10-console.conf"
    journald = etc / "systemd" / "journald.conf.d" / "10-console.conf"
    for path in (sshd, sysctl, journald):
        path.parent.mkdir(parents=True)
    sshd.write_bytes(DROPIN.read_bytes())
    sysctl.write_text("kernel.printk = 3 4 1 3\n", encoding="utf-8")
    journald.write_text("[Journal]\nForwardToConsole=no\nMaxLevelConsole=debug\n", encoding="utf-8")

    result = run(host_bin, etc, usr)

    assert result.returncode == 0, result.stderr
    # Refreshed in place as a regular file, so a fallback image can read it.
    assert sshd.is_file() and not sshd.is_symlink()
    assert sshd.read_bytes() == newer
    assert not sysctl.exists()
    assert journald.exists(), "an operator-edited copy must stay"
    assert "ssh/sshd_config.d/bluefin-server.conf" in result.stdout
    assert "sysctl.d/10-console.conf" in result.stdout

    again = run(host_bin, etc, usr)
    assert again.returncode == 0, again.stderr
    assert again.stdout == "", "a second run with nothing stale must change nothing"


def test_the_helper_creates_a_missing_copy_and_replaces_the_old_link(tmp_path: Path, host_bin: Path) -> None:
    usr = make_usr(tmp_path, DROPIN.read_bytes())

    # Fresh /etc (a first boot, or a diskless node's tmpfs): the copy is
    # created, parent directory included.
    etc = tmp_path / "etc-fresh"
    result = run(host_bin, etc, usr)
    assert result.returncode == 0, result.stderr
    sshd = etc / "ssh" / "sshd_config.d" / "bluefin-server.conf"
    assert sshd.is_file() and not sshd.is_symlink()
    assert sshd.read_bytes() == DROPIN.read_bytes()

    # The link form an earlier version of this change left in /etc, with
    # exactly its tmpfiles target, becomes a regular file.
    etc = tmp_path / "etc-linked"
    sshd = etc / "ssh" / "sshd_config.d" / "bluefin-server.conf"
    sshd.parent.mkdir(parents=True)
    sshd.symlink_to("../../../usr/lib/bluefin/sshd_config.d/bluefin-server.conf")
    result = run(host_bin, etc, usr)
    assert result.returncode == 0, result.stderr
    assert sshd.is_file() and not sshd.is_symlink()
    assert sshd.read_bytes() == DROPIN.read_bytes()

    # An operator's own file at that path stays.
    etc = tmp_path / "etc-edited"
    sshd = etc / "ssh" / "sshd_config.d" / "bluefin-server.conf"
    sshd.parent.mkdir(parents=True)
    sshd.write_text("# mine\n", encoding="utf-8")
    result = run(host_bin, etc, usr)
    assert result.returncode == 0, result.stderr
    assert sshd.read_text(encoding="utf-8") == "# mine\n"

    # An operator's own symlink at that path (pointing elsewhere) stays.
    etc = tmp_path / "etc-op-link"
    mine = tmp_path / "mine.conf"
    mine.write_text("# linked\n", encoding="utf-8")
    sshd = etc / "ssh" / "sshd_config.d" / "bluefin-server.conf"
    sshd.parent.mkdir(parents=True)
    sshd.symlink_to(mine)
    result = run(host_bin, etc, usr)
    assert result.returncode == 0, result.stderr
    assert sshd.is_symlink()
    assert sshd.resolve() == mine.resolve()
