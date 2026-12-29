#!/usr/bin/env bash
# Publish one Bluefin Server release set (dist/diskless/), or rehearse it.
#
#   publish-release.sh verify            DIR VERSION KEYRING [--existing] [--arch x86_64|aarch64]
#   publish-release.sh taggable          VERSION
#   publish-release.sh release           DIR VERSION [--dry-run] [--prerelease]
#   publish-release.sh oci               DIR VERSION REF [--channel TAG | --no-channel] [--plain-http] [--pull-back]
#   publish-release.sh tag-channel       VERSION REF CHANNEL [--plain-http]
#   publish-release.sh release-channel   DIR VERSION CHANNEL [--dry-run]
#   publish-release.sh verify-parity     DIR VERSION REF [--plain-http]
#   publish-release.sh promote-candidate [--soak-hours HOURS] [--release TAG] [--ref REF] [--plain-http] [--force] [--reason TEXT]
#   publish-release.sh promote-stable    VERSION REF [--keyring PATH] [--plain-http]
#
# .github/workflows/build.yml runs these same commands in the `release` job
# on main and in the `release-dry-run` job on every pull request. The dry
# run only prints the `gh release` commands, and pushes the OCI artifact to
# a throwaway local registry and pulls it back.
#
# A release publishes the top-level files of DIR: the ones SHA256SUMS lists,
# plus SHA256SUMS and SHA256SUMS.gpg, and the size report image-check
# measures (bluefin-server_<ver>.size.json, scripts/ci/image-sizes.py). That
# report is information for humans: no signature covers it and nothing on a
# node reads it. Subdirectories (efi-keys/, sysupdate-keys/) stay local.
set -euo pipefail

ARTIFACT_TYPE=application/vnd.projectbluefin.server.release.v1
TITLE_KEY=org.opencontainers.image.title
RELEASE_NOTES="$(dirname "${BASH_SOURCE[0]}")/ci/release-notes.py"

die() { echo "publish-release: $*" >&2; exit 1; }

size_report() { echo "bluefin-server_$1.size.json"; }

# Top-level regular files of DIR, sorted: exactly what a release publishes.
published_files() {
    find "$1" -mindepth 1 -maxdepth 1 -type f -printf '%f\n' | LC_ALL=C sort
}

# "<sha256> <name>" for every published file of DIR (release VERSION), from
# the verified SHA256SUMS plus the files it cannot list.
published_digests() {
    local unlisted=(SHA256SUMS SHA256SUMS.gpg)
    if [ -f "$1/$(size_report "$2")" ]; then
        unlisted+=("$(size_report "$2")")
    fi
    {
        sed -E 's/^([0-9a-f]{64}) [ *]/\1 /' "$1/SHA256SUMS"
        (cd "$1" && sha256sum "${unlisted[@]}") | sed -E 's/  / /'
    } | LC_ALL=C sort -k2
}

# retry ATTEMPTS COMMAND...: run COMMAND until it succeeds, at most ATTEMPTS
# times, waiting RETRY_DELAY seconds (default 15) times the attempt number
# in between. For network calls: a dropped connection is not a failed release.
retry() {
    local attempts="$1" n=1
    shift
    until "$@"; do
        [ "${n}" -lt "${attempts}" ] || return 1
        echo "::warning title=Retrying::${1} ${2:-} failed (attempt ${n} of ${attempts})" >&2
        sleep $(( ${RETRY_DELAY:-15} * n ))
        n=$(( n + 1 ))
    done
}

output() {
    echo "$1=$2"
    if [ -n "${GITHUB_OUTPUT:-}" ]; then
        echo "$1=$2" >> "${GITHUB_OUTPUT}"
    fi
}

check_version() {
    [[ "$1" =~ ^[0-9][0-9A-Za-z.]{0,16}$ ]] || die "invalid version: $1"
}

# `latest` never moves backwards: a re-run of an older release must not
# repoint it. True when VERSION sorts at or above CURRENT (or there is no
# CURRENT yet). sort -V orders YY.MM.<run> versions as strverscmp() does.
is_newest() {
    local ver="$1" current="$2"
    [ -z "${current}" ] || [ "$(printf '%s\n' "${current}" "${ver}" | sort -V | tail -n1)" = "${ver}" ]
}

# Published versions of REPO (without the leading v), sorted ascending under sort -V.
# When --include-prereleases is passed, include pre-releases (excluding drafts).
published_github_versions() {
    local repo="$1" flags=(--exclude-drafts --exclude-pre-releases) tags
    if [ "${2:-}" = --include-prereleases ]; then
        flags=(--exclude-drafts)
    fi
    tags="$(gh release list --repo "${repo}" "${flags[@]}" \
        --limit 1000 --json tagName --jq '.[].tagName')" \
        || die "cannot list the releases of ${repo}"
    sed -n 's/^v\([0-9]\)/\1/p' <<<"${tags}" | sort -V
}

# "published", "draft" or "none": what REPO has for the release tag TAG.
# check_version keeps TAG to characters that are safe inside the jq program.
release_state() {
    local rows
    rows="$(gh release list --repo "$1" --limit 1000 --json tagName,isDraft \
        --jq ".[] | select(.tagName == \"$2\") | if .isDraft then \"draft\" else \"published\" end")" \
        || die "cannot list the releases of $1"
    if grep -qx published <<<"${rows}"; then
        echo published
    elif grep -qx draft <<<"${rows}"; then
        echo draft
    else
        echo none
    fi
}

# The version REF:CHANNEL carries (its org.opencontainers.image.version
# annotation), or nothing when that tag does not exist yet. Other errors abort.
oci_channel_version() {
    local ref="$1" channel="$2" manifest err version
    shift 2
    err="$(mktemp)"
    if ! manifest="$(oras manifest fetch "$@" "${ref}:${channel}" 2>"${err}")"; then
        if grep -q ': not found' "${err}"; then
            rm -f "${err}"
            return 0
        fi
        cat "${err}" >&2
        rm -f "${err}"
        die "cannot read ${ref}:${channel}"
    fi
    rm -f "${err}"
    version="$(jq -r '.annotations["org.opencontainers.image.version"] // empty' <<<"${manifest}")"
    [ -n "${version}" ] || die "${ref}:${channel} has no org.opencontainers.image.version annotation"
    echo "${version}"
}

# The file names one image version ships (see the description of
# elements/oci/bluefin-server-image.bst). Each must appear exactly once;
# k0s and the NVIDIA Container Toolkit carry their own version axis.
expected_patterns() {
    local v="${1//./\\.}" arch="${2:-x86_64}"
    local uuid='[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}'
    printf '%s\n' \
        "bluefin-server_${v}\\.raw" \
        "bluefin-server_${v}_${uuid}\\.usr\\.raw" \
        "bluefin-server_${v}_${uuid}\\.usr-verity\\.raw" \
        "bluefin-server-${v}\\.efi" \
        "bluefin-server_mainline-${v}\\.efi" \
        "bluefin-server-netboot_${v}\\.efi" \
        "bluefin-server-netboot-mainline_${v}\\.efi" \
        "bluefin-server-netboot_${v}\\.esp\\.raw" \
        "bluefin-server-installer_${v}\\.raw" \
        "bluefin-server_${v}\\.spdx\\.json" \
        "zfs_${v}\\.raw\\.zst" \
        "kubestellar_${v}\\.raw\\.zst" \
        "kubeadm_${v}\\.raw\\.zst" \
        "homelab_${v}\\.raw\\.zst" \
        "argo-workflows_${v}\\.raw\\.zst" \
        "mcp_${v}\\.raw\\.zst" \
        "podman_${v}\\.raw\\.zst" \
        "docker_${v}\\.raw\\.zst" \
        "tailscale_${v}\\.raw\\.zst" \
        "netbird_${v}\\.raw\\.zst" \
        "nspawn-org_${v}\\.raw\\.zst" \
        "firmware-server-nic_${v}\\.raw\\.zst" \
        "nvidia-open-595_${v}\\.raw\\.zst" \
        "nvidia-open-620_${v}\\.raw\\.zst" \
        "k0s-[0-9][0-9A-Za-z.+-]*\\.raw\\.zst" \
        "nvidia-container-toolkit-[0-9][0-9A-Za-z.+-]*\\.raw\\.zst"
    if [ "${arch}" = x86_64 ]; then
        printf '%s\n' \
            "amd-gpu_${v}\\.raw\\.zst" \
            "intel-gpu_${v}\\.raw\\.zst"
    fi
    # The homelab Ignition templates: unversioned, so that
    # releases/latest/download/<name> always names the newest.
    local t
    for t in homelab-control-plane homelab-node homelab-k0s-control-plane homelab-k0s-node; do
        printf '%s\\.bu\n%s\\.ign\n' "${t}" "${t}"
    done
    printf '%s\\.bu\n' home-server home-server-cluster
}

cmd_verify() {
    [ $# -ge 3 ] || die "usage: verify DIR VERSION KEYRING [--existing] [--arch x86_64|aarch64]"
    local dir="$1" ver="$2" keyring="$3" existing=0 arch=x86_64
    shift 3
    while [ $# -gt 0 ]; do
        case "$1" in
            --existing) existing=1 ;;
            --arch)
                [ $# -ge 2 ] || die "--arch requires x86_64 or aarch64"
                arch="$2"
                shift ;;
            *) die "unknown option: $1" ;;
        esac
        shift
    done
    case "${arch}" in
        x86_64|aarch64) ;;
        *) die "unknown arch: ${arch} (expected x86_64 or aarch64)" ;;
    esac
    check_version "${ver}"
    [ -d "${dir}" ] || die "no such directory: ${dir}"
    local keyring_path
    keyring_path="$(realpath -e "${keyring}")" || die "no such keyring: ${keyring}"
    keyring="${keyring_path}"
    [ -f "${dir}/SHA256SUMS" ] || die "missing SHA256SUMS"
    [ -f "${dir}/SHA256SUMS.gpg" ] || die "missing SHA256SUMS.gpg"

    # The same check systemd-sysupdate and systemd-importd make on nodes.
    gpgv --keyring "${keyring}" "${dir}/SHA256SUMS.gpg" "${dir}/SHA256SUMS" \
        || die "SHA256SUMS.gpg does not verify against ${keyring}"

    local line name listed=()
    while IFS= read -r line; do
        [[ "${line}" =~ ^[0-9a-f]{64}\ [\ *]([^/]+)$ ]] \
            || die "malformed SHA256SUMS line: ${line}"
        name="${BASH_REMATCH[1]}"
        [ -f "${dir}/${name}" ] || die "listed in SHA256SUMS but missing: ${name}"
        listed+=("${name}")
    done < "${dir}/SHA256SUMS"
    [ "${#listed[@]}" -gt 0 ] || die "SHA256SUMS is empty"

    local dup
    dup="$(printf '%s\n' "${listed[@]}" | LC_ALL=C sort | uniq -d)"
    [ -z "${dup}" ] || die "listed more than once in SHA256SUMS: ${dup}"

    (cd "${dir}" && sha256sum --check --strict --quiet SHA256SUMS) \
        || die "checksum mismatch"

    # Everything a release would publish is covered by the signature, but
    # the size report, which nothing trusts.
    local report unsigned
    report="$(size_report "${ver}")"
    unsigned="$(LC_ALL=C comm -23 \
        <(published_files "${dir}" | grep -vxF -e SHA256SUMS -e SHA256SUMS.gpg -e "${report}") \
        <(printf '%s\n' "${listed[@]}" | LC_ALL=C sort))"
    [ -z "${unsigned}" ] || die "not covered by SHA256SUMS: ${unsigned//$'\n'/ }"
    if [ -f "${dir}/${report}" ]; then
        jq -e --arg v "${ver}" '.image_version == $v and (.metrics | type == "object")' \
            "${dir}/${report}" >/dev/null || die "${report} is not a size report of ${ver}"
    fi

    if [ "${existing}" = 0 ]; then
        local pattern count
        for name in "${listed[@]}"; do
            grep -qxEf <(expected_patterns "${ver}" "${arch}") <<<"${name}" \
                || die "${name} is not a file of release ${ver}"
        done
        while IFS= read -r pattern; do
            count="$(printf '%s\n' "${listed[@]}" | grep -cxE "${pattern}" || true)"
            [ "${count}" -eq 1 ] \
                || die "release ${ver} needs exactly one file matching ${pattern}, found ${count}"
        done < <(expected_patterns "${ver}" "${arch}")
    fi

    # What actions/attest needs to accept it as an SPDX SBOM.
    local sbom="${dir}/bluefin-server_${ver}.spdx.json"
    jq -e '.spdxVersion == "SPDX-2.3" and (.packages | length > 0)
        and ([.packages[].SPDXID] | length == (unique | length))
        and (.creationInfo.created | type == "string")' "${sbom}" >/dev/null \
        || die "$(basename "${sbom}") is not an SPDX 2.3 document with unique packages and a creation time"

    # Attestation subjects: every published file (sha256sum format).
    local subjects="${RUNNER_TEMP:-${TMPDIR:-/tmp}}/release-subjects-${ver}.sha256"
    published_digests "${dir}" "${ver}" | sed 's/ /  /' > "${subjects}"
    echo "release set ${ver}: ${#listed[@]} files match SHA256SUMS, signature verified"
    output subjects "${subjects}"
}

# GITHUB_TOKEN cannot create a tag (gh release create, the refs API or a git
# push) at a commit whose copy of the running workflow file differs from the
# default branch's: that needs the workflows permission, which GITHUB_TOKEN
# never has. Runs on main queue, so a merge that edits the workflow can land
# before an earlier run publishes. Its content ships with the newer run under
# that run's version; this version is skipped with a warning (publish=false)
# instead of failing with HTTP 403.
cmd_taggable() {
    [ $# -eq 1 ] || die "usage: taggable VERSION"
    local ver="$1"
    check_version "${ver}"
    [ -n "${GITHUB_WORKFLOW_REF:-}" ] || die "GITHUB_WORKFLOW_REF is not set"
    local sha="${GITHUB_SHA:-$(git rev-parse HEAD)}"
    local repo="${GITHUB_REPOSITORY:-projectbluefin/server}"
    # <owner>/<repo>/.github/workflows/<file>@<ref>
    local workflow="${GITHUB_WORKFLOW_REF%@*}"
    workflow=".github/${workflow#*/.github/}"

    local ours theirs
    ours="$(git rev-parse --verify --quiet "${sha}:${workflow}")" \
        || die "${workflow} not found at ${sha}"
    theirs="$(gh api "repos/${repo}/contents/${workflow}" --jq .sha)" \
        || die "cannot read ${workflow} on the default branch of ${repo}"
    [[ "${theirs}" =~ ^[0-9a-f]{40}$ ]] || die "unexpected blob id for ${workflow}: ${theirs}"

    if [ "${ours}" = "${theirs}" ]; then
        echo "${workflow} at ${sha} matches the default branch: v${ver} can be tagged"
        output publish true
        return
    fi
    local msg="v${ver} is not published: ${workflow} changed on the default branch after ${sha}, and GITHUB_TOKEN may not tag a commit whose running workflow differs from the default branch. The run for the newer commit publishes this content."
    echo "::warning title=Release skipped::${msg}"
    if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
        echo "${msg}" >> "${GITHUB_STEP_SUMMARY}"
    fi
    output publish false
}

cmd_release() {
    [ $# -ge 2 ] || die "usage: release DIR VERSION [--dry-run] [--prerelease] [--built-at TS] [--promoted-at TS]"
    local dir="$1" ver="$2" dry=0 prerelease=0 built_at="" promoted_at=""
    shift 2
    while [ $# -gt 0 ]; do
        case "$1" in
            --dry-run) dry=1 ;;
            --prerelease) prerelease=1 ;;
            --built-at)
                [ $# -ge 2 ] || die "--built-at requires a timestamp"
                built_at="$2"
                shift ;;
            --promoted-at)
                [ $# -ge 2 ] || die "--promoted-at requires a timestamp"
                promoted_at="$2"
                shift ;;
            *) die "unknown option: $1" ;;
        esac
        shift
    done
    check_version "${ver}"
    local sha="${GITHUB_SHA:-$(git rev-parse HEAD)}"
    local files=()
    mapfile -t files < <(published_files "${dir}" | sed "s|^|${dir%/}/|")
    [ "${#files[@]}" -gt 0 ] || die "nothing to publish in ${dir}"

    local repo="${GITHUB_REPOSITORY:-projectbluefin/server}"
    local server_url="${GITHUB_SERVER_URL:-https://github.com}"

    # GitHub's own choice of "Latest" goes by creation date, and
    # releases/latest/download/ must never step back to an older version.
    # Stable releases diff against the previous stable release; pre-releases
    # diff against the previous release of any kind (including pre-releases).
    local raw_versions versions=() newest="" prev_ver="" cand
    if [ "${prerelease}" = 1 ]; then
        raw_versions="$(published_github_versions "${repo}" --include-prereleases)"
    else
        raw_versions="$(published_github_versions "${repo}")"
    fi
    if [ -n "${raw_versions}" ]; then
        mapfile -t versions <<<"${raw_versions}"
        newest="${versions[-1]}"
        for cand in "${versions[@]}"; do
            if [ "${cand}" != "${ver}" ] && [ "$(printf '%s\n' "${cand}" "${ver}" | sort -V | tail -n1)" = "${ver}" ]; then
                prev_ver="${cand}"
            fi
        done
    fi

    # GitHub rejects --prerelease together with --latest (HTTP 422), so
    # pre-releases always pass --prerelease --latest=false.
    local latest=--latest=false publish_flags=()
    if [ "${prerelease}" = 1 ]; then
        publish_flags=(--prerelease --latest=false)
    else
        if is_newest "${ver}" "${newest}"; then
            latest=--latest
        else
            echo "::notice title=Not the latest release::v${ver} is older than v${newest}, which stays Latest"
        fi
        publish_flags=("${latest}")
    fi

    local commits_json="[]"
    local notes_args=(
        --version "${ver}"
        --sha "${sha}"
        --repo "${repo}"
        --server-url "${server_url}"
        --commits-json -
    )
    if [ -n "${prev_ver}" ]; then
        commits_json="$(gh api "repos/${repo}/compare/v${prev_ver}...${sha}" --jq '.commits' 2>/dev/null || echo '[]')"
        notes_args+=(--prev-tag "v${prev_ver}")
    fi
    if [ -n "${built_at}" ]; then
        notes_args+=(--built-at "${built_at}")
    fi
    if [ -n "${promoted_at}" ]; then
        notes_args+=(--promoted-at "${promoted_at}")
    fi

    local report
    report="$(size_report "${ver}")"
    if [ -f "${dir}/${report}" ]; then
        notes_args+=(--size-report "${dir}/${report}")
    fi

    local notes
    notes="$(python3 "${RELEASE_NOTES}" "${notes_args[@]}" <<<"${commits_json}")"

    # Nothing is visible until the last step: the release is a draft while its
    # assets upload, the uploaded assets are checked against the verified set,
    # and only then is the draft published (which is when the tag appears). A
    # version is published exactly once: a published one is never touched, and
    # a draft is only ever one an earlier, failed attempt of this job left.
    local tag="v${ver}"
    local create=(gh release create "${tag}" --repo "${repo}" --draft --target "${sha}"
        --title "Bluefin Server ${ver}" --notes "${notes}")
    local upload=(gh release upload "${tag}" --repo "${repo}" --clobber "${files[@]}")
    local publish=(gh release edit "${tag}" --repo "${repo}" --draft=false "${publish_flags[@]}")
    if [ "${dry}" = 1 ]; then
        echo "dry run, would run:"
        printf '%q ' "${create[@]}"
        echo
        printf '%q ' "${upload[@]}"
        echo
        printf '%q ' "${publish[@]}"
        echo
        return
    fi

    local state
    state="$(release_state "${repo}" "${tag}")"
    [ "${state}" != published ] || die "${tag} is already published; a version is published exactly once"
    if [ "${state}" = draft ]; then
        echo "removing the unpublished draft an earlier attempt left for ${tag}"
        gh release delete "${tag}" --repo "${repo}" --yes
    fi

    "${create[@]}"
    retry 3 "${upload[@]}" || die "uploading the assets of ${tag} failed; the draft is left unpublished"
    diff -u <(published_digests "${dir}" "${ver}") \
        <(gh release view "${tag}" --repo "${repo}" --json assets \
            --jq '.assets[] | "\(.digest | ltrimstr("sha256:")) \(.name)"' | LC_ALL=C sort -k2) \
        || die "the assets uploaded to ${tag} do not match the verified release set; the draft is left unpublished"
    retry 3 "${publish[@]}" || die "publishing ${tag} failed; the draft is left unpublished"
}

cmd_oci() {
    [ $# -ge 3 ] || die "usage: oci DIR VERSION REF [--channel TAG | --no-channel] [--plain-http] [--pull-back]"
    local dir="$1" ver="$2" ref="$3" channel=latest no_channel=0 pull_back=0 flags=()
    shift 3
    while [ $# -gt 0 ]; do
        case "$1" in
            --channel)
                [ $# -ge 2 ] || die "--channel requires a tag name"
                channel="$2"
                shift ;;
            --no-channel) no_channel=1 ;;
            --plain-http) flags+=(--plain-http) ;;
            --pull-back) pull_back=1 ;;
            *) die "unknown option: $1" ;;
        esac
        shift
    done
    check_version "${ver}"
    [[ "${channel}" =~ ^[A-Za-z0-9._-]+$ ]] || die "invalid channel tag: ${channel}"
    local source="${GITHUB_SERVER_URL:-https://github.com}/${GITHUB_REPOSITORY:-projectbluefin/server}"
    local files=()
    mapfile -t files < <(published_files "${dir}")

    local current="" tags="${ver}" newest=false
    if [ "${no_channel}" = 0 ]; then
        current="$(oci_channel_version "${ref}" "${channel}" "${flags[@]}")"
        if is_newest "${ver}" "${current}"; then
            tags="${ver},${channel}"
            newest=true
        else
            echo "::notice title=${channel} not moved::${ref}:${channel} stays at ${current}, newer than ${ver}"
        fi
    fi

    (cd "${dir}" && oras push "${flags[@]}" \
        --artifact-type "${ARTIFACT_TYPE}" \
        --annotation "org.opencontainers.image.version=${ver}" \
        --annotation "org.opencontainers.image.source=${source}" \
        --annotation "org.opencontainers.image.revision=${GITHUB_SHA:-$(git rev-parse HEAD)}" \
        "${ref}:${tags}" "${files[@]}")

    local digest channel_digest
    digest="$(oras resolve "${flags[@]}" "${ref}:${ver}")"
    if [ "${no_channel}" = 0 ] && [ "${newest}" = true ]; then
        channel_digest="$(oras resolve "${flags[@]}" "${ref}:${channel}")"
        [ "${digest}" = "${channel_digest}" ] || die "${ref}:${channel} is ${channel_digest}, not ${digest}"
    fi

    # The registry holds exactly the published files, byte for byte.
    diff -u <(published_digests "${dir}" "${ver}") \
        <(oras manifest fetch "${flags[@]}" "${ref}@${digest}" \
            | jq -r --arg k "${TITLE_KEY}" '.layers[] | "\(.digest | ltrimstr("sha256:")) \(.annotations[$k])"' \
            | LC_ALL=C sort -k2) \
        || die "${ref}@${digest} does not match ${dir}"

    if [ "${pull_back}" = 1 ]; then
        local tmp
        tmp="$(mktemp -d)"
        # shellcheck disable=SC2064
        trap "rm -rf '${tmp}'" EXIT
        oras pull "${flags[@]}" -o "${tmp}" "${ref}@${digest}"
        diff -u <(published_files "${dir}") <(published_files "${tmp}") \
            || die "pulled file list differs"
        (cd "${tmp}" && sha256sum --check --strict --quiet SHA256SUMS) \
            || die "pulled files do not match SHA256SUMS"
        cmp "${dir}/SHA256SUMS.gpg" "${tmp}/SHA256SUMS.gpg" \
            || die "pulled SHA256SUMS.gpg differs"
        echo "pulled ${ref}@${digest} back: ${#files[@]} files match"
    fi

    output name "${ref}"
    output digest "${digest}"
    output latest "${newest}"
    output channel "${channel}"
}

cmd_promote_candidate() {
    local soak_hours=48 requested="" force=0 reason="" ref="" flags=()
    while [ $# -gt 0 ]; do
        case "$1" in
            --soak-hours)
                [ $# -ge 2 ] || die "--soak-hours requires an integer"
                soak_hours="$2"
                shift ;;
            --release)
                [ $# -ge 2 ] || die "--release requires a tag"
                requested="$2"
                shift ;;
            --ref)
                [ $# -ge 2 ] || die "--ref requires an OCI reference"
                ref="$2"
                shift ;;
            --plain-http) flags+=(--plain-http) ;;
            --reason)
                [ $# -ge 2 ] || die "--reason requires text"
                reason="$2"
                shift ;;
            --force) force=1 ;;
            *) die "unknown option: $1" ;;
        esac
        shift
    done
    [[ "${reason}" != *[$'\r\n']* ]] || die "--reason must be a single line"
    if [ "${force}" = 1 ] && ! [[ "${reason}" =~ [^[:space:]] ]]; then
        die "--force requires a non-empty --reason for auditability"
    fi
    [[ "${soak_hours}" =~ ^[0-9]+$ ]] || die "invalid --soak-hours: ${soak_hours}"
    local repo="${GH_REPO:-${GITHUB_REPOSITORY:-projectbluefin/server}}"
    local owner="${repo%%/*}"
    if [ -z "${ref}" ]; then
        ref="ghcr.io/${owner,,}/bluefin-server"
    fi
    local now="${NOW_EPOCH:-$(date -u +%s)}"
    local prev
    prev="$(published_github_versions "${repo}" | tail -n1)"

    if [ "${force}" = 0 ]; then
        local hold_issues bot_issues issues blocker
        # Anyone can open an issue with any title on a public repository, so
        # the title only counts when tracking-issue.sh opened it with the
        # workflow's GITHUB_TOKEN. Labels need triage rights already. Query
        # each blocker class directly so >100 open issues never hide a hold.
        hold_issues="$(gh issue list --repo "${repo}" --state open --label promotion-hold --limit 100 --json title,labels,author)" \
            || die "cannot list open issues of ${repo}"
        bot_issues="$(gh issue list --repo "${repo}" --state open --author 'github-actions[bot]' --limit 100 --json title,labels,author)" \
            || die "cannot list open issues of ${repo}"
        issues="$(jq -s 'add' <<<"${hold_issues}"$'\n'"${bot_issues}")"
        blocker="$(jq -r '
            [ .[] | select(((.title == "Nightly build failing" or .title == "Reproducibility check failing")
                            and .author.login == "app/github-actions")
                           or any(.labels[]?; .name == "promotion-hold")) | .title ]
            | first // empty
        ' <<<"${issues}")"
        if [ -n "${blocker}" ]; then
            echo "::notice title=Promotion held::blocking issue open: ${blocker}"
            output promote false
            return 0
        fi
    fi

    local ver="" sha="" manifest manifest_ver created_epoch min_age=$(( soak_hours * 3600 ))
    if [ -n "${requested}" ]; then
        ver="${requested#v}"
        check_version "${ver}"
        manifest="$(oras manifest fetch "${flags[@]}" "${ref}:${ver}")" \
            || die "OCI artifact ${ref}:${ver} not found"
        manifest_ver="$(jq -r '.annotations["org.opencontainers.image.version"] // empty' <<<"${manifest}")"
        [ "${manifest_ver}" = "${ver}" ] \
            || die "${ref}:${ver} declares version '${manifest_ver}', expected '${ver}'"
        sha="$(jq -r '.annotations["org.opencontainers.image.revision"] // empty' <<<"${manifest}")"
        [ -n "${sha}" ] || die "${ref}:${ver} has no org.opencontainers.image.revision annotation"
    else
        local raw_tags cand
        raw_tags="$(oras repo tags "${flags[@]}" "${ref}")" \
            || die "cannot list tags of ${ref}"
        # Pick from all versioned OCI tags old enough to soak, newest first,
        # so frequent merges to main never starve promotion.
        while IFS= read -r cand; do
            [ -n "${cand}" ] || continue
            if [ "${force}" = 0 ] && [ -n "${prev}" ] && { [ "${cand}" = "${prev}" ] || ! is_newest "${cand}" "${prev}"; }; then
                break
            fi
            manifest="$(oras manifest fetch "${flags[@]}" "${ref}:${cand}" 2>/dev/null)" || continue
            manifest_ver="$(jq -r '.annotations["org.opencontainers.image.version"] // empty' <<<"${manifest}")"
            [ "${manifest_ver}" = "${cand}" ] || continue
            created_epoch="$(jq -r '(.annotations["org.opencontainers.image.created"] // empty) | if . == "" then empty else fromdateiso8601 end' <<<"${manifest}" 2>/dev/null || true)"
            [ -n "${created_epoch}" ] || continue
            if [ $(( now - created_epoch )) -ge "${min_age}" ]; then
                sha="$(jq -r '.annotations["org.opencontainers.image.revision"] // empty' <<<"${manifest}")"
                [ -n "${sha}" ] || continue
                ver="${cand}"
                break
            fi
        done < <(grep -E '^[0-9][0-9A-Za-z.]{0,16}$' <<<"${raw_tags}" | sort -Vr)
    fi

    if [ -z "${ver}" ]; then
        echo "::notice title=No eligible candidate::no OCI build has soaked for at least ${soak_hours}h"
        output promote false
        return 0
    fi
    if [ "${force}" = 0 ] && [ -n "${prev}" ] && { [ "${ver}" = "${prev}" ] || ! is_newest "${ver}" "${prev}"; }; then
        echo "::notice title=Already up to date::candidate v${ver} is not newer than stable v${prev}"
        output promote false
        return 0
    fi

    output promote true
    output tag "v${ver}"
    output version "${ver}"
    output sha "${sha}"
    output previous_tag "${prev:+v${prev}}"
    output previous_version "${prev}"
    output forced "$([ "${force}" = 1 ] && echo true || echo false)"
    output reason "${reason}"
}

# Verify that every file in DIR (downloaded from GitHub Release) matches the
# OCI manifest layers at REF:VERSION byte-for-byte.
cmd_verify_parity() {
    [ $# -ge 3 ] || die "usage: verify-parity DIR VERSION REF [--plain-http]"
    local dir="$1" ver="$2" ref="$3" flags=()
    shift 3
    while [ $# -gt 0 ]; do
        case "$1" in
            --plain-http) flags+=(--plain-http) ;;
            *) die "unknown option: $1" ;;
        esac
        shift
    done
    check_version "${ver}"
    [ -d "${dir}" ] || die "no such directory: ${dir}"
    (cd "${dir}" && sha256sum -c --quiet SHA256SUMS) \
        || die "${dir} files do not match SHA256SUMS"
    local digest manifest manifest_ver
    digest="$(oras resolve "${flags[@]}" "${ref}:${ver}")"
    manifest="$(oras manifest fetch "${flags[@]}" "${ref}@${digest}")"
    manifest_ver="$(jq -r '.annotations["org.opencontainers.image.version"] // empty' <<<"${manifest}")"
    [ "${manifest_ver}" = "${ver}" ] \
        || die "${ref}@${digest} declares version '${manifest_ver}', expected '${ver}'"
    diff -u <(published_digests "${dir}" "${ver}") \
        <(jq -r --arg k "${TITLE_KEY}" '.layers[] | "\(.digest | ltrimstr("sha256:")) \(.annotations[$k])"' <<<"${manifest}" \
            | LC_ALL=C sort -k2) \
        || die "${dir} does not match ${ref}@${digest}"
    echo "parity verified: ${dir} matches ${ref}@${digest}"
    output digest "${digest}"
}

cmd_promote_stable() {
    [ $# -ge 2 ] || die "usage: promote-stable VERSION REF [--keyring PATH] [--plain-http]"
    local ver="$1" ref="$2" keyring="files/os/sysupdate-keys/import-pubring.gpg" flags=()
    shift 2
    while [ $# -gt 0 ]; do
        case "$1" in
            --keyring)
                [ $# -ge 2 ] || die "--keyring requires a path"
                keyring="$2"
                shift ;;
            --plain-http) flags+=(--plain-http) ;;
            *) die "unknown option: $1" ;;
        esac
        shift
    done
    check_version "${ver}"
    local repo="${GH_REPO:-${GITHUB_REPOSITORY:-projectbluefin/server}}"
    local tag="v${ver}"

    local digest manifest manifest_ver sha
    digest="$(oras resolve "${flags[@]}" "${ref}:${ver}")"
    manifest="$(oras manifest fetch "${flags[@]}" "${ref}@${digest}")"
    manifest_ver="$(jq -r '.annotations["org.opencontainers.image.version"] // empty' <<<"${manifest}")"
    [ "${manifest_ver}" = "${ver}" ] \
        || die "${ref}@${digest} declares version '${manifest_ver}', expected '${ver}'"
    sha="$(jq -r '.annotations["org.opencontainers.image.revision"] // empty' <<<"${manifest}")"
    local built_at promoted_at
    built_at="$(jq -r '.annotations["org.opencontainers.image.created"] // empty' <<<"${manifest}")"
    promoted_at="${PROMOTED_AT:-$(date -u +%Y-%m-%dT%H:%M:%SZ)}"

    local state newest latest=--latest=false tmp=""
    state="$(release_state "${repo}" "${tag}")"
    newest="$(published_github_versions "${repo}" | tail -n1)"
    if is_newest "${ver}" "${newest}"; then
        latest=--latest
    fi
    if [ "${state}" = published ]; then
        if [ "${latest}" != --latest ]; then
            echo "::notice title=Not the latest release::${tag} is older than v${newest}, which stays Latest"
        fi
        local edit_args=("${tag}" --repo "${repo}" --prerelease=false "${latest}")
        local existing_body banner=""
        existing_body="$(gh release view "${tag}" --repo "${repo}" --json body --jq '.body // empty' 2>/dev/null || true)"
        # shellcheck disable=SC2016
        if [ -n "${existing_body}" ] && [[ "${existing_body}" != *'**Promoted to `stable`:**'* ]]; then
            local timeline_args=(--version "${ver}" --sha "${sha:-0000000}" --repo "${repo}" --promoted-at "${promoted_at}" --timeline-only)
            if [ -n "${built_at}" ]; then
                timeline_args+=(--built-at "${built_at}")
            fi
            banner="$(python3 "${RELEASE_NOTES}" "${timeline_args[@]}")"
            if [ -n "${banner}" ]; then
                edit_args+=(--notes "${banner}"$'\n\n'"${existing_body}")
            fi
        fi
        retry 3 gh release edit "${edit_args[@]}" \
            || die "promoting ${tag} to stable failed"
    else
        [ -n "${sha}" ] || die "${ref}@${digest} has no org.opencontainers.image.revision annotation"
        tmp="$(mktemp -d)"
        # shellcheck disable=SC2064
        trap "rm -rf '${tmp}'" EXIT RETURN
        oras pull "${flags[@]}" -o "${tmp}" "${ref}@${digest}"
        GITHUB_OUTPUT=/dev/null cmd_verify "${tmp}" "${ver}" "${keyring}" --existing
        local release_args=("${tmp}" "${ver}" --promoted-at "${promoted_at}")
        if [ -n "${built_at}" ]; then
            release_args+=(--built-at "${built_at}")
        fi
        GITHUB_SHA="${sha}" GITHUB_REPOSITORY="${repo}" cmd_release "${release_args[@]}"
    fi

    local t current tagged
    for t in stable latest; do
        current="$(oci_channel_version "${ref}" "${t}" "${flags[@]}")"
        if is_newest "${ver}" "${current}"; then
            oras tag "${flags[@]}" "${ref}@${digest}" "${t}"
            tagged="$(oras resolve "${flags[@]}" "${ref}:${t}")"
            [ "${tagged}" = "${digest}" ] || die "${ref}:${t} is ${tagged}, not ${digest}"
        else
            echo "::notice title=${t} not moved::${ref}:${t} stays at ${current}, newer than ${ver}"
        fi
    done

    output digest "${digest}"
    output latest "${latest}"
}

# Point REF:CHANNEL at REF:VERSION when VERSION is at or above the current
# channel tag. Used after updating the rolling pre-release channel so mutable
# OCI channel tags advance only after the GitHub channel assets are updated.
cmd_tag_channel() {
    [ $# -ge 3 ] || die "usage: tag-channel VERSION REF CHANNEL [--plain-http]"
    local ver="$1" ref="$2" channel="$3" flags=()
    shift 3
    while [ $# -gt 0 ]; do
        case "$1" in
            --plain-http) flags+=(--plain-http) ;;
            *) die "unknown option: $1" ;;
        esac
        shift
    done
    check_version "${ver}"
    [[ "${channel}" =~ ^[A-Za-z0-9._-]+$ ]] || die "invalid channel tag: ${channel}"
    local digest manifest_ver current tagged moved=false
    digest="$(oras resolve "${flags[@]}" "${ref}:${ver}")"
    manifest_ver="$(oras manifest fetch "${flags[@]}" "${ref}@${digest}" \
        | jq -r '.annotations["org.opencontainers.image.version"] // empty')"
    [ "${manifest_ver}" = "${ver}" ] \
        || die "${ref}@${digest} declares version '${manifest_ver}', expected '${ver}'"
    current="$(oci_channel_version "${ref}" "${channel}" "${flags[@]}")"
    if is_newest "${ver}" "${current}"; then
        oras tag "${flags[@]}" "${ref}@${digest}" "${channel}"
        tagged="$(oras resolve "${flags[@]}" "${ref}:${channel}")"
        [ "${tagged}" = "${digest}" ] || die "${ref}:${channel} is ${tagged}, not ${digest}"
        moved=true
    else
        echo "::notice title=${channel} not moved::${ref}:${channel} stays at ${current}, newer than ${ver}"
    fi
    output digest "${digest}"
    output channel "${channel}"
    output moved "${moved}"
}

# Update a rolling pre-release channel (e.g. `testing`) with DIR's assets so
# systemd-sysupdate has a fixed URL (releases/download/<channel>/). Never moves
# the git tag once the release exists (GITHUB_TOKEN cannot move tags across
# workflow edits). Uploads versioned assets first, SHA256SUMS and
# SHA256SUMS.gpg last, then deletes stale assets from earlier versions.
cmd_release_channel() {
    [ $# -ge 3 ] || die "usage: release-channel DIR VERSION CHANNEL [--dry-run]"
    local dir="$1" ver="$2" channel="$3" dry=0
    shift 3
    while [ $# -gt 0 ]; do
        case "$1" in
            --dry-run) dry=1 ;;
            *) die "unknown option: $1" ;;
        esac
        shift
    done
    check_version "${ver}"
    [[ "${channel}" =~ ^[a-z][a-z0-9-]{0,31}$ ]] || die "invalid channel: ${channel}"
    local sha="${GITHUB_SHA:-$(git rev-parse HEAD)}"
    local repo="${GITHUB_REPOSITORY:-projectbluefin/server}"

    local names=() payload_files=() manifest_files=() name
    mapfile -t names < <(published_files "${dir}")
    [ "${#names[@]}" -gt 0 ] || die "nothing to publish in ${dir}"
    for name in "${names[@]}"; do
        case "${name}" in
            SHA256SUMS|SHA256SUMS.gpg) manifest_files+=("${dir%/}/${name}") ;;
            *) payload_files+=("${dir%/}/${name}") ;;
        esac
    done
    [ "${#manifest_files[@]}" -eq 2 ] || die "${dir} must contain SHA256SUMS and SHA256SUMS.gpg"

    local state current="" existing_assets=() asset prev_body="" prev_sha=""
    state="$(release_state "${repo}" "${channel}")"
    if [ "${state}" = published ]; then
        mapfile -t existing_assets < <(
            gh release view "${channel}" --repo "${repo}" --json assets --jq '.assets[].name' \
                || die "cannot list assets of ${channel} in ${repo}"
        )
        prev_body="$(gh release view "${channel}" --repo "${repo}" --json body --jq '.body // empty' 2>/dev/null || true)"
        if [[ "${prev_body}" =~ \<!--\ channel-sha:([0-9a-f]{40})\ --\> ]]; then
            prev_sha="${BASH_REMATCH[1]}"
        elif [[ "${prev_body}" =~ \(([0-9a-f]{40})\) ]]; then
            prev_sha="${BASH_REMATCH[1]}"
        fi
        for asset in "${existing_assets[@]}"; do
            if [[ "${asset}" =~ ^bluefin-server_([0-9][0-9A-Za-z.]{0,16})\.raw$ ]]; then
                if [ -z "${current}" ] || ! is_newest "${current}" "${BASH_REMATCH[1]}"; then
                    current="${BASH_REMATCH[1]}"
                fi
            fi
        done
        if ! is_newest "${ver}" "${current}"; then
            echo "::notice title=${channel} not moved::${channel} stays at v${current}, newer than v${ver}"
            output moved false
            return 0
        fi
    fi

    local stale=()
    for asset in "${existing_assets[@]}"; do
        if ! grep -qxF "${asset}" < <(printf '%s\n' "${names[@]}"); then
            stale+=("${asset}")
        fi
    done

    local server_url="${GITHUB_SERVER_URL:-https://github.com}"
    local built_at="${BUILT_AT:-$(date -u '+%Y-%m-%d %H:%M UTC')}"
    local commits_json="[]"
    local notes_args=(
        --version "${ver}"
        --sha "${sha}"
        --repo "${repo}"
        --server-url "${server_url}"
        --intro "Rolling \`${channel}\` channel build \`${ver}\` (\`${sha:0:7}\`, built ${built_at})."
        --head-ref "${sha}"
        --commits-json -
    )
    if [ -n "${prev_sha}" ] && [ "${prev_sha}" != "${sha}" ]; then
        commits_json="$(gh api "repos/${repo}/compare/${prev_sha}...${sha}" --jq '.commits' 2>/dev/null || echo '[]')"
        notes_args+=(--prev-tag "${prev_sha}")
    fi
    local report
    report="$(size_report "${ver}")"
    if [ -f "${dir}/${report}" ]; then
        notes_args+=(--size-report "${dir}/${report}")
    fi

    local title="Bluefin Server (${channel}) — v${ver}"
    local notes
    notes="$(python3 "${RELEASE_NOTES}" "${notes_args[@]}" <<<"${commits_json}")"$'\n\n'"<!-- channel-sha:${sha} -->"
    if [ "${dry}" = 1 ]; then
        if [ "${state}" != published ]; then
            echo "gh release create ${channel} --repo ${repo} --target ${sha} --prerelease --latest=false --title \"${title}\" --notes \"${notes}\""
        else
            echo "gh release edit ${channel} --repo ${repo} --prerelease --latest=false --title \"${title}\" --notes \"${notes}\""
        fi
        echo "gh release upload ${channel} --repo ${repo} --clobber ${payload_files[*]}"
        echo "gh release upload ${channel} --repo ${repo} --clobber ${manifest_files[*]}"
        for asset in "${stale[@]}"; do
            echo "gh release delete-asset ${channel} ${asset} --repo ${repo} --yes"
        done
        output moved true
        return 0
    fi

    if [ "${state}" != published ]; then
        if [ "${state}" = draft ]; then
            retry 3 gh release delete "${channel}" --repo "${repo}" --yes
        fi
        retry 3 gh release create "${channel}" --repo "${repo}" --target "${sha}" \
            --prerelease --latest=false --title "${title}" --notes "${notes}"
    fi
    retry 3 gh release upload "${channel}" --repo "${repo}" --clobber "${payload_files[@]}"
    retry 3 gh release upload "${channel}" --repo "${repo}" --clobber "${manifest_files[@]}"
    retry 3 gh release edit "${channel}" --repo "${repo}" \
        --prerelease --latest=false --title "${title}" --notes "${notes}"
    for asset in "${stale[@]}"; do
        retry 3 gh release delete-asset "${channel}" "${asset}" --repo "${repo}" --yes
    done
    output moved true
}

sub="${1:-}"
[ $# -gt 0 ] && shift
case "${sub}" in
    verify) cmd_verify "$@" ;;
    taggable) cmd_taggable "$@" ;;
    release) cmd_release "$@" ;;
    release-channel) cmd_release_channel "$@" ;;
    oci) cmd_oci "$@" ;;
    tag-channel) cmd_tag_channel "$@" ;;
    verify-parity) cmd_verify_parity "$@" ;;
    promote-candidate) cmd_promote_candidate "$@" ;;
    promote-stable) cmd_promote_stable "$@" ;;
    *) die "usage: $0 verify|taggable|release|release-channel|oci|tag-channel|verify-parity|promote-candidate|promote-stable ..." ;;
esac
