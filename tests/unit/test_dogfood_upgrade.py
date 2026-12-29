"""Contract and override-loop checks for scripts/dogfood-upgrade.sh."""

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "dogfood-upgrade.sh"
SYSUPDATE_D = ROOT / "files" / "os" / "sysupdate.d"
TEXT = SCRIPT.read_text(encoding="utf-8")


def _extract_update_probe() -> str:
    match = re.search(
        r'cat > "\$\{state\}/update\.probe" <<\'EOF\'\n(.*?)\nEOF',
        TEXT,
        re.DOTALL,
    )
    assert match is not None, "update.probe heredoc not found"
    return match.group(1)


def test_script_fails_fast_and_has_valid_bash_syntax() -> None:
    assert "set -euo pipefail" in TEXT
    result = subprocess.run(["bash", "-n", str(SCRIPT)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_creates_etc_sysupdate_dir_before_writing_and_asserts_override() -> None:
    probe = _extract_update_probe()
    mkdir_idx = probe.find("mkdir -p /etc/sysupdate.d")
    redirect_idx = probe.find('> "/etc/sysupdate.d/')
    assert mkdir_idx != -1, "update.probe must run mkdir -p /etc/sysupdate.d"
    assert redirect_idx != -1
    assert mkdir_idx < redirect_idx
    assert "grep -q 'PROBE override=0 count=[1-9]'" in TEXT


def test_update_probe_creates_missing_dir_and_rewrites_all_transfers(tmp_path: Path) -> None:
    probe = _extract_update_probe()
    # Keep only the override setup up to the systemctl guard.
    override_block = probe.split("\nrc=0\n", 1)[0]
    dst = tmp_path / "etc" / "sysupdate.d"
    assert not dst.exists()

    rewritten = (
        override_block.replace("@DOGFOOD_PORT@", "8765")
        .replace("/usr/lib/sysupdate.d", str(SYSUPDATE_D))
        .replace("/etc/sysupdate.d", str(dst))
    )
    result = subprocess.run(["bash", "-e", "-c", rewritten], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr

    expected_transfers = sorted(p.name for p in SYSUPDATE_D.glob("*.transfer"))
    assert expected_transfers, "no .transfer files in files/os/sysupdate.d"
    actual_transfers = sorted(p.name for p in dst.glob("*.transfer"))
    assert actual_transfers == expected_transfers
    assert f"PROBE override=0 count={len(expected_transfers)}" in result.stdout

    for name in expected_transfers:
        content = (dst / name).read_text(encoding="utf-8")
        assert "Path=http://10.0.2.2:8765/" in content, name
        assert "https://" not in content, name


def test_sysext_upgrade_and_rollback_verify_zfs_pool_persistence() -> None:
    assert "zpool create -f -m /var/lib/dogfood-zpool dogfoodpool /var/lib/dogfood-zpool.img" in TEXT
    assert "grep -q 'PROBE zfs-seed=ok' \"${state}/2-update.log\"" in TEXT
    assert "grep -q 'PROBE zfs-pool=ok' \"${state}/3-verify.log\"" in TEXT
    assert "grep -q 'PROBE zfs-pool=ok' \"${state}/5-rollback.log\"" in TEXT
    assert TEXT.count("zpool import -d /var/lib dogfoodpool") == 2
    assert TEXT.count("dogfood-zfs-sentinel-${old_ver}") == 3
