---
name: usb-installer
description: BuildStream and systemd-sysinstall internals for the offline USB installer bluefin-server-installer_<ver>.raw, its UKI profiles, udev rules, and ESP credential forwarding.
metadata:
  type: reference
  status: stable
  last_updated: "2026-12-24"
  context7-sources:
    - /systemd/systemd
    - /openssh/openssh-portable
---
# Offline USB Installer Internals

Operator instructions (writing the stick, profiles, interactive install, developer-mode stick) live in [`docs/usb-installer.md`](../usb-installer.md). This skill covers installer internals and build contracts.

## When to Use

- Changing `systemd-sysinstall` drop-ins, UKI profiles, or `bluefin-installer-*` helpers.
- Editing the installer ESP layout in `elements/oci/bluefin-server-image.bst`.
- Debugging non-empty disk erasure or console prompt ordering in QEMU.

## Layout and Boot Flow

`bluefin-server-installer_<ver>.raw` contains:
- `usr` (`bluefin-installer-usr`) and `usr-verity` (`bluefin-installer-usr-verity`). The installer UKI selects `/usr` by **label** (not verity-derived UUID) so an existing install on disk is never opened as the installer's `/usr`.
- ESP (`bluefin-installer`): signed `systemd-boot`, installer UKI (`EFI/Linux/`), Disk UKI outside `EFI/Linux/` (`bluefin/bluefin-server-<ver>.efi`), `bluefin/repart.d/`, `loader/keys/auto/`, `loader/credentials/`, and shared `bluefin/extensions/` (+ unsigned `SHA256SUMS`).

Kernel command line masks `systemd-networkd-wait-online` (`rd.systemd.mask=` and `systemd.mask=`) and sets `systemd.unit=system-install.target` and `firstboot.keymap=us`.

## Non-Empty Disk Erasure (`udev` Workaround)

`90-bluefin-installer-forget-partitions.rules` runs `partx --delete` on non-installer partition devices until `systemd-sysinstall` creates `/run/bluefin-sysinstall/started` (after `udevadm settle`). This works around systemd-repart v261 leaving stale kernel partition devices when erasing occupied disks (`Device or resource busy`). Drop this rule once FSDK's systemd-repart clears them directly.

## `systemd-sysinstall` Drop-In

`run-bluefin-installer.mount` mounts the stick ESP at `/run/bluefin/installer` with `fmask=0133,dmask=0022`.

`systemd-sysinstall.service.d/10-bluefin-installer.conf` configures:
- `--definitions=/run/bluefin/installer/bluefin/repart.d`
- `--kernel=${BLUEFIN_INSTALL_KERNEL}`
- `--erase=yes`, `--reboot=no`, `--mute-console=yes`
- `OnSuccess=bluefin-installer-done.service` (`SuccessAction=reboot`, `FailureAction=reboot`)
- `RemainAfterExit=no` (keeps `OnSuccess=` firing on systemd v262)
- `FailureAction=none` (keeps failure output and RAM journal alive for inspection)

`bluefin-installer-disk.service` queries `io.systemd.Repart.ListCandidateDevices` (`ignoreRoot`) and writes `BLUEFIN_INSTALL_TARGET` into `/run/bluefin-installer-disk/sysinstall.env`.

## Multi-Profile UKI (`elements/oci/bluefin-server-boot.bst`)

All 4 installer menu entries are profiles of one signed UKI:
1. **Bluefin Server** (default minimal): no extra credential.
2. **Bluefin Home Server**: adds `systemd.set_credential=bluefin.install-home-server:1`. `bluefin-home-server-install` prompts only for optional Podman/Docker/cluster toggles (default: Podman on, Docker/cluster off). Homebrew comes from the base-image seed (`/usr/share/homebrew/brew.tar.zst`, [homebrew-seed.md](homebrew-seed.md)), **not** nspawn. First boot prompts on `tty1` for the root password just like minimal and Homelab.
3. **Homelab: Control Plane**: adds `systemd.set_credential=bluefin.install-homelab:control-plane`.
4. **Homelab: Node**: adds `systemd.set_credential=bluefin.install-homelab:node`.

`bluefin-homelab-install.service` (`ConditionCredential=bluefin.install-homelab`) writes `BLUEFIN_INSTALL_ARGS` referencing `/run/bluefin/installer/bluefin/homelab/repart.d` (`50-bluefin-homelab.conf`), copying `bluefin/extensions/` (never `bluefin/homelab/`) onto the installed ESP. Home Server uses `50-home-server.conf` independently via `BLUEFIN_HOME_SERVER_INSTALL_ARGS`.

For interactive Homelab installs (skipped when `systemd.unit-dropin.systemd-sysinstall.service*` is present), `bluefin-homelab-install` also supports pulling a remote `.bu`/`.ign`/`.yaml`/`.yml` file or shallow bare Git repo (`homelab-<role>.{bu,ign}`):
- Starts `systemd-networkd.service`, `systemd-resolved.service` (and `systemd-timesyncd.service` if present) on demand only when a remote URL is chosen; waits up to 30 s for a `routable` link and waits for `systemd-resolved` active (plus `^nameserver ` in `/run/systemd/resolve/resolv.conf` for non-`.local` hostnames).
- Merges optional `<ESP>/bluefin/homelab/ca.crt` (PEM, ≤256 KiB) with the system bundle into `${RUNTIME_DIRECTORY}/ca-bundle.crt`.
- Caps fetched configs at 512 KiB (under systemd's 1 MiB credential limit), validates `.ign` via `jq` and `.bu`/`.yaml`/`.yml` for structure/encoding, rejects Git symlinks (`mode 120000`) via `ls-tree`, and guards against role mismatches.
- Persists successful non-query URLs to `<ESP>/bluefin/homelab/config-urls` (max 10, MRU, no `chmod` on vfat) by temporarily remounting `/run/bluefin/installer` `rw,nosuid,nodev,noexec` and always restoring `ro,nosuid,nodev,noexec` via an `EXIT INT TERM` trap.

`check-image` rejects installer images ≥ 4 GiB. ESP size is computed with 25% slack plus reserve.

## Console Banner (`/usr/lib/issue.d/30-bluefin.issue`)

Uses agetty escapes (`\n`, `\a`, `\4`) to display hostname, IP addresses, mDNS name, SSH guidance, and update health lines.

## Secure Boot

`bluefin-installer-secure-boot.service` runs before `systemd-sysinstall`; if it fails, no disk is touched. In Setup Mode it offers to enroll the stick's keys and restart. Operator steps: [`docs/usb-installer.md`](../usb-installer.md#firmware-requirements).

## ESP Credential Forwarding

Only the installer stick's copy of `10-esp.conf` appends:
`CopyFiles=/run/bluefin/installer/loader/credentials:/loader/credentials`

Use `--with-key=null` only for throwaway lab sticks (e.g., `user=<user>`, paired with `passwd.hashed-password.<user>`). See [`docs/provisioning.md`](../provisioning.md) and [tpm2-credential-sealing.md](tpm2-credential-sealing.md).

## Trust Model for `bluefin/extensions/`

`bluefin/extensions/SHA256SUMS` is **unsigned** (signing it per build would break installer reproducibility). Trust is strictly equivalent to physical custody of the USB stick and installed ESP. `bluefin-sysext-fetch.service` deletes consumed `.raw.zst` files after verification.

## Verification

- [ ] `just dogfood-installer` passes (blank disk, `prior-install`, `foreign-gpt`).
- [ ] `DOGFOOD_CONSOLE_NOISE=1`, `DOGFOOD_CONSOLE_FAILURE=kernel|declined|unanswered|cancelled|no-disk|too-small|home-server-cancelled` and `DOGFOOD_CONSOLE_DISKS=1` pass in CI `installer` bucket.
- [ ] `just dogfood-homelab-installer` passes in opt-in E2E.
- [ ] `scripts/dogfood-homelab-remote.sh <dir>` passes (interactive HTTPS Git + `ca.crt`, ESP `config-urls` persistence, Node `[1]` reuse, offline boot, RO media fallback).
- [ ] No hardcoded personal usernames in examples.

## See also

- [`docs/usb-installer.md`](../usb-installer.md) — operator guide.
- [homebrew-seed.md](homebrew-seed.md) — base-image Homebrew seed.
- [homelab-profile.md](homelab-profile.md) — Homelab templates and add-on sysexts.
- [ddi-installer-build.md](ddi-installer-build.md) — QEMU `DOGFOOD_*` variables.
