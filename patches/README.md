# patches/

`patch_queue` sources apply every file in a directory, in file name order,
on top of the junction they belong to. `just validate` fails if one no longer
applies.

## freedesktop-sdk/

Applied to the freedesktop-sdk junction (`elements/freedesktop-sdk.bst`).
Every patch that edits an FSDK element (0006, 0007, 0009 and 0010) changes that element's cache
key and the keys of everything that depends on it, so those artifacts come
from the Bluefin cache or a local build, never from FSDK's cache. Keep the
queue short.

These kernel patches reach only the opt-in mainline kernel. The default LTS
kernel carries the same settings in `files/kernel-lts/fdsdk-config.sh`; change both.

| Patch | Why | Upstream status | Drop when |
|---|---|---|---|
| `0001-project.conf-Add-GNOME-CAS-servers.patch` | Adds the GNOME and Bluefin artifact and source caches to FSDK's own `project.conf`, so the junction pulls from them without per-user BuildStream config. Taken from gnome-build-meta and extended with Bluefin CAS. | Downstream by design (GNOME carries it too). | GNOME/Bluefin caches stop serving FSDK 26.08 artifacts. gnome-50 builds on FSDK 25.08, so check the hit rate before the next FSDK minor. |
| `0006-linux-kubernetes-cilium-networking.patch` | Builds VXLAN, GENEVE, the tc BPF classifier/action, ingress qdisc, INET_DIAG (+TCP/UDP, DIAG_DESTROY) and `NOTRACK` for Cilium and the kubeadm/k0s sysexts. Written into `fdsdk-config.sh`, so FSDK's expected-config check fails the build if Kconfig drops one. | Not proposed upstream. | FSDK's kernel config enables them. |
| `0007-linux-watchdog.patch` | Builds in `WATCHDOG`/`WATCHDOG_CORE` and builds the common x86 server / BMC / Super-I/O watchdog drivers (`i6300esb`, `iTCO_wdt`, `sp5100_tco`, `it87`, `w83627hf_wdt` — which also covers the Nuvoton NCT6775/6776/6779/6791/6792 Super-I/O family — `softdog`, `ipmi_watchdog`) as modules. `/dev/watchdog` (which systemd's `RuntimeWatchdogSec=` needs) only appears once a driver binds: `i6300esb`/`iTCO_wdt`/`sp5100_tco` autoload via modalias; the Super-I/O, IPMI and `softdog` drivers have no modalias and must be loaded via `modules-load.d` or `modprobe`. `softdog` is not autoloaded so it never claims `watchdog0` ahead of a hardware driver.  The x86-only Kconfig symbols are wrapped in `case "$arch" in x86_64)` so the aarch64 build (declared in `project.conf`) does not fail "Missing XYZ" at olddefconfig time (issue #377). | Not proposed upstream. | FSDK's kernel config enables `WATCHDOG` and builds these drivers. |
| `0009-linux-server-no-firmware-hw.patch` | The image ships no `/usr/lib/firmware`, so it turns off Wi-Fi (`WLAN`, `CFG80211`, `MAC80211`), Bluetooth (`BT`) and the `amdgpu`, `radeon`, `nouveau` and `xe` GPU drivers, which need firmware for all or nearly all of their hardware (~24 MB of modules in `/usr`, plus cfg80211, mac80211 and the Bluetooth core built into vmlinux), and on x86_64 compresses vmlinuz with zstd instead of gzip (~3 MB per UKI; arm64 has no Kconfig compression choice, so the switch is arch-guarded). Because FSDK's lines put those drivers in expected-configs, the appended block removes from that check exactly the options that go from set to unset (listed in the kernel build log; `CEC_CORE`/`MEDIA_CEC_RC` go too, since only amdgpu's display code selected them) and leaves every other check in place. Appended after `0007`. | Downstream by design: FSDK's kernel also serves desktops and VMs. | The image ships firmware, or FSDK builds without these drivers and with zstd. |
| `0010-linux-server-kernel-hwe.patch` | Brings the opt-in mainline kernel to `kernel-hwe` parity with LTS, FCOS, Talos, and Flatcar across hardening (`FORTIFY_SOURCE`, `SIGNED_PE_FILE_VERIFICATION`, `KEXEC_BZIMAGE_VERIFY_SIG`, `RANDOMIZE_KSTACK_OFFSET_DEFAULT`, `SECURITY_DMESG_RESTRICT`, `TCG_TPM2_HMAC`, `KFENCE`, `DEBUG_LIST`, `BUG_ON_DATA_CORRUPTION`, `ZERO_CALL_USED_REGS`, `UBSAN_BOUNDS`), ACPI UCSI/USB4, Kubernetes/Cilium networking (`NETKIT`, `XDP_SOCKETS`, `IP_SCTP`, `IPV6_SEG6_LWTUNNEL`, `NET_CLS_MATCHALL`, `NET_FOU`, BBR/FQ, IPsec, IPVS, kTLS, RDMA), modern NICs (`IDPF`, `IONIC`, `ENIC`, `BE2NET`, `INFINIBAND_IRDMA`, `INFINIBAND_BNXT_RE`, `INFINIBAND_IONIC`, `MLX4_INFINIBAND`, `RDMA_SIW`), storage (`Ceph`/`RBD`, `DM_*`, NVMe multipath/target/auth, `BLK_DEV_DRBD`, NFS4.2), bare-metal HBAs, virtualization/confidential compute (`USERFAULTFD`, `VFIO_DEVICE_CDEV`, `VIRTIO_MEM`, `AMD_MEM_ENCRYPT`, `SEV_GUEST`), and BMC/watchdogs (`IPMI_SSIF`, `WDAT_WDT`, `DRM_AST`, `DRM_MGAG200`, `EDAC_GHES`). Also trims desktop-only FSDK subsystems (`SOUND`, `MEDIA_SUPPORT`, `IIO`, `INPUT_TOUCHSCREEN`, `INPUT_TABLET`, `FIREWIRE`) after `0009`, updating `expected-configs` for only the options dropped. Applied after `0009`. | Downstream by design: FSDK's kernel also serves desktops and VMs. | FSDK enables these server options and separates desktop-only subsystems. |

`0002`–`0005` (glib-stage1 tests off; SONAME symlinks for
gobject-introspection-base, gdk-pixbuf and appstream) were removed with FSDK's
`components/os-release.bst` from `elements/base/base-stack.bst`: that element
was the only path that pulled those four components into the graph. If a new
dependency brings them back, recover the patches from git history.
