---
name: kubeadm-sysext
description: BuildStream packaging, version policy, containerd migration helper, and Kubernetes kernel options for the kubeadm sysext.
metadata:
  type: reference
  status: stable
  last_updated: "2026-12-24"
  context7-sources:
    - /kubernetes/kubernetes
---
# kubeadm Sysext Packaging

Operator usage lives in [`docs/sysexts/kubeadm.md`](../sysexts/kubeadm.md). Base-OS NFS and iSCSI client docs live in [`docs/boot-and-install.md`](../boot-and-install.md#base-os-storage-clients).

## When to Use

- Bumping Kubernetes, `containerd`, `runc`, `cri-tools`, or CNI plugin versions in `include/kubeadm.yml`.
- Editing `elements/oci/kubeadm-sysext.bst`, `kubeadm-init.service`, or containerd `imports` migration logic.
- Auditing kernel config patch `0006-linux-kubernetes-cilium-networking.patch`.

## Contents & Runtime Contract

- `elements/oci/kubeadm-sysext.bst` packs `kubelet`, `kubeadm`, `kubectl`, `containerd`, `runc`, `crictl`, and CNI plugins (`%{systemd-arch}`).
- Units: `containerd.service`, `kubelet.service` (+ `10-kubeadm.conf`), `kubeadm-init.service`, `kubeadm-init-config.service`.
- Preset `80-kubeadm.preset` disables `containerd`, `kubelet`, and `kubeadm-init` by default.
- Image-locked (`32-kubeadm.transfer` / `kubeadm.feature`) and bundled on the USB installer ESP.
- Base-OS `open-iscsi`: `iscsid.socket` is enabled (`80-bluefin-iscsi.preset`), `iscsi.service` auto-login and `isnsd` (open-isns iSNS server, TCP 3205) are disabled (`80-bluefin-unused.preset`, alongside `systemd-homed`).

## Version Policy

- Pinned in `include/kubeadm.yml`.
- Self-hosted Renovate batches Tuesday post-release patch bumps into `upstream-binaries` (with `cri-tools`, `containerd`, `runc`, CNI plugins, `k0s`, `tailscale`, `netbird`, and `nvidia-container-toolkit`) and runs `.github/scripts/sync-pins.py --changed`.
- Minor Kubernetes bumps are manual: update `include/kubeadm.yml` versions and SHA-256 sums for both `x86_64` and `aarch64`, update `test_kubeadm_sysext.py` if needed, and verify with `just dogfood-kubeadm`.

## Containerd Drop-In Migration

A helper migrates legacy `/etc/containerd/config.toml` configs to include the drop-in `imports` directive so extensions like `nvidia-container-toolkit` register their runtime handler cleanly. Covered by `tests/unit/test_kubeadm_containerd_migrate_behavior.py`.

## Kernel Options

`patches/freedesktop-sdk/0006-linux-kubernetes-cilium-networking.patch` enables VXLAN, GENEVE, BPF classifiers/actions, INET diagnostics, and NOTRACK. Asserted by `tests/unit/test_kubeadm_sysext.py`.

## Verification

- [ ] `pytest tests/unit/test_kubeadm_sysext.py tests/unit/test_kubeadm_init.py tests/unit/test_kubeadm_containerd_migrate_behavior.py` passes.
- [ ] `just dogfood-kubeadm` passes (single-node control plane + Cilium).

## See also

- [`docs/sysexts/kubeadm.md`](../sysexts/kubeadm.md) — operator guide.
- [homelab-profile.md](homelab-profile.md) — multi-node homelab templates.
- [bump-fsdk-version.md](bump-fsdk-version.md) — FSDK kernel patches.
