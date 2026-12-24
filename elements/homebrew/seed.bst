kind: manual
description: |
  The Homebrew seed: /usr/share/homebrew/brew.tar.zst, a reproducible archive
  of the Homebrew/brew tree at a pinned release tag (with a local git
  repository whose origin is Homebrew/brew, so `brew update` works) and the
  portable-ruby that tag vendors, under a single top-level .linuxbrew
  directory. bluefin-homebrew-seed.service extracts it to
  /home/linuxbrew/.linuxbrew on first boot. No compiler, make or system ruby
  ships; bottles need only the base's git, curl, bash, file, zstd, tar, xz
  and gzip. Pins live in include/homebrew.yml.

(@):
- include/arch.yml
- include/homebrew.yml

build-depends:
- base/base-stack.bst
- freedesktop-sdk.bst:components/git.bst
- freedesktop-sdk.bst:components/tar.bst
- freedesktop-sdk.bst:components/zstd.bst

sources:
- kind: git_repo
  url: github:Homebrew/brew.git
  ref: "%{homebrew-version}-0-g%{homebrew-commit}"
  directory: brew
- kind: tar
  url: github:Homebrew/homebrew-portable-ruby/releases/download/%{homebrew-portable-ruby-version}/portable-ruby-%{homebrew-portable-ruby-version}.%{ruby-tag}.bottle.tar.gz
  ref: "%{ruby-sha256}"
  base-dir: portable-ruby/%{homebrew-portable-ruby-version}
  directory: ruby
- kind: local
  path: files/homebrew
  directory: files

variables:
  strip-binaries: ""
  ruby-tag: x86_64_linux
  ruby-sha256: "%{homebrew-portable-ruby-x86-64-sha256}"

(?):
- arch == "aarch64":
    variables:
      ruby-tag: arm64_linux
      ruby-sha256: "%{homebrew-portable-ruby-arm64-sha256}"

config:
  install-commands:
  - |
    set -euo pipefail
    stage=seed/.linuxbrew
    repo=$stage/Homebrew
    mkdir -p "$stage"
    mv brew "$repo"
    for d in bin sbin etc include lib opt share var/homebrew/linked Cellar; do
      mkdir -p "$stage/$d"
    done
    ln -s ../Homebrew/bin/brew "$stage/bin/brew"
    vendor=$repo/Library/Homebrew/vendor/portable-ruby
    mkdir -p "$vendor"
    mv ruby "$vendor/%{homebrew-portable-ruby-version}"
    ln -s "%{homebrew-portable-ruby-version}" "$vendor/current"
    # git_repo stages the pinned commit and trees but omits regular file
    # blobs. Restore those from the tracked files so a fetch can use the
    # pinned commit as a base for deltas.
    git -C "$repo" add --renormalize .
    git -C "$repo" checkout -q -B main
    git -C "$repo" remote remove origin 2>/dev/null || true
    git -C "$repo" remote add origin https://github.com/Homebrew/brew
    git -C "$repo" update-ref refs/remotes/origin/main HEAD
    git -C "$repo" symbolic-ref refs/remotes/origin/HEAD refs/remotes/origin/main
    git -C "$repo" tag -f "%{homebrew-version}" HEAD
    # The index caches each file's inode, ctime and mtime, and the reflogs
    # stamp the checkout above with the build time, so neither is the same
    # twice. Rebuild the index from HEAD with no stat data (git re-reads the
    # files and refreshes it on first use) and drop the reflogs.
    git -C "$repo" read-tree HEAD
    rm -rf "$repo/.git/logs"
    git -C "$repo" fsck --full --no-dangling
    mkdir -p "%{install-root}%{datadir}/homebrew"
    tar --sort=name --mtime=@1767225600 --owner=0 --group=0 --numeric-owner \
      --format=posix --pax-option=delete=atime,delete=ctime \
      -C seed -cf - .linuxbrew | zstd -19 -T1 -q -o "%{install-root}%{datadir}/homebrew/brew.tar.zst"
    install -Dm0755 files/bluefin-homebrew-seed -t "%{install-root}%{libexecdir}/"
    install -Dm0644 files/bluefin-homebrew-seed.service files/bluefin-homebrew-seed.path \
      -t "%{install-root}%{indep-libdir}/systemd/system/"
    install -Dm0644 files/80-bluefin-homebrew.preset \
      "%{install-root}%{indep-libdir}/systemd/system-preset/80-bluefin-homebrew.preset"
    install -Dm0644 files/bluefin-homebrew.tmpfiles \
      "%{install-root}%{indep-libdir}/tmpfiles.d/50-bluefin-homebrew.conf"
    install -Dm0644 files/90-bluefin-homebrew.sh \
      "%{install-root}%{indep-libdir}/bluefin/profile.d/90-bluefin-homebrew.sh"
