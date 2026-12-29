kind: manual
description: |
  Install the k0s component systemd-sysupdate transfer definition.
  On an aarch64 build the Source Path= points at a release tag that does not
  exist (GitHub Releases carry only x86_64 files), so the fetch fails without
  writing anything. Remove that once ARM download sources are published.

build-depends:
  - base/base-stack.bst
  - freedesktop-sdk.bst:components/sed.bst

sources:
  - kind: local
    path: files/os/sysupdate.k0s.d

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
      install -d "%{install-root}/usr/lib/sysupdate.k0s.d"
      for f in *.transfer; do
        install -m0644 "${f}" "%{install-root}/usr/lib/sysupdate.k0s.d/${f}"
      done
      if [ -n '%{sources-sed}' ]; then
        sed -i '%{sources-sed}' "%{install-root}"/usr/lib/sysupdate.k0s.d/*.transfer
      fi
