# Bluefin Server — Agent Entry Point

Bluefin Server is an image-based Linux server OS composed from freedesktop-sdk (FSDK) 26.08 components with BuildStream 2. One build of `oci/bluefin-server-image.bst` (element names are relative to `elements/`, so the file is `elements/oci/bluefin-server-image.bst`) produces the full release set for one image version:
- the /usr image (`oci/bluefin-server-usr.bst`): an erofs partition plus its dm-verity hash partition, with the root hash recorded in a `usrhash` file
- five signed UKIs (`oci/bluefin-server-boot.bst`): LTS netboot, disk, and installer UKIs, plus opt-in mainline netboot and disk UKIs (`kernel-mainline`)
- the OS DDI `bluefin-server_<ver>.raw` (usr + usr-verity + ESP), which doubles as the installer payload for diskless installs
- a netboot ESP image with signed systemd-boot and Secure Boot key enrollment payloads
- an offline USB installer `bluefin-server-installer_<ver>.raw` (usr + usr-verity + ESP with systemd-boot, the installer UKI, the disk UKI and `repart.d`) that boots into `systemd-sysinstall`; its Homelab boot entries also install a homelab template and the kubeadm + homelab sysexts from the stick
- the homelab Ignition templates `homelab-{,k0s-}{control-plane,node}.{bu,ign}` (`homelab/homelab-templates.bst`)
- optional opt-in `systemd-sysext` images: `oci/k0s-sysext.bst` (controller, or worker when `/etc/k0s/token` exists), `oci/kubeadm-sysext.bst` (kubeadm worker: kubelet, containerd), `oci/homelab-sysext.bst` and its add-ons `oci/argo-workflows-sysext.bst`, `oci/mcp-sysext.bst`, `oci/kubestellar-sysext.bst` (KubeStellar Console), `oci/zfs-sysext.bst`, `oci/drbd-sysext.bst`, `oci/nvidia-open-620-sysext.bst` and `oci/nvidia-open-595-sysext.bst` (NVIDIA open kernel modules), `oci/nvidia-container-toolkit-sysext.bst` (CDI; own version axis like k0s), `oci/amd-gpu-sysext.bst` (AMD GPU/NPU + `amd-smi`), `oci/intel-gpu-sysext.bst` (Intel GPU/NPU), `oci/firmware-server-nic-sysext.bst` (curated server NIC firmware), `oci/nspawn-org-sysext.bst` (nspawn.org CLI), `oci/tailscale-sysext.bst` (Tailscale VPN daemon and CLI), `oci/netbird-sysext.bst` (NetBird VPN daemon and CLI), `runtimes/podman-sysext.bst` and `runtimes/docker-sysext.bst` (rootless host engines)
- the base-image Homebrew seed (`homebrew/seed.bst`) and Home Server profile templates `home-server{,-cluster}.bu` (`homebrew/templates.bst`)
- an SPDX 2.3 SBOM `bluefin-server_<ver>.spdx.json` (`oci/bluefin-server-sbom.bst`)
- a `SHA256SUMS` over the whole set, signed in-element (`SHA256SUMS.gpg`); nodes verify it against the image keyring (see the sysupdate verification skill). CI adds one unlisted, informational file to the release: `bluefin-server_<ver>.size.json`

A green build on `main` publishes `dist/diskless/` as-is to the `testing` channel: an ORAS OCI artifact `ghcr.io/<owner>/bluefin-server:<ver>,testing` (with provenance and SBOM attestations) plus the single rolling `testing` GitHub Pre-release (with a per-build changelog since the previous `testing` build); pull requests that build rehearse it in `release-dry-run`. Every Tuesday, `promote-stable.yml` promotes the newest OCI build aged ≥48h to `stable`, creating its versioned GitHub Release `v<ver>` with the cumulative changelog since the previous stable release (see [`docs/skills/ci-tooling.md`](docs/skills/ci-tooling.md)). `main` merges only through the merge queue, whose required checks include the full build and boot test of every merge group that can change the image set; before the queue, most pull requests run only `validate`, and the full build runs on pull requests labeled `full-build` or changing the FSDK junction, its patches, or the LTS kernel, and on `main`.

## What agents should know first

1. Read this file.
2. Load [`docs/skills/index.md`](docs/skills/index.md) to route to the skill for your task.
3. Cross-repo factory directives: follow [`projectbluefin/common:docs/factory/agentic-model.md`](https://github.com/projectbluefin/common/blob/main/docs/factory/agentic-model.md).
4. Mandatory use of `projectbluefin` MCP server: query before investigating, designing, or implementing:
   - `search_knowledge(query, limit)` — engineering patterns, coverage gaps, CI conventions, and per-repository findings across `projectbluefin/*`.
   - `get_factory_status()` / `get_work_queue()` — live Hive factory state.
   - Offline fallback: `~/agent.md`, refreshed by `~/.local/bin/sync-hive-kb` (search with `grep`, never load whole file into context).
5. Never guess label names, workflow secrets, or infrastructure hostnames — check the relevant skill. Use `<build-cache-host>` and `<registry-host>:30500` for generic placeholders.

## Hard rules

1. The OS composes from FSDK components via BuildStream. No Flatcar or other-distro binaries. Never use `platform.bst`.
2. Keep the CPU baseline broad: no `x86_64_v3`.
3. Installation stays `systemd-sysinstall`-native and `systemd-repart`-based; no shell installers or non-native installer scripts.
4. Kubernetes, ZFS, and container runtimes ship only as opt-in `systemd-sysext` images, never in the base /usr, and no preset enables them.
5. /usr is a read-only erofs filesystem verified by dm-verity, pinned by `usrhash=` in a signed UKI. Boot and root selection uses discoverable partitions and verity-derived UUIDs; never hardcode device paths.
6. One canonical source per fact; do not duplicate content across docs.
7. No user-facing `/usr/bin/bluefin*` commands; OS glue lives in `/usr/libexec/` only for genuine upstream systemd/FSDK gaps.
8. No `*-migrate.service` units for pre-1.0 config, preset, or feature changes — document breaking changes in release notes instead.
9. Never wrap or re-implement `systemd-sysupdate` (manifest fetching, GPG verification, INI parsing). Read-only reporting that reads a single `Path=` value to label the update channel (`bluefin-node-info`) is exempt.

## Commit and attribution conventions

- Use Conventional Commits (`feat:`, `fix:`, `docs:`, `ci:`, `chore:`, etc.).
- Every AI-authored commit must include standard attribution trailers:
  ```text
  Assisted-by: <Model> via GitHub Copilot
  Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>
  ```
- Staging audit before every commit: never use `git add -A` or `git add .`. Run `git status` and `git diff --cached --name-only` to ensure only intended files are staged.

## Build / test commands

All local `just` targets run BuildStream inside the FSDK `bst2` container via `just bst`; BuildStream is not installed locally.

| Command | Purpose |
|---|---|
| `just validate` | Merge-contract graph check — run this on every change. |
| `just test-unit` | Unit tests (pytest + bats). |
| `just lint-python` | ruff and mypy over the Python, as CI runs them (tools pinned in `.github/requirements-ci.txt`). |
| `just gen-dev-keys` | Generate throwaway Secure Boot and image (`SHA256SUMS`) signing keys in `files/boot-keys/` (gitignored), plus the committed public INSECURE dev module pair from `files/dev-keys/` (`--private-module-key` for a fresh one). |
| `just set-version V` | Set `image-version` in `include/image.yml` (≤17 chars, increasing under strverscmp). |
| `just build-image` / `just export-image` | Build and export the release image set to `dist/diskless/`. |
| `just check-image [DIR] [BASELINE]` | Fail on missing libraries or unit/udev programs in an exported set; diff `/usr` against a baseline. |
| `just dogfood` / `just dogfood-check` | Boot `dist/diskless/` diskless in QEMU with Secure Boot (interactive / headless probe). |
| `just dogfood-install [<next-dir> [<broken-dir>]]` | QEMU end-to-end: diskless boot, install to disk, boot it, A/B update to `<next-dir>`, then roll back from a broken `<broken-dir>` (`DOGFOOD_SYSEXT=nvidia` or `zfs,nvidia` follows the NVIDIA sysexts instead of, or with, ZFS). |
| `just publish-oci REF [DIR] [PLAIN_HTTP]` | Push `dist/diskless/` as an ORAS OCI artifact tagged `<version>,latest` (one layer per file). Local rehearsal; CI publishes via `scripts/publish-release.sh`. |
| `just build-sysext` / `just export-sysext` | Build and export the k0s `systemd-sysext` image (KubeStellar ships with the homelab add-ons: `just export-homelab-sysext`). |
| `just build-zfs-sysext` / `just export-zfs-sysext` | Build and export the OpenZFS `systemd-sysext`. |
| `just build-drbd-sysext` / `just export-drbd-sysext` | Build and export the DRBD 9 `systemd-sysext`. |
| `just build-nvidia-sysext` / `just export-nvidia-sysext` | Build and export an NVIDIA open-kernel-module `systemd-sysext` (`FLAVOUR=nvidia-open-620` default, or `nvidia-open-595`). |
| `just dogfood-nvidia` | Install `dist/diskless/` in QEMU, merge its NVIDIA sysext and probe it (no GPU). |

## Skill routing

| Task | Skill |
|---|---|
| Boot / install / update architecture and local build + dogfood | [`docs/skills/ddi-installer.md`](docs/skills/ddi-installer.md), [`docs/skills/updates-operations.md`](docs/skills/updates-operations.md), [`docs/skills/ddi-installer-build.md`](docs/skills/ddi-installer-build.md) |
| Offline USB installer (unattended installs, install-time provisioning) | [`docs/skills/usb-installer.md`](docs/skills/usb-installer.md) |
| Network boot at scale (Booty: HTTP boot, per-node Ignition) | [`docs/skills/booty-integration.md`](docs/skills/booty-integration.md) |
| Diskless boot failures, RAM sizing, node logs, Ignition configs | [`docs/skills/diskless-troubleshooting.md`](docs/skills/diskless-troubleshooting.md) |
| Deploy to Akamai Cloud (Linode), Ignition from the Metadata service | [`docs/skills/akamai.md`](docs/skills/akamai.md) |
| Factory role, k0s sysext rationale, lab integration | [`docs/skills/factory-integration.md`](docs/skills/factory-integration.md) |
| Work with `systemd-sysext` / `systemd-confext` | [`docs/skills/systemd-sysext-extensions.md`](docs/skills/systemd-sysext-extensions.md) |
| Build or run the kubeadm worker sysext | [`docs/skills/kubeadm-sysext.md`](docs/skills/kubeadm-sysext.md) |
| Homelab Ignition templates, the installer's Homelab entries | [`docs/skills/homelab-profile.md`](docs/skills/homelab-profile.md) |
| Build or ship the k0s sysext | [`docs/skills/k0s-sysext.md`](docs/skills/k0s-sysext.md), [`docs/skills/k0s-sysext-ops.md`](docs/skills/k0s-sysext-ops.md) |
| NVIDIA driver / Container Toolkit sysexts | [`docs/skills/nvidia-sysext.md`](docs/skills/nvidia-sysext.md) |
| Update the FSDK pin / versioning | [`docs/skills/bump-fsdk-version.md`](docs/skills/bump-fsdk-version.md) |
| CI workflows, action SHA pinning | [`docs/skills/ci-tooling.md`](docs/skills/ci-tooling.md) |
| Merge queue, required checks, adding or renaming a gating CI job | [`docs/skills/merge-queue.md`](docs/skills/merge-queue.md) |
| Review, SRE-test, fix, and land server PRs on a maintainer cluster | [`docs/skills/server-reviewer.md`](docs/skills/server-reviewer.md) |
| Release signing / sysupdate trust | [`docs/skills/systemd-sysupdate-verification.md`](docs/skills/systemd-sysupdate-verification.md) |
| Secure Boot / module / signing key inventory, rotation, CI secrets | [`docs/skills/secure-boot-keys.md`](docs/skills/secure-boot-keys.md) |
| Node access (root / SSH) and credential sealing with TPM2 | [`docs/skills/tpm2-credential-sealing.md`](docs/skills/tpm2-credential-sealing.md) |
| System containers (`machinectl`) | [`docs/skills/system-containers.md`](docs/skills/system-containers.md) |
| Homebrew in the base image | [`docs/skills/homebrew-seed.md`](docs/skills/homebrew-seed.md) |
| Cut bloat / avoid over-engineering | [`docs/skills/avoid-over-engineering.md`](docs/skills/avoid-over-engineering.md) |
| Add or refactor skills | [`docs/skills/skill-improvement.md`](docs/skills/skill-improvement.md) |
| Architecture roadmap and distro comparison | [`docs/skills/architecture-roadmap.md`](docs/skills/architecture-roadmap.md), [`docs/skills/gap-analysis-distros.md`](docs/skills/gap-analysis-distros.md) |
| Operator documentation (sysadmins) | [`docs/boot-and-install.md`](docs/boot-and-install.md), [`docs/sysexts/index.md`](docs/sysexts/index.md) |

## Documentation conventions

- Update only the skill that matches your change.
- Keep `AGENTS.md` small; do not list deep context here.
- Remove `TODO/FIXME` and work-in-progress markers before merging; move unfinished work to issues.
- Validate documentation changes with `python3 .github/scripts/docs-checks.py`.

## Boundaries

- Do not add Containerfiles or shell-based installers.
- Do not hardcode block device paths in boot configuration.
- Do not put Kubernetes, ZFS, or debug tooling in the base /usr if it can live in a sysext or system container.
- Do not duplicate a fact already in a skill.
- Never hardcode internal-only hostnames or IPs; use `<build-cache-host>` / `<registry-host>:30500` placeholders.
- Never refer to counting or usage metrics as telemetry; call it countme.

## Verification

- [ ] `just validate` passes.
- [ ] `python3 .github/scripts/docs-checks.py` passes.
- [ ] Any changed skill is listed in [`docs/skills/index.md`](docs/skills/index.md).
- [ ] No internal-only hostnames or proprietary names appear in `AGENTS.md` or skills.
