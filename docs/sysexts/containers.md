# Container Runtime and CLI Sysexts

Bluefin Server keeps container engines out of the base `/usr`. Install rootless `podman`, rootless `docker`, or the `nspawn-org` CLI as opt-in, image-locked sysexts.

These engines coexist with Kubernetes `containerd` without conflict: they create no rootful API socket and store binaries privately under `/usr/lib/bluefin/{podman,docker}`.

## Podman

Enable and merge the rootless Podman sysext:

```bash
sudo updatectl enable --now podman
sudo systemd-sysext refresh
```

Verify the wrapper binary:

```bash
/usr/lib/bluefin/podman/podman --version
```

Invoke `/usr/lib/bluefin/podman/podman` (the wrapper applies Bluefin's engine and storage configuration) rather than `/usr/lib/bluefin/podman/bin/podman`.

## Docker

Enable and merge the rootless Docker sysext:

```bash
sudo updatectl enable --now docker
sudo systemd-sysext refresh
```

Verify the binary:

```bash
/usr/lib/bluefin/docker/bin/docker --version
```

## Start Rootless User Units

Ensure the target non-root user has non-overlapping subordinate UID/GID ranges (`/etc/subuid`, `/etc/subgid`) and lingering enabled:

```bash
sudo loginctl enable-linger <user>
```

As `<user>`, reload user units and enable the chosen engine:

```bash
systemctl --user daemon-reload

# Podman:
systemctl --user enable --now bluefin-podman.socket

# Docker:
systemctl --user enable --now bluefin-docker.service
```

API socket endpoints:

| Engine | Socket Path |
|---|---|
| Podman | `$XDG_RUNTIME_DIR/bluefin-podman/api.sock` |
| Docker | `$XDG_RUNTIME_DIR/bluefin-docker/api.sock` |

If [base-image Homebrew](../system-containers.md#base-image-homebrew) is seeded, `/etc/profile.d/90-bluefin-homebrew.sh` exports `CONTAINER_HOST` and `DOCKER_HOST` automatically for the seed owner's login shells.

For GPU passthrough via CDI on rootless Podman or Docker, see [NVIDIA Sysexts](nvidia.md#rootless-podman-and-docker).

## nspawn.org

The `nspawn-org` sysext provides the `/usr/bin/nspawn` CLI tool and is enabled by default in the **Bluefin Home Server** profile.

```bash
sudo updatectl enable --now nspawn-org
sudo systemd-sysext refresh
nspawn --version
```

## Related Pages

- [System Extensions](index.md) — full sysext matrix and management commands.
- [System Containers and Homebrew](../system-containers.md) — `machinectl`, `importctl`, and Homebrew seed.
