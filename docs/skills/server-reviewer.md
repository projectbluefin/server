---
name: server-reviewer
description: Review, SRE-test, repair, and land projectbluefin/server PRs into main (the testing channel) using a maintainer's Bluefin Server cluster. Use when triaging server PRs, running live Secure Boot KVM verification, fixing lab-exposed PR defects, or checking the published testing channel.
metadata:
  type: how-to
  status: stable
  last_updated: "2026-12-24"
---

# Server Reviewer — Self-Hosting SRE Gate

Maintainers use this skill on their own Bluefin Server cluster to review, test, fix, and land `projectbluefin/server` PRs into `main` (which publishes signed `:testing` pre-releases promoted weekly to `:stable`). It is a **decoupled maintainer review tool**: it does not couple to repository CI, rulesets, or Prow.

## Core vocabulary

- **Channel baseline** — the latest published signed `:testing` release and its live `stable -> testing` upgrade from `:latest` (verified against `files/os/sysupdate-keys/import-pubring.gpg`).
- **Ephemeral merge candidate** — `origin/main` merged with the PR head for that run (recording both `pr_head_sha` and `base_main_sha`).
- **Proof** — a PR comment containing: workflow name with phase **`Succeeded` (`exit 0`)**, `pr_head_sha` + `base_main_sha`, image digest/version, **verbatim `PROBE` lines captured before pod GC** (`podGC.deleteDelayDuration: 1h`), an optional `<details>` serial tail, and a `Gaps / Not tested` section. A `Failed` workflow (even from an outer `grep` typo), an empty/pod-GC'd log, metadata checks, static reads, or stale-SHA runs are **not** proof.
- **Blast class** — `A` (OS/boot/runtime/sysext), `B` (CI/scripts/harnesses), or `C` (docs-only), defined in [`server-reviewer-matrix.md`](server-reviewer-matrix.md).

## Disclosed references

- [`server-reviewer-two-axis.md`](server-reviewer-two-axis.md) — Parallel fresh-context **Standards** (repo rules, base-OS minimalism, 12 Fowler smells) and **Spec** review.
- [`server-reviewer-matrix.md`](server-reviewer-matrix.md) — 5-layer SRE test pyramid, Blast-class matrix, positive/negative/state-transition scenarios, and the PR comment proof template.
- [`server-reviewer-cluster.md`](server-reviewer-cluster.md) — Implementation-agnostic Bluefin Server cluster harness using `ghcr.io/projectbluefin/lab-runner` (zero runtime package installs), `bst-build-re`, base-OS gotchas, and merge-queue CLI commands.

---

## Ordered 7-gate procedure

Complete gates in order. A red or unverified gate blocks every gate after it.

### Gate 0 — On-demand channel baseline (before any PR batch)

Run on demand at the start of a review session (no background cron required):

1. Fetch the latest published `:latest` (`stable`) and `:testing` versions from GHCR using `oras manifest fetch`.
2. Pull both signed release sets in `ghcr.io/projectbluefin/lab-runner` (see [`server-reviewer-cluster.md`](server-reviewer-cluster.md)) and verify `SHA256SUMS.gpg` with `scripts/publish-release.sh verify` against `files/os/sysupdate-keys/import-pubring.gpg`.
3. Run `scripts/dogfood-diskless.sh <testing> --check` and `scripts/dogfood-upgrade.sh <stable> <testing>` under Secure Boot KVM.
4. If Gate 0 is red or unverified for the latest published `:testing` version, freeze merges immediately (dequeue every entry on `main`'s merge queue and disable `autoMerge` on open PRs) and fix the baseline first.

**Done when:** the current published `:testing` version has a **`Succeeded` (`exit 0`)** workflow with verbatim captured `PROBE` lines proving GPG signature verification, diskless Secure Boot boot, and `stable -> testing` live upgrade.

### Gate 1 — Triage, pin guardrails, and isolation

1. Read each PR's exact `headRefOid`, changed files, labels, reviews, check runs, and `autoMergeRequest`.
2. Respect active lockstep pins (e.g., FSDK/kernel version pins) — hold and skip PRs that alter pinned tracking behavior.
3. Check for outside-fork workflows stuck in `action_required` and active `CHANGES_REQUESTED` reviews.
4. Do all inspection, rebasing, and patching in an isolated `/tmp` clone; leave the local working tree and untracked files untouched.
5. When placing a PR on hold, perform **all four** actions together:
   - add the `hold` label
   - post `/hold`
   - remove `lgtm` (if present)
   - run `gh pr merge <N> --disable-auto`

**Done when:** target PRs are isolated in `/tmp`, pin-blocked PRs are fully held, and exact `headRefOid` + `base_main_sha` are recorded.

### Gate 2 — Parallel two-axis review

Run [`server-reviewer-two-axis.md`](server-reviewer-two-axis.md) against the ephemeral merge candidate (`origin/main` + PR head):

1. Pin `origin/main`, confirm diff is non-empty, and locate the spec source (linked issue / PR body / doc spec).
2. Spawn two parallel sub-agents with **fresh context windows**: **Standards** (repo hard rules, `CONTEXT.md`, matching skills, `elements/bluefin-server/os-base.bst` minimalism, 12 Fowler smells) and **Spec** (requirements vs implementation).
3. Report `## Standards` and `## Spec` separately — never merge or rerank across axes.
4. Run `python3 .github/scripts/docs-checks.py` on the merged result (target ≤ 300 lines per skill; 500 is the hard CI cap; split any file near the cliff before merging).
5. Assign **Blast class** (`A`, `B`, or `C`) from [`server-reviewer-matrix.md`](server-reviewer-matrix.md) and lock the PR-specific probes.

**Done when:** separate `## Standards` and `## Spec` reports, base-OS binary audit, and `docs-checks.py` results are recorded, and a Blast class + test plan are locked.

### Gate 3 — Live SRE verification (ephemeral merge candidate)

1. For Blast Class `A`, build the ephemeral merge candidate (`origin/main` + PR head) via `bst-build-re` pushing `<registry-host>:30500/bluefin-server-image:pr-<N>` (serialized on the `bst-build` semaphore; inspect live template parameters first).
2. Run the Blast-Class scenario from [`server-reviewer-matrix.md`](server-reviewer-matrix.md) inside `ghcr.io/projectbluefin/lab-runner` with `podGC.deleteDelayDuration: 1h`: every Class A PR runs **full `scripts/dogfood-install.sh`** (install + A/B update + broken rollback) **plus** the PR-specific positive/negative/state-transition probe.
3. Confirm workflow phase is **`Succeeded` (`exit 0`)**, inspect child nodes, capture **verbatim `PROBE` lines** from the pod log before GC, and verify logs contain no secrets. If a harness/grep typo caused `Failed`, fix the harness and re-run to `Succeeded` (`exit 0`).
4. Post the lightweight PR comment proof block from [`server-reviewer-matrix.md`](server-reviewer-matrix.md) (including `<details>` serial tail if useful and explicit `Gaps / Not tested`).

**Done when:** the PR comment holds verbatim `PROBE` lines from a **`Succeeded` (`exit 0`)** workflow matching the exact `pr_head_sha` and `base_main_sha`.

### Gate 4 — Repair loop

1. Classify failures first: **infrastructure** (quota, BuildBarn, registry, mirror) vs **PR defect**. Recover infra before retrying; never mask a PR failure as flaky infra.
2. For localized PR defects within scope, fix on the PR branch in `/tmp` and add a regression test matching the real constraint (e.g., minimal `PATH` without `find`/`awk`).
3. Commit with Conventional Commits, `Signed-off-by:`, AI attribution trailers, and explicit `git add <path>` staging audit (never `git add -A` or `git add .`). Push via SSH (`git@github.com:<fork-owner>/server.git`) when touching `.github/workflows/*`.
4. **Every push invalidates all prior proof and reviews.** Re-read `headRefOid`, approve pending fork CI runs if authorized, and restart at Gate 3.

**Done when:** the repair commit is pushed, a new `headRefOid` is recorded, and Gate 3 passes cleanly on that new SHA.

### Gate 5 — Admission via merge queue

`projectbluefin/server` merges **only** through GitHub's merge queue (see [`merge-queue.md`](merge-queue.md)). Never bypass rulesets or merge directly.

Verify every condition on the **exact current `headRefOid`**:
- Gate 0 is green for the current published `:testing` version.
- Gate 2 is clean (no unresolved Standards/Spec/binary/docs-budget blockers).
- Gate 3 proof is **`Succeeded` (`exit 0`)**, includes verbatim captured `PROBE` lines + `Gaps / Not tested`, and matches the current `headRefOid`.
- Every required CI check and maintainer approval is active on the current `headRefOid`.

Enqueue with `gh pr merge <N> --auto --squash`. Remember: Prow does not auto-dequeue its own entries on `/hold` — dequeue manually via GraphQL `dequeuePullRequest`.

**Done when:** the PR lands through the merge queue and its squash commit appears on `main`.

### Gate 6 — Post-merge release-signed channel proof

Whenever published `:testing` advances on `main` (from your merge group or any other merge), re-run Gate 0 against the new signed `:testing` release (`stable -> latest :testing` upgrade) before starting the next PR batch.

**Done when:** the latest signed `:testing` artifact passes Gate 0 with **`Succeeded` (`exit 0`)** and verbatim captured `PROBE` lines.

---

## Rationalizations vs reality

| Rationalization | Reality |
|---|---|
| "Attestations passed, so `:testing` is healthy." | Metadata proves packaging, not bootability. Run Gate 0 on Secure Boot KVM with `import-pubring.gpg`. |
| "Dev-key PR builds passed, so we tested `:testing`." | Dev-key builds prove a branch (L3), not the release-signed GHCR `:testing` artifact (L5). |
| "The workflow exited `1` only because of my outer `grep` typo." | Fix the harness and re-run to `Succeeded` (`exit 0`). A `Failed` workflow is never proof. |
| "The pod was GC'd after exit `0`, so assertions must have passed." | Always set `podGC.deleteDelayDuration: 1h` and capture verbatim `PROBE` lines; empty logs are never proof. |
| "Unit tests are green, so runtime scripts work." | Ubuntu CI runners ship `awk` and `find`. Base `/usr` does not. |
| "Adding `hold` stops the PR from merging." | Also run `gh pr merge <N> --disable-auto` and manually dequeue Prow entries via GraphQL. |
