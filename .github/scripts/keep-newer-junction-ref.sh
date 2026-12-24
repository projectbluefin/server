#!/usr/bin/env bash
# Undo a tracked freedesktop-sdk ref that is older than the committed one.
# track-junctions.yml runs this right after `bst source track`.
#
# `track:` is a tag glob, so tracking resolves to the newest point-release tag.
# When the committed pin is ahead of that tag (26.08.6-122 against 26.08.6-0),
# the result is a rollback. Restoring the file leaves propose-pr.sh nothing to
# propose; the next point release (26.08.7-0) sorts higher and goes through.
#
# Refs are `freedesktop-sdk-X.Y.Z-N-g<sha>`: point release, then the number of
# commits since its tag. A ref in any other form stops the run, because its
# order is unknown.
set -euo pipefail

junction=elements/freedesktop-sdk.bst

die() { echo "keep-newer-junction-ref: $*" >&2; exit 1; }

# Print "X.Y.Z-N" from the junction file on stdin.
position() {
    local ref
    ref="$(awk '/^[[:space:]]*ref:/ && !seen { print $2; seen = 1 }')"
    [[ "${ref}" =~ ^freedesktop-sdk-([0-9]+\.[0-9]+\.[0-9]+-[0-9]+)-g[0-9a-f]+$ ]] \
        || die "cannot order the $1 ref '${ref}'"
    echo "${BASH_REMATCH[1]}"
}

pinned="$(git show "HEAD:${junction}" | position committed)"
tracked="$(position tracked < "${junction}")"

if [ "${tracked}" != "${pinned}" ] \
    && [ "$(printf '%s\n' "${pinned}" "${tracked}" | sort -V | tail -n 1)" = "${pinned}" ]; then
    git checkout --quiet HEAD -- "${junction}"
    echo "::notice::Keeping freedesktop-sdk ${pinned}: upstream resolved to the older ${tracked}."
fi
