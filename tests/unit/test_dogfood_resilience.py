"""Contract and stubbed-guest checks for scripts/dogfood-resilience.sh."""

import hashlib
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "dogfood-resilience.sh"
SYSUPDATE_D = ROOT / "files" / "os" / "sysupdate.d"
TEXT = SCRIPT.read_text(encoding="utf-8")

STUB_DISKLESS = r"""#!/usr/bin/env bash
set -euo pipefail

dir="$(realpath "$1")"
probe="${DOGFOOD_EXTRA_PROBE:?}"
guest="${STUB_GUEST_ROOT:?}"
bin="${STUB_GUEST_BIN:?}"
step="$(basename "${probe}")"

mkdir -p "${guest}/run" "${guest}/var/lib" "${guest}/etc" "${guest}/usr/lib/sysupdate.d" \
    "${guest}/usr/lib/systemd" "${guest}/sys/module/i6300esb" "${guest}/dev"
ln -sfn /dev/null "${guest}/dev/watchdog0"
printf 'IMAGE_ID=bluefin-server\nIMAGE_VERSION=%s\n' "${STUB_IMAGE_VER:-26.08.1}" > "${guest}/usr/lib/os-release"

rewrite_probe() {
    sed -e "s|/run/|${guest}/run/|g" \
        -e "s|/var/lib/|${guest}/var/lib/|g" \
        -e "s|/etc/sysupdate.d|${guest}/etc/sysupdate.d|g" \
        -e "s|/usr/lib/sysupdate.d|${guest}/usr/lib/sysupdate.d|g" \
        -e "s|/usr/lib/os-release|${guest}/usr/lib/os-release|g" \
        -e "s|/usr/lib/systemd/systemd-bless-boot|${bin}/systemd-bless-boot|g" \
        -e "s|/sys/module/i6300esb|${guest}/sys/module/i6300esb|g" \
        -e "s|/dev/watchdog0|${guest}/dev/watchdog0|g" \
        "$1"
}

case "${step}" in
    install.probe)
        echo "PROBE install=0"
        echo "PROBE failed=0"
        ;;
    sshd.probe)
        PATH="${bin}:${PATH}" bash -c "$(rewrite_probe "${probe}")"
        echo "PROBE failed=0"
        ;;
    interrupt.probe)
        if [ -n "${DOGFOOD_SERVE_EXTRA:-}" ]; then
            rm -rf "${guest}/served-extra"
            cp -a "${DOGFOOD_SERVE_EXTRA}" "${guest}/served-extra"
        fi
        printf '%s' "${STUB_HTTP_LOG:-}" > "${dir}/dogfood-http.log"
        STUB_GUEST_ROOT="${guest}" PATH="${bin}:${PATH}" bash -c "$(rewrite_probe "${probe}")"
        echo "PROBE failed=0"
        ;;
    watchdog.probe)
        STUB_GUEST_ROOT="${guest}" PATH="${bin}:${PATH}" bash -c "$(rewrite_probe "${probe}")" || true
        if [ "${STUB_WATCHDOG_MODE:-reset}" = reset ] && [ -f "${guest}/run/stub-watchdog-reset" ]; then
            # Simulate a hardware reset: tmpfs /run is wiped, persistent /var survives.
            rm -rf "${guest}/run"
            mkdir -p "${guest}/run"
            STUB_GUEST_ROOT="${guest}" PATH="${bin}:${PATH}" bash -c "$(rewrite_probe "${probe}")"
        fi
        echo "PROBE failed=0"
        ;;
    *)
        echo "unexpected probe: ${step}" >&2
        exit 1
        ;;
esac
"""


def _write_exec(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _run_resilience(
    tmp_path: Path,
    *,
    ssh_offered: str = "publickey",
    http_log: str = '127.0.0.1 - - [01/Jan/2026 00:00:00] "GET /bluefin-server_99.99.9999_11111111-2222-4333-8444-555555555555.usr.raw HTTP/1.1" 200 -\n',
    watchdog_mode: str = "reset",
) -> tuple[subprocess.CompletedProcess[str], Path, Path]:
    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    shutil.copy2(SCRIPT, scripts_dir / "dogfood-resilience.sh")
    _write_exec(scripts_dir / "dogfood-diskless.sh", STUB_DISKLESS)

    release_dir = tmp_path / "release"
    release_dir.mkdir()
    (release_dir / "bluefin-server-26.08.1.efi").write_bytes(b"fake-uki")

    guest_root = tmp_path / "guest"
    sysupdate_dst = guest_root / "usr" / "lib" / "sysupdate.d"
    sysupdate_dst.mkdir(parents=True)
    for transfer in SYSUPDATE_D.glob("*.transfer"):
        shutil.copy2(transfer, sysupdate_dst / transfer.name)

    guest_bin = tmp_path / "bin"
    guest_bin.mkdir()
    _write_exec(guest_bin / "passwd", "#!/usr/bin/env bash\necho 'root L 01/01/2026 0 99999 7 -1'\n")
    _write_exec(guest_bin / "ss", "#!/usr/bin/env bash\necho 'LISTEN 0 128 0.0.0.0:22 0.0.0.0:*'\n")
    _write_exec(guest_bin / "sleep", "#!/usr/bin/env bash\nexit 0\n")
    _write_exec(guest_bin / "sync", "#!/usr/bin/env bash\nexit 0\n")
    _write_exec(guest_bin / "journalctl", "#!/usr/bin/env bash\necho 'DOWNLOAD INVALID: Checksum did not check out'\n")
    _write_exec(guest_bin / "systemd-bless-boot", "#!/usr/bin/env bash\necho 'good'\n")

    _write_exec(
        guest_bin / "ssh",
        """#!/usr/bin/env bash
case "$*" in
    *"-i "*"good_key"*) exit 0 ;;
    *"-i "*"bad_key"*)
        echo "root@127.0.0.1: Permission denied (${STUB_SSH_OFFERED})." >&2
        exit 255
        ;;
    *"PreferredAuthentications=none"*)
        if [ -z "${STUB_SSH_OFFERED}" ]; then
            exit 0
        fi
        echo "root@127.0.0.1: Permission denied (${STUB_SSH_OFFERED})." >&2
        exit 255
        ;;
    *)
        echo "unexpected ssh invocation: $*" >&2
        exit 255
        ;;
esac
""",
    )

    _write_exec(
        guest_bin / "systemctl",
        """#!/usr/bin/env bash
case "$*" in
    "start sshd.service"|"daemon-reexec"|"reset-failed systemd-sysupdate.service")
        exit 0
        ;;
    "show -P RuntimeWatchdogUSec")
        if [ -f "${STUB_GUEST_ROOT}/run/systemd/system.conf.d/99-wdt-test.conf" ]; then
            echo "0"
        else
            echo "1min"
        fi
        exit 0
        ;;
    "start --wait systemd-sysupdate.service")
        rm -rf "${STUB_GUEST_ROOT}/captured-sysupdate.d"
        cp -a "${STUB_GUEST_ROOT}/etc/sysupdate.d" "${STUB_GUEST_ROOT}/captured-sysupdate.d"
        exit 1
        ;;
    *)
        echo "unexpected systemctl invocation: $*" >&2
        exit 1
        ;;
esac
""",
    )

    _write_exec(
        guest_bin / "python3",
        """#!/usr/bin/env bash
cat >/dev/null
case "${STUB_WATCHDOG_MODE}" in
    reset)
        touch "${STUB_GUEST_ROOT}/run/stub-watchdog-reset"
        # Emulate an immediate hardware reset cutting off the parent shell.
        kill -KILL "$PPID"
        ;;
    no-reset-ebusy)
        echo "OSError: [Errno 16] Device or resource busy: '/dev/watchdog0'" >&2
        exit 1
        ;;
    no-reset-timeout)
        exit 0
        ;;
    *)
        echo "unknown watchdog mode: ${STUB_WATCHDOG_MODE}" >&2
        exit 1
        ;;
esac
""",
    )

    state_dir = tmp_path / "state"
    env = {
        **os.environ,
        "DOGFOOD_STATE": str(state_dir),
        "STUB_GUEST_ROOT": str(guest_root),
        "STUB_GUEST_BIN": str(guest_bin),
        "STUB_IMAGE_VER": "26.08.1",
        "STUB_SSH_OFFERED": ssh_offered,
        "STUB_HTTP_LOG": http_log,
        "STUB_WATCHDOG_MODE": watchdog_mode,
    }
    res = subprocess.run(
        ["bash", str(scripts_dir / "dogfood-resilience.sh"), str(release_dir)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    return res, guest_root, state_dir


def test_script_fails_fast_and_has_valid_bash_syntax() -> None:
    assert "set -euo pipefail" in TEXT
    res = subprocess.run(["bash", "-n", str(SCRIPT)], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr


def test_resilience_checks_sshd_interrupted_update_and_watchdog() -> None:
    assert "ssh.authorized_keys.root" in TEXT
    assert "PreferredAuthentications=none" in TEXT
    assert "PROBE sshd=pw:L good:0 bad:[1-9][0-9]* offered:publickey$" in TEXT
    assert "systemd-sysupdate.service" in TEXT
    assert "Verify=no" in TEXT
    assert "dogfood-http.log" in TEXT
    assert "PROBE interrupt-rc=[1-9][0-9]*" in TEXT
    assert "PROBE interrupt-bless=(good|clean)" in TEXT
    assert "DOGFOOD_WATCHDOG=i6300esb" in TEXT
    assert "PROBE-LOG wdt=first-boot" in TEXT
    assert "recovered=no" in TEXT
    assert "recovered:${recovered:-yes}" in TEXT
    assert "PROBE watchdog=drv:loaded dev:present rt:1min recovered:yes" in TEXT


def test_resilience_passes_when_all_three_protections_hold(tmp_path: Path) -> None:
    res, guest_root, _ = _run_resilience(tmp_path)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "PASS: resilience checks" in res.stdout

    # Served manifest matches the three default-enabled transfer patterns and
    # every served payload is truncated relative to its SHA256SUMS digest.
    served = guest_root / "served-extra"
    sums_lines = (served / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
    assert len(sums_lines) == 3
    entries = {name: digest for digest, name in (line.split(" *", 1) for line in sums_lines)}
    uuid_re = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
    assert any(re.fullmatch(rf"bluefin-server_99\.99\.9999_{uuid_re}\.usr\.raw", n) for n in entries)
    assert any(re.fullmatch(rf"bluefin-server_99\.99\.9999_{uuid_re}\.usr-verity\.raw", n) for n in entries)
    assert "bluefin-server-99.99.9999.efi" in entries
    for name, expected_sha in entries.items():
        payload = served / name
        assert payload.is_file()
        assert hashlib.sha256(payload.read_bytes()).hexdigest() != expected_sha

    # Temporary /etc/sysupdate.d overrides disable signature verification and
    # redirect Path= to the local HTTP server, then get cleaned up afterwards.
    captured = guest_root / "captured-sysupdate.d"
    usr_transfer = (captured / "10-usr.transfer").read_text(encoding="utf-8")
    assert "[Transfer]\nVerify=no\n" in usr_transfer
    assert "Path=http://10.0.2.2:" in usr_transfer
    assert not (guest_root / "etc" / "sysupdate.d").exists()


@pytest.mark.parametrize(
    "offered",
    [
        "publickey,password",
        "password,publickey",
        "publickey,keyboard-interactive",
        "",
    ],
)
def test_password_check_fails_when_server_offers_non_publickey_auth(tmp_path: Path, offered: str) -> None:
    res, _, state_dir = _run_resilience(tmp_path, ssh_offered=offered)
    assert res.returncode != 0
    assert f"offered:{offered}" in (state_dir / "2-sshd.log").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "http_log",
    [
        "",
        (
            '127.0.0.1 - - [01/Jan/2026 00:00:00] "GET /SHA256SUMS HTTP/1.1" 200 -\n'
            '127.0.0.1 - - [01/Jan/2026 00:00:00] "GET /SHA256SUMS.gpg HTTP/1.1" 200 -\n'
        ),
        '127.0.0.1 - - [01/Jan/2026 00:00:00] "GET /bluefin-server_99.99.9999_11111111-2222-4333-8444-555555555555.usr.raw HTTP/1.1" 404 -\n',
    ],
    ids=["empty", "manifest-only", "payload-404"],
)
def test_update_check_fails_when_no_payload_download_started(tmp_path: Path, http_log: str) -> None:
    res, _, _ = _run_resilience(tmp_path, http_log=http_log)
    assert res.returncode != 0


@pytest.mark.parametrize("mode", ["no-reset-ebusy", "no-reset-timeout"])
def test_watchdog_check_fails_when_guest_never_resets(tmp_path: Path, mode: str) -> None:
    res, _, state_dir = _run_resilience(tmp_path, watchdog_mode=mode)
    assert res.returncode != 0
    wdt_log = (state_dir / "4-watchdog.log").read_text(encoding="utf-8")
    assert "PROBE watchdog=drv:loaded dev:present rt:1min recovered:no" in wdt_log
    assert "recovered:yes" not in wdt_log
