"""A guest that fails its boot check says why in the multi-guest script's own output."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

DISKLESS = """#!/usr/bin/env bash
echo "FAIL: booted, but units failed:" >&2
for n in 1 2 3 4 5; do echo "[FAILED] Failed to start stub${n}.service" >&2; done
if [ -n "${DOGFOOD_PROBE_LOG:-}" ]; then
    echo "PROBE cp-passphrase=a-b-c" > "${DOGFOOD_PROBE_LOG}"
    # Stay alive until the script has read the passphrase: it gives up on a guest
    # that is gone. The absolute path avoids the stubbed sleep on PATH.
    /bin/sleep 1
fi
exit 1
"""
LAN = """lan_start() { :; }
lan_stop() { :; }
nic() { echo none; }
"""


def executable(path: Path, text: str) -> None:
    path.write_text(text)
    path.chmod(0o755)


@pytest.mark.parametrize(
    ("script", "guests"),
    [
        ("dogfood-homelab-cluster.sh", ("cp", "node", "bad")),
        ("dogfood-homelab-templates.sh", ("cp", "node")),
        ("dogfood-mdns.sh", ("a", "b")),
    ],
)
def test_guest_failure_reason_reaches_the_output(tmp_path: Path, script: str, guests: tuple[str, ...]) -> None:
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    shutil.copy(ROOT / "scripts" / script, scripts / script)
    executable(scripts / "dogfood-diskless.sh", DISKLESS)
    (scripts / "dogfood-lan.sh").write_text(LAN)
    release = tmp_path / "release"
    release.mkdir()
    for name in ("kubeadm_1.raw.zst", "homelab_1.raw.zst", "homelab-control-plane.bu", "homelab-node.ign"):
        (release / name).touch()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    executable(bin_dir / "zstd", '#!/bin/sh\nwhile [ "$1" != -o ]; do shift; done\n: > "$2"\n')
    executable(bin_dir / "mkfs.xfs", "#!/bin/sh\n")
    executable(bin_dir / "sleep", "#!/bin/sh\n")
    env = os.environ | {"PATH": f"{bin_dir}:{os.environ['PATH']}", "DOGFOOD_STATE": str(tmp_path / "state")}

    result = subprocess.run(
        ["bash", str(scripts / script), str(release)], env=env, capture_output=True, text=True, timeout=60
    )

    assert result.returncode == 1
    for guest in guests:
        assert f"{guest}: FAIL: booted, but units failed:" in result.stderr, result.stderr
        for n in range(1, 6):
            assert f"{guest}: [FAILED] Failed to start stub{n}.service" in result.stderr, result.stderr
