"""The offline hardware/firmware sysext QEMU check stays tied to what the image ships."""

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "dogfood-hardware.sh"
DISKLESS = ROOT / "scripts" / "dogfood-diskless.sh"
JUSTFILE = ROOT / "Justfile"
TEXT = SCRIPT.read_text(encoding="utf-8")

PROBE_KEY = re.compile(r"PROBE ([a-z][a-z0-9-]*)=")
EMITTED_KEY = re.compile(r"(?:PROBE | )([a-z][a-z0-9-]*)=")

SYSEXT_DIRS = {
    "amd-gpu": ROOT / "files" / "amd-gpu" / "sysext",
    "intel-gpu": ROOT / "files" / "intel-gpu" / "sysext",
    "firmware-server-nic": ROOT / "files" / "firmware-server-nic" / "sysext",
    "drbd": ROOT / "files" / "drbd" / "sysext",
}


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
    assert len(asserted) >= 15
    assert asserted <= emitted, f"asserted but never printed: {sorted(asserted - emitted)}"


def test_guest_probe_avoids_missing_base_os_binaries() -> None:
    probe = TEXT.split('cat > "${state}/hardware.probe" <<EOF', 1)[1].split("\nEOF\n", 1)[0]
    for line in probe.splitlines():
        if line.lstrip().startswith("#"):
            continue
        assert not re.search(r"\b(awk|jq)\b", line), f"guest probe calls missing tool: {line}"


def test_queried_units_exist_in_sysext_sources() -> None:
    shipped = {
        path.name
        for d in SYSEXT_DIRS.values()
        for path in d.glob("*.service")
    }
    queried = set(re.findall(r"\b((?:amd-gpu|intel-gpu|firmware-server-nic|drbd)-[a-z0-9-]+\.service)\b", TEXT))
    assert queried == {
        "amd-gpu-ldconfig.service",
        "amd-gpu-load.service",
        "intel-gpu-load.service",
        "firmware-server-nic-rebind.service",
        "drbd-load-module.service",
    }
    assert queried <= shipped, f"queried but not shipped: {sorted(queried - shipped)}"


def test_covers_all_three_sysexts_just_recipe_and_nvidia_hook() -> None:
    for name in SYSEXT_DIRS:
        assert name in TEXT
    assert "dogfood-hardware *ARGS:\n    bash scripts/dogfood-hardware.sh dist/diskless {{ARGS}}" in JUSTFILE.read_text(
        encoding="utf-8"
    )
    assert "--with-nvidia" in TEXT
    assert "DOGFOOD_HARDWARE_INCLUDE_NVIDIA" in TEXT
    assert 'bash "${here}/dogfood-nvidia.sh"' in TEXT


def _extract_version_block(script: Path) -> str:
    lines = script.read_text(encoding="utf-8").splitlines()
    start = next(i for i, line in enumerate(lines) if 'uki="$(ls ' in line)
    return "\n".join(lines[start : start + 3])


@pytest.mark.parametrize(
    ("stub_name", "expected_ver"),
    [
        ("bluefin-server-netboot_0.42.esp.raw", "0.42"),
        ("bluefin-server-1.42.2.efi", "1.42.2"),
        (None, None),
    ],
    ids=["ci-netboot-esp", "broken-disk-uki", "empty-dir"],
)
def test_version_resolution_handles_ci_broken_and_empty_dirs(
    tmp_path: Path, stub_name: str | None, expected_ver: str | None
) -> None:
    if stub_name is not None:
        (tmp_path / stub_name).touch()
    snippet = _extract_version_block(SCRIPT)
    out = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", f'dir="{tmp_path}"\n{snippet}\necho "VER=$ver"'],
        capture_output=True,
        text=True,
        check=False,
    )
    if expected_ver is None:
        assert out.returncode != 0
        assert "ERROR:" in out.stderr
    else:
        assert out.returncode == 0, out.stderr
        assert f"VER={expected_ver}" in out.stdout.splitlines()
