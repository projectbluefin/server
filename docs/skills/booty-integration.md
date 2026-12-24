---
name: booty-integration
description: Build and security integration reference for Booty network boot, signed bluefin-node.ign verification, and ignition_allow_unsigned cut-over.
metadata:
  type: reference
  status: stable
  last_updated: "2026-12-24"
---
# Booty Integration Internals

Operator network boot instructions live in [`docs/network-boot.md`](../network-boot.md).

## When to Use

- Changing `ignition_allow_unsigned` or `ignition-pubring.pgp` handling.
- Updating which release artifacts Booty mirrors (`:stable` / `:testing` / `:<ver>`).

## Artifacts Synced by Booty

Booty mirrors release sets from GitHub Releases or OCI (`ghcr.io/<owner>/bluefin-server:<ver>`, `:stable`, or `:testing`):
- Netboot UKI, OS DDI, `SHA256SUMS`, `SHA256SUMS.gpg`.
- Image-locked sysexts (`zfs`, `kubeadm`, `homelab`, `argo-workflows`, `mcp`, `kubestellar`, `nvidia-open-595`, `podman`, `docker`, `nspawn-org`, `tailscale`, `netbird`) and independent sysexts (`k0s`, `nvidia-container-toolkit`).

## Signed `bluefin-node.ign` Verification

- A node with no `ignition.config` / `ignition.config.url` credential fetches `bluefin-node.ign` next to its boot origin (with the `bluefin.ignition.platform=linode` opt-in, Akamai/Linode Metadata user data is checked first; see [akamai.md](akamai.md)).
- `bluefin-ignition-credentials.service` verifies `bluefin-node.ign` against its detached signature and `ignition-pubring.pgp`. Only HTTP 404 means no config; other errors fail the boot.
- Enforce strict signature verification with `BST_FLAGS="-o ignition_allow_unsigned False"`.
- Audit key state with `scripts/check-ignition-keys.sh` and sign node configs with `scripts/sign-node-config.sh`.

## Verification

- [ ] `pytest tests/unit/test_ignition_keys.py tests/unit/test_check_ignition_keys.py tests/unit/test_sign_node_config.py` passes.
- [ ] `DOGFOOD_BOOT=http scripts/dogfood-diskless.sh dist/diskless` passes.

## See also

- [`docs/network-boot.md`](../network-boot.md) — operator guide.
- [akamai.md](akamai.md) — Akamai/Linode Metadata Ignition opt-in.
- [ddi-installer.md](ddi-installer.md) — initrd boot chain.
