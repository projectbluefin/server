# System Containers and Homebrew

Use `systemd-nspawn` system containers for mutable Linux toolboxes (Debian, Ubuntu, Fedora) without adding packages to the immutable base `/usr`.

## Manage Containers with `machinectl` and `system-container`

List running containers:

```bash
machinectl list
```

Bluefin Server ships the `/usr/bin/system-container` wrapper around `machinectl`:

```bash
system-container start <name>
system-container enter <name>
system-container stop <name>
system-container reset <name>
```

| Command | Underlying Action |
|---|---|
| `system-container start <name>` | `machinectl start <name>` |
| `system-container stop <name>` | `machinectl poweroff <name>` |
| `system-container enter <name>` | `machinectl shell <name>` |
| `system-container reset <name>` | `machinectl remove <name>` |

To pull a container image directly with `importctl`:

```bash
sudo importctl pull-raw <image-url> <name>
```

Images live under `/var/lib/machines/`. Container state persists across reboots and OS updates on installed nodes.

## Base-Image Homebrew

Homebrew is seeded directly from the base image at `/usr/share/homebrew/brew.tar.zst`. It is **not** a system container and **not** a `systemd-sysext`.

On first boot with a regular user (UID ≥ 1000):

1. `bluefin-homebrew-seed.service` extracts the seed archive to `/home/linuxbrew/.linuxbrew` owned by that user.
2. `/etc/profile.d/90-bluefin-homebrew.sh` adds Homebrew to `PATH` for the seed owner's login shells.
3. The same profile script sets default rootless container sockets when unset:
   - `CONTAINER_HOST=unix:///run/user/$(id -u)/bluefin-podman/api.sock`
   - `DOCKER_HOST=unix:///run/user/$(id -u)/bluefin-docker/api.sock` (when `bluefin-docker.service` is active; otherwise defaults to Podman).

Verify Homebrew in a regular user login shell:

```bash
brew --version
ls -ld /home/linuxbrew/.linuxbrew
```

Check seed service logs if Homebrew is not present:

```bash
systemctl status bluefin-homebrew-seed.service
journalctl -u bluefin-homebrew-seed.service -e
```

## Related Pages

- [Containers Sysexts](sysexts/containers.md) — rootless Podman, Docker, and the `nspawn-org` CLI.
- [Offline USB Installer](usb-installer.md) — the Home Server profile.
