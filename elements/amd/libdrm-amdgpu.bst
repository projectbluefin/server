kind: manual
description: |
  libdrm built with -Damdgpu=enabled for amd-smi and the amd-gpu sysext.
  FSDK's components/libdrm.bst disables amdgpu support (-Damdgpu=disabled),
  so we build libdrm 2.4.134 locally here without modifying the FSDK junction.

(@):
- include/arch.yml
- include/amd-smi.yml

build-depends:
- base/base-stack.bst
- freedesktop-sdk.bst:public-stacks/buildsystem-meson.bst
- freedesktop-sdk.bst:components/xorg-lib-pciaccess.bst

sources:
- kind: tar
  url: freedesktop_dri:libdrm/libdrm-%{libdrm-amdgpu-version}.tar.xz
  ref: '%{libdrm-amdgpu-sha256}'

config:
  configure-commands:
  - |
    meson setup _build \
      --prefix=%{prefix} \
      --libdir=%{libdir} \
      --buildtype=release \
      -Dintel=disabled \
      -Dradeon=disabled \
      -Damdgpu=enabled \
      -Dnouveau=disabled \
      -Dvmwgfx=disabled \
      -Domap=disabled \
      -Dexynos=disabled \
      -Dfreedreno=disabled \
      -Dtegra=disabled \
      -Dvc4=disabled \
      -Detnaviv=disabled \
      -Dcairo-tests=disabled \
      -Dvalgrind=disabled \
      -Dudev=false
  build-commands:
  - meson compile -C _build -j %{max-jobs}
  install-commands:
  - DESTDIR="%{install-root}" meson install -C _build
