kind: manual
description: |
  Install systemd-sysupdate transfer definitions into /usr/lib/sysupdate.d
  (x86_64 stable: releases/latest/download/, aarch64 stable:
  releases/download/stable-aarch64/). On x86_64, also generate
  /usr/lib/sysupdate-testing.d pointing at the rolling `testing` GitHub
  pre-release tag (releases/download/testing/).

build-depends:
  - base/base-stack.bst
  - freedesktop-sdk.bst:components/sed.bst

sources:
  - kind: local
    path: files/os/sysupdate.d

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
      install -d "%{install-root}/usr/lib/sysupdate.d"
      if [ "%{arch}" = "x86_64" ]; then
        install -d "%{install-root}/usr/lib/sysupdate-testing.d"
      fi
      for f in *.feature *.transfer; do
        if [ "%{arch}" = "aarch64" ]; then
          case "${f}" in
            46-amd-gpu.transfer|amd-gpu.feature|48-intel-gpu.transfer|intel-gpu.feature)
              continue
              ;;
          esac
        fi
        sed 's|^Path=https://github.com/projectbluefin/server/releases/latest/download/$|Path=%{sysupdate-stable-url}|' \
          "${f}" > "%{install-root}/usr/lib/sysupdate.d/${f}"
        chmod 0644 "%{install-root}/usr/lib/sysupdate.d/${f}"
        if [ "%{arch}" = "x86_64" ]; then
          sed 's|^Path=https://github.com/projectbluefin/server/releases/latest/download/$|Path=https://github.com/projectbluefin/server/releases/download/testing/|' \
            "${f}" > "%{install-root}/usr/lib/sysupdate-testing.d/${f}"
          chmod 0644 "%{install-root}/usr/lib/sysupdate-testing.d/${f}"
        fi
      done
