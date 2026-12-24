"""The batched offline sysext QEMU check stays tied to what the image ships."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "dogfood-sysexts.sh"
DISKLESS = ROOT / "scripts" / "dogfood-diskless.sh"
JUSTFILE = ROOT / "Justfile"
TEXT = SCRIPT.read_text(encoding="utf-8")

PROBE_KEY = re.compile(r"PROBE ([a-z][a-z0-9-]*)=")
EMITTED_KEY = re.compile(r"(?:PROBE | )([a-z][a-z0-9-]*)=")


def test_script_is_fail_fast_and_offline() -> None:
    assert "set -euo pipefail" in TEXT
    assert "DOGFOOD_BOOT=disk" in TEXT
    assert "dogfood-install.sh" in TEXT
    assert "10.0.2.2" in TEXT


def test_every_asserted_probe_key_is_emitted() -> None:
    emitting = [
        line
        for t in (TEXT, DISKLESS.read_text(encoding="utf-8"))
        for line in t.splitlines()
        if "PROBE " in line and "echo" in line
    ]
    asserting = [
        line for line in TEXT.splitlines() if "PROBE " in line and line.startswith("check ")
    ]
    emitted = {m[1] for line in emitting for m in EMITTED_KEY.finditer(line)}
    asserted = {m[1] for line in asserting for m in PROBE_KEY.finditer(line)}
    assert len(asserted) >= 10
    assert asserted <= emitted, f"asserted but never printed: {sorted(asserted - emitted)}"


def test_guest_probe_avoids_missing_base_os_binaries() -> None:
    probe = TEXT.split('cat > "${state}/sysexts.probe" <<EOF', 1)[1].split("\nEOF\n", 1)[0]
    for line in probe.splitlines():
        if line.lstrip().startswith("#"):
            continue
        assert not re.search(r"\b(awk|jq)\b", line), f"guest probe calls missing tool: {line}"


def test_covers_all_five_runtime_cli_and_vpn_sysexts_and_recipe_exists() -> None:
    for name in ("podman", "docker", "nspawn-org", "tailscale", "netbird"):
        assert name in TEXT
    for key in ("podman", "docker", "nspawn", "tailscale", "netbird"):
        assert f"PROBE {key}=" in TEXT
    assert "podman-user-generator -dryrun" in TEXT
    assert "dogfood-sysexts:\n    bash scripts/dogfood-sysexts.sh dist/diskless" in JUSTFILE.read_text(
        encoding="utf-8"
    )
