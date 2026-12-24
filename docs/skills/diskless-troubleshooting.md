---
name: diskless-troubleshooting
description: Initrd failure-handling internals and Ignition constraints for Bluefin Server diskless boots.
metadata:
  type: reference
  status: stable
  last_updated: "2026-12-24"
---
# Diskless Troubleshooting Internals

Operator troubleshooting (minimum RAM, symptom table, journal capture, recovery) lives in [`docs/troubleshooting.md`](../troubleshooting.md).

## When to Use

- Editing initrd failure/reboot units under `files/initrd/`.
- Updating `bluefin-ignition-credentials` or Ignition stage handling.

## Initrd Failure Behavior

- `files/initrd/usr/lib/systemd/system/emergency.service.d/10-reboot.conf` prints a failure summary to every console and reboots instead of dropping to an emergency shell.

## Minimum RAM

- Before `rd.systemd.pull`, a RAM headroom check refuses images that cannot fit in tmpfs. Plan ≥ 4 GiB RAM for minimal diskless nodes (8 GiB+ with Kubernetes/Homelab).

## Ignition

- Ignition runs in the initrd on every diskless boot (no first-boot marker on tmpfs root); configs must be idempotent.
- Because the signed UKI locks the kernel command line, `ignition.*` kargs are ignored with a console warning. Supply `ignition.config`, `ignition.config.url`, Linode Metadata with `bluefin.ignition.platform=linode` ([akamai.md](akamai.md)), or `bluefin-node.ign` beside the UKI.
- Example persistent `/var` fixture: `tests/fixtures/ignition/var-on-disk.ign`.

## Verification

- [ ] `pytest tests/unit/test_initrd_diagnostics.py tests/unit/test_ignition_credentials.py` passes.
- [ ] `just dogfood-check` passes.

## See also

- [`docs/troubleshooting.md`](../troubleshooting.md) — operator guide.
- [akamai.md](akamai.md) — Akamai/Linode Metadata Ignition opt-in.
- [ddi-installer.md](ddi-installer.md) — diskless boot chain.
