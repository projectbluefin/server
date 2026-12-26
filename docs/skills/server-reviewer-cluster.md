---
name: server-reviewer-cluster
description: Self-hosting Bluefin Server lab cluster harness for server-reviewer using ghcr.io/projectbluefin/lab-runner (zero runtime package installs), bst-build-re, base-OS gotchas, and merge-queue CLI commands.
metadata:
  type: reference
  status: stable
  last_updated: "2026-12-24"
---

# Server Reviewer — Bluefin Server Cluster Harness

Reference for [`server-reviewer.md`](server-reviewer.md). Written generically for any maintainer's Bluefin Server + Argo Workflows lab cluster.

---

## Cluster guardrails

- **CLI-only access:** use `kubectl`, `argo`, `skopeo`, `oras`, and `gh`. Never SSH into cluster nodes.
- **ArgoCD owns WorkflowTemplates:** never `kubectl apply` managed WorkflowTemplates. Submit ad-hoc `Workflow` objects with `metadata.generateName`, `activeDeadlineSeconds`, `ttlStrategy`, and **`podGC: { strategy: OnWorkflowCompletion, deleteDelayDuration: 1h }`** so succeeded pods survive long enough to capture verbatim `PROBE` lines.
- **Resource declarations:** every container declares requests **and** limits for `cpu`, `memory`, AND `ephemeral-storage`.
- **Serialized BuildStream builds:** `bst-build-re` shares the `bst-build` semaphore. Always inspect child nodes for hidden failures.
- **Zero runtime package installs:** run Secure Boot KVM tests directly in `ghcr.io/projectbluefin/lab-runner` (which ships headless KVM+slirp QEMU, FSDK Secure Boot OVMF under `/usr/share/ovmf/`, `oras`, `gpgv`, `objcopy`, `sfdisk`, `mtools`, `mkfs.vfat`, `mkfs.ext4`, `zstd`, `skopeo`, `git`, `curl`, `jq`, and `python3`).

---

## Building an ephemeral merge candidate (`bst-build-re`)

Inspect live parameters before submitting:

```bash
kubectl -n argo get workflowtemplate bluefin-server-build-pipeline \
  -o jsonpath='{.spec.arguments.parameters}'
```

Submit `bluefin-server-pr-<N>-` building the PR's merge candidate (`refs/pull/<N>/merge`, or a local merge of `origin/main` + PR head) and pushing `<registry-host>:30500/bluefin-server-image:pr-<N>`. Record the workflow name, `pr_head_sha`, `base_main_sha`, and OCI digest.

---

## Ad-hoc Secure Boot KVM workflow (`lab-runner`)

Use one single-container workflow for both Gate 0/6 (GHCR `:latest` + `:testing`) and Gate 3 (local registry `pr-<N>`):

```yaml
apiVersion: argoproj.io/v1alpha1
kind: Workflow
metadata:
  generateName: live-verify-testing-channel-
  namespace: argo
spec:
  entrypoint: verify
  activeDeadlineSeconds: 3600
  podGC:
    strategy: OnWorkflowCompletion
    deleteDelayDuration: 1h
  ttlStrategy:
    secondsAfterCompletion: 3600
    secondsAfterFailure: 7200
  templates:
    - name: verify
      container:
        image: ghcr.io/projectbluefin/lab-runner:26.08
        command: [bash, -c]
        args:
          - |
            set -euo pipefail
            git clone --depth 1 --branch main https://github.com/projectbluefin/server.git /work/server
            cd /work/server
            export OVMF_CODE=/usr/share/ovmf/OVMF_CODE.fd
            export OVMF_CODE_INSECURE=/usr/share/ovmf/OVMF_CODE.fd
            export OVMF_VARS=/usr/share/ovmf/OVMF_VARS.fd

            # Gate 0 / 6: pull signed releases directly from GHCR via ORAS
            stable_ver="$(oras manifest fetch ghcr.io/projectbluefin/bluefin-server:latest | jq -r '.annotations["org.opencontainers.image.version"]')"
            testing_ver="$(oras manifest fetch ghcr.io/projectbluefin/bluefin-server:testing | jq -r '.annotations["org.opencontainers.image.version"]')"
            mkdir -p /work/dist/stable /work/dist/testing
            oras pull -o /work/dist/stable ghcr.io/projectbluefin/bluefin-server:latest
            oras pull -o /work/dist/testing ghcr.io/projectbluefin/bluefin-server:testing
            bash scripts/publish-release.sh verify /work/dist/stable "${stable_ver}" files/os/sysupdate-keys/import-pubring.gpg --existing
            bash scripts/publish-release.sh verify /work/dist/testing "${testing_ver}" files/os/sysupdate-keys/import-pubring.gpg
            bash scripts/dogfood-diskless.sh /work/dist/testing --check
            DOGFOOD_STATE=/work/upgrade-state bash scripts/dogfood-upgrade.sh /work/dist/stable /work/dist/testing
        securityContext:
          privileged: true
          runAsUser: 0
        volumeMounts:
          - name: dev
            mountPath: /dev
          - name: work
            mountPath: /work
        resources:
          requests:
            cpu: "4"
            memory: "8Gi"
            ephemeral-storage: "40Gi"
          limits:
            cpu: "8"
            memory: "12Gi"
            ephemeral-storage: "60Gi"
      volumes:
        - name: dev
          hostPath:
            path: /dev
        - name: work
          emptyDir: {}
```

For Gate 3 (Blast Class A PRs), replace the GHCR pull with the local registry tarball pull below, then run `DOGFOOD_STATE=/work/install-state bash scripts/dogfood-install.sh "${dist}"` (plus the PR-specific probe).

---

## Base-OS & harness gotchas

- **Guest probes:** base `/usr` ships POSIX `sh`, `sed`, and `grep` — NOT `awk` or `find` (`findutils`).
- **Sysext filenames:** `systemd-sysext merge` matches release version; place test sysexts at `/var/lib/extensions/<name>_<IMAGE_VERSION>.raw`, not `<name>.raw`.
- **`sshd -T`:** `sshd` ships disabled with no host keys. Generate a temporary key and run `sshd -T -h <tmpkey>`; match case-insensitively.
- **`objcopy` initrd extraction:** run `objcopy --dump-section .initrd=/work/initrd.raw "${uki}"` without `/dev/null`.
- **Local registry vs GHCR pulls:** GHCR releases are multi-layer ORAS artifacts (`oras pull`). `bst-build-re` pushes a single-layer `tar+gzip` image without `org.opencontainers.image.title`; extract it with:
  ```bash
  oras copy --from-plain-http <registry-host>:30500/bluefin-server-image:pr-<N> --to-oci-layout /work/oci:pr-<N>
  layer="$(oras manifest fetch --oci-layout /work/oci:pr-<N> | jq -r '.layers[0].digest' | cut -d: -f2)"
  tar -xzf "/work/oci/blobs/sha256/${layer}" -C /work/raw
  ```
- **Unattended `systemd-sysinstall`:** plaintext `.cred` files in ESP `/loader/credentials/` are not applied for unattended installs.

---

## Merge-queue & fork CLI commands

```bash
# List merge queue entries (with PR node IDs)
gh api graphql -f query='{ repository(owner:"projectbluefin", name:"server") { mergeQueue(branch:"main") { entries(first:20) { nodes { position state pullRequest { id number title } } } } } }'

# Dequeue a PR manually (Prow does not auto-dequeue its own entries)
gh api graphql -f query='mutation { dequeuePullRequest(input: {id: "<PR_NODE_ID>"}) { mergeQueueEntry { id } } }'

# Disable native GitHub auto-merge (required whenever holding a PR)
gh pr merge <N> --disable-auto

# List workflow runs waiting for outside-fork approval
gh api 'repos/projectbluefin/server/actions/runs?status=action_required&per_page=20' \
  --jq '.workflow_runs[] | "\(.id) \(.name) head=\(.head_sha[0:8]) branch=\(.head_branch) actor=\(.actor.login)"'

# Push PR repair commits touching .github/workflows/* over SSH (gh OAuth lacks workflow scope)
git push git@github.com:<fork-owner>/server.git <branch>
```
