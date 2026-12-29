kind: manual
description: |
  amdgpu_top (lean TUI + JSON build without egui) from
  Umio-Yasuno/amdgpu_top, linked against amd/libdrm-amdgpu.bst.

(@):
- include/arch.yml
- include/amdgpu-top.yml
- include/amdgpu-top-cargo.yml

build-depends:
- base/base-stack.bst
- freedesktop-sdk.bst:components/rust.bst
- freedesktop-sdk.bst:public-stacks/buildsystem-make.bst
- freedesktop-sdk.bst:components/pkg-config.bst
- amd/libdrm-amdgpu.bst

depends:
- amd/libdrm-amdgpu.bst

sources:
  (<):
  - kind: tar
    url: github:Umio-Yasuno/amdgpu_top/archive/refs/tags/v%{amdgpu-top-version}.tar.gz
    ref: '%{amdgpu-top-sha256}'

config:
  build-commands:
  - cargo build --release --frozen --offline --no-default-features --features="libdrm_link,tui,json"
  install-commands:
  - install -D -m 0755 target/release/amdgpu_top "%{install-root}%{bindir}/amdgpu_top"
  - install -D -m 0644 LICENSE "%{install-root}%{datadir}/licenses/amdgpu_top/LICENSE"
