# kubeadm Sysext

The `kubeadm` sysext provides the Kubernetes node stack (`kubelet`, `kubeadm`, `containerd`, `runc`, and CNI plugins). It is **image-locked** to the OS version.

For a single-binary Kubernetes distribution, see [k0s](k0s.md). For turnkey multi-node templates with Cilium, Envoy Gateway, and add-ons, see [Homelab](homelab.md).

## Enable and Merge

```bash
sudo updatectl enable --now kubeadm
sudo systemd-sysext refresh
```

Verify the merged binaries:

```bash
systemd-sysext status
command -v kubeadm kubelet containerd
```

Services (`containerd.service`, `kubelet.service`, `kubeadm-init.service`) ship disabled by preset (`80-kubeadm.preset`). Enable only the services required for your node role.

## Worker Node

1. Enable and start `containerd.service` and `kubelet.service`:

```bash
sudo systemctl enable --now containerd.service kubelet.service
```

2. Join an existing cluster using your control plane's join command:

```bash
sudo kubeadm join <control-plane>:6443 --token <token> \
  --discovery-token-ca-cert-hash sha256:<hash>
```

## Single-Node Control Plane

For standalone control planes provisioned via Ignition or [Homelab](homelab.md), `kubeadm-init-config.service` and `kubeadm-init.service` initialize the cluster once on first boot.

Check cluster health:

```bash
sudo kubectl --kubeconfig=/etc/kubernetes/admin.conf get nodes
systemctl status containerd.service kubelet.service
```

## Containerd Drop-in Imports

Bluefin Server configures `containerd` to import drop-in configs (used by extensions such as the [NVIDIA Container Toolkit](nvidia.md#nvidia-container-toolkit-cdi) to register the `nvidia` runtime handler without editing `/etc/containerd/config.toml` directly).

## Kernel Networking

The base kernel includes Cilium and Kubernetes networking options (VXLAN, GENEVE, BPF classifiers/actions, INET diagnostics, and NOTRACK).

## Kubernetes Minor Updates

An OS update can bring a new Kubernetes minor version. It does not upgrade the
running control plane. After the update, upgrade the first control-plane node:

```bash
sudo kubeadm upgrade apply "$(kubeadm version -o short)"
```

Then run `sudo kubeadm upgrade node` on every other node. Finish this before
installing an OS update with the next Kubernetes minor version.

## Automatic Reboots (`kured`)

When `kubelet.service` is active, `/usr/libexec/bluefin-host kube-interlock` holds `systemd-sysupdate-reboot.service` and writes `/run/reboot-required` so `kured` drains and reboots the node safely. See [Updates and Verification](../updates.md#reboot-holds-and-coordination).

## Related Pages

- [Homelab](homelab.md) — automated kubeadm/k0s templates and add-ons.
- [Boot and Install](../boot-and-install.md#base-os-storage-clients) — base-OS NFS and iSCSI clients for persistent volumes.
