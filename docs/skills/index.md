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
| [`akamai.md`](akamai.md) | Deploying to Akamai Cloud (Linode), Ignition from the Metadata service | Why Akamai nodes are diskless BIOS, the Metadata user-data source, trust model. |
| [`avoid-over-engineering.md`](avoid-over-engineering.md) | Cutting scope, deleting code, resisting bloat | Rules and red flags for keeping solutions small. |
| [`architecture-roadmap.md`](architecture-roadmap.md) | Future architecture direction, long-lead design | Roadmap for systemd-native architecture work. |
| [`booty-integration.md`](booty-integration.md) | HTTP boot, iPXE chainloading, per-node Ignition, kubeadm worker provisioning via Booty | How the Booty network boot server serves releases to nodes. |
| [`bump-fsdk-version.md`](bump-fsdk-version.md) | Pinning or retagging the FSDK junction | Update the pinned FSDK release and derived tags. |
| [`ci-tooling.md`](ci-tooling.md) | GitHub Actions, workflow SHA pinning, CI conventions | CI conventions and release pipeline rules. |
| [`ddi-installer-build.md`](ddi-installer-build.md) | Building and dogfooding the image set | Local build, export, and QEMU dogfood workflow. |
| [`ddi-installer.md`](ddi-installer.md) | Boot flow, diskless pull, `systemd-sysinstall`, A/B sysupdate | Boot, install, and update architecture. |
| [`diskless-troubleshooting.md`](diskless-troubleshooting.md) | Diskless node reboot-loops, RAM sizing, keeping logs, writing Ignition configs | Failure summary, minimum RAM, failure modes, logs, supported Ignition subset. |
| [`factory-integration.md`](factory-integration.md) | Lab integration, boot-test workflow, factory role | How Bluefin Server is consumed by the CI lab. |
| [`gap-analysis-distros.md`](gap-analysis-distros.md) | Comparing Bluefin Server to other server OSes | Source-verified comparison to Ubuntu, Talos, Flatcar, FCOS. |
| [`homelab-profile.md`](homelab-profile.md) | The homelab Ignition templates, how they pull in the sysexts, the USB installer's Homelab entries | Templates per runtime and role, what they turn on, publication, QEMU checks. |
| [`kubeadm-sysext.md`](kubeadm-sysext.md) | Joining a kubeadm cluster, single-node kubeadm control plane, kubelet/containerd sysext, Kubernetes kernel options | Build and runtime contract for the kubeadm sysext (worker or single-node control plane). |
| [`k0s-sysext-ops.md`](k0s-sysext-ops.md) | Operating k0s on Bluefin Server | Runtime operation and troubleshooting for the k0s sysext. |
| [`k0s-sysext.md`](k0s-sysext.md) | Building the k0s sysext | BuildStream element and publish steps for the k0s sysext. |
| [`merge-queue.md`](merge-queue.md) | Adding, renaming or removing a gating CI job, the merge queue ruleset, a stuck merge group | Merge queue settings, required checks, and how Prow and bots enqueue. |
| [`nvidia-sysext.md`](nvidia-sysext.md) | Adding, bumping, or debugging an NVIDIA driver (open kernel modules) or Container Toolkit (CDI) sysext | Flavours and adding one, open-modules-only (Turing+) policy, driver and toolkit bumps, CDI and GPU Operator values. |
| [`secure-boot-keys.md`](secure-boot-keys.md) | Rotating signing keys, setting up CI secrets, debugging signature verification, shim and shim-review | Key inventory, `gen-dev-keys`, CI secrets, rotation, and the shim vendor certificate. |
| [`server-reviewer-cluster.md`](server-reviewer-cluster.md) | Running `server-reviewer` KVM checks on a Bluefin Server lab cluster | Self-hosting `lab-runner` workflow, `bst-build-re`, base-OS gotchas, and merge-queue CLI. |
| [`server-reviewer-matrix.md`](server-reviewer-matrix.md) | Assigning Blast class, choosing live KVM probes, or formatting PR proof | 5-layer SRE test pyramid, full Class A scenarios, and PR comment proof template. |
| [`server-reviewer-two-axis.md`](server-reviewer-two-axis.md) | Running parallel Standards and Spec review during Gate 2 | Two-axis sub-agent prompts, base-OS binary audit, and 12 Fowler code smells. |
| [`server-reviewer.md`](server-reviewer.md) | Reviewing, SRE-testing, fixing, and landing `projectbluefin/server` PRs | Decoupled 7-gate maintainer review workflow into `main` (`testing`). |
| [`skill-improvement.md`](skill-improvement.md) | Adding, splitting, or refactoring skills | Meta-skill that owns the documentation loop. |
| [`system-containers.md`](system-containers.md) | Running `systemd-nspawn` toolboxes | System container operation with `machinectl`. |
| [`homebrew-seed.md`](homebrew-seed.md) | Homebrew in the base image | Seed archive, pins, first-boot extraction. |
| [`systemd-sysext-extensions.md`](systemd-sysext-extensions.md) | Optional layers via `systemd-sysext` / `systemd-confext` | Extension identity, loading, and version matching. |
| [`systemd-sysupdate-verification.md`](systemd-sysupdate-verification.md) | Image-based A/B updates and signed manifests | Release signing, `systemd-sysupdate`, and trust model. |
| [`tpm2-credential-sealing.md`](tpm2-credential-sealing.md) | First-boot credentials, root/SSH node access, TPM2 sealing | Provisioning credentials, node access, and sealing with `systemd-creds`. |
| [`updates-operations.md`](updates-operations.md) | Automatic A/B updates, boot health gate, rollback deadline, kured/FleetLock interlocks, diskless update check | Runtime update, rollback, and reboot-coordination architecture. |
| [`usb-installer.md`](usb-installer.md) | The offline USB installer image, unattended installs, install-time provisioning | `bluefin-server-installer_<ver>.raw` boot flow, sysinstall drop-in, ESP credentials. |

## Standing facts

- **Publish registry:** factory OCI registry at `<registry-host>:30500` (or configured by operator).
- **Cluster build workflow:** `bluefin-server-build-pipeline` in the downstream factory CI repository.
- **Cluster boot-test workflow:** `bluefin-server-boot-test` in the downstream factory CI repository.
- **Version scheme:** two axes — `image-version` (per build, `include/image.yml`, set by `just set-version`; CI uses `YY.MM.<run>` on main and `0.<run>` on PRs) and `installer-version` (`project.conf`, tracking only the pinned FSDK point release).
