---
name: server-reviewer-matrix
description: 5-layer SRE test pyramid, Blast-class matrix, live KVM test scenarios, and PR comment proof template for projectbluefin/server PRs and the published testing channel.
metadata:
  type: reference
  status: stable
  last_updated: "2026-12-24"
---

# Server Reviewer — SRE Test Matrix

Reference for [`server-reviewer.md`](server-reviewer.md). Every PR is assigned a **Blast class** during Gate 2 and must satisfy every required layer before Gate 5 admission.

---

## 5-layer SRE test pyramid

| Layer | What runs | Key / source | What it proves | What it does NOT prove |
|---|---|---|---|---|
| **L1 — Static & graph** | `just validate`, `docs-checks.py`, `actionlint`, `zizmor`, `shellcheck` | Local / GHA | BuildStream graph, doc line budgets, workflow safety | Runtime execution |
| **L2 — Unit tests** | `pytest`, `bats`, `go test` | Ubuntu GHA runner | Logic regressions against mocks | Missing base-OS binaries (`awk`/`find`), real kernel/systemd |
| **L3 — Dev-key PR image** | `bst-build-re` -> `<registry-host>:30500/bluefin-server-image:pr-<N>` + Secure Boot KVM | Dev keys | Ephemeral merge candidate (`origin/main` + PR head) boots, installs, updates, rolls back, and passes probes | Real release GPG signing or GHCR `:testing` publication |
| **L4 — Merge-queue gate** | `merge_group` required checks | GHA merge group | Combined tree on `main` compiles and passes CI | Live upgrade from current `:stable` |
| **L5 — Release-signed channel** | GHCR `:latest` + `:testing` + `import-pubring.gpg` on KVM | Production release keys | Real signed `:testing` boots and upgrades cleanly from `:stable` | Nothing skipped — this is the channel baseline |

**Hard rule:** Layer 3 never substitutes for Layer 5. Gate 0 and Gate 6 always run Layer 5.

---

## Blast-class matrix

Assign the **highest** class matching any file in the PR diff.

| Class | Matching paths / changes | Required layers | Minimum live KVM proof |
|---|---|---|---|
| **A — OS / Boot / Runtime / Sysext** | `elements/`, `files/os/`, `files/runtimes/`, `files/boot/`, `files/homelab/`, `include/`, kernel, UKI, initrd, `repart.d`, `sysupdate.d`, presets, sysexts | L1 + L2 + **L3** + L4 + **L5** (Gate 0 & 6) | Full `scripts/dogfood-install.sh` (install + A/B update + broken rollback) **plus** PR-specific positive, negative, and state-transition probes |
| **B — CI / Scripts / Harnesses** | `.github/workflows/`, `scripts/`, `Justfile`, `tests/e2e/`, `renovate.json` | L1 + L2 + L4 (+ **L5** if touching release/publish/upgrade paths) | Live execution of the changed script/harness against real artifacts or fixtures (no dry-run-only claims) |
| **C — Docs only** | `docs/`, `AGENTS.md`, `CONTEXT.md`, `*.md` | L1 + L2 + L4 | Merged-tree `docs-checks.py` passes (all skills ≤ 500 lines; target ≤ 300) |

---

## Concrete SRE testing scenarios

Every booted guest in Blast Class A must assert the **base invariants**:
`secureboot=enabled (user)`, `verity=verified`, `bless=good` (on installed disk boots), and `failed=0`.

### 1. Channel baseline & promotion rehearsal (Gate 0 / Gate 6)

- **Positive:** `oras pull` GHCR `:latest` (`stable`) and `:testing`, verify both with `scripts/publish-release.sh verify <dir> <ver> files/os/sysupdate-keys/import-pubring.gpg` (add `--existing` for `:latest`), boot `:testing` diskless (`scripts/dogfood-diskless.sh <testing> --check`).
- **State transition:** run `scripts/dogfood-upgrade.sh <stable> <testing>` (diskless install of `:stable` -> live `systemd-sysupdate` over HTTP with `Verify=yes` against installed keyring -> reboot asserting `IMAGE_VERSION`, `bless=good`, `failed=0`).
- **Negative (trust/release changes):** `DOGFOOD_TAMPER=raw`, `DOGFOOD_TAMPER=sums`, and `DOGFOOD_FIRMWARE=foreign-keys` must refuse boot/download.

### 2. Base OS / config / hardening / migration PRs

- **Positive:** full `dogfood-install.sh` plus verifying vendor drop-ins in `/usr/lib/...` and active daemon config (e.g., `sshd -T -h <tmpkey>`).
- **State transition:** seed unmodified vendor copies AND operator-edited copies in `/etc` -> run migration unit -> verify unmodified copies are cleaned up while operator edits survive and stamp/result succeeds.
- **Negative:** confirm disabled services stay disabled by preset on fresh boot.

### 3. Initrd / UKI / metadata / Ignition / boot PRs

- **Positive:** extract `.initrd` from the built netboot UKI (`objcopy --dump-section .initrd=/work/initrd.raw <uki>`), assert required files/symlinks (e.g., `etc/resolv.conf`).
- **Negative / fail-closed:** run built-initrd helpers against a local mock HTTP server covering matching `200`, non-matching platform, and upstream `500`/timeout (must fail closed).
- **State transition:** live Secure Boot KVM boot via `dogfood-install.sh`.

### 4. `systemd-sysext` PRs

- **Positive:** place sysext at `/var/lib/extensions/<name>_<IMAGE_VERSION>.raw`, run `systemd-sysext merge` (`rc=0`), verify binaries, units, and presets.
- **Adversarial (minimal base OS):** execute every generator/helper inside the real booted base OS with its minimal `PATH` (no `awk`, no `find`). Verify exit `0` and expected output.
- **State transition:** `systemd-sysext unmerge` (`rc=0`, `failed=0`).

### 5. CI / script / harness PRs (Blast Class B)

- Execute the exact modified script/command against a real artifact or fixture (not just `bash -n`).
- For workflows: run `actionlint`, `zizmor`, `tests/unit/test_required_checks.py`, and `tests/unit/test_ci_workflows.py`.

---

## Mandatory PR comment proof template

Post verbatim on the PR before Gate 5:

```markdown
### Live SRE verification — PASS | FAIL
- **PR / SHAs:** `#<N>` @ `<pr_head_sha>` merged onto `main` @ `<base_main_sha>`
- **Blast class:** `A` | `B` | `C` (Layers: `L1, L2, L3, ...`)
- **Build workflow:** `<bluefin-server-pr-N-xxxx>` -> `<registry-host>:30500/bluefin-server-image:pr-<N>` (`<digest>`)
- **Verify workflow:** `<live-verify-...>` (Secure Boot KVM, phase **`Succeeded`**, exit **`0`**)
- **Gate 0 baseline:** `<workflow-name>` (`<stable_ver>` -> `<testing_ver>`, PASS)

#### Verbatim probes (captured from pod log before GC)
- Positive: `<exact PROBE line>`
- Negative / fail-closed: `<exact PROBE line>`
- State transition: `<exact PROBE line>`
- Base invariants: `secureboot=... verity=... bless=... failed=...`

#### Gaps / Not tested
- `<exact environment or scope limits, e.g. x86_64-only host, mock HTTP server>`

<details><summary>Serial / probe tail (optional)</summary>

```text
<relevant excerpt>
```

</details>
```

A PR comment with a `Failed` workflow (even from an outer `grep` typo), missing SHAs, pod-GC'd empty logs, inferred probe lines, or missing `Gaps / Not tested` is incomplete and blocks Gate 5.
