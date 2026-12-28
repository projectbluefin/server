---
name: updates-operations
description: Use when configuring, debugging, or opting out of Bluefin Server A/B systemd-sysupdate updates, boot health gates, rollback deadlines, kured or FleetLock reboot interlocks, or diskless update checks.
metadata:
  type: reference
  status: stable
  last_updated: "2026-12-24"
  context7-sources:
    - /systemd/systemd
---
# Updates, Rollback, and Reboot Interlocks

## When to Use

- Writing or refining `systemd-sysupdate` transfers (`files/os/sysupdate.d/`) or optional features.
- Debugging automatic updates, boot counting, `bluefin-boot-deadline.timer`, or `bluefin-update-pending`.
- Configuring operator holds (`/etc/reboot-lock`) or kured interlocks.

## When NOT to Use

- Boot chain, diskless pull, `systemd-sysinstall`, Ignition, or Booty setup (see [ddi-installer.md](ddi-installer.md)).
- Release signing keys, `SHA256SUMS.gpg`, or login banner format (see [systemd-sysupdate-verification.md](systemd-sysupdate-verification.md)).

## Transfers and optional features

Installed nodes update with `systemd-sysupdate` against the transfers in
`files/os/sysupdate.d/`:

- `10-usr.transfer` and `11-usr-verity.transfer` fill the inactive usr /
  usr-verity slot (matched by `bluefin_usr_@v` partition labels).
- `20-uki.transfer` installs the default LTS disk UKI (`bluefin-server-<ver>.efi`)
  into `/EFI/Linux` with boot counting (`TriesLeft=3`, at most 2 UKIs kept).
- `21-uki-mainline.transfer` (`kernel-mainline` feature, opt-in) installs the
  mainline FSDK disk UKI (`bluefin-server_mainline-<ver>.efi`) alongside LTS
  with boot counting (`TriesLeft=3`, at most 2 UKIs kept). Out-of-tree
  kernel-module sysexts (`zfs`, `nvidia-open-620`, `nvidia-open-595`) target
  LTS only.
- `30-zfs.transfer`, `31-kubestellar.transfer`, `32-kubeadm.transfer`,
  `33-nvidia-open-595.transfer`, `34-nvidia-open-620.transfer`,
  `35-homelab.transfer`, `36-argo-workflows.transfer`, `37-mcp.transfer`,
  `41-podman.transfer`, `42-docker.transfer`, `43-nspawn-org.transfer`,
  `44-tailscale.transfer`, and `45-netbird.transfer` are optional **features**
  (enabled with `updatectl enable zfs` or a drop-in
  `/etc/sysupdate.d/zfs.feature.d/enable.conf` with `[Feature] Enabled=true`).
  When enabled, the matching sysext is downloaded with every OS update into
  `/var/lib/extensions` (two versions kept, `ProtectVersion=%A`); systemd-sysext
  merges only the one matching the booted image, so a boot-counted rollback
  keeps ZFS (or the NVIDIA driver).

`updatectl features` lists the optional features on installed and diskless
nodes; every QEMU boot test asserts it (`PROBE updatectl-features=ok`). Two
systemd 261 limits keep it working (#375):

- A `.feature` file carries only `Description=` (and `Enabled=`).
  `Documentation=` or `AppStream=` makes `systemd-sysupdate --json` emit a
  field updatectl's strict parser rejects, so every `updatectl features`
  fails with "Cannot assign requested address" (fixed in systemd 262).
- A diskless node mounts no `$BOOT`, so `20-uki.transfer` and
  `21-uki-mainline.transfer` cannot resolve and sysupdated would have no host
  target ("Invalid target: host").
  `systemd-sysupdated.service.d/10-diskless.conf` masks both transfers in
  `/run/sysupdate.d/` on diskless boots; enabled sysext features are fetched
  there by `bluefin-sysext-fetch`
  ([systemd-sysext-extensions.md](systemd-sysext-extensions.md)).

The k0s and NVIDIA Container Toolkit sysexts are separate sysupdate components
on their own version axes (`sysupdate.k0s.d/`,
`sysupdate.nvidia-container-toolkit.d/`). Sources are the release assets on
GitHub Releases, verified against the GPG-signed `SHA256SUMS` with
`Verify=yes`; see [systemd-sysupdate-verification.md](systemd-sysupdate-verification.md).

The `/usr/libexec/bluefin-*` update and first-boot helpers named below are
symlinks to one private static Go binary, `/usr/libexec/bluefin-host`, which
runs the helper its name says (see
[ddi-installer-build.md](ddi-installer-build.md)).

## Automatic updates on installed nodes

`files/os/systemd/system-preset/80-bluefin-updates.preset` enables FSDK's
`systemd-sysupdate.timer` (15 min after boot, then every 2 h, randomized) and
`systemd-sysupdate-reboot.timer` (04:10, randomized), which FSDK's
`90-sysupdate.preset` would otherwise disable. `systemd-sysupdate.service` runs
stock `systemd-sysupdate update` directly against `/usr/lib/sysupdate.d/`
(`stable`, `releases/latest/download/`). To follow `testing`, link
`/run/sysupdate.d` to `/usr/lib/sysupdate-testing.d` via
`/etc/tmpfiles.d/bluefin-testing.conf` (pointing at the rolling `testing`
GitHub pre-release). The reboot unit runs `systemd-sysupdate reboot`, which
reboots only when a newer version than the booted one is installed.

- **Boot health gate.** The preset enables
  `systemd-boot-check-no-failures.service` (`RequiredBy=boot-complete.target`,
  after `multi-user.target`), and `systemd-bless-boot` marks a boot-counted UKI
  good only after `boot-complete.target`. A good boot is one that reaches
  `multi-user.target` with no failed unit. Only sysupdate-installed UKIs are
  counted, so diskless boots never pull in `boot-complete.target`.
  `systemd-sysupdate.service.d/30-boot-complete.conf` orders every update
  check after `boot-complete.target`, so an update source that cannot be
  reached never fails a unit before a counted boot is judged.
- **Rollback.** systemd-boot only moves on at the *next* boot, so the preset
  also enables `bluefin-boot-deadline.timer`. It runs on boot-counted boots
  only (the `LoaderBootCountPath` EFI variable exists; never on diskless,
  installer, blessed or uncounted boots) and fires 15 minutes after boot. If
  `systemd-bless-boot status` is still `indeterminate` (or `bad`) and
  `boot-complete.target` is not active, `/usr/libexec/bluefin-boot-deadline`
  logs the failed units and reboots, so systemd-boot uses up the next try and,
  after the third, boots the previous UKI. The last try boots as `dirty` and
  reboots only when another UKI can still be booted, so a node with nothing to
  fall back to does not loop. The service is not ordered after
  `multi-user.target`, so a boot that hangs gets the same treatment. Change the
  deadline with a drop-in (`[Timer]`, `OnBootSec=`, then `OnBootSec=30min`).
  - *On Kubernetes nodes* (kubelet or k0s starting, running or stopping) it
    does not reboot: a node that has been up for 15 minutes may carry
    workloads, so it touches `/run/reboot-required` and kured cordons, drains
    and reboots it within its cluster lock, as for an update. Each try then
    costs a drain, and without kured the node stays on the unblessed image
    until someone reboots it. When the Kubernetes unit itself is stopped,
    failed or crash-looping (`Restart=always` keeps it `activating` in the
    `auto-restart` sub-state, never `failed`) the node is `NotReady`, has
    nothing to drain and cannot run kured, so it reboots directly.
  - *Operator hold*: `/run/reboot-lock` or `/etc/reboot-lock` stops the
    reboot and the kured flag, like the nightly reboot below.
  - After a rollback, `systemd-sysupdate pending` still reports the failed
    version, which would bring the node back to it every night (or through
    kured every two hours). `/usr/libexec/bluefin-update-pending` wraps it and
    says no while that version's UKI has no tries left
    (`bluefin-server-<ver>+0-<done>.efi`); it gates the kured flag and the
    nightly reboot. The next newer release takes the failed version's slot and
    clears the block. A boot that fails in the initrd reboots on its own
    (`emergency.service.d/10-reboot.conf`).
- **Reboot interlock.** `systemd-sysupdate-reboot.service.d/20-interlock.conf`
  skips the nightly reboot when:
  - `/run/reboot-lock` (until the next boot) or `/etc/reboot-lock` (until
    removed) exists, the operator hold from
    [#182](https://github.com/projectbluefin/server/pull/182) by Bob Killen.
    Kured has its own lock and does not read these files;
  - the newest installed version already failed its boot tries
    (`bluefin-update-pending`, above);
  - `kubelet.service`, `k0scontroller.service` or `k0sworker.service` is
    running (not crash-looping, as above), the Kubernetes interlock also
    proposed in #182. Kubernetes nodes reboot through [kured](https://kured.dev/)
    (cordon, drain, one node at a time): `systemd-sysupdate.service.d/20-kured.conf`
    touches `/run/reboot-required` after each run once `bluefin-update-pending`
    reports an update. Without kured, a Kubernetes node keeps the staged update
    until someone reboots it.
- **Opting out.** `systemctl disable --now systemd-sysupdate-reboot.timer`
  stages updates without rebooting; also disable `systemd-sysupdate.timer` to
  stop updating. Presets apply on first boot only, so nodes installed before
  this preset need `systemctl preset systemd-sysupdate.timer
  systemd-sysupdate-reboot.timer systemd-boot-check-no-failures.service
  bluefin-boot-deadline.timer` once.

## Diskless and installer boots

Diskless nodes and the USB installer have no slots. Their `10-diskless.conf`
drop-ins condition `systemd-sysupdate.service`,
`systemd-sysupdate-reboot.service` and both timers off when
`/run/machines/rootdisk.raw` exists or the command line has `root=tmpfs`. A
diskless node updates by rebooting into whatever its boot server serves.

## Common Rationalizations

| Rationalization | Reality |
|---|---|
| "Diskless nodes need sysupdate." | Diskless nodes update by rebooting into a newer image; sysupdate is disabled when booted diskless, and the boot server (Booty) decides what the next boot pulls. |
| "The update timer should reboot Kubernetes nodes too." | Kubernetes nodes reboot through kured (drain first); the reboot unit's `ExecCondition=` stands down while kubelet or k0s runs. |
| "Boot counting alone rolls back a bad update." | Only on the next boot. `bluefin-boot-deadline.timer` supplies that reboot when a counted boot misses `boot-complete.target`, and `bluefin-update-pending` keeps the node from rebooting into the failed version again. |

## Verification

- [ ] `just dogfood-install NEXT=<dir>` passes (install, disk boot with both update timers enabled, A/B update through `systemd-sysupdate.service` with the kured flag and interlock, blessed after `boot-complete.target`).
- [ ] `DOGFOOD_BROKEN=unit scripts/dogfood-install.sh <dir> <next> <broken>` passes (a unit failing on `<broken>`: three deadline reboots, fallback to `<next>`, then no kured flag and no nightly reboot).

## See also

- [ddi-installer.md](ddi-installer.md) — boot chain, diskless pull, `systemd-sysinstall` install, Ignition, and Booty.
- [systemd-sysupdate-verification.md](systemd-sysupdate-verification.md) — release signing, transfer verification, and login banner.
- [ddi-installer-build.md](ddi-installer-build.md) — local build, export, and dogfood workflow.
- [CONTEXT.md](../../CONTEXT.md) — canonical project domain glossary (Slot, Transfer).
- `systemd-sysupdate(8)`, `systemd-bless-boot(8)`
