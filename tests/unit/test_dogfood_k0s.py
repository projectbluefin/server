"""The k0s single-node QEMU check stays tied to what the sysext ships."""

import json
import re
from pathlib import Path

from _systemd import SystemdFile

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "dogfood-k0s.sh"
DISKLESS = ROOT / "scripts" / "dogfood-diskless.sh"
JUSTFILE = ROOT / "Justfile"
TEXT = SCRIPT.read_text(encoding="utf-8")


def test_ignition_links_the_unit_the_os_ships() -> None:
    wanted_by = SystemdFile(ROOT / "files/os/systemd/system/k0s-first-boot.service").words(
        "Install", "WantedBy"
    )
    assert f'"path": "/etc/systemd/system/{wanted_by[0]}.wants/k0s-first-boot.service"' in TEXT
    assert '"target": "/usr/lib/systemd/system/k0s-first-boot.service"' in TEXT
    assert '"path": "/var/lib/k0s/k0s.raw"' in TEXT
    assert '"verification": {"hash": "sha256-${sum}"}' in TEXT


def test_ignition_seeds_the_persistent_var_disk() -> None:
    config = json.loads(TEXT.split('k0s.ign" <<EOF\n')[1].split("\nEOF")[0])
    filesystem = config["storage"]["filesystems"][0]
    assert filesystem["path"] == "/var"
    assert rf'What={filesystem["device"]}\nWhere=/var\nType={filesystem["format"]}' in TEXT


def test_checks_single_mode_controller_worker_contract() -> None:
    unit = SystemdFile(ROOT / "files/k0s/sysext/k0scontroller.service")
    assert "--single" in unit.value("Service", "Environment")
    assert "--enable-worker" in unit.value("Service", "Environment")
    assert "k0s token create" not in TEXT
    assert "role:controller ver:v${k0s_re}" in TEXT
    assert "${k0s_ver/-k0s./+k0s.}" in TEXT


def test_every_asserted_probe_key_is_emitted() -> None:
    emitted = {
        m[1]
        for t in (TEXT, DISKLESS.read_text(encoding="utf-8"))
        for line in t.splitlines()
        if "echo" in line
        for m in re.finditer(r"(?:PROBE | )([a-z0-9][a-z0-9-]*)=", line)
    }
    asserted = {
        m[1]
        for line in TEXT.splitlines()
        if line.startswith(("grep", "check "))
        for m in re.finditer(r"PROBE ([a-z0-9][a-z0-9-]*)=", line)
    }
    assert asserted and asserted <= emitted


def test_just_recipe_exists() -> None:
    assert "dogfood-k0s:\n    bash scripts/dogfood-k0s.sh dist/diskless" in JUSTFILE.read_text(
        encoding="utf-8"
    )
