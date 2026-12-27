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
- Image-locked sysexts (`zfs`, `kubeadm`, `homelab`, `argo-workflows`, `mcp`, `kubestellar`, `nvidia-open-620`, `nvidia-open-595`, `podman`, `docker`, `nspawn-org`, `tailscale`, `netbird`) and independent sysexts (`k0s`, `nvidia-container-toolkit`).

## Signed `bluefin-node.ign` Verification

- **Legacy BIOS**: BIOS iPXE boots the UKI's kernel and initrd sections directly. Diskless only: no install, no sysupdate, no boot counting (those need UEFI).
- A node with no `ignition.config` / `ignition.config.url` credential fetches `bluefin-node.ign` next to its boot origin (with the `bluefin.ignition.platform=linode` opt-in, Akamai/Linode Metadata user data is checked first; see [akamai.md](akamai.md)).
- `bluefin-ignition-credentials.service` verifies `bluefin-node.ign` against its detached signature (`bluefin-node.ign.gpg`) and `ignition-pubring.pgp`. Only HTTP 404 means no config; other errors fail the boot.
- Enforce strict signature verification with `BST_FLAGS="-o ignition_allow_unsigned False"`.
- Audit key state with `scripts/check-ignition-keys.sh` and sign node configs with `scripts/sign-node-config.sh`.

### The Ignition config key

| Build | `ignition-pubring.pgp` in the initrd | Secret key |
|---|---|---|
| Release | `files/release-keys/ignition-pubring.pgp` (committed; CI copies it in) | held off CI |
| Pull request, nightly, local | dev key from `just gen-dev-keys` | `files/boot-keys/ignition-signing.asc` (gitignored) |

`scripts/check-ignition-keys.sh` runs on every CI key set to confirm the keyring is present and shares no key with `import-pubring.pgp`; release builds fail if `files/release-keys/ignition-pubring.pgp` is missing or a secret key is present. Sign the exact bytes served as `bluefin-node.ign` with `scripts/sign-node-config.sh ignition-signing.asc bluefin-node.ign`, which writes `bluefin-node.ign.gpg` next to it.

## Transitional: unsigned configs on netboot

`ignition_allow_unsigned` (`project.conf`, default `True`) lets a netboot node apply a config whose `.gpg` returns 404. An on-path attacker can force this. Set the default to `False` ([#327](https://github.com/projectbluefin/server/issues/327)) once:

1. Booty signs every `bluefin-node.ign` it serves with a key in `ignition-pubring.pgp`, and serves the `.gpg` next to it.
2. A Booty release that does so is out and deployed.
3. The `full-build` boot test passes its signed-config steps, and the plain HTTP boot step serves a signed config.

## Verification

- [ ] `pytest tests/unit/test_ignition_keys.py tests/unit/test_check_ignition_keys.py tests/unit/test_sign_node_config.py` passes.
- [ ] `DOGFOOD_BOOT=http scripts/dogfood-diskless.sh dist/diskless` passes.

## See also

- [`docs/network-boot.md`](../network-boot.md) — operator guide.
- [akamai.md](akamai.md) — Akamai/Linode Metadata Ignition opt-in.
- [ddi-installer.md](ddi-installer.md) — initrd boot chain.
