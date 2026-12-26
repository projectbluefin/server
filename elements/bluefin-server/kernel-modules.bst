kind: manual
description: |
  Default Bluefin Server kernel (Linux 7.3 LTS) plus its modules, signed with
  our module key (files/boot-keys/linux-module-cert.key) and zstd-compressed.
  The kernel trusts the matching certificate through
  bluefin-server/keys/linux-module-cert.bst, so lockdown accepts exactly these
  modules and ones we sign later (ZFS, NVIDIA).

(@):
- include/kernel-sign.yml

build-depends:
- base/base-stack.bst
- freedesktop-sdk.bst:public-stacks/runtime-gnu.bst
- freedesktop-sdk.bst:components/findutils.bst
- freedesktop-sdk.bst:components/kmod.bst
- kernel/linux-lts.bst
- freedesktop-sdk.bst:components/openssl.bst
- freedesktop-sdk.bst:components/sign-file.bst
- freedesktop-sdk.bst:components/zstd.bst
- bluefin-server/keys/module-signing-key.bst

config:
  install-commands:
  - '%{kernel-modules-stage}'
  - '%{kernel-modules-sign}'
  - '%{kernel-modules-depmod}'
