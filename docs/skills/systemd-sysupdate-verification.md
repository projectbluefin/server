---
name: systemd-sysupdate-verification
description: Maintainer reference for systemd-sysupdate transfers, in-element SHA256SUMS.gpg signing, SPDX SBOM, publish-release.sh, attestations, and signing-key rotation.
metadata:
  type: reference
  status: stable
  last_updated: "2026-12-24"
  context7-sources:
    - /systemd/systemd
---
# Release Signing, SBOM, and Publishing Internals

Operator verification (`gpgv`, `updatectl`, `gh attestation verify`) and update health live in [`docs/updates.md`](../updates.md). This skill covers maintainer signing, SBOM, and publishing internals.

## When to Use

- Editing `files/os/sysupdate.d/`, `scripts/publish-release.sh`, or `elements/oci/bluefin-server-sbom.bst`.
- Rotating the `SHA256SUMS.gpg` signing key or debugging `promote-stable.yml` provenance checks.

## Transfers and Keyring

Base transfers (`files/os/sysupdate.d/`): `10-usr.transfer`, `11-usr-verity.transfer`, `20-uki.transfer`.

Optional image-locked feature transfers (`ProtectVersion=%A`, `InstancesMax=2`):
- `30-zfs`, `31-kubestellar`, `32-kubeadm`, `33-nvidia-open-595`, `35-homelab`, `36-argo-workflows`, `37-mcp`, `41-podman`, `42-docker`, `43-nspawn-org`, `44-tailscale`, `45-netbird`.

Independent component transfers:
- `files/os/sysupdate.k0s.d/70-k0s.transfer`
- `files/os/sysupdate.nvidia-container-toolkit.d/71-nvidia-container-toolkit.transfer`

`bluefin-server/os-sysupdate-keys.bst` installs the public keyring at `/usr/lib/systemd/import-pubring.pgp` (checked in as `files/os/sysupdate-keys/import-pubring.gpg`). Both `systemd-sysupdate` and initrd `rd.systemd.pull` verify `SHA256SUMS.gpg` against this keyring.

- `bluefin-update-status.service` prints `(testing)` next to the version when `/etc/bluefin/channel` selects `testing`, `Updates misconfigured: ...` if invalid, and `Updates blocked: enabled feature <feature> is not in this release's manifest`, plus the command to clear it, when an `/etc/sysupdate.d/<feature>.feature.d/` drop-in enables a feature that no local transfer lists in `[Transfer] Features=`, or that `bluefin-sysupdate-migrate` could not archive (recorded in `/run/bluefin-sysupdate-migrate/blocked`).
- Channel and `testing` updates: `sudo bluefinctl channel [stable|testing]` sets `/etc/bluefin/channel` for `systemd-sysupdate.service.d/15-channel.conf` (`bluefinctl sysupdate`, host-only on the timer). One-off pull without changing `/etc`: `sudo bluefinctl update-testing [v<ver>]` (also updates installed `k0s` and `nvidia-container-toolkit` components; update k0s controllers before workers). Both resolve the newest tag from `ghcr.io/projectbluefin/bluefin-server:testing` (`org.opencontainers.image.version`) instead of `api.github.com` and still download/GPG-verify from GitHub Releases.

## In-Element Signing (`oci/bluefin-server-image.bst`)

The image element hashes every top-level release asset (`*.raw *.efi *.raw.zst *.spdx.json *.bu *.ign`) into `SHA256SUMS`, signs it with `files/boot-keys/sysupdate-signing.asc` to produce `SHA256SUMS.gpg`, and asserts `gpgv --keyring /boot-keys/import-pubring.pgp SHA256SUMS.gpg SHA256SUMS` inside the build sandbox.

It also exports `sysupdate-keys/import-pubring.pgp` for `release-dry-run` (not published in GitHub Releases or OCI layers).

## SPDX 2.3 SBOM (`elements/oci/bluefin-server-sbom.bst`)

- Covers base `/usr`, kernel, all 14 sysexts (`zfs`, `kubeadm`, `homelab`, `argo-workflows`, `mcp`, `kubestellar`, `nvidia-open-595`, `nvidia-container-toolkit`, `k0s`, `podman`, `docker`, `nspawn-org`, `tailscale`, `netbird`), and `homebrew/seed.bst`.
- Records the exact pinned `freedesktop-sdk` release version from `elements/freedesktop-sdk.bst`.
- Sets `creationInfo.created` from `SOURCE_DATE_EPOCH` (`2011-11-11T11:11:11Z`) for deterministic builds.

## Publishing (`scripts/publish-release.sh`)

- **`build.yml` (`release` job on `main`)**: verifies `SHA256SUMS.gpg`, pushes ORAS OCI artifact `ghcr.io/<owner>/bluefin-server:<ver>`, attaches Sigstore provenance + SPDX SBOM attestations, publishes an immutable GitHub Pre-release (`--prerelease --latest=false`), and only then moves `:testing` to that version (`tag-channel`).
- **`promote-stable.yml` (Tuesdays)**: selects newest pre-release aged ≥48h, verifies OCI provenance (`--signer-workflow` + `--source-ref refs/heads/main`) and SPDX 2.3 SBOM attestation, runs the 7 `e2e-opt-in.sh` scenarios + `dogfood-upgrade.sh`, then promotes the immutable digest to `:stable`, `:latest`, and GitHub Latest.
- **`release-dry-run`**: runs `verify`, pushes to a digest-pinned local `registry` service container, and renders `gh release create` on PRs that build.

`bluefin-server_<ver>.size.json` is uploaded unsigned alongside the release for CI informational tracking.

## Rotating the Signing Key

1. Add the new public key to `files/os/sysupdate-keys/import-pubring.gpg` alongside the old key.
2. Ship a **bridge release** signed with the old key so existing nodes trust both keys.
3. Update `SYSUPDATE_SIGNING_KEY` in the `release` GitHub environment and publish the next release signed with the new key.
4. Once nodes have rotated, remove the old public key in a follow-up release.

## Verification

- [ ] `pytest tests/unit/test_sysupdate_transfers.py tests/unit/test_publish_release.py tests/unit/test_sbom_finalize.py` passes.
- [ ] `just validate` passes.
- [ ] On a node: `gpgv --keyring /usr/lib/systemd/import-pubring.pgp SHA256SUMS.gpg SHA256SUMS` succeeds.

## See also

- [`docs/updates.md`](../updates.md) — operator guide.
- [secure-boot-keys.md](secure-boot-keys.md) — key inventory and CI secrets.
- [ci-tooling.md](ci-tooling.md) — release workflows.
