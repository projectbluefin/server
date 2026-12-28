kind: manual
description: |
  AMD Container Toolkit (amd-ctk + amd-container-runtime) from
  ROCm/container-toolkit for Podman and containerd/k3s GPU passthrough via CDI
  (/run/cdi/amd.json).

(@):
- include/arch.yml
- include/amd-ctk.yml
- include/amd-ctk-modules.yml

build-depends:
- base/base-stack.bst
- freedesktop-sdk.bst:components/go.bst

sources:
  (<):
  - kind: tar
    url: github:ROCm/container-toolkit/archive/refs/tags/v%{amd-ctk-version}.tar.gz
    ref: '%{amd-ctk-sha256}'
  - kind: local
    path: files/amd-gpu/amd-ctk-modules.txt

environment:
  GOROOT: "%{libdir}/go"
  GOARCH: "%{go-arch}"
  CGO_ENABLED: "0"
  GOPROXY: "off"
  GOTOOLCHAIN: "local"

variables:
  strip-binaries: ""

config:
  build-commands:
  - |
    set -euo pipefail
    export GOPATH="${PWD}/.gopath" GOCACHE="${PWD}/.gocache"
    mkdir -p vendor
    mv -vf amd-ctk-modules.txt vendor/modules.txt
    go build -mod=vendor -trimpath -buildvcs=false \
      -ldflags="-s -w -X main.Version=v%{amd-ctk-version}" \
      -o bin/amd-ctk ./cmd/amd-ctk
    go build -mod=vendor -trimpath -buildvcs=false \
      -ldflags="-s -w -X main.Version=v%{amd-ctk-version}" \
      -o bin/amd-container-runtime ./cmd/container-runtime
  install-commands:
  - install -D -m 0755 bin/amd-ctk "%{install-root}%{bindir}/amd-ctk"
  - install -D -m 0755 bin/amd-container-runtime "%{install-root}%{bindir}/amd-container-runtime"
  - install -D -m 0644 LICENSE "%{install-root}%{datadir}/licenses/amd-ctk/LICENSE"
