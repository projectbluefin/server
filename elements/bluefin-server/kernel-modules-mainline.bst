kind: manual
description: |
  Opt-in mainline kernel (freedesktop-sdk's current stable kernel) plus its
  modules, signed with our module key (files/boot-keys/linux-module-cert.key)
  and zstd-compressed. The kernel trusts the matching certificate through the
  linux-module-cert override, so lockdown accepts these modules. Shipped
  alongside the default LTS modules in /usr/lib/modules/<kver>/ for the opt-in
  kernel-mainline UKIs.

(@):
- include/kernel-sign.yml

build-depends:
- base/base-stack.bst
- freedesktop-sdk.bst:public-stacks/runtime-gnu.bst
- freedesktop-sdk.bst:components/findutils.bst
- freedesktop-sdk.bst:components/kmod.bst
- freedesktop-sdk.bst:components/linux.bst
- freedesktop-sdk.bst:components/openssl.bst
- freedesktop-sdk.bst:components/sign-file.bst
- freedesktop-sdk.bst:components/zstd.bst
- bluefin-server/keys/module-signing-key.bst

config:
  install-commands:
  - '%{kernel-modules-stage}'
  - '%{kernel-modules-sign}'
  - '%{kernel-modules-depmod}'
