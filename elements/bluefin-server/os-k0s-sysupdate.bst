kind: manual
description: |
  Install the k0s component systemd-sysupdate transfer definition into
  /usr/lib/sysupdate.k0s.d, rewriting the source URL for the build
  architecture (x86_64: releases/latest/download/, aarch64:
  releases/download/stable-aarch64/).

build-depends:
  - base/base-stack.bst
  - freedesktop-sdk.bst:components/sed.bst

sources:
  - kind: local
    path: files/os/sysupdate.k0s.d

variables:
  strip-binaries: ""
  sysupdate-stable-url: "https://github.com/projectbluefin/server/releases/latest/download/"
  (?):
    - arch == "aarch64":
        sysupdate-stable-url: "https://github.com/projectbluefin/server/releases/download/stable-aarch64/"

config:
  install-commands:
    - |
      set -eu
      install -d "%{install-root}/usr/lib/sysupdate.k0s.d"
      sed 's|^Path=https://github.com/projectbluefin/server/releases/latest/download/$|Path=%{sysupdate-stable-url}|' \
        70-k0s.transfer > "%{install-root}/usr/lib/sysupdate.k0s.d/70-k0s.transfer"
      chmod 0644 "%{install-root}/usr/lib/sysupdate.k0s.d/70-k0s.transfer"
