"""Contracts for delivering the NVIDIA Container Toolkit sysext to installed nodes.

The toolkit is on its own version axis like k0s, so it is delivered the way
k0s is: a sysupdate component (``/usr/lib/sysupdate.nvidia-container-toolkit.d``)
fetches it into ``/var/lib/nvidia-container-toolkit`` behind a stable
``nvidia-container-toolkit.raw`` symlink, and an opt-in unit merges it through
``/run/extensions`` on every boot.
"""

import socket
import subprocess
from pathlib import Path

import yaml

from _systemd import SystemdFile, preset

ROOT = Path(__file__).resolve().parents[2]
UNITS = ROOT / "files" / "os" / "systemd" / "system"
ACTIVATE = UNITS / "nvidia-container-toolkit-activate.service"
FETCH = UNITS / "nvidia-container-toolkit-fetch.service"
PRESETS = sorted((ROOT / "files" / "os" / "systemd" / "system-preset").glob("*.preset"))
ELEMENTS = ROOT / "elements"
COMPONENT_ELEMENT = ELEMENTS / "bluefin-server" / "os-nvidia-container-toolkit-sysupdate.bst"
UNITS_ELEMENT = ELEMENTS / "bluefin-server" / "os-k0s-first-boot.bst"
STACK = ELEMENTS / "bluefin-server" / "os-stack.bst"
STATE = "/var/lib/nvidia-container-toolkit"
IMAGE = f"{STATE}/nvidia-container-toolkit.raw"


def load(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def in_os_stack(element: Path) -> bool:
    return element.relative_to(ELEMENTS).as_posix() in load(STACK)["depends"]


def test_component_transfer_ships_in_usr() -> None:
    data = load(COMPONENT_ELEMENT)
    assert data["kind"] == "manual"
    assert [s["path"] for s in data["sources"]] == ["files/os/sysupdate.nvidia-container-toolkit.d"]
    assert data["variables"]["sysupdate-stable-url"].endswith("/releases/latest/download/")
    (arm_block,) = data["variables"]["(?)"]
    assert arm_block['arch == "aarch64"']["sysupdate-stable-url"].endswith(
        "/releases/download/stable-aarch64/"
    )
    cmds = "\n".join(data["config"]["install-commands"])
    assert "/usr/lib/sysupdate.nvidia-container-toolkit.d/71-nvidia-container-toolkit.transfer" in cmds
    assert "%{sysupdate-stable-url}" in cmds
    assert in_os_stack(COMPONENT_ELEMENT)


def test_units_ship_in_usr_but_stay_opt_in() -> None:
    assert [s["path"] for s in load(UNITS_ELEMENT)["sources"]] == ["files/os/systemd/system"]
    for unit in (ACTIVATE.name, FETCH.name):
        assert preset(unit, PRESETS) == "disable", (
            f"the toolkit is opt-in: FSDK has no 'disable *' default, so {unit} "
            "must be disabled explicitly and no earlier preset may enable it"
        )


def test_a_seeded_node_skips_the_network_fetch() -> None:
    fetch = SystemdFile(FETCH)
    assert f"!{IMAGE}" in fetch.values("Unit", "ConditionPathExists")
    assert fetch.commands() == [
        ["/usr/bin/systemd-sysupdate", "--component=nvidia-container-toolkit", "update"]
    ]
    assert fetch.value("Service", "Type") == "oneshot"
    assert fetch.value("Service", "Restart") == "on-failure"
    assert "network-online.target" in fetch.words("Unit", "After")
    assert ACTIVATE.name in fetch.words("Unit", "Before")


def test_activation_merges_through_run_extensions_after_a_soft_fetch() -> None:
    unit = SystemdFile(ACTIVATE)
    assert FETCH.name in unit.words("Unit", "Wants") and FETCH.name in unit.words("Unit", "After")
    for hard in ("Requires", "Requisite", "BindsTo"):
        assert FETCH.name not in unit.words("Unit", hard), "a failed fetch must not fail activation"
    assert "containerd.service" in unit.words("Unit", "After"), (
        "try-restart is a JOB_NOP while containerd is still activating, so the "
        "merge must wait for it to finish starting"
    )
    for hard in ("Wants", "Requires", "Requisite", "BindsTo"):
        assert "containerd.service" not in unit.words("Unit", hard), (
            "containerd.service ships in the kubeadm sysext only; this must stay "
            "ordering-only"
        )
    assert "bluefin-oci-owner-prepare.service" in unit.words("Unit", "After"), (
        "try-restart can be skipped while bluefin-docker.service (Type=notify) "
        "is still being started by bluefin-oci-owner-prepare.service"
    )
    for hard in ("Wants", "Requires", "Requisite", "BindsTo"):
        assert "bluefin-oci-owner-prepare.service" not in unit.words("Unit", hard), (
            "bluefin-oci-owner-prepare.service is opt-in; this must stay ordering-only"
        )
    assert unit.value("Service", "StateDirectory") == "nvidia-container-toolkit"
    assert unit.value("Service", "RemainAfterExit") == "yes", (
        "bluefin-sysext-activate.service re-requests multi-user.target; without "
        "RemainAfterExit the merge would run again under running services"
    )
    assert unit.value("Service", "Restart") == "on-failure"
    assert ["/usr/bin/test", "-e", IMAGE] in unit.commands("ExecStartPre")
    start = unit.commands()
    install = ["/usr/bin/install", "-D", "-m", "0644", IMAGE, "/run/extensions/nvidia-container-toolkit.raw"]
    refresh = ["/usr/bin/systemd-sysext", "refresh"]
    reload = ["/usr/bin/systemctl", "daemon-reload"]
    cdi_dirs = ["/usr/bin/install", "-d", "-m", "0755", "/run/cdi", "/etc/cdi"]
    containerd = ["/usr/bin/systemctl", "try-restart", "containerd.service"]
    docker_reload = [
        "/usr/bin/sh",
        "-c",
        'for d in /run/user/*; do [ -S "$d/systemd/private" ] || continue; u="${d#/run/user/}"; [ "$u" = 0 ] && continue; /usr/bin/systemctl --user --machine="${u}@.host" try-restart bluefin-docker.service || true; done',
    ]
    units = ["/usr/bin/systemctl", "start", "--no-block", "nvidia-cdi-refresh.path", "nvidia-cdi-refresh.service"]
    assert start == [install, refresh, reload, cdi_dirs, containerd, docker_reload, units], (
        "copy, merge, reload, create CDI dirs, restart an already-running "
        "containerd and rootless bluefin-docker so they re-read their configs "
        "and /run/cdi, then start the sysext's units by name: the merge comes "
        "after PID 1 built the boot transaction"
    )
    exec_lines = unit.values("Service", "ExecStart")
    assert [line for line in exec_lines if "try-restart containerd.service" in line][0].startswith("-"), (
        "containerd.service ships in the kubeadm sysext only; a node without it "
        "must not fail activation"
    )
    docker_exec = [line for line in exec_lines if "bluefin-docker.service" in line][0]
    assert docker_exec.startswith("-"), (
        "rootless docker user managers are optional; a node without them must "
        "not fail activation"
    )
    assert "%" not in docker_exec, (
        "avoid unescaped '%' in ExecStart= so systemd never interprets a specifier"
    )

    assert "multi-user.target" not in [w for argv in start for w in argv], (
        "re-requesting multi-user.target pulls this unit and "
        "bluefin-sysext-activate.service back in, and the two loop until start "
        "limits fail units"
    )
    assert not [w for argv in start for w in argv if "systemd-sysupdate" in w]
    assert unit.words("Install", "WantedBy") == ["multi-user.target"]


def test_docker_reload_restarts_only_active_user_managers(tmp_path: Path) -> None:
    unit = SystemdFile(ACTIVATE)
    [argv] = [cmd for cmd in unit.commands() if any("bluefin-docker.service" in arg for arg in cmd)]
    assert argv[:2] == ["/usr/bin/sh", "-c"]

    run_user = tmp_path / "run" / "user"
    root_sock_dir = run_user / "0" / "systemd"
    root_sock_dir.mkdir(parents=True)
    root_sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock_dir = run_user / "1000" / "systemd"
    sock_dir.mkdir(parents=True)
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        root_sock.bind(str(root_sock_dir / "private"))
        sock.bind(str(sock_dir / "private"))
        non_sock_dir = run_user / "1001" / "systemd"
        non_sock_dir.mkdir(parents=True)
        (non_sock_dir / "private").write_text("not a socket", encoding="utf-8")

        log = tmp_path / "systemctl.log"
        fake_systemctl = tmp_path / "systemctl"
        fake_systemctl.write_text(f'#!/bin/sh\necho "$*" >> "{log}"\n', encoding="utf-8")
        fake_systemctl.chmod(0o755)

        script = argv[2].replace("/run/user", str(run_user)).replace("/usr/bin/systemctl", str(fake_systemctl))
        result = subprocess.run(["/usr/bin/sh", "-c", script], check=False)
        assert result.returncode == 0
        assert log.read_text(encoding="utf-8").splitlines() == [
            "--user --machine=1000@.host try-restart bluefin-docker.service"
        ]
    finally:
        sock.close()
        root_sock.close()
