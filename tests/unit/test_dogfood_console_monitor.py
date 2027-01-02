"""Exercise in-script monitor plumbing, not native firmware/UI coverage."""
from __future__ import annotations

import json
import os
import re
import shlex
import socket
import subprocess
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TEXT = (ROOT / "scripts/dogfood-installer.sh").read_text()


def function(name: str) -> str:
    match = re.search(rf"^{name}\(\) \{{.*?\n", TEXT, re.M)
    if match and match[0].rstrip().endswith("}"):
        return match[0]
    match = re.search(rf"^{name}\(\) \{{\n.*?^\}}\n", TEXT, re.M | re.S)
    assert match, name
    return match[0]


@pytest.mark.parametrize("abort", [False, True])
def test_short_monitor_input_and_cleanup(tmp_path: Path, abort: bool) -> None:
    state = tmp_path / ("long-state-" * 15)
    state.mkdir()
    qemu = tmp_path / "qemu"
    qemu.write_text("""#!/usr/bin/env python3
import json, socket, sys
from pathlib import Path
args = sys.argv[1:]
monitor = args[args.index('-monitor') + 1].split(',')[0].removeprefix('unix:')
state = Path(args[args.index('-serial') + 1].removeprefix('file:')).parent
(state / 'qemu-args.json').write_text(json.dumps(args))
with socket.socket(socket.AF_UNIX) as server:
    server.bind(monitor)
    server.listen(1)
    (state / 'ready').touch()
    conn, _ = server.accept()
    with conn, (state / 'commands').open('wb') as commands:
        while data := conn.recv(4096):
            commands.write(data)
""")
    qemu.chmod(0o755)
    script = (
        'set -euo pipefail\nstate="$1"; timeout_s=10\n'
        + function("cleanup")
        + function("boot_start")
        + function("type_keys")
        + f'qemu=({shlex.quote(str(qemu))}); trap cleanup EXIT\n'
        + 'boot_start 2-install -nic none\n'
        + 'printf "%s\\n%s\\n" "${monitor_path}" "${qemu_pid}" > "${state}/identity"\n'
        + 'for ((n=0; n<100; n++)); do [ ! -f "${state}/ready" ] || break; sleep 0.02; done\n'
        + 'test -f "${state}/ready"\n'
        + ('exit 7\n' if abort else 'type_keys 2-install $\'a\\n\'\nwait "${qemu_pid}"\n')
    )
    result = subprocess.run(
        ["bash", "-c", script, "monitor", str(state)],
        capture_output=True, text=True, timeout=15,
    )
    assert result.returncode == (7 if abort else 0), result.stderr
    monitor, pid = (state / "identity").read_text().splitlines()
    args = json.loads((state / "qemu-args.json").read_text())
    assert args.count("-monitor") == 1
    assert "-S" not in args
    assert len(monitor.encode()) < 108
    assert args[args.index("-monitor") + 1] == f"unix:{monitor},server=on,wait=off"
    assert not Path(monitor).parent.exists(), "socket directory leaked"
    assert not Path(f"/proc/{pid}").exists(), "guest leaked"
    if not abort:
        commands = (state / "commands").read_text()
        assert "sendkey a" in commands
        assert "sendkey ret" in commands


def test_install_stays_in_script_with_native_postconditions(tmp_path: Path) -> None:
    assert "DOGFOOD_CONSOLE_DRIVER" not in TEXT
    assert "run_console_driver" not in TEXT
    install = function("console_install")
    assert install.count('check_console_install "${name}"') == 1
    assert 'type_keys "${name}"' in install
    assert "mcopy -o" in TEXT
    (tmp_path / "2-install.ttyS1.log").write_text("")
    script = (
        'state="$1"; target_dev=/dev/disk/by-id/virtio-bluefin-target\n'
        'fail() { echo "$*" >&2; exit 1; }\n'
        'check_done_screen() { echo "unexpected done check"; }\n'
        + function("check_console_install")
        + 'check_console_install 2-install\n'
    )
    result = subprocess.run(["bash", "-c", script, "probes", str(tmp_path)], capture_output=True, text=True)
    assert result.returncode != 0
    assert "expected the ESP and usr slot A" in result.stderr
    assert "unexpected done check" not in result.stdout


def test_console_frames_expose_geometry_without_changing_cursor_field() -> None:
    assert 'read -r rows cols x y < <(od -An -tu1 -N4 /dev/vcsa)' in TEXT
    assert 'screen="rows ${rows} cols ${cols} x ${x} cursor ${y}' in TEXT
    assert 'printf \'=== console %s printk=%s mute=%s noise=%s\\n\'' in TEXT


class _MenuMonitor:
    """A stand-in QEMU monitor in front of a four-entry systemd-boot menu:
    sendkey moves the highlight, screendump writes the screen. With
    <countdown>, the keys never stop the timeout, so every screen differs.
    Without <dump>, screendump writes nothing."""

    def __init__(self, path: Path, countdown: bool = False, dump: bool = True, truncate: bool = False) -> None:
        self.commands: list[str] = []
        self.dump = dump
        self.truncate = truncate
        self.highlight = 0
        self.dumps = 0
        self.countdown = countdown
        self._srv = socket.socket(socket.AF_UNIX)
        self._srv.bind(str(path))
        self._srv.listen(4)
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self._srv.accept()
            except OSError:
                return
            with conn, conn.makefile("r") as lines:
                for line in lines:
                    self._run(line.strip())

    def _run(self, command: str) -> None:
        self.commands.append(command)
        verb, _, arg = command.partition(" ")
        if verb == "sendkey":
            moves = {"home": 0, "end": 3, "down": min(self.highlight + 1, 3), "up": max(self.highlight - 1, 0)}
            self.highlight = moves.get(arg, self.highlight)
        elif verb == "screendump" and self.dump:
            self.dumps += 1
            tick = self.dumps if self.countdown else 0
            payload = bytes([self.highlight, tick, 0, 0, 0, 0])
            Path(arg).write_bytes(b"P6\n2 1\n255\n" + (payload[:3] if self.truncate else payload))

    def close(self) -> None:
        self._srv.close()


def run_boot_menu(tmp_path: Path, entry: int, countdown: bool = False,
                  menu: str = "Boot in 3 s.\nBluefin Server 0.1\nBluefin Home Server\n"
                              "Homelab: control plane\nHomelab: node\n") -> tuple[subprocess.CompletedProcess, _MenuMonitor]:
    (tmp_path / "2-install.ttyS0").write_text(menu)
    monitor = _MenuMonitor(tmp_path / "m.mon", countdown)
    script = (
        'set -euo pipefail\nstate="$1"; monitor_path="$2"\n'
        'fail() { echo "FAIL: $*" >&2; exit 1; }\n'
        + function("monitor_send") + function("framebuffer_capture") + function("menu_capture")
        + function("boot_menu")
        + 'sleep 60 & qemu_pid=$!; trap \'kill "${qemu_pid}"\' EXIT\n'
        + f'boot_menu 2-install {entry}\n'
    )
    try:
        result = subprocess.run(["bash", "-c", script, "menu", str(tmp_path), str(tmp_path / "m.mon")],
                                capture_output=True, text=True, timeout=60)
    finally:
        monitor.close()
    return result, monitor


def test_boot_menu_stops_the_countdown_and_picks_the_entry(tmp_path: Path) -> None:
    result, monitor = run_boot_menu(tmp_path, 1)
    assert result.returncode == 0, result.stderr
    keys = [c.removeprefix("sendkey ") for c in monitor.commands if c.startswith("sendkey ")]
    assert keys == ["end", "end", "home", "down", "ret"]
    assert monitor.highlight == 1
    assert [c.split("/")[-1] for c in monitor.commands if c.startswith("screendump ")] == [
        f"2-install.boot-menu-{step}.ppm" for step in ("stopped", "held", "selected")]
    for step in ("stopped", "held", "selected"):
        png = tmp_path / f"2-install.boot-menu-{step}.png"
        assert png.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
        assert not (tmp_path / f"2-install.boot-menu-{step}.ppm").exists()
    assert "PROBE boot-menu entry=1 keys=end,end,home,down,ret" in result.stdout
    # Console runs boot the stock stick; only unattended runs edit a copy.
    assert 'if [ "${install_mode}" = unattended ]; then\n    cp --reflink=auto' in TEXT


def test_boot_menu_fails_when_the_countdown_keeps_running(tmp_path: Path) -> None:
    result, monitor = run_boot_menu(tmp_path, 0, countdown=True)
    assert result.returncode != 0
    assert "did not stop its countdown" in result.stderr
    assert "sendkey ret" not in monitor.commands


def test_boot_menu_fails_without_the_installer_profiles(tmp_path: Path) -> None:
    result, monitor = run_boot_menu(tmp_path, 0, menu="Boot in 3 s.\nBluefin Server 0.1\n")
    assert result.returncode != 0
    assert "does not offer 'Bluefin Home Server'" in result.stderr
    assert "sendkey ret" not in monitor.commands


# Each installer screen a person answers, the call that holds it on screen,
# and the picture taken before the answer is typed (#876).
SCREENS = {
    "console_install": [
        ('wait_prompt "${name}" "Enable ${option}.*yes/no or q to cancel:$"',
         "home-server-options", "type_keys \"${name}\" $'\\n'"),
        ("hold_console \"${name}\" disk ", "disk-question", "type_keys \"${name}\" $'9\\n'"),
        ("hold_console \"${name}\" summary ", "install-summary", "type_keys \"${name}\" $'maybe\\n'"),
        ("hold_console \"${name}\" \"done\" ", "install-done", "boot_wait \"${name}\" ''"),
    ],
    "diskless_console_install": [
        ("'Please enter target disk device:", "diskless-install", "type_keys \"${name}\" $'\\x15'\"${n}\""),
        ("'yes' to confirm the choices above", "diskless-summary", "type_keys \"${name}\" $'\\x15no\\n'"),
        ('wait_declined "${name}"', "diskless-declined", "type_keys \"${name}\" $'poweroff\\n'"),
    ],
    "console_first_boot": [
        ("'new root password' \"${timeout_s}\"", "root-password", "type_keys \"${name}\" $'\\n'"),
        ('> "${log}.login-screen.log"', "login-prompt", 'type_keys "${name}" "${user}"'),
        ("uid=[0-9]+", "first-login", "boot_wait \"${name}\""),
    ],
}


@pytest.mark.parametrize("func", sorted(SCREENS))
def test_each_installer_screen_is_pictured_while_it_waits(func: str) -> None:
    body = function(func)
    for held, step, answer in SCREENS[func]:
        call = f'screen_capture "${{name}}" {step}\n'
        assert body.count(call) == 1, f"{func}: no picture of {step}"
        at = body.index(call)
        assert body.index(held) < at < body.index(answer, body.index(held)), f"{func}: {step} pictured off its screen"


def run_screen_capture(
    tmp_path: Path, step: str, dump: bool = True, truncate: bool = False
) -> tuple[subprocess.CompletedProcess, _MenuMonitor]:
    monitor = _MenuMonitor(tmp_path / "m.mon", dump=dump, truncate=truncate)
    script = (
        'set -euo pipefail\nstate="$1"; monitor_path="$2"\n'
        'fail() { echo "FAIL: $*" >&2; exit 1; }\n'
        + function("monitor_send") + function("framebuffer_capture") + function("screen_capture")
        + f'screen_capture 2-install {step}\n'
    )
    try:
        result = subprocess.run(["bash", "-c", script, "screen", str(tmp_path), str(tmp_path / "m.mon")],
                                capture_output=True, text=True, timeout=60)
    finally:
        monitor.close()
    return result, monitor


def test_screen_capture_writes_a_stable_file_name(tmp_path: Path) -> None:
    result, monitor = run_screen_capture(tmp_path, "disk-question")
    assert result.returncode == 0, result.stderr
    assert monitor.commands == [f"screendump {tmp_path}/2-install.screen-disk-question.ppm"]
    png = tmp_path / "2-install.screen-disk-question.png"
    assert png.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert not (tmp_path / "2-install.screen-disk-question.ppm").exists()


def test_screen_capture_fails_without_a_screendump(tmp_path: Path) -> None:
    result, monitor = run_screen_capture(tmp_path, "install-done", dump=False)
    assert result.returncode != 0
    assert "no screendump of the screen (install-done)" in result.stderr
    assert not (tmp_path / "2-install.screen-install-done.png").exists()
    assert not (tmp_path / "2-install.screen-install-done.ppm").exists()


def test_screen_capture_fails_on_truncated_ppm(tmp_path: Path) -> None:
    result, _ = run_screen_capture(tmp_path, "disk-question", truncate=True)
    assert result.returncode != 0
    assert "truncated PPM: 3 of 6 bytes" in result.stderr
    assert not (tmp_path / "2-install.screen-disk-question.png").exists()


def test_console_install_omits_locked_root_password_credential() -> None:
    assert 'if [ "${install_mode}" != console ]; then\n    install_creds+=(-smbios "$(cred passwd.hashed-password.root "${state}/passwd.hashed-password.root")")\nfi' in TEXT


def test_console_install_types_every_wrong_disk_answer_before_the_right_one() -> None:
    body = function("console_install")
    steps = ["type_keys \"${name}\" $'9\\n'", "There is no disk 9",
             "type_keys \"${name}\" $'disk\\n'", "Not a disk number: disk",
             "type_keys \"${name}\" $'\\n'\n        wait_disk_question \"${name}\"",
             "type_keys \"${name}\" \"${n}\"$'\\n'"]
    at = [body.index(step) for step in steps]
    assert at == sorted(at)


def run_disk_question(tmp_path: Path, disks: int, rows: list[str]) -> subprocess.CompletedProcess:
    """Run console_install up to the summary against a fixed disk list; print each answer typed."""
    (tmp_path / "list").write_text("".join(f"{row}\n" for row in rows))
    stubs = "".join(f"{name}() {{ :; }}\n" for name in (
        "cred", "boot_menu", "hold_console", "screen_capture", "wait_disk_question"))
    script = (
        'set -euo pipefail\nstate="$1"; console_disks="$2"; console_failure=none; profile=minimal\n'
        "target_size=16G; target_dev=/dev/disk/by-id/virtio-bluefin-target; stick=(); disk=(); install_creds=()\n"
        + stubs
        + 'fail() { echo "FAIL: $*" >&2; exit 1; }\n'
        'boot_start() { echo "qemu: $*"; }\n'
        'last_screen() { cat "${state}/list"; }\n'
        "disk_questions() { echo 1; }\n"
        'wait_prompt() { echo "asked: $2"; }\n'
        "wait_screen() { [ \"$2\" != \"type 'yes' to confirm\" ] || exit 0; }\n"
        'type_keys() { printf "typed: %q\\n" "$2"; }\n'
        + function("console_install") + "console_install t\n"
    )
    return subprocess.run(["bash", "-c", script, "disks", str(tmp_path), str(disks)],
                          capture_output=True, text=True, timeout=30)


TARGET_ROW = "  1) 16G      0x1af4                         virtio-bluefin-target"
DECOY_ROW = "  2) 8G       0x1af4                         virtio-bluefin-decoy"


def test_the_only_disk_is_picked_with_enter_alone(tmp_path: Path) -> None:
    result = run_disk_question(tmp_path, 1, [TARGET_ROW])
    assert result.returncode == 0, result.stderr
    assert [line for line in result.stdout.splitlines() if line.startswith("typed: ")] == [r"typed: $'\n'"]
    assert r"asked: Disk number \[1\], or q to cancel:$" in result.stdout.splitlines()
    assert "bluefin-decoy" not in result.stdout
    assert not (tmp_path / "decoy.raw").exists()
    assert "decoy-parts=none" in (tmp_path / "done-probe.conf").read_text()


def test_the_only_disk_must_be_the_only_one_listed(tmp_path: Path) -> None:
    result = run_disk_question(tmp_path, 1, [TARGET_ROW, DECOY_ROW])
    assert result.returncode != 0
    assert "more than the only disk" in result.stderr
    assert "typed: " not in result.stdout


def test_two_disks_still_need_the_number(tmp_path: Path) -> None:
    result = run_disk_question(tmp_path, 2, [TARGET_ROW, DECOY_ROW])
    assert result.returncode == 0, result.stderr
    assert [line for line in result.stdout.splitlines() if line.startswith("typed: ")] == [
        r"typed: $'9\n'", r"typed: $'disk\n'", r"typed: $'\n'", r"typed: $'1\n'"]
    assert "serial=bluefin-decoy" in result.stdout
    assert ("decoy-parts=$$(lsblk -rno TYPE /dev/disk/by-id/virtio-bluefin-decoy | grep -cx part)"
            in (tmp_path / "done-probe.conf").read_text())


def wait_disk_question(tmp_path: Path, screen: str, count: int) -> subprocess.CompletedProcess:
    (tmp_path / "t.screen.log").write_text(screen)
    script = (
        'set -euo pipefail\nstate="$1"\nsleep 60 & qemu_pid=$!\n'
        "trap 'kill \"${qemu_pid}\" 2>/dev/null || true' EXIT\n"
        'fail() { echo "FAIL: $*" >&2; exit 1; }\n'
        + function("last_screen")
        + function("disk_questions")
        + function("wait_prompt") + function("wait_disk_question")
        + f"wait_disk_question t {count} 2\n"
    )
    return subprocess.run(["bash", "-c", script, "wait", str(tmp_path)],
                          capture_output=True, text=True, timeout=30)


def test_wait_disk_question_needs_a_new_question_after_an_empty_answer(tmp_path: Path) -> None:
    question = "Disk number (1-2), or q to cancel:"

    def screen(lines: list[str], cursor: int | None = None) -> str:
        cur = len(lines) - 1 if cursor is None else cursor
        return ("=== screen 0 " + str(cur) + "\n" + "\n".join(lines)
                + "\n=== console 1 printk=0 mute=active noise=0\n")

    before = [question + " disk", "Not a disk number: disk", question]
    unanswered = wait_disk_question(tmp_path, screen(before), 3)
    assert unanswered.returncode != 0
    assert "did not ask for the disk again" in unanswered.stderr
    asked_again = wait_disk_question(tmp_path, screen([*before, question]), 3)
    assert asked_again.returncode == 0, asked_again.stderr
    # Count met, but cursor is not on the unanswered prompt: must honor the 2s deadline.
    off_prompt = wait_disk_question(tmp_path, screen([*before, question, "still busy"]), 3)
    assert off_prompt.returncode != 0
    assert "the monitor never asked" in off_prompt.stderr


def test_first_boot_types_a_second_empty_password_at_the_new_question() -> None:
    body = function("console_first_boot")
    steps = ["type_keys \"${name}\" $'\\n'", "wait_screen \"${name}\" 'not accepted here' 60",
             "wait_prompt \"${name}\" 'new root password( [^a]|:|$)' 60",
             "type_keys \"${name}\" $'\\n'", 'wait_second_refusal "${name}"',
             "wait_prompt \"${name}\" 'new root password( [^a]|:|$)' 60",
             'type_keys "${name}" "${pw}a"$\'\\n\'']
    pos = 0
    for step in steps:
        found_at = body.find(step, pos)
        assert found_at >= 0, f"missing or out-of-order step: {step}"
        pos = found_at + len(step)


def test_wait_second_refusal_needs_both_refusals_in_one_snapshot(tmp_path: Path) -> None:
    question = "Please enter the new root password (empty to skip):"
    refused = [question, "No password entered, skipping.", "",
               "Root needs a password to log in at this console. An empty answer",
               "would lock root for good, so it is not accepted here.", ""]

    def wait(*snapshots: list[str]) -> subprocess.CompletedProcess:
        (tmp_path / "t.screen.log").write_text("".join(
            f"=== screen {n} rows 50 cols 160 x 0 cursor {len(lines) - 1}\n" + "\n".join(lines) + "\n"
            for n, lines in enumerate(snapshots)))
        script = (
            'set -euo pipefail\nstate="$1"\nsleep 60 & qemu_pid=$!\n'
            "trap 'kill \"${qemu_pid}\" 2>/dev/null || true' EXIT\n"
            'fail() { echo "FAIL: $*" >&2; exit 1; }\n'
            + function("last_screen") + function("wait_second_refusal") + "wait_second_refusal t 2\n"
        )
        return subprocess.run(["bash", "-c", script, "wait", str(tmp_path)],
                              capture_output=True, text=True, timeout=30)

    # The log repeats the first refusal in every later snapshot.
    once = wait([*refused, question], [*refused, question, "No password entered, skipping."])
    assert once.returncode != 0
    assert "the second empty root password was not refused" in once.stderr
    twice = wait([*refused, question], [*refused, *refused, question])
    assert twice.returncode == 0, twice.stderr


def test_first_boot_types_two_different_passwords_before_the_real_one() -> None:
    body = function("console_first_boot")
    before_login = body[:body.index("login-screen.log")]
    fresh_re = re.search(r"'(new root password\([^']+)' 60", before_login)
    assert fresh_re, "the first password question is not awaited after a mismatch"
    steps = [
        'type_keys "${name}" "${pw}a"$\'\\n\'',
        "wait_prompt \"${name}\" 'root password again' 60",
        'type_keys "${name}" "${pw}b"$\'\\n\'',
        "wait_screen \"${name}\" 'Entered passwords did not match, please try again\\.' 60",
        f"wait_prompt \"${{name}}\" '{fresh_re[1]}' 60",
        'type_keys "${name}" "${pw}"$\'\\n\'',
        "wait_prompt \"${name}\" 'root password again' 60",
        'type_keys "${name}" "${pw}"$\'\\n\'',
    ]
    pos = 0
    for step in steps:
        found_at = before_login.find(step, pos)
        assert found_at >= 0, f"missing or out-of-order step before login: {step}"
        pos = found_at + len(step)
    # The "again" question must not pass for the first one.
    for line, first in (("Please enter the new root password (empty to skip):", True),
                        ("Please enter new root password:", True),
                        ("Please enter the new root password again:", False)):
        found = subprocess.run(["grep", "-qE", fresh_re[1]], input=line, text=True).returncode == 0
        assert found is first, line


def test_console_install_types_a_wrong_answer_before_it_confirms_or_declines() -> None:
    body = function("console_install")
    steps = ["type_keys \"${name}\" $'maybe\\n'", 'wait_confirm_again "${name}" maybe',
             'if [ "${console_failure}" = declined ]; then', "type_keys \"${name}\" $'no\\n'",
             "check_console_failure \"${name}\" 'Installation not confirmed, cancelling'", "return 0",
             "type_keys \"${name}\" $'yes\\n'"]
    pos = 0
    for step in steps:
        found_at = body.find(step, pos)
        assert found_at >= 0, f"missing or out-of-order step: {step}"
        pos = found_at + len(step)


def test_console_install_presses_enter_alone_at_the_summary_after_a_wrong_answer() -> None:
    body = function("console_install")
    steps = ['wait_confirm_again "${name}" maybe', 'if [ "${console_failure}" = unanswered ]; then',
             "type_keys \"${name}\" $'\\n'", "check_console_failure \"${name}\" 'Installation cancelled\\.$'",
             "return 0", "type_keys \"${name}\" $'yes\\n'"]
    pos = 0
    for step in steps:
        found_at = body.find(step, pos)
        assert found_at >= 0, f"missing or out-of-order step: {step}"
        pos = found_at + len(step)


@pytest.mark.parametrize(("line", "matches"), [
    ("Installation cancelled.", True),
    ("Installation cancelled: no disk was chosen.", False),
    ("Installation cancelled. No disk was changed.", False),
    ("Installation not confirmed, cancelling.", False),
])
def test_the_enter_alone_message_is_not_another_cancellation(line: str, matches: bool) -> None:
    branch = function("console_install").split('"${console_failure}" = unanswered ]', 1)[1]
    found = re.search(r"check_console_failure \"\$\{name\}\" '([^']+)'", branch)
    assert found
    # wait_screen and hold_console use grep -E, check_console_failure plain grep.
    for grep in (["grep", "-qE"], ["grep", "-q"]):
        assert (subprocess.run([*grep, found[1]], input=line + "\n", text=True).returncode == 0) is matches


def test_wait_confirm_again_needs_a_new_question_below_the_refusal(tmp_path: Path) -> None:
    question = ["Please type 'yes' to confirm the choices above and begin the", "installation:"]
    refused = "Invalid input 'maybe'."

    def wait(*lines: str) -> subprocess.CompletedProcess:
        (tmp_path / "t.screen.log").write_text(
            "=== screen 0 0\n" + "\n".join(lines) + "\n=== console 1 printk=0 mute=active noise=0\n")
        script = (
            'set -euo pipefail\nstate="$1"\nsleep 60 & qemu_pid=$!\n'
            "trap 'kill \"${qemu_pid}\" 2>/dev/null || true' EXIT\n"
            'fail() { echo "FAIL: $*" >&2; exit 1; }\n'
            + function("last_screen") + function("confirm_asked_again") + function("wait_confirm_again")
            + "wait_confirm_again t maybe 2\n"
        )
        return subprocess.run(["bash", "-c", script, "wait", str(tmp_path)],
                              capture_output=True, text=True, timeout=30)

    # The question answered before is still on screen above the refusal.
    for screen in ([*question], [*question, refused]):
        result = wait(*screen)
        assert result.returncode != 0
        assert "did not ask for the confirmation again after 'maybe'" in result.stderr
    asked_again = wait(*question, refused, *question)
    assert asked_again.returncode == 0, asked_again.stderr


@pytest.mark.parametrize("parts", [0, 2])
@pytest.mark.parametrize(("message", "shown"), [
    ("Installation not confirmed, cancelling", "Installation not confirmed, cancelling."),
    (r"Installation cancelled\.$", "Installation cancelled."),
], ids=["declined", "unanswered"])
def test_a_declined_install_must_leave_both_disks_empty(
    tmp_path: Path, message: str, shown: str, parts: int
) -> None:
    (tmp_path / "t.screen.log").write_text(shown + "\n")
    (tmp_path / "t.ttyS1.log").write_text(
        "PROBE failure-result=exit-code status=1 action=none\nPROBE failure-journal=retained\n"
        f"PROBE failure-parts={parts} decoy-parts=0\nPROBE failure-done-invocation=\n"
        "PROBE-LOG failure-disk-choice BLUEFIN_INSTALL_TARGET=/dev/target\n")
    (tmp_path / "t.ttyS2.log").write_text("systemd-sysinstall.service: Failed with result 'exit-code'.\n")
    script = (
        'set -euo pipefail\nstate="$1"; target_dev=/dev/target; timeout_s=5\n'
        '(exec sleep 60) & qemu_pid=$!\n'
        'fail() { echo "FAIL: $*" >&2; exit 1; }\n'
        'wait_screen() { :; }; hold_console() { :; }; boot_wait() { :; }; sleep() { :; }\n'
        + function("last_screen") + function("check_console_failure")
        + f"check_console_failure t '{message}'\n"
    )
    result = subprocess.run(["bash", "-c", script, "declined", str(tmp_path)],
                            capture_output=True, text=True, timeout=30)
    if parts:
        assert result.returncode != 0
        assert "left partitions on the target or other disk" in result.stderr
    else:
        assert result.returncode == 0, result.stderr
        assert shown in (tmp_path / "t.failure.screen.txt").read_text()


def test_console_install_cancels_at_the_disk_question_before_it_picks_a_disk() -> None:
    body = function("console_install")
    steps = ['wait_disk_question "${name}"', 'if [ "${console_failure}" = cancelled ]; then',
             "type_keys \"${name}\" $'q\\n'",
             "check_console_failure \"${name}\" 'Installation cancelled: no disk was chosen\\.' disk", "return 0",
             "type_keys \"${name}\" \"${n}\"$'\\n'"]
    pos = 0
    for step in steps:
        found_at = body.find(step, pos)
        assert found_at >= 0, f"missing or out-of-order step: {step}"
        pos = found_at + len(step)


CANCELLED = {
    "screen": "Installation cancelled: no disk was chosen.\n"
              "No disk was changed. Ctrl-Alt-Del restarts the installer.\n",
    "ttyS1": "PROBE cancel-result=exit-code status=1 action=none\n"
             "PROBE cancel-sysinstall-state=inactive invocation=\nPROBE cancel-disk-choice=\n"
             "PROBE failure-done-invocation=\nPROBE cancel-disks=2\nPROBE failure-parts=0 decoy-parts=0\n",
    "ttyS2": "bluefin-installer-disk[9]: bluefin-installer-disk: installation cancelled: no disk was chosen\n"
             "systemd[1]: Dependency failed for System Install Tool.\n",
}


@pytest.mark.parametrize(("log", "old", "new", "error"), [
    ("screen", "", "", ""),
    ("screen", "No disk was changed.", "", "does not say that no disk was changed"),
    ("ttyS1", "exit-code status=1", "success status=0", "the disk question did not fail"),
    ("ttyS1", "inactive invocation=", "active invocation=0123", "systemd-sysinstall ran after the cancel"),
    ("ttyS1", "disk-choice=", "disk-choice=BLUEFIN_INSTALL_TARGET=/dev/target", "still names a disk"),
    ("ttyS1", "cancel-disks=2", "cancel-disks=1", "expected 2 disks besides the stick: PROBE cancel-disks=1"),
    ("ttyS1", "failure-parts=0", "failure-parts=2", "left partitions on the target or other disk"),
    ("ttyS1", "done-invocation=", "done-invocation=0123", "the done unit ran after failure"),
    ("ttyS2", "Dependency failed for", "Starting", "did not stop systemd-sysinstall from starting"),
    ("ttyS2", "systemd[1]: ", "systemd[1]: Starting System Install Tool...\nsystemd[1]: ",
     "systemd-sysinstall started after the cancel"),
    ("ttyS2", "systemd[1]: ", "systemd[1]: Started System Install Tool.\nsystemd[1]: ",
     "systemd-sysinstall started after the cancel"),
    ("ttyS2", "systemd[1]: ", "systemd[1]: Starting systemd-sysinstall.service - System Install Tool...\nsystemd[1]: ",
     "systemd-sysinstall started after the cancel"),
])
def test_a_cancelled_disk_question_must_not_start_sysinstall(
    tmp_path: Path, log: str, old: str, new: str, error: str
) -> None:
    for name, text in CANCELLED.items():
        (tmp_path / f"t.{name}.log").write_text(text.replace(old, new) if name == log and old else text)
    script = (
        'set -euo pipefail\nstate="$1"; target_dev=/dev/target; timeout_s=5; console_failure=cancelled\n'
        '(exec sleep 60) & qemu_pid=$!\n'
        'fail() { echo "FAIL: $*" >&2; exit 1; }\n'
        'wait_screen() { :; }; hold_console() { :; }; boot_wait() { :; }; sleep() { :; }\n'
        + function("last_screen") + function("check_disk_cancelled") + function("check_console_failure")
        + "check_console_failure t 'Installation cancelled: no disk was chosen\\.' disk\n"
    )
    result = subprocess.run(["bash", "-c", script, "cancelled", str(tmp_path)],
                            capture_output=True, text=True, timeout=30)
    if error:
        assert result.returncode != 0
        assert error in result.stderr
    else:
        assert result.returncode == 0, result.stderr


NO_DISK = "Installation cancelled: no disk to install to was found (the USB stick itself is never offered)."


def run_no_disk(tmp_path: Path, screen: str = f"{NO_DISK}\nNo disk was changed.\n",
                disks: int = 0) -> subprocess.CompletedProcess:
    """Run console_install for no-disk against fixed logs of the guest."""
    (tmp_path / "t.screen.log").write_text(screen)
    (tmp_path / "t.ttyS1.log").write_text(CANCELLED["ttyS1"].replace("cancel-disks=2", f"cancel-disks={disks}"))
    (tmp_path / "t.ttyS2.log").write_text(
        CANCELLED["ttyS2"].replace("no disk was chosen", "no disk to install to was found"))
    script = (
        'set -euo pipefail\nstate="$1"; console_disks=2; console_failure=no-disk; profile=minimal; timeout_s=5\n'
        "target_dev=/dev/disk/by-id/virtio-bluefin-target; stick=(the-stick); disk=(the-target); install_creds=()\n"
        '(exec sleep 60) & qemu_pid=$!\n'
        'fail() { echo "FAIL: $*" >&2; kill "${qemu_pid}" 2>/dev/null || true; exit 1; }\n'
        + "".join(f"{name}() {{ :; }}\n" for name in (
            "cred", "boot_menu", "hold_console", "screen_capture", "wait_screen", "boot_wait", "sleep"))
        + 'boot_start() { echo "qemu: $*"; }\n'
        'wait_prompt() { echo "asked: $2"; }\n'
        'type_keys() { printf "typed: %q\\n" "$2"; }\n'
        + function("last_screen") + function("wait_question") + function("check_disk_cancelled")
        + function("check_console_failure") + function("console_install") + "console_install t\n"
    )
    return subprocess.run(["bash", "-c", script, "no-disk", str(tmp_path)],
                          capture_output=True, text=True, timeout=30)


def test_no_disk_attaches_the_stick_alone_and_types_nothing(tmp_path: Path) -> None:
    result = run_no_disk(tmp_path)
    assert result.returncode == 0, result.stderr
    qemu = next(line for line in result.stdout.splitlines() if line.startswith("qemu: "))
    assert "the-stick" in qemu
    assert "the-target" not in qemu
    assert "bluefin-decoy" not in qemu
    assert not (tmp_path / "decoy.raw").exists()
    assert "typed: " not in result.stdout
    assert "asked: " not in result.stdout


def test_no_disk_fails_when_the_installer_asks_for_a_disk(tmp_path: Path) -> None:
    result = run_no_disk(tmp_path, f"Disk number [1], or q to cancel: \n{NO_DISK}\nNo disk was changed.\n")
    assert result.returncode != 0
    assert "asked for a disk without having one" in result.stderr


def test_no_disk_fails_when_the_guest_has_a_disk(tmp_path: Path) -> None:
    result = run_no_disk(tmp_path, disks=1)
    assert result.returncode != 0
    assert "expected 0 disks besides the stick: PROBE cancel-disks=1" in result.stderr


HOME_QUESTION = "Enable Podman host engine? [yes], yes/no or q to cancel:"
HOME_CANCELLED = (f"{HOME_QUESTION} maybe\nChoose yes or no (Enter accepts the displayed default).\n"
                  f"{HOME_QUESTION} q\n\nInstallation cancelled. No disk was changed.\n")


def run_home_server_cancelled(tmp_path: Path, screen: str = HOME_CANCELLED, ttys1: str = CANCELLED["ttyS1"],
                              unit: str = "bluefin-home-server-install") -> subprocess.CompletedProcess:
    """Run console_install for home-server-cancelled against fixed logs of the guest."""
    (tmp_path / "t.screen.log").write_text(screen)
    (tmp_path / "t.ttyS1.log").write_text(ttys1)
    (tmp_path / "t.ttyS2.log").write_text(
        f"{unit}[9]: {unit}: installation cancelled\nsystemd[1]: Dependency failed for System Install Tool.\n")
    script = (
        'set -euo pipefail\nstate="$1"; console_disks=2; console_failure=home-server-cancelled; profile=home-server\n'
        "timeout_s=5; screen_seen=0; target_dev=/dev/disk/by-id/virtio-bluefin-target\n"
        "stick=(the-stick); disk=(the-target); install_creds=()\n"
        '(exec sleep 60) & qemu_pid=$!\n'
        'fail() { echo "FAIL: $*" >&2; kill "${qemu_pid}" 2>/dev/null || true; exit 1; }\n'
        + "".join(f"{name}() {{ :; }}\n" for name in (
            "cred", "boot_start", "hold_console", "screen_capture", "boot_wait", "sleep"))
        + 'boot_menu() { echo "menu: $2"; }\n'
        'wait_screen() { echo "shown: $2"; grep -qE -- "$2" "${state}/$1.screen.log" || fail "never showed $2"; }\n'
        'wait_prompt() { echo "asked: $2"; }\n'
        'wait_question() { echo "complete: $2"; }\n'
        'type_keys() { printf "typed: %q\\n" "$2"; }\n'
        + function("last_screen") + function("check_disk_cancelled")
        + function("check_console_failure") + function("console_install") + "console_install t\n"
    )
    return subprocess.run(["bash", "-c", script, "home-server-cancelled", str(tmp_path)],
                          capture_output=True, text=True, timeout=30)


def test_a_wrong_home_server_answer_is_asked_again_before_the_cancel(tmp_path: Path) -> None:
    result = run_home_server_cancelled(tmp_path)
    assert result.returncode == 0, result.stderr
    steps = [line for line in result.stdout.splitlines() if line.startswith(("menu: ", "shown: ", "asked: ", "complete: ", "typed: "))]
    asked = "asked: Enable Podman host engine.*yes/no or q to cancel:$"
    assert steps == [
        "menu: 1", asked, r"typed: $'maybe\n'",
        r"shown: Choose yes or no \(Enter accepts the displayed default\)\.", asked, r"typed: $'q\n'",
        "complete: Installation cancelled. No disk was changed.",
        r"shown: Installation cancelled\. No disk was changed\.",
    ]
    assert "No disk was changed." in (tmp_path / "t.failure.screen.txt").read_text()


@pytest.mark.parametrize(("change", "error"), [
    ({"screen": HOME_CANCELLED.replace("Choose yes or no", "")}, "never showed Choose yes or no"),
    ({"screen": f"{HOME_CANCELLED}Disk number (1-2), or q to cancel:\n"}, "asked for a disk after the cancel"),
    ({"ttys1": CANCELLED["ttyS1"].replace("exit-code status=1", "success status=0")},
     "the Home Server question did not fail"),
    ({"ttys1": CANCELLED["ttyS1"].replace("inactive invocation=", "active invocation=0123")},
     "systemd-sysinstall ran after the cancel"),
    ({"ttys1": CANCELLED["ttyS1"].replace("cancel-disks=2", "cancel-disks=1")}, "expected 2 disks besides the stick"),
    ({"ttys1": CANCELLED["ttyS1"].replace("decoy-parts=0", "decoy-parts=1")},
     "left partitions on the target or other disk"),
    ({"unit": "bluefin-installer-disk"}, "no cancellation reason in the serial journal"),
])
def test_a_cancelled_home_server_question_must_not_go_on(
    tmp_path: Path, change: dict[str, str], error: str
) -> None:
    result = run_home_server_cancelled(tmp_path, **change)
    assert result.returncode != 0
    assert error in result.stderr


@pytest.mark.parametrize(("profile", "wanted"), [
    ("minimal", "home-server-cancelled needs DOGFOOD_PROFILE=home-server"),
    ("home-server", "no bluefin-server-installer_"),
])
def test_home_server_cancelled_needs_the_home_server_profile(tmp_path: Path, profile: str, wanted: str) -> None:
    # The empty artifact directory ends an accepted run right after the options.
    env = {k: v for k, v in os.environ.items() if not k.startswith("DOGFOOD_")}
    env.update(DOGFOOD_INSTALL="console", DOGFOOD_CONSOLE_FAILURE="home-server-cancelled",
               DOGFOOD_PROFILE=profile, DOGFOOD_STATE=str(tmp_path / "state"))
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    result = subprocess.run(["bash", str(ROOT / "scripts/dogfood-installer.sh"), str(artifacts)],
                            env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode != 0
    assert wanted in result.stderr


TOO_SMALL = "The selected disk is not large enough for an OS installation."
DISK_LIST = ("  1) 8G       unknown model                  virtio-bluefin-target\n"
             "  2) 8G       unknown model                  virtio-bluefin-decoy\n")


def run_too_small(tmp_path: Path, shown: str = TOO_SMALL, parts: int = 0) -> subprocess.CompletedProcess:
    """Run console_install for too-small against fixed logs of the guest."""
    (tmp_path / "t.screen.log").write_text(DISK_LIST + shown + "\n")
    (tmp_path / "t.ttyS1.log").write_text(
        "PROBE failure-result=exit-code status=1 action=none\nPROBE failure-journal=retained\n"
        f"PROBE failure-parts={parts} decoy-parts=0\nPROBE failure-done-invocation=\n"
        "PROBE-LOG failure-disk-choice BLUEFIN_INSTALL_TARGET=/dev/disk/by-id/virtio-bluefin-target\n")
    (tmp_path / "t.ttyS2.log").write_text("systemd-sysinstall.service: Failed with result 'exit-code'.\n")
    script = (
        'set -euo pipefail\nstate="$1"; console_disks=2; console_failure=too-small; profile=minimal; timeout_s=5\n'
        "target_size=8G; target_dev=/dev/disk/by-id/virtio-bluefin-target\n"
        "stick=(the-stick); disk=(the-target); install_creds=()\n"
        '(exec sleep 60) & qemu_pid=$!\n'
        'fail() { echo "FAIL: $*" >&2; kill "${qemu_pid}" 2>/dev/null || true; exit 1; }\n'
        + "".join(f"{name}() {{ :; }}\n" for name in (
            "cred", "boot_start", "boot_menu", "hold_console", "screen_capture", "wait_screen", "wait_prompt",
            "wait_disk_question", "boot_wait", "sleep"))
        + 'type_keys() { printf "typed: %q\\n" "$2"; }\n'
        + function("last_screen") + function("disk_questions") + function("wait_too_small")
        + function("check_console_failure") + function("console_install") + "console_install t\n"
    )
    return subprocess.run(["bash", "-c", script, "too-small", str(tmp_path)],
                          capture_output=True, text=True, timeout=30)


def test_too_small_picks_the_target_and_accepts_the_refusal(tmp_path: Path) -> None:
    result = run_too_small(tmp_path)
    assert result.returncode == 0, result.stderr
    typed = [line for line in result.stdout.splitlines() if line.startswith("typed: ")]
    assert typed[-1] == "typed: $'1\\n'"
    assert TOO_SMALL in (tmp_path / "t.failure.screen.txt").read_text()


def test_too_small_fails_when_the_installer_accepts_the_disk(tmp_path: Path) -> None:
    result = run_too_small(
        tmp_path, "Please type 'yes' to confirm the choices above and begin the\ninstallation:")
    assert result.returncode != 0
    assert "accepted a disk that is too small" in result.stderr


def test_too_small_fails_when_the_target_was_partitioned(tmp_path: Path) -> None:
    result = run_too_small(tmp_path, parts=2)
    assert result.returncode != 0
    assert "left partitions on the target or other disk" in result.stderr


def test_the_too_small_target_fits_only_without_slot_b() -> None:
    # 8G must stay below what the install needs, and above what it would need if
    # slot B could be left out: only then does the refusal prove the slot counts.
    def gib(name: str) -> float:
        text = (ROOT / "files/os/repart.d" / name).read_text(encoding="utf-8")
        number, unit = re.search(r"^SizeMinBytes=(\d+)([MG])$", text, re.M).groups()
        return int(number) / (1024 if unit == "M" else 1)

    sizes = {p.name: gib(p.name) for p in (ROOT / "files/os/repart.d").glob("*.conf")}
    target = int(re.search(r"^    target_size=(\d+)G$", TEXT, re.M)[1])
    slot_b = sizes["30-usr-b.conf"] + sizes["31-usr-verity-b.conf"]
    assert sum(sizes.values()) - slot_b < target < sum(sizes.values())


DECLINED = "Installation not confirmed, cancelling."
DISKLESS_SCREEN = """  1) /dev/disk/by-id/virtio-bluefin-decoy
  2) /dev/disk/by-id/virtio-bluefin-target
Selected Disk: /dev/disk/by-id/virtio-bluefin-target
Erase Disk: yes
Register in Firmware: yes
"""


def run_diskless_declined(tmp_path: Path, shown: str = DECLINED, written: str = "") -> subprocess.CompletedProcess:
    """Run diskless_console_install for declined against a fixed screen; the
    guest writes one byte to the disk image <written> before it powers off."""
    (tmp_path / "t.screen.log").write_text(DISKLESS_SCREEN + shown + "\n")
    (tmp_path / "target.raw").write_bytes(bytes(1 << 20))
    script = (
        'set -euo pipefail\nstate="$1"; written="$2"; dir="$1"; target="$1/target.raw"; port=0; ver=1; timeout_s=5\n'
        f"here={shlex.quote(str(ROOT / 'scripts'))}; console_failure=declined\n"
        "target_dev=/dev/disk/by-id/virtio-bluefin-target\n"
        "medium=(); disk=(); journal_creds=(); screen_creds=()\n"
        '(exec sleep 60) & qemu_pid=$!\n'
        "trap 'kill \"${qemu_pid}\" ${http_pid:-} 2>/dev/null || true' EXIT\n"
        'fail() { echo "FAIL: $*" >&2; exit 1; }\n'
        + "".join(f"{name}() {{ :; }}\n" for name in (
            "cred", "boot_start", "wait_screen", "wait_prompt", "wait_question", "screen_capture", "sleep"))
        + 'openssl() { cat >/dev/null; echo hash; }\n'
        'truncate() { command truncate -s 1M "$3"; }\n'
        'boot_wait() { [ -z "${written}" ] || printf x | dd of="${state}/${written}" bs=1 seek=512 conv=notrunc status=none; }\n'
        'type_keys() { printf "typed: %q\\n" "$2"; }\n'
        + function("last_screen") + function("diskless_install_command") + function("wait_declined")
        + function("diskless_console_install") + "diskless_console_install t\n"
    )
    return subprocess.run(["bash", "-c", script, "diskless", str(tmp_path), written],
                          capture_output=True, text=True, timeout=30)


def test_a_declined_diskless_install_types_no_and_leaves_both_disks_blank(tmp_path: Path) -> None:
    result = run_diskless_declined(tmp_path)
    assert result.returncode == 0, result.stderr
    typed = [line for line in result.stdout.splitlines() if line.startswith("typed: ")]
    assert typed[-2:] == [r"typed: $'\025no\n'", r"typed: $'poweroff\n'"]


@pytest.mark.parametrize("written", ["target.raw", "decoy.raw"])
def test_a_declined_diskless_install_fails_when_a_disk_was_written(tmp_path: Path, written: str) -> None:
    result = run_diskless_declined(tmp_path, written=written)
    assert result.returncode != 0
    assert f"the declined install wrote to {written}" in result.stderr


def test_a_declined_diskless_install_fails_when_the_install_went_ahead(tmp_path: Path) -> None:
    result = run_diskless_declined(tmp_path, shown="Installation succeeded.")
    assert result.returncode != 0
    assert "installed after a 'no' at its summary" in result.stderr
    assert "poweroff" not in result.stdout


@pytest.mark.parametrize(("failure", "noise", "accepted"), [
    ("declined", "0", True), ("declined", "1", False), ("none", "1", False), ("kernel", "0", False),
    ("unanswered", "0", False), ("cancelled", "0", False), ("no-disk", "0", False), ("too-small", "0", False),
    ("home-server-cancelled", "0", False),
])
def test_the_diskless_console_install_takes_declined_only(
    tmp_path: Path, failure: str, noise: str, accepted: bool
) -> None:
    # The empty artifact directory ends an accepted run right after the options.
    env = {k: v for k, v in os.environ.items() if not k.startswith("DOGFOOD_")}
    env.update(DOGFOOD_INSTALL="diskless-console", DOGFOOD_CONSOLE_FAILURE=failure, DOGFOOD_CONSOLE_NOISE=noise,
               DOGFOOD_STATE=str(tmp_path / "state"))
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    result = subprocess.run(["bash", str(ROOT / "scripts/dogfood-installer.sh"), str(artifacts)],
                            env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode != 0
    wanted = "no bluefin-server-netboot_" if accepted else "console noise/failure requires DOGFOOD_INSTALL=console"
    assert wanted in result.stderr
