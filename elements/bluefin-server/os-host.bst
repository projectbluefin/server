kind: manual
description: |
  bluefin-host: the base OS's private non-interactive runtime helpers in one
  static Go binary at /usr/libexec/bluefin-host (files/homelab/cluster/cmd/bluefin-host,
  standard library only, no cgo). Nothing is installed in /usr/bin. Each
  helper keeps its path as a symlink, /usr/libexec/bluefin-<name> -> bluefin-host:
  - update path: bluefin-update-pending, bluefin-boot-deadline,
    bluefin-sysext-fetch, bluefin-boot-origin;
  - first boot: bluefin-hostname, bluefin-firstboot-credentials;
  - bluefin-sysext-modules, which module sysexts' load units run.
  Unit drop-ins call `/usr/libexec/bluefin-host kube-interlock`, `kured-flag`,
  and `mask-uki-transfer` directly.

  Runtime tools it runs (os-base.bst): systemctl, journalctl, bootctl,
  systemd-analyze, systemd-sysupdate, systemd-sysext, systemd-bless-boot,
  gpgv, depmod, modprobe.

  `go vet` and the helpers' tests run in-element.

build-depends:
- base/base-stack.bst
- freedesktop-sdk.bst:components/go.bst

sources:
- kind: local
  path: files/homelab/cluster

environment:
  GOROOT: "%{libdir}/go"
  GOTOOLCHAIN: local
  GOPROXY: "off"
  GOFLAGS: -mod=vendor -trimpath -buildvcs=false
  CGO_ENABLED: "0"

variables:
  # -s -w below already drops the symbol tables.
  strip-binaries: ""

config:
  build-commands:
  - |
    set -eu
    export GOPATH="${PWD}/.gopath" GOCACHE="${PWD}/.gocache"
    go vet ./cmd/bluefin-host/... ./internal/host/...
    go test ./cmd/bluefin-host/... ./internal/host/...
    go build -ldflags "-s -w" -o bluefin-host ./cmd/bluefin-host

  install-commands:
  - |
    set -eu
    install -D -m 0755 bluefin-host "%{install-root}/usr/libexec/bluefin-host"
    for helper in boot-deadline boot-origin firstboot-credentials hostname \
        sysext-fetch sysext-modules update-pending; do
      ln -s bluefin-host "%{install-root}/usr/libexec/bluefin-${helper}"
    done
