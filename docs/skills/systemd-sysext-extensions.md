---
name: systemd-sysext-extensions
description: BuildStream and runtime contracts for systemd-sysext and systemd-confext extensions, including kernel-module loading via bluefin-sysext-modules.
metadata:
  type: reference
  status: stable
  last_updated: "2026-12-27"
  context7-sources:
    - /systemd/systemd
---
# Sysext Packaging and Internals

Operator documentation (complete 19-sysext matrix, `updatectl` workflow, and troubleshooting) lives in [`docs/sysexts/index.md`](../sysexts/index.md). This skill covers element packaging and invariants.

## When to Use

- Adding or modifying a `systemd-sysext` element under `elements/oci/` or `elements/runtimes/`.
- Debugging `bluefin-sysext-modules`, `bluefin-sysext-fetch.service`, or `bluefin-sysext-activate.service`.

## Shipped Extensions (19)

On `x86_64`, Bluefin Server ships 19 extensions (17 image-locked, 2 independent). On `aarch64`, it ships 17 (`amd-gpu` and `intel-gpu` are `x86_64`-only):

- **Image-locked (17)** (`ID=bluefin-server`, `VERSION_ID=<image-version>`, `extension-release.<name>_<ver>`):
  `zfs`, `drbd`, `kubeadm`, `homelab`, `argo-workflows`, `mcp`, `kubestellar`, `nvidia-open-595`, `nvidia-open-620`, `amd-gpu`, `intel-gpu`, `firmware-server-nic`, `podman`, `docker`, `nspawn-org`, `tailscale`, `netbird`.
- **Independent (2)** (`ID=_any`, unversioned `extension-release.<name>`):
  `k0s`, `nvidia-container-toolkit`.

All 19 pack with `include/sysext.yml` (erofs + zstd) and ship in `oci/bluefin-server-image.bst`. Ten are bundled on the USB installer ESP (`bluefin/extensions/`); `k0s`, `zfs`, `drbd`, `nvidia-open-*`, `amd-gpu`, `intel-gpu`, `firmware-server-nic`, and `nvidia-container-toolkit` are not.

## Delivery and Activation

- **Image-locked**: `/usr/lib/sysupdate.d/<NN>-<name>.transfer` + `<name>.feature` → `/var/lib/extensions/<name>_<ver>.raw`.
- **Independent**: `/usr/lib/sysupdate.<comp>.d/<NN>-<comp>.transfer` → staged outside `/var/lib/extensions/` and copied to `/run/extensions/` on activation.
- **`bluefin-sysext-fetch.service`**: opt-in oneshot (enabled by Homelab and Home Server templates). Once per version (stamped in `/var/lib/bluefin-sysext-fetch/<ver>`), prefers `<ESP>/bluefin/extensions/` (unsigned `SHA256SUMS`), then boot origin (`Verify=yes`), then `systemd-sysupdate update`.
- **`bluefin-sysext-activate.service`**: re-requests `multi-user.target` after merging so enable links inside newly merged extensions activate in the same boot.
- **Podman Quadlet**: `podman-sysext` also ships `podman-user-generator` (wired to `/usr/lib/bluefin/podman/podman`) and opt-in user units (`podman-auto-update.{service,timer}`, `podman-clean-transient.service`, `podman-kube@.service`, `podman-restart.service`, `podman-user-wait-network-online.service`), disabled by default in `80-bluefin-podman.preset`.

## Kernel-module sysexts

- Each kernel-module extension (`zfs`, `drbd`, `nvidia-open-595`, `nvidia-open-620`, `amd-gpu`, `intel-gpu`) ships no `modules.*` index (an index inside an extension would shadow the base image's or another extension's index).
- `/usr/libexec/bluefin-sysext-modules` (symlink to `bluefin-host`) builds a combined index under `/run/bluefin/kmods` and invokes `modprobe`.
- All six elements enforce exactly one kernel version under `/usr/lib/modules` (`tests/unit/test_kmod_sysexts.py`).

## Packaging Constraints

- Never ship `/usr/lib/os-release` inside a sysext.
- Never symlink `/etc/ssh/sshd_config.d/*` directly into an extension path.
- Include new sysexts in `elements/oci/bluefin-server-image.bst`, `elements/oci/bluefin-server-sbom.bst`, `Justfile` `validate`, `docs/sysexts/index.md`, and a subpage under `docs/sysexts/`.

## Cache and Build Footprint

- Reuse FSDK elements already cached in the base/kernel/ZFS closure. Run `just bst show --deps all <element>` before adding a new `build-depends:`; an uncached FSDK leaf (e.g. `components/patch.bst`) can pull in a full `gcc-stage2` bootstrap rebuild.
- Split kernel-module sysexts into compile (`<name>.bst`, no keys, no `image-version`), sign (`<name>-signed.bst`), and pack (`oci/<name>-sysext.bst`) with no runtime `depends:` so key rotations and version bumps never recompile modules and staging transfers only the modules.
- When an in-tree kernel module would shadow an out-of-tree sysext (like `kernel/drivers/block/drbd`), prune it in `include/kernel-sign.yml` (`kernel-modules-stage`) rather than editing `files/kernel-lts/fdsdk-config.sh` (which invalidates `kernel/linux-lts.bst`).

## Verification

- [ ] `pytest tests/unit/test_sysext_export_contract.py tests/unit/test_sysext_pack_contract.py tests/unit/test_sysext_fetch.py tests/unit/test_sysext_modules.py tests/unit/test_kmod_sysexts.py` passes.
- [ ] `pytest tests/unit/test_docs_contracts.py` passes.

## See also

- [`docs/sysexts/index.md`](../sysexts/index.md) — operator guide.
- [k0s-sysext.md](k0s-sysext.md), [kubeadm-sysext.md](kubeadm-sysext.md), [nvidia-sysext.md](nvidia-sysext.md), [homelab-profile.md](homelab-profile.md).
