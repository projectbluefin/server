kind: manual
description: |
  Install systemd-sysupdate transfer definitions into /usr/lib/sysupdate.d
  (stable: releases/latest/download/) and generate /usr/lib/sysupdate-testing.d
  pointing at the rolling `testing` GitHub pre-release tag
  (releases/download/testing/).

build-depends:
  - base/base-stack.bst
  - freedesktop-sdk.bst:components/sed.bst

sources:
  - kind: local
    path: files/os/sysupdate.d

variables:
  strip-binaries: ""

config:
  install-commands:
    - |
      set -eu
      install -d "%{install-root}/usr/lib/sysupdate.d" "%{install-root}/usr/lib/sysupdate-testing.d"
      for f in *.feature *.transfer; do
        install -m0644 "${f}" "%{install-root}/usr/lib/sysupdate.d/${f}"
        sed 's|^Path=https://github.com/projectbluefin/server/releases/latest/download/$|Path=https://github.com/projectbluefin/server/releases/download/testing/|' \
          "${f}" > "%{install-root}/usr/lib/sysupdate-testing.d/${f}"
      done
