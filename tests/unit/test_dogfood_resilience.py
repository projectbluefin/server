"""Contract checks for scripts/dogfood-resilience.sh."""

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "dogfood-resilience.sh"
TEXT = SCRIPT.read_text(encoding="utf-8")


def test_script_fails_fast_and_has_valid_bash_syntax() -> None:
    assert "set -euo pipefail" in TEXT
    res = subprocess.run(["bash", "-n", str(SCRIPT)], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr


def test_resilience_checks_sshd_interrupted_update_and_watchdog() -> None:
    assert "ssh.authorized_keys.root" in TEXT
    assert "PROBE sshd=pw:L good:0 bad:[1-9][0-9]* pass:[1-9][0-9]*" in TEXT
    assert "systemd-sysupdate.service" in TEXT
    assert "PROBE interrupt-rc=[1-9][0-9]*" in TEXT
    assert "PROBE interrupt-bless=(good|clean)" in TEXT
    assert "DOGFOOD_WATCHDOG=i6300esb" in TEXT
    assert "PROBE watchdog=drv:loaded dev:present rt:1min recovered:yes" in TEXT
