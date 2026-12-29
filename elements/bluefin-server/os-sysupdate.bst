kind: manual
description: |
  Install systemd-sysupdate transfer definitions into /usr/lib/sysupdate.d
  (stable: releases/latest/download/) and generate /usr/lib/sysupdate-testing.d
  pointing at the rolling `testing` GitHub pre-release tag
  (releases/download/testing/).

  GitHub Releases carry only x86_64 files, under names with no architecture.
  On an aarch64 build every Source Path= points at a release tag that does not
  exist, so updatectl and systemd-sysupdate fail without writing anything.
  Remove the aarch64 branch once ARM download sources are published.

build-depends:
  - base/base-stack.bst
  - freedesktop-sdk.bst:components/sed.bst

sources:
  - kind: local
    path: files/os/sysupdate.d

variables:
  strip-binaries: ""
  arm-unavailable-url: "https://github.com/projectbluefin/server/releases/download/aarch64-unavailable/"
  (?):
    - arch == "aarch64":
        sources-sed: "s|^Path=https://github.com/projectbluefin/server/releases/[^ ]*$|Path=%{arm-unavailable-url}|"
    - arch != "aarch64":
        sources-sed: ""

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
      if [ -n '%{sources-sed}' ]; then
        sed -i '%{sources-sed}' \
          "%{install-root}"/usr/lib/sysupdate.d/*.transfer \
          "%{install-root}"/usr/lib/sysupdate-testing.d/*.transfer
      fi
