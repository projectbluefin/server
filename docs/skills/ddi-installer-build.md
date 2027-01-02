---
name: ddi-installer-build
description: Local BuildStream build, export, check-image, reproducibility, and QEMU dogfood workflow for Bluefin Server.
metadata:
  type: how-to
  status: stable
  last_updated: "2026-12-27"
---
# Local Build and Dogfood Workflow

All `just` targets run BuildStream inside the FSDK `bst2` container via `podman`. BuildStream is not installed directly on the host.

## Core Commands

```sh
just gen-dev-keys             # throwaway SB + image signing keys in files/boot-keys/
just validate                 # version checks + resolve element graphs
just lint-python              # ruff check + mypy
just test-unit                # pytest -n auto --cov + bats tests/unit
just set-version V            # set image-version in include/image.yml (<=17 chars)
just build-image              # build oci/bluefin-server-image.bst
just export-image [OUT]       # export full release set (default dist/diskless/)
just check-image [DIR] [BASE] # verify libs, unit/udev binaries, and optional diff
just publish-oci REF [DIR]    # push dist/diskless/ via scripts/publish-release.sh
```

Sysext targets: `build-sysext`/`export-sysext` (k0s), `build-zfs-sysext`/`export-zfs-sysext`, `build-drbd-sysext`/`export-drbd-sysext`, `build-homelab-sysext`/`export-homelab-sysext`, `build-nvidia-sysext`/`export-nvidia-sysext`, `build-nvidia-container-toolkit-sysext`/`export-nvidia-container-toolkit-sysext`, `build-tailscale-sysext`/`export-tailscale-sysext`, `build-netbird-sysext`/`export-netbird-sysext`.

Template target: `just homelab-templates [CHECK=1]` compiles `files/homelab/templates/*.bu` to `.ign` via pinned Butane.

## Exported Artifacts (`dist/diskless/`)

`just export-image` writes the full `oci/bluefin-server-image.bst` output:
- OS DDI, usr/usr-verity raw images, 5 signed UKIs (LTS `disk`, `netboot`, `installer`, plus mainline `disk` and `netboot`), netboot ESP, offline USB installer.
- All 17 image-locked sysexts on x86_64 (`zfs`, `drbd`, `kubeadm`, `homelab`, `argo-workflows`, `mcp`, `kubestellar`, `nvidia-open-620`, `nvidia-open-595`, `amd-gpu`, `intel-gpu`, `firmware-server-nic`, `podman`, `docker`, `nspawn-org`, `tailscale`, `netbird`) and 2 independent sysexts (`k0s`, `nvidia-container-toolkit`).
- Homelab and Home Server templates (`.bu` / `.ign`), `efi-keys/`, SPDX 2.3 SBOM, `SHA256SUMS`, `SHA256SUMS.gpg`.

## `bluefin-host` Go Binary

`/usr/libexec/bluefin-host` (`files/homelab/cluster/cmd/bluefin-host/main.go`) consolidates the private runtime helpers installed as `/usr/libexec/bluefin-*` symlinks. Nothing is installed in `/usr/bin`. Test Go changes with `gofmt -l`, `go vet`, and `go test -race` inside `files/homelab/cluster/`.

## QEMU Dogfood Harness

```sh
just dogfood                              # interactive Secure Boot diskless boot
just dogfood-check                        # headless diskless boot probe
just dogfood-install [NEXT] [BROKEN]      # diskless -> install -> A/B update -> rollback
just dogfood-installer [NEXT]             # offline USB installer E2E
just dogfood-nvidia [FLAVOUR]             # merge NVIDIA sysext (no GPU)
just dogfood-hardware [--with-nvidia]     # merge amd-gpu, intel-gpu, firmware-server-nic, drbd (no GPU)
just dogfood-kubeadm                      # single-node kubeadm control plane
just dogfood-homelab-cluster              # two-node mDNS join + wrong passphrase
just dogfood-homelab-templates            # diskless homelab templates
just dogfood-homelab-installer            # offline Homelab USB installer + cluster
just dogfood-mdns                         # two diskless nodes resolving .local
```

Key environment variables:
- `DOGFOOD_BOOT=http` — UEFI HTTP boot (verifies `StubDeviceURL` and `bluefin-node.ign`).
- `DOGFOOD_KERNEL=lts|mainline` — selects LTS or mainline netboot UKI for `DOGFOOD_BOOT=http`.
- `DOGFOOD_TAMPER=raw|sums` — negative signature checks.
- `DOGFOOD_FIRMWARE=foreign-keys` — verifies foreign Secure Boot DB refusal.
- `DOGFOOD_SYSEXT=zfs|nvidia|zfs,nvidia` — selects sysexts tracked across A/B updates.
- `DOGFOOD_BROKEN=slot|unit` — tests missing-slot or failing-unit (`bluefin-boot-deadline`) rollback.
- `DOGFOOD_TARGET=prior-install|foreign-gpt|ext4|xfs` — non-empty target disk tests.
- `DOGFOOD_CONSOLE_NOISE=1` / `DOGFOOD_CONSOLE_FAILURE=kernel|declined|unanswered|cancelled|no-disk|too-small|home-server-cancelled` — console prompt noise, pre-write failure, "no" or Enter alone at the summary, "q" at the disk question, no disk but the stick, an 8G target that sysinstall must refuse & a wrong answer, then "q" at the first Home Server question (with `DOGFOOD_PROFILE=home-server`).
- `DOGFOOD_CONSOLE_DISKS=1`: console install onto the only disk, picked with Enter alone.
- `DOGFOOD_INSTALL=diskless-console` — interactive tty1 diskless install; with `DOGFOOD_CONSOLE_FAILURE=declined`, "no" at the summary must leave both disks blank.
- `DOGFOOD_PROFILE=home-server` — USB installer Home Server profile check.
- `DOGFOOD_RETRY_OK=<ERE>` — `--check` ignores matching `[FAILED]` console lines for a retrying unit (`Restart=on-failure`); the probe's own `failed=0` must still hold.

A `--check` boot that prints `BLUEFIN: BOOT FAILED` twice has rebooted into the same failure and stops early instead of waiting out `DOGFOOD_TIMEOUT`.

Installer screendumps capture the boot menu (`<boot>.boot-menu-{stopped,held,selected}.png`) and each interactive prompt (`<boot>.screen-<step>.png`: `home-server-options` for Home Server, `disk-question`, `install-summary`, `install-done`, `root-password`, `login-prompt`, `first-login`, `diskless-install`, `diskless-summary`). A missing screendump fails the run.

## Reproducible Builds

- `SOURCE_DATE_EPOCH` is BuildStream's fixed sandbox default (`1321009871`).
- `SYSTEMD_REPART_MKFS_OPTIONS_VFAT=--invariant` fixes ESP timestamps and volume IDs.
- `.github/workflows/reproducibility.yml` rebuilds project elements weekly without remote caches and diffs every output except `*.gpg`.

## Release Automation

`main` publishes `dist/diskless/` as a `testing` pre-release (`:testing`) via `scripts/publish-release.sh`. `promote-stable.yml` promotes to `stable` / `:latest` on Tuesdays. For signing keys and `check-image.py`, see [secure-boot-keys.md](secure-boot-keys.md) and [ci-tooling.md](ci-tooling.md).

## Verification

- [ ] `just validate` passes.
- [ ] `just check-image dist/diskless` passes on a fresh export.
- [ ] `just dogfood-check` passes with zero failed units.
- [ ] Build times match expectations in [ci-tooling.md](ci-tooling.md#build-time-and-caches).
