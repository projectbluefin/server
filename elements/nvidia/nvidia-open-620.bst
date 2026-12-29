kind: manual
description: |
  NVIDIA driver branch 620 (LTSB): the open kernel modules built from
  the .run's kernel-open/ tree against the LTS kernel (kernel/linux-lts.bst), unsigned, plus the
  headless userspace, GSP firmware and license. Recipe:
  include/nvidia-driver.yml; version and sha256: include/nvidia.yml.

  No runtime `depends:`: nvidia/nvidia-open-620-signed.bst stages this
  artifact at a private location.

(@):
- include/nvidia.yml
- include/nvidia-driver.yml

build-depends:
- base/base-stack.bst
- freedesktop-sdk.bst:public-stacks/buildsystem-make.bst
- kernel/linux-lts.bst
- freedesktop-sdk.bst:components/elfutils.bst
- freedesktop-sdk.bst:components/kmod.bst
- freedesktop-sdk.bst:components/tar.bst
- freedesktop-sdk.bst:components/zstd.bst

sources:
- kind: remote
  url: nvidia_download:XFree86/Linux-x86_64/%{nvidia-version}/NVIDIA-Linux-x86_64-%{nvidia-version}.run
  ref: "%{nvidia-open-620-x86-64-sha256}"

(?):
- arch == "aarch64":
    sources:
    - kind: remote
      url: nvidia_download:XFree86/Linux-aarch64/%{nvidia-version}/NVIDIA-Linux-aarch64-%{nvidia-version}.run
      ref: "%{nvidia-open-620-arm64-sha256}"
    variables:
      # The arm64 libnvidia-eglcore, libnvidia-glcore and libnvidia-glsi link
      # against it; the x86_64 and 595 builds do not need it.
      nvidia-extra-libs: libnvidia-rmapi-tegra

variables:
  nvidia-flavour: nvidia-open-620
  nvidia-version: "%{nvidia-open-620-version}"

config:
  build-commands:
  - "%{nvidia-driver-build}"
  install-commands:
  - "%{nvidia-driver-install}"
