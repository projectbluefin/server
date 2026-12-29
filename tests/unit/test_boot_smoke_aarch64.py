"""boot-smoke-aarch64.sh reads the probe's verdict from the lines journald prints.

The probe unit uses ``StandardOutput=journal+console``, so journald puts a
timestamp and ``bash[pid]:`` before each line, and the serial console ends it
with CR LF. Patterns anchored to the whole line never matched: a good boot
waited out the timeout and failed, and a failed unit would have gone unnoticed.

QEMU is a stub that writes what the guest would print on its serial port.
"""

import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "ci" / "boot-smoke-aarch64.sh"

QEMU = """#!/bin/bash
# Stand-in for qemu-system-aarch64: write the console text, then power off.
while [ $# -gt 0 ]; do
    if [ "$1" = -serial ]; then printf '%b' "${FAKE_CONSOLE}" > "${2#file:}"; fi
    shift
done
"""


def console(*probe_lines: str) -> str:
    return "".join(f"[   72.{n:06d}] bash[812]: {line}\\r\\n" for n, line in enumerate(probe_lines))


def run(tmp_path: Path, text: str) -> subprocess.CompletedProcess[str]:
    image = tmp_path / "set"
    image.mkdir()
    (image / "bluefin-server_1.2.3.raw").touch()
    (image / "bluefin-server-netboot_1.2.3.esp.raw").touch()
    firmware = tmp_path / "aavmf.fd"
    firmware.touch()
    stubs = tmp_path / "bin"
    stubs.mkdir()
    for name, body in {
        "qemu-system-aarch64": QEMU,
        "python3": "#!/bin/bash\nexit 0\n",  # the image server; the stub guest downloads nothing
        "sleep": "#!/bin/bash\nexit 0\n",
    }.items():
        (stubs / name).write_text(body, encoding="utf-8")
        (stubs / name).chmod(0o755)
    return subprocess.run(
        ["bash", str(SCRIPT), str(image)],
        env={
            **os.environ,
            "PATH": f"{stubs}:{os.environ['PATH']}",
            "AAVMF_CODE": str(firmware),
            "AAVMF_VARS": str(firmware),
            "BOOT_TIMEOUT": "20",
            "DOGFOOD_STATE": str(tmp_path / "state"),
            "FAKE_CONSOLE": text,
        },
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_a_good_boot_passes(tmp_path: Path) -> None:
    result = run(tmp_path, console("PROBE arch=aarch64", "PROBE failed=0", "PROBE ok"))
    assert result.returncode == 0, result.stderr
    assert "PASS: aarch64 TCG boot smoke (1.2.3)" in result.stdout
    assert "PROBE arch=aarch64" in result.stdout


def test_a_failed_unit_fails_the_smoke(tmp_path: Path) -> None:
    result = run(tmp_path, console("PROBE failed=2", "PROBE ok"))
    assert result.returncode == 1
    assert "reported failed systemd units" in result.stderr


def test_a_boot_without_the_probe_fails(tmp_path: Path) -> None:
    result = run(tmp_path, "[   72.000000] systemd[1]: Started Journal Service.\\r\\n")
    assert result.returncode == 1
    assert "did not reach PROBE ok" in result.stderr
