---
name: tpm2-credential-sealing
description: Implementation reference for Bluefin Server first-boot credential provisioning, root/SSH access defaults, hostname/mDNS helpers, and TPM2 sealing.
metadata:
  type: reference
  status: stable
  last_updated: "2026-12-24"
  context7-sources:
    - /systemd/systemd
---
# Credential Provisioning & TPM2 Internals

Operator instructions (node access, SSH, hostname/mDNS, `systemd-creds encrypt`) live in [`docs/provisioning.md`](../provisioning.md).

## When to Use

- Editing `elements/bluefin-server/os-creds-prov.bst`, `os-sshd-{config,preset}.bst`, or `bluefin-firstboot-credentials`.
- Debugging locked-root PAM login, `tty1` password prompting, or `ssh-host-keygen.service`.

## Node access

- `elements/bluefin-server/os-creds-prov.bst`: credential wiring for `ssh.authorized_keys.*`, `ssh.listen`, `passwd.hashed-password.*` (including `passwd.hashed-password.root`), `sysusers.extra`, `tmpfiles.extra`, `firstboot.hostname`, and `systemd-network-generator` drop-ins (`network.conf.*`, `network.link.*`, `network.netdev.*`, `network.network.*`, e.g. `network.network.10-static` → `/run/systemd/network/10-static.network`).
- `elements/bluefin-server/os-sshd-config.bst` / `os-sshd-preset.bst`: installs OpenSSH disabled by default with `UsePAM yes` (required so locked accounts accept key-based SSH).
- `/usr/libexec/bluefin-firstboot-credentials` and `/usr/libexec/bluefin-hostname`: private Go helpers in `files/homelab/cluster/internal/host/`.
- `bluefin-root-password-prompt`: prompts on `tty1` when root is locked and no credential/Ignition override is supplied.
- Default hostname derivation: `bluefin-<machine-id>` announced over mDNS via `systemd-resolved`.

## TPM2 and Null-Key Constraints

- Check availability with `systemd-analyze has-tpm2` (preferred over deprecated `systemd-creds has-tpm2`).
- PCR-locked credentials (e.g. `--tpm2-pcrs=7+11`) break across UKI updates unless policy updates track new measurements; prefer standard TPM2 sealing (`--with-key=tpm2`) into `/loader/credentials/` for static node secrets.
- Never commit or ship `--with-key=null` credentials in releases; null-key creds are plaintext-equivalent and suitable only for throwaway lab sticks.

### Stable SSH host keys on a diskless node

Diskless nodes generate fresh host keys in tmpfs on every boot unless supplied via Ignition or encrypted `tmpfiles.extra` credentials (e.g. `f~ /etc/ssh/ssh_host_ed25519_key 0600 root root -` alongside `15-wired-diskless.network`).

## Verification

- [ ] `pytest tests/unit/test_credentials_provisioning.py tests/unit/test_firstboot_credentials_behavior.py tests/unit/test_root_credential_contract.py tests/unit/test_hostname_helper.py` passes.
- [ ] `bats tests/unit/bluefin-root-password-prompt_test.bats` passes.

## See also

- [`docs/provisioning.md`](../provisioning.md) — operator guide.
- [usb-installer.md](usb-installer.md) — ESP credential forwarding.
