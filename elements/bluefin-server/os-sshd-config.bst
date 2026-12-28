kind: manual
description: |
  sshd configuration. The main sshd_config includes
  /etc/ssh/sshd_config.d/*.conf, and the vendor drop-in installs directly
  into the factory /etc/ssh/sshd_config.d/ so new installs and diskless
  boots get UsePAM yes and key-only defaults without a boot-time migration
  helper.

build-depends:
  - base/base-stack.bst

sources:
  - kind: local
    path: files/os/ssh
    directory: ssh-src
  - kind: local
    path: files/os/sshd_config.d
    directory: dropin-src

variables:
  strip-binaries: ""

config:
  install-commands:
    - |
      set -eu
      install -Dm0644 ssh-src/sshd_config "%{install-root}/etc/ssh/sshd_config"
      install -Dm0644 dropin-src/*.conf -t "%{install-root}/etc/ssh/sshd_config.d/"
