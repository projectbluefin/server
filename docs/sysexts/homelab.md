# Homelab Sysexts and Add-ons

The `homelab` sysext automates single- or multi-node Kubernetes clusters using declarative Ignition templates and an ordered manifest applier (`bluefin-homelab-apply.service`).

## Extensions in This Stack

| Extension | Feature | Role |
|---|---|---|
| `homelab` | `homelab` | Base manifests, `bluefin-homelab-apply.service`, and `bluefin-cluster-*` mDNS join services. |
| `argo-workflows` | `argo-workflows` | Argo Workflows add-on (requires `homelab`). |
| `mcp` | `mcp` | Kubernetes MCP server add-on (requires `homelab`). |
| `kubestellar` | `kubestellar` | KubeStellar Console (and opt-in full KubeStellar) add-on (requires `homelab`). |

All four are image-locked and bundled on the [Offline USB Installer](../usb-installer.md).

## Templates

Every release publishes Butane (`.bu`) and compiled Ignition (`.ign`) templates for both `kubeadm` and `k0s`:

- `homelab-control-plane.{bu,ign}`
- `homelab-node.{bu,ign}`
- `homelab-k0s-control-plane.{bu,ign}` (experimental)
- `homelab-k0s-node.{bu,ign}` (experimental)

Edit the `.bu` template before use (cluster settings, hostnames, SSH keys, optional add-ons) and compile with Butane, or select **Homelab: Control Plane** / **Homelab: Node** directly in the USB installer menu.

## Enable Manually

On an installed node, enable `homelab` and any desired add-ons:

```bash
sudo updatectl enable --now homelab argo-workflows mcp kubestellar
sudo systemd-sysext refresh
```

`bluefin-homelab-apply.service` runs only when `/etc/bluefin/homelab.conf` exists and `HOMELAB_ROLE` is not `node`. It waits for Kubernetes (`kubelet` or `k0scontroller`), applies enabled components in order, skips unset inputs, retries failures, and never deletes existing resources.

## Multi-Node Join Over mDNS

1. On the control plane, `bluefin-cluster-prepare.service` and `bluefin-cluster-serve.service` generate and serve a join bundle protected by a join passphrase printed on `tty1`.
2. On each worker (`HOMELAB_ROLE=node`), `bluefin-cluster-join.service` discovers the control plane over mDNS and joins with the matching passphrase.
3. `bluefin-cluster-hosts.timer` refreshes cluster host entries via `bluefin-cluster-hosts.service`.

## Add-ons

### Argo Workflows (`argo-workflows`)

Deploys Argo Workflows behind Envoy Gateway HTTPS with client-token authentication.

### Kubernetes MCP Server (`mcp`)

Deploys a bearer-authenticated Kubernetes MCP server (read-only by default). Its `mcp-client` account includes read-only cluster node access (`mcp-client-nodes-read`, covering `nodes` and `metrics.k8s.io/nodes`).

### Node OS Observability (`bluefin-node-info`)

The unprivileged `bluefin-node-info` DaemonSet (`kube-system`) reads host OS state from read-only mounts and publishes `bluefin.dev/version`, `bluefin.dev/channel`, `bluefin.dev/kernel-flavor`, `bluefin.dev/staged-version`, `bluefin.dev/reboot-required`, `bluefin.dev/reboot-paused`, and `sysext.bluefin.dev/<name>=<version>` labels (plus `bluefin.dev/channel-source`, `bluefin.dev/keyring-sha256`, `bluefin.dev/sysexts-merged`, and `bluefin.dev/sysexts-staged` annotations) on each `Node`:

```bash
kubectl get nodes -L bluefin.dev/version,bluefin.dev/channel,bluefin.dev/kernel-flavor,bluefin.dev/reboot-required,bluefin.dev/reboot-paused
```

The `sysexts-merged` and `sysexts-staged` annotations list the merged and downloaded extension images. The reporter restarts hourly to pick up `systemd-sysext refresh`; for an immediate update run `kubectl -n kube-system rollout restart ds/bluefin-node-info`.

It is on by default. Set `HOMELAB_BLUEFIN_NODE_INFO=no` in `/etc/bluefin/homelab.conf` to skip it; if it was already applied, also run `kubectl -n kube-system delete ds bluefin-node-info`.

### KubeStellar (`kubestellar`)

Deploys the KubeStellar Console behind an auth gate supporting local admin sign-in and optional GitHub OAuth.

### TLS and CA Trust

Control planes expose add-on UIs through Envoy Gateway with a cluster-generated CA certificate. Trust the cluster CA on client workstations to avoid browser certificate warnings.

## Upgrading Existing Clusters

`bluefin-homelab-apply.service` only applies manifests and never deletes existing cluster resources. When a component update tightens or replaces a resource, clusters that already ran the previous version keep the old object until an operator removes it.

### Loki RBAC Tightening (Loki Chart 22.8.4)

Loki chart 22.8.4 replaces the cluster-wide `ClusterRole` (`loki-clusterrole`) and `ClusterRoleBinding` (`loki-clusterrolebinding`) with a namespace-scoped `Role` and `RoleBinding` (`loki`) in `monitoring`. New installs receive only the namespace-scoped binding, but upgraded clusters that already ran Loki (`HOMELAB_LOKI=yes`) keep the old cluster-wide binding allowing the `loki` service account to `get`, `list`, and `watch` `Secrets` and `ConfigMaps` in every namespace.

After the update applies and the replacement namespace-scoped objects exist, remove the old cluster-wide objects:

```bash
kubectl -n monitoring get role,rolebinding loki
kubectl delete clusterrolebinding loki-clusterrolebinding
kubectl delete clusterrole loki-clusterrole
```

## Verify

```bash
systemctl status bluefin-homelab-apply.service
journalctl -u bluefin-homelab-apply.service -b
sudo kubectl --kubeconfig=/etc/kubernetes/admin.conf get nodes
sudo kubectl --kubeconfig=/etc/kubernetes/admin.conf get pods -A
```

## Related Pages

- [Offline USB Installer](../usb-installer.md) — turnkey Homelab boot entries.
- [kubeadm](kubeadm.md) and [k0s](k0s.md) — underlying Kubernetes runtime extensions.
