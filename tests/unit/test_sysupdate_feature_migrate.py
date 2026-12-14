"""Contracts for the systemd-sysupdate deprecated-feature migration.

Release transitions such as Homebrew becoming a first-boot seed drop a feature's
transfer definitions from the release manifest, but leave the operator's
``/etc/sysupdate.d/<feature>.feature.d/`` drop-in behind. Because
systemd-sysupdate requires every enabled feature to be provided by a remote
transfer set, that stale drop-in makes it report "No update needed" and the
node silently stops updating (issue #688).

These tests pin the shipped fix's packaging and wiring:

* the helper is the ``sysupdate-migrate`` command of the shared
  ``bluefin-host`` Go binary (``internal/host/sysupdatemigrate``), linked as
  ``/usr/libexec/bluefin-sysupdate-migrate`` -- not a standalone script
* the one-shot unit runs ahead of the update path (before the timer and the
  update unit itself) and is enabled by a /usr wants symlink
* the ``systemd-sysupdate.service`` drop-in runs the helper as
  ``ExecStartPre`` so timer-triggered updates (and ``systemctl start
  systemd-sysupdate.service``) are covered; a direct
  ``systemd-sysupdate update`` or ``updatectl update`` bypasses it

The helper's behaviour (archiving, restoring, idempotence, offline and
unverified-manifest handling) is covered by the Go tests in
``internal/host/sysupdatemigrate/sysupdatemigrate_test.go``.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GO_PACKAGE = (
    ROOT
    / "files"
    / "homelab"
    / "cluster"
    / "internal"
    / "host"
    / "sysupdatemigrate"
    / "sysupdatemigrate.go"
)
HOST_MAIN = (
    ROOT / "files" / "homelab" / "cluster" / "cmd" / "bluefin-host" / "main.go"
)
OS_HOST = ROOT / "elements" / "bluefin-server" / "os-host.bst"
SERVICE = (
    ROOT / "files" / "os" / "systemd" / "system" / "bluefin-sysupdate-migrate.service"
)
DROPIN = (
    ROOT
    / "files"
    / "os"
    / "systemd"
    / "system"
    / "systemd-sysupdate.service.d"
    / "05-bluefin-prune-deprecated-features.conf"
)
USR = ROOT / "elements" / "oci" / "bluefin-server-usr.bst"
STACK = ROOT / "elements" / "bluefin-server" / "os-stack.bst"


# ── Packaging contracts -----------------------------------------------------


def test_helper_is_bluefin_host_subcommand() -> None:
    assert GO_PACKAGE.is_file(), "the Go sysupdatemigrate package is missing"
    # Registered as a bluefin-host helper, like diskless-update-check.
    assert '"sysupdate-migrate":' in HOST_MAIN.read_text(encoding="utf-8")
    # os-host.bst links /usr/libexec/bluefin-sysupdate-migrate to the binary.
    os_host = OS_HOST.read_text(encoding="utf-8")
    assert "sysupdate-migrate" in os_host, (
        "os-host.bst must link bluefin-sysupdate-migrate into /usr/libexec"
    )


def test_no_standalone_bash_helper_or_element() -> None:
    # The base OS's runtime helpers are one static Go binary; the earlier
    # standalone bash script and its import element must not come back.
    assert not (ROOT / "files" / "os" / "sysupdate-migrate").exists()
    assert not (
        ROOT / "elements" / "bluefin-server" / "os-sysupdate-feature-migrate.bst"
    ).exists(), "the bash helper's element must stay dropped"
    assert "os-sysupdate-feature-migrate.bst" not in STACK.read_text("utf-8")


def test_migration_unit_runs_before_the_update_path() -> None:
    service = SERVICE.read_text(encoding="utf-8")
    assert "[Unit]" in service and "[Service]" in service and "[Install]" in service
    assert "Description=Bluefin: prune deprecated systemd-sysupdate features" in service
    assert "Type=oneshot" in service, "the migration is a one-shot helper"
    assert "ExecStart=/usr/libexec/bluefin-sysupdate-migrate" in service
    assert "Before=systemd-sysupdate.timer" in service, (
        "the migration must run ahead of the update timer"
    )
    assert "Before=systemd-sysupdate.service" in service
    assert "Wants=network-online.target" in service and "After=network-online.target" in service, (
        "the helper fetches the remote SHA256SUMS, so it needs the network up"
    )
    assert "ConditionPathExists=!/run/machines/rootdisk.raw" in service and (
        "ConditionKernelCommandLine=!root=tmpfs" in service
    ), "installed nodes only, like systemd-sysupdate.service.d/10-diskless.conf"
    assert "WantedBy=multi-user.target" in service, (
        "the unit must be enabled so it runs at boot"
    )


def test_update_unit_prunes_features_before_every_service_run() -> None:
    dropin = DROPIN.read_text(encoding="utf-8")
    assert "[Service]" in dropin
    assert "ExecStartPre=-/usr/libexec/bluefin-sysupdate-migrate" in dropin, (
        "the prune must run before systemd-sysupdate itself, so timer-triggered "
        "updates are covered"
    )
    # The bound is documented where operators will read it: a direct
    # `systemd-sysupdate update` / `updatectl update` bypasses the drop-in.
    assert "updatectl" in DROPIN.read_text(encoding="utf-8")


def test_migration_unit_is_enabled_in_usr() -> None:
    # Presets only apply on first boot; updated nodes need the /usr link.
    usr = USR.read_text(encoding="utf-8")
    assert "multi-user.target.wants/bluefin-sysupdate-migrate.service" in usr


def test_default_search_path_covers_all_sysupdate_dirs() -> None:
    text = GO_PACKAGE.read_text(encoding="utf-8")
    for d in ("/etc/", "/run/", "/usr/local/lib/", "/usr/lib/"):
        assert f"{d}sysupdate.d" in text


def test_helper_verifies_manifest_signature() -> None:
    # The manifest is trusted only after gpgv verifies SHA256SUMS.gpg
    # against the import keyring, like diskless.Check and
    # systemd-sysupdate (Verify=yes) itself.
    text = GO_PACKAGE.read_text(encoding="utf-8")
    assert "SHA256SUMS.gpg" in text
    assert "gpgv" in text
