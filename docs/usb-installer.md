# Offline USB Installer

Use `bluefin-server-installer_<ver>.raw` to install Bluefin Server to disk without network access during installation.

## Write the USB Stick

Download `bluefin-server-installer_<ver>.raw` and verify its checksum and signature per [Updates and Verification](updates.md#verify-a-release). Write it directly to a USB device:

```bash
lsblk -d -o NAME,SIZE,MODEL,TRAN
sudo dd if=bluefin-server-installer_<ver>.raw of=/dev/sdX bs=4M status=progress conv=fsync
```

Replace `/dev/sdX` with the USB drive. All existing data on `/dev/sdX` is erased.

## Firmware Requirements

1. Boot in **UEFI mode** (CSM/legacy BIOS is unsupported).
2. Set firmware to **Setup Mode** (cleared PK). When the installer asks, choose **Enroll the Bluefin Server keys and restart**, then boot the stick again if the firmware does not. VMs may enroll automatically.
3. If your firmware does not support Setup Mode, manually enroll the public keys from the release `efi-keys/` directory. See [Secure Boot](secure-boot.md).

The installer refuses to run when Secure Boot is disabled unless you choose **Continue without Secure Boot** at the installer prompt (or set the `bluefin.install-allow-insecure-boot` credential for testing).

## Boot Menu Profiles

| Boot Entry | Profile | Bundled Extensions | First-Boot Login |
|---|---|---|---|
| **Bluefin Server** | Minimal base OS | None | Prompts on `tty1` to set the root password. |
| **Bluefin Home Server** | Personal server | Base-image Homebrew seed, `podman` (default), `nspawn-org`, optional `docker` and cluster | Prompts on `tty1` for the root password. Homebrew is seeded for the first regular user (UID ≥ 1000). |
| **Homelab: Control Plane** | Kubernetes control plane | `kubeadm`, `homelab`, `argo-workflows`, `mcp`, `kubestellar` | Prompts on `tty1` for the root password and prints the cluster join passphrase. |
| **Homelab: Node** | Kubernetes worker | `kubeadm`, `homelab`, `argo-workflows`, `mcp`, `kubestellar` | Prompts for the join passphrase during install; prompts on `tty1` for the root password on first boot. |

All bundled extensions on the installer stick reside in `<ESP>/bluefin/extensions/` and are copied onto the installed disk's ESP during setup. `bluefin-sysext-fetch.service` installs them on first boot against the local `SHA256SUMS` file (unsigned; trust is equivalent to physical access to the USB stick).

### Profile Credentials

The Home Server and Homelab entries set systemd credentials on the kernel command line:

- `systemd.set_credential=bluefin.install-home-server:1` (Home Server)
- Optional boolean credentials for Home Server: `bluefin.homebrew.podman`, `bluefin.homebrew.docker`, `bluefin.homebrew.cluster`
- `homelab-control-plane.bu` and `homelab-node.bu` supply the default Homelab Ignition configurations. See [Homelab](sysexts/homelab.md).

Homebrew in the Home Server profile is extracted from the base-image seed (`/usr/share/homebrew/brew.tar.zst`) for the first regular user; it does not run in an nspawn container. See [System Containers and Homebrew](system-containers.md#base-image-homebrew).

## Interactive Installation

1. Boot the target machine from the USB stick.
2. Select a boot entry from the `systemd-boot` menu.
3. For **Homelab: Control Plane** and **Homelab: Node**, choose the Ignition/Butane configuration source (press Enter for the built-in offline template, pick a previously cached URL, edit one, or enter a new Git repo or raw `.bu`/`.ign`/`.yaml`/`.yml` URL).
4. Wait for `systemd-sysinstall` to detect disks.
5. Select the target disk and confirm erasure.
6. For **Homelab: Node**, enter the cluster join passphrase from the control plane.
7. Remove the USB stick when prompted and reboot.
8. On first boot, complete the `tty1` root password prompt (unless provisioned via Ignition or credentials).

### Remote Homelab Configuration

During interactive **Homelab: Control Plane** and **Homelab: Node** installs, you can pull your cluster configuration directly from a Git repository or raw URL instead of editing files on the stick:

- **Offline default:** Choosing `0` (the default when no matching URL is cached) uses the built-in template on the stick without bringing up the network.
- **Git repository URLs:** The installer performs a shallow bare clone (default branch, 64 MiB limit) over wired DHCPv4 and reads `homelab-<role>.bu` (falling back to `homelab-<role>.ign`) from the repo root.
- **Raw file URLs:** URLs whose path ends in `.bu`, `.ign`, `.yaml`, or `.yml` are downloaded directly (512 KiB limit). Use a raw URL for subdirectories, non-default branches, or `homelab-k0s-*` configs.
- **URL history on the stick:** Successfully fetched URLs without `?query` parameters are remembered in `<ESP>/bluefin/homelab/config-urls` (up to 10 entries, newest first) so subsequent nodes default to your repo. URLs containing `?` are never saved. If the USB stick is write-protected/read-only, the installer warns and continues.
- **Self-signed / LAN CAs:** Place your PEM CA certificate at `<ESP>/bluefin/homelab/ca.crt` on the stick to trust it during HTTPS fetches.
- **v1 limits:** Unauthenticated `https://` (or interactively confirmed plain `http://`) only — `ssh://` and `git@` URLs and private-repo credentials are not supported.
- **Idempotency:** Fetched configs are sealed as the node's `ignition.config` credential and applied by Ignition on every boot, so keep them idempotent (for example, seed `/etc/bluefin/homelab.conf` via `tmpfiles.d` `C` rather than overwriting it).

## Unattended Installs and ESP Credentials

Any encrypted `.cred` files placed in the installer stick's `/loader/credentials/` directory are copied onto the installed disk's `/loader/credentials/` and passed to `systemd-stub` on every boot.

Common credentials:

- `ignition.config` — Ignition configuration applied in the initrd.
- `ssh.authorized_keys.root` — SSH public keys for root.
- `ssh.listen` — enable OpenSSH daemon on TCP port 22.
- `passwd.hashed-password.root` — pre-set root password hash.
- `sysusers.extra` / `tmpfiles.extra` — create users and home directories.

See [Provisioning and Node Access](provisioning.md) for encryption and TPM2 sealing commands.

## Developer-Mode Stick

To land directly on an installed machine with a non-root admin user and remote SSH enabled, place the following encrypted credentials in `/loader/credentials/` on the installer ESP (use `--with-key=null` only for throwaway lab sticks):

Null-key credentials are refused when Secure Boot is on. Turn Secure Boot off on the target and choose **Continue without Secure Boot**, or seal per node with `--with-key=tpm2`.

```bash
# Example sysusers.extra creating an admin user in wheel
printf 'u <user> - "Admin" /home/<user> /bin/bash\nm <user> wheel\n' > sysusers.extra
systemd-creds encrypt --with-key=null --name=sysusers.extra sysusers.extra sysusers.extra.cred

# Enable TCP SSH. systemd-ssh-generator needs the binary form, so decode it.
printf 22 | sudo systemd-creds encrypt --with-key=null --name=ssh.listen - - | base64 -d > ssh.listen.cred
```

Add `passwd.hashed-password.<user>` and `ssh.authorized_keys.<user>` credentials so `<user>` can log in over SSH. Remove plaintext source files after encrypting.
