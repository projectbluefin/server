---
name: ci-tooling
description: CI workflow conventions, action SHA pinning, secrets/environments, build-time cache warming, and Python/workflow linting for projectbluefin/server.
metadata:
  type: reference
  status: stable
  last_updated: "2026-12-27"
  context7-sources:
    - /actions/checkout
---
# CI Tooling and Workflows

Reference for `.github/workflows/`, secrets, and build caching. For merge queue rules and required checks, see [merge-queue.md](merge-queue.md).

## Pinning and Tooling

- Pin every GitHub Action to a full 40-char commit SHA with trailing `# vX.Y.Z` tag.
- Pin Python CI tools in `.github/requirements-ci.txt`. Run `just lint-python` (`ruff check` + `mypy`) and `just test-unit` (`pytest` + `bats`).
- Lint workflows with `actionlint` and `zizmor`.
- Always set `persist-credentials: false` on `actions/checkout`.
- Keep permissions minimal (`contents: read` default; elevate per job only).

## Environments and Secrets

Every secret beyond `GITHUB_TOKEN` (except `PROW_TOKEN`, see [merge-queue.md](merge-queue.md)) lives in an environment restricted to `main`:

| Environment | Secrets | Jobs |
|---|---|---|
| `release` | `BOOT_KEYS_TARBALL`, `SYSUPDATE_SIGNING_KEY` | `build` (`release=true`); `build` (`publish=true` in `build-aarch64.yml`); `promote` in `promote-stable.yml` (branch policy only, reads no secrets); `post-release` in `promote-stable.yml` (dispatches `server-release` using mergeraptor app secrets) |
| `bst-cache` | `CASD_CLIENT_KEY` (`CASD_CLIENT_CERT` is a repo variable) | `sdk-cache`, `kernel-cache` (`cache-warm.yml`), `build` (`merge_group` in `build.yml`; non-publish `main` dispatch in `build-aarch64.yml`) |

`build` selects its environment with:
`${{ needs.changes.outputs.release == 'true' && 'release' || (github.event_name == 'merge_group' && 'bst-cache' || '') }}`.
`pull_request` and branch dispatches run with no environment and no signing secrets. `tests/unit/test_release_workflow.py` enforces this table.

## Workflow Summary

| Workflow | Trigger | Purpose |
|---|---|---|
| `build.yml` | PR, `merge_group`, `push/main`, dispatch | `changes` → `validate`, `boot-test-preflight`, `build` (full image set + all 18 sysexts + `SHA256SUMS.gpg`), `boot-test` matrix (`diskless`, `install`, `installer`, `installer-disks`, `sysexts`), `boot-test-result`, `image-check` (`check-image.py` + `image-sizes.py` + advisory Trivy `rootfs` scan, uploaded as the `trivy-sarif` artifact), `release` (GHCR `<ver>`/`:testing` + rolling `testing` pre-release on `main`), `release-dry-run`, `status` (push only: opens, updates or closes the `"Build of main failing"` tracking issue). |
| `build-aarch64.yml` | Tuesdays `14:00 UTC`, `workflow_dispatch` | Weekly non-blocking aarch64 stable release publisher on `ubuntu-26.04-arm` (`BST_FLAGS=-o arch aarch64`). Resolves the current `x86_64` GitHub Latest tag (skips if already on GHCR), signs with `release` keys, runs `check-image.py` + `publish-release.sh verify --arch aarch64`, publishes attested OCI artifacts to `ghcr.io/<owner>/bluefin-server-aarch64:<ver>,stable,latest`, and updates the rolling `stable-aarch64` GitHub Release OTA feed (`--prerelease --latest=false`, not a required check). Scheduled failures are tracked in `"Weekly aarch64 build failing"` via `status`. Manual dispatch defaults to a dev build (`0.<run>`, pushes key-free outputs to CAS on `main`). |
| `promote-stable.yml` | Tuesdays `09:00 UTC`, dispatch | Picks newest GHCR `<ver>` aged ≥48h (blocked by open `"Reproducibility check failing"` or `promotion-hold` label; `force` bypasses this and requires single-line `reason`), verifies SLSA provenance and SPDX 2.3 SBOM attestation, runs 8 `e2e-opt-in.sh` scenarios via `workflow_call` + `dogfood-upgrade.sh` (bare, and with sysexts + rollback on `main`) against the GHCR artifact at its `org.opencontainers.image.revision` commit, creates the versioned GitHub Release `v<ver>` (cumulative `prev-stable...v<ver>` changelog with build/promotion UTC timestamps and soak duration) if not yet published, promotes exact digest to `:stable`, `:latest`, GitHub Latest, signs a SLSA VSA, checks the live channels, then `post-release` dispatches `server-release` to `projectbluefin/documentation` and `projectbluefin/website`. |
| `e2e-opt-in.yml` | `workflow_dispatch`, `workflow_call` | Run of the 8 `scripts/ci/e2e-opt-in.sh` scenarios (`mdns`, `kubeadm`, `k0s`, `nvidia`, `hardware`, `homelab-cluster`, `homelab-templates`, `homelab-installer`); `nvidia` also verifies `nvidia-container-toolkit`. |
| `verify-testing.yml` | `workflow_run` (after `Build image artifacts` completes on `main`), `workflow_dispatch` (optional `release` tag; empty verifies the current `:testing`) | Checks every newly published `:testing` build, so regressions surface on publish rather than on Tuesday. `resolve` picks the candidate and the current GitHub Latest as stable baseline (skips when `:testing` was not published for the triggering commit) and verifies its build provenance attestation; then `e2e` (the 8 `e2e-opt-in.yml` scenarios), `e2e-upgrade` (stable → testing live upgrade) and `e2e-upgrade-sysexts` (with sysexts + release-signed rollback). No secrets; `status` opens, updates or closes the `"Testing verification failing"` tracking issue via `tracking-issue.sh`. |
| `cache-warm.yml` | `push/main` (cache-input paths, `x86_64` only), Sundays `03:30 UTC` (`x86_64` + `aarch64`), dispatch | `sdk-cache` (`seed shared`) then parallel `arch × variant × kernel` (`x86_64`/`aarch64` × `release`/`dev` × `lts`/`mainline`) `kernel-cache` pushing key-free outputs to `cache.projectbluefin.io:11002` via mTLS. Scheduled failures are tracked in `"Weekly cache warm failing"` via `status`. |
| `reproducibility.yml` | Mondays `09:00 UTC`, dispatch | Rebuilds project elements without remote caches and diffs outputs (except `*.gpg`). |
| `checks.yml` | Every PR, `merge_group`, `push/main` | `unit` (`just lint-python`, pytest + bats, `root`-marked tests under `sudo`), `go` (`gofmt`/`go vet`/`go test -race`, 250,000-input fuzz smoke of `FuzzParse` and `FuzzPullURL`), `docs` (`.github/scripts/docs-checks.py`), `actionlint`, and `zizmor`. No `paths:` filter. |
| `scorecard.yml` | Sundays `14:15 UTC`, `branch_protection_rule`, dispatch | OpenSSF Scorecard: uploads SARIF artifact + Code Scanning (`security-events: write`) and publishes to `api.scorecard.dev` via OIDC (`id-token: write`); no `run` steps. |
| `prow.yml` | Events, cron `23 */4 * * *`, label-sync Sun `03:23 UTC` | `authorize` + `prow` (`cncf/prow-github-actions`) + `label-sync` from `projectbluefin/.project/prow.yaml`. |

Dependency and junction version tracking runs through self-hosted Renovate (`projectbluefin/renovate-config`), which executes allowlisted `postUpgradeTasks` (`.github/scripts/sync-pins.py --changed` and `.github/scripts/sync-junction.py`). Status jobs use `.github/scripts/tracking-issue.sh` to open/close failure issues.

## Dogfood QEMU boots and countme

Dogfood boots share the release image and diskless guests have volatile `/var`,
so a reporter that gates only on a `/var` marker would count every QEMU boot as
another active system. Every OS-booting dogfood/QEMU harness
(`scripts/dogfood-diskless.sh`, `scripts/dogfood-installer.sh`,
`scripts/dogfood-homelab-installer.sh`) must inject the
`systemd.unit-dropin.projectbluefin-countme.service` credential generated by
`dogfood_countme_off` in `scripts/dogfood-firmware.sh` through its common QEMU
arguments. `tests/unit/test_countme.py` enforces all three harnesses.

## Image Build Split and Publishing

- `build` uploads `dist/diskless/` in parts (`image-set-netboot`, `-installer`, `-sysupdate`, `-sysexts`, catch-all `image-set-core`); `tests/unit/test_ci_image_artifacts.py` keeps the split exhaustive.
- `image-check` fails if `usr_raw` or `usr_verity_raw` exceeds 90% of the 2 GiB slot minimum, and warns on >5% / >5 MiB growth.
- Non-release builds also emit `1.<run>.1` and `1.<run>.2` via `oci/bluefin-server-update-test.bst` (`-o update_test_only True`: fast `zstd -3`, LTS-only UKIs, minimal ZFS + NVIDIA sysexts) for A/B update and rollback tests (`DOGFOOD_SYSEXT=zfs,nvidia`).
- Releases push versioned `testing` builds to GHCR (`<ver>`, `:testing`) and update the single rolling `testing` GitHub pre-release (per-build changelog) via `scripts/publish-release.sh`; `promote-stable.yml` creates the versioned GitHub Release `v<ver>` (cumulative changelog) and promotes to `:stable` / `:latest` on Tuesdays and dispatches `server-release`. `release-dry-run` rehearses the same commands on PRs that build.
- Versions: `YY.MM.<run>` on `main` releases, `0.<run>` on non-releases (`just set-version`).

## Build Time and Caches

Canonical figures:
- **Full `build` on `main`**: median ~50 min, p90 ~2 h (slow runs compile the kernel).
- **Cold FSDK kernel**: ~1 h 43 min build + ~6 min fetch (junction override `linux-module-cert.bst` and `patches/freedesktop-sdk/0006-*` change its cache key).
- **Boot test buckets** (merge queue): `installer` holds the 8 USB-console scenarios plus `diskless-console`; `installer-disks` holds the 3 non-empty disk scenarios plus the non-console blank-disk update contract and Secure Boot refusal (balanced from `installer`). Release builds run fewer scenarios: `diskless` ~3 min, `install` ~1 min.
- **Version-only change**: ~2 min local warm cache; <10 min CI.
- **NVIDIA driver sysext**: ~400 MB `.run`, ~1 min build, adds ~183 MB per image set.

Docs-only PRs skip `build` via `.github/scripts/image-build-needed.py` checked out from the PR's base revision (`tests/unit/test_image_build_needed.py` guarantees no build input skips).

## Verification

- [ ] `actionlint` and `zizmor` pass on workflow edits.
- [ ] `just lint-python` and `tests/unit/test_release_workflow.py` + `tests/unit/test_ci_workflows.py` pass.
- [ ] New `go.mod` modules are registered in `checks.yml`.
- [ ] New secrets are scoped to a `main`-only environment.

## See also

- [merge-queue.md](merge-queue.md) — required checks and ruleset.
- [ddi-installer-build.md](ddi-installer-build.md) — local builds and `DOGFOOD_*` harness.
- [systemd-sysupdate-verification.md](systemd-sysupdate-verification.md) — publishing, SBOM, and attestations.
