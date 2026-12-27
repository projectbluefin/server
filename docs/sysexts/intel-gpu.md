# Intel GPU and NPU Sysext

The `intel-gpu` sysext provides signed Intel GPU and NPU kernel modules alongside Intel graphics and NPU firmware for `x86_64` systems. It is **image-locked** to the host default LTS kernel (`*-lts`, not `kernel-mainline`) and OS version, and is disabled by default.

## Included Hardware Support

- **Intel QuickSync (`i915`)**: GuC, HuC, and DMC firmware under `/usr/lib/firmware/i915/`. Because `i915` remains in the base image and probes before `systemd-sysext` merges, loading `/usr/lib/firmware/i915/` requires reloading `i915` (`sudo modprobe -r i915 && sudo modprobe i915`) or unbinding/rebinding the GPU PCI device after merge.
- **Intel Arc GPUs (`xe`)**: signed `xe.ko.zst` kernel module and firmware under `/usr/lib/firmware/xe/`.
- **Intel Core Ultra NPUs (`intel_vpu`)**: signed `intel_vpu.ko.zst` kernel module and firmware under `/usr/lib/firmware/intel/vpu/`.

## Enable and Merge

On an installed node:

```bash
sudo updatectl enable --now intel-gpu
sudo systemd-sysext refresh
```

On an already-booted host, `systemd-sysext refresh` reloads units without starting `multi-user.target` wants. Either reboot or run `sudo systemctl start intel-gpu-load.service` to load `xe` and `intel_vpu` immediately.

Verify the extension is merged:

```bash
systemd-sysext status
```

## Kernel Module Loading

Do **not** run bare `modprobe xe` or `modprobe intel_vpu`. Because extension modules omit `modules.*` indexes, `intel-gpu-load.service` loads `xe` and `intel_vpu` through `/usr/libexec/bluefin-sysext-modules`.

Check module load status:

```bash
systemctl status intel-gpu-load.service
lsmod | grep -E '^(xe|intel_vpu)\b'
sudo modinfo -b "$(sudo /usr/libexec/bluefin-sysext-modules --basedir)" xe intel_vpu
```

## Updates and Rollback

Because `intel-gpu` is image-locked, `systemd-sysupdate` downloads the matching `intel-gpu_<ver>.raw` alongside every OS update and retains the previous version for A/B rollback. Do not delete the previous version's `.raw` file until the previous **Slot** is retired.

## Related Pages

- [System Extensions](index.md) — full sysext matrix and management commands.
