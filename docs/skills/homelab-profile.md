---
name: homelab-profile
description: Maintainer reference for Homelab Ignition templates, add-on sysexts (argo-workflows, mcp, kubestellar), manifest rendering, and QEMU checks.
metadata:
  type: reference
  status: stable
  last_updated: "2026-12-26"
---
# Homelab Profile Internals

Operator usage (templates, mDNS join, add-on UIs, CA trust) lives in [`docs/sysexts/homelab.md`](../sysexts/homelab.md).

## When to Use

- Editing `files/homelab/templates/*.bu`, `scripts/render-homelab-manifests.py`, or `elements/oci/{homelab,argo-workflows,mcp,kubestellar}-sysext.bst`.
- Changing `bluefin-homelab-apply.service` or `bluefin-cluster` Go services.

## Elements and Templates

- Templates (`homelab/homelab-templates.bst`): `homelab-{,k0s-}{control-plane,node}.{bu,ign}`. Recompile with `just homelab-templates` and check with `just homelab-templates CHECK=1`. Note: `homelab-k0s-{control-plane,node}` templates are **experimental** (no multi-node k0s E2E in CI yet; `dogfood-k0s.sh` tests `--single` only).
- Sysexts: `homelab-sysext.bst` (`bluefin-cluster` Go binary + base manifests), `argo-workflows-sysext.bst`, `mcp-sysext.bst`, `kubestellar-sysext.bst`.
- Manifest rendering: `scripts/render-homelab-manifests.py` renders `files/homelab/manifests/` and `files/homelab/addons/` (`just render-homelab-manifests`).
- Chart and manifest updates: Renovate only lists newer `Chart(...)` / `Manifest(...)` versions on the Dependency Dashboard. To take one, change the version and SHA-256 and re-render in the same PR; a ticked Renovate PR changes the version alone and cannot merge as is.

## Runtime Architecture

- `bluefin-homelab-apply.service` runs only when `/etc/bluefin/homelab.conf` exists and `HOMELAB_ROLE` is not `node`. It applies base manifests and enabled add-ons in order, skips unset inputs, retries failures, and never deletes resources. `HOMELAB_GATEWAY_ISSUER` (default `homelab-ca`) selects the `ClusterIssuer` for Gateway TLS (`45-cert-manager/23-gateway-cert.yaml`). `HOMELAB_ENVOY_PATCH_POLICY=yes` (default off) enables `extensionApis.enableEnvoyPatchPolicy` in `envoy-gateway-config` (`40-envoy-gateway/10-envoy-gateway.yaml`) and rolls `deployment/envoy-gateway` via its pod-template annotation so `EnvoyPatchPolicy` (needed for HTTP/3 `prefer_gro`) survives reboots.
- `bluefin-cluster-prepare.service` / `bluefin-cluster-serve.service` run on control planes; `bluefin-cluster-join.service` and `bluefin-cluster-hosts.timer` run on nodes.
- All 4 sysexts are image-locked and bundled on the USB installer ESP (`bluefin/extensions/`).

## Verification

- [ ] `just homelab-templates CHECK=1` passes.
- [ ] `pytest tests/unit/test_homelab_{addons,cluster,installer,sysext,templates}.py tests/unit/test_render_homelab_manifests.py` passes.
- [ ] `bats tests/unit/bluefin-homelab-apply_test.bats tests/unit/bluefin-kubestellar_test.bats` passes.
- [ ] Opt-in E2E: `just dogfood-homelab-cluster`, `just dogfood-homelab-templates`, `just dogfood-homelab-installer`.

## See also

- [`docs/sysexts/homelab.md`](../sysexts/homelab.md) — operator guide.
- [kubeadm-sysext.md](kubeadm-sysext.md), [k0s-sysext.md](k0s-sysext.md), [usb-installer.md](usb-installer.md).
