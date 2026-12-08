---
name: index
description: Lazy-load manifest for Bluefin Server skills. Load this file after AGENTS.md, then read only the skill that matches your current task.
metadata:
  type: index
  status: stable
  last_updated: "2026-10-08"
---
# docs/skills — Index

This is the lazy-load routing table for agent skills. Keep this file in memory while you work; load only the skill file named in each row.

## Loading contract

1. Read `AGENTS.md` first.
2. Consult [`CONTEXT.md`](../../CONTEXT.md) for canonical project domain terminology (OS DDI, Installer, Netboot UKI, Disk UKI, Slot, Sysext, Transfer).
3. Read this file.
4. Read **one** skill file from the table below that matches the current task.
5. Do not load unrelated skills. If a skill references another file, follow the link only when the referenced topic is part of the current task.

## Routing table

| Skill file | When to load | One-line scope |
|---|---|---|
| [`avoid-over-engineering.md`](avoid-over-engineering.md) | Cutting scope, deleting code, resisting bloat | Rules and red flags for keeping solutions small. |
| [`architecture-roadmap.md`](architecture-roadmap.md) | Future architecture direction, long-lead design | Roadmap for systemd-native architecture work. |
| [`booty-integration.md`](booty-integration.md) | HTTP boot, iPXE chainloading, per-node Ignition, kubeadm worker provisioning via Booty | How the Booty network boot server serves releases to nodes. |
| [`bump-fsdk-version.md`](bump-fsdk-version.md) | Pinning or retagging the FSDK junction | Update the pinned FSDK release and derived tags. |
| [`ci-conventions.md`](ci-conventions.md) | Workflow SHA pinning, Python lint, permissions, secrets, job inventory | Org CI conventions, environments/secrets, and workflow structure. |
| [`ci-tooling.md`](ci-tooling.md) | PR labels, build/boot-test pipeline, build times and CAS caches | Labels, core CI process, build-time/cache internals, verification. |
| [`ddi-installer-build.md`](ddi-installer-build.md) | Building and exporting the image set | Local build, export, pruning, reproducibility, keys. |
| [`ddi-installer-dogfood.md`](ddi-installer-dogfood.md) | Boot-testing the image set in QEMU | `just dogfood*`, `scripts/dogfood-*.sh`, the `DOGFOOD_*` variables. |
| [`ddi-installer.md`](ddi-installer.md) | Boot flow, diskless pull, `systemd-sysinstall` | Boot, install, and update architecture. |
| [`updates-operations.md`](updates-operations.md) | Update scheduling, health gate, rollback, reboot interlocks | Sysupdate features/components, reboot timers, `bluefin-boot-deadline`, kured/FleetLock interlocks, diskless update check. |
| [`diskless-troubleshooting.md`](diskless-troubleshooting.md) | Diskless node reboot-loops, RAM sizing, keeping logs, writing Ignition configs | Failure summary, minimum RAM, failure modes, logs, supported Ignition subset. |
| [`factory-integration.md`](factory-integration.md) | Lab integration, boot-test workflow, factory role | How Bluefin Server is consumed by the CI lab. |
| [`gap-analysis-distros.md`](gap-analysis-distros.md) | Comparing Bluefin Server to other server OSes | Source-verified comparison to Ubuntu, Talos, Flatcar, FCOS. |
| [`homelab-profile.md`](homelab-profile.md) | The homelab Ignition templates, how they pull in the sysexts, the USB installer's Homelab entries | Templates per runtime and role, what they turn on, publication, QEMU checks. |
| [`kubeadm-sysext.md`](kubeadm-sysext.md) | Joining a kubeadm cluster, single-node kubeadm control plane, kubelet/containerd sysext, Kubernetes kernel options | Build and runtime contract for the kubeadm sysext (worker or single-node control plane). |
| [`k0s-sysext-ops.md`](k0s-sysext-ops.md) | Operating k0s on Bluefin Server | Runtime operation and troubleshooting for the k0s sysext. |
| [`k0s-sysext.md`](k0s-sysext.md) | Building the k0s sysext | BuildStream element and publish steps for the k0s sysext. |
| [`merge-queue.md`](merge-queue.md) | Adding, renaming or removing a gating CI job, the merge queue ruleset, a stuck merge group | Merge queue settings, required checks, and how Prow and bots enqueue. |
| [`nvidia-sysext.md`](nvidia-sysext.md) | Adding, bumping, or debugging an NVIDIA driver (open kernel modules) or Container Toolkit (CDI) sysext | Flavours and adding one, open-modules-only (Turing+) policy, driver and toolkit bumps. |
| [`nvidia-sysext-ops.md`](nvidia-sysext-ops.md) | Running an NVIDIA GPU node | Choosing the sysexts, nouveau eviction, CDI and the `nvidia` runtime handler, GPU Operator values. |
| [`secure-boot-keys.md`](secure-boot-keys.md) | Rotating signing keys, setting up CI secrets, debugging signature verification, shim and shim-review | Key inventory, `gen-dev-keys`, CI secrets, rotation, and the shim vendor certificate. |
| [`skill-improvement.md`](skill-improvement.md) | Adding, splitting, or refactoring skills | Meta-skill that owns the documentation loop. |
| [`system-containers.md`](system-containers.md) | Running `systemd-nspawn` toolboxes | System container operation with `machinectl`. |
| [`homebrew-seed.md`](homebrew-seed.md) | Homebrew in the base image | Seed archive, pins, first-boot extraction. |
| [`systemd-sysext-extensions.md`](systemd-sysext-extensions.md) | Optional layers via `systemd-sysext` / `systemd-confext` | Extension identity, loading, and version matching. |
| [`sysext-kernel-modules.md`](sysext-kernel-modules.md) | Kernel-module-carrying sysexts (OpenZFS, NVIDIA) | No `modules.*` index in a sysext; `bluefin-sysext-modules` builds the merged index and loads modules. |
| [`systemd-sysupdate-verification.md`](systemd-sysupdate-verification.md) | Image-based A/B updates and signed manifests | Release signing, `systemd-sysupdate`, and trust model. |
| [`sysupdate-operations.md`](sysupdate-operations.md) | Operating sysupdate trust in the field | Update-health banner, checking status by hand, signing-key rotation. |
| [`tpm2-credential-sealing.md`](tpm2-credential-sealing.md) | First-boot credentials, root/SSH node access, TPM2 sealing | Provisioning credentials, node access, and sealing with `systemd-creds`. |
| [`usb-installer.md`](usb-installer.md) | The offline USB installer image, stick layout, boot menu, Secure Boot | `bluefin-server-installer_<ver>.raw` boot flow, sysinstall drop-in, Secure Boot check. |
| [`usb-installer-provisioning.md`](usb-installer-provisioning.md) | USB installer provisioning, credentials, developer sticks | Homelab and Home Server entries, unattended installs, first-boot prompts, ESP credentials, stick trust model, and burning a developer stick. |

## Standing facts

- **Publish registry:** factory OCI registry at `<registry-host>:30500` (or configured by operator).
- **Cluster build workflow:** `bluefin-server-build-pipeline` in the downstream factory CI repository.
- **Cluster boot-test workflow:** `bluefin-server-boot-test` in the downstream factory CI repository.
- **Version scheme:** two axes — `image-version` (per build, `include/image.yml`, set by `just set-version`; CI uses `YY.MM.<run>` on main and `0.<run>` on PRs) and `installer-version` (`project.conf`, tracking only the pinned FSDK point release).
