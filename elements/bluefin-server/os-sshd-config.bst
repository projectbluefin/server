kind: manual
description: |
  sshd configuration. The main sshd_config, which only includes
  /etc/ssh/sshd_config.d/*.conf, goes to the factory /etc. The vendor
  drop-in goes to /usr/lib/bluefin/sshd_config.d:
  bluefin-migrate-etc-vendor (os-host.bst) copies it into
  /etc/ssh/sshd_config.d as a regular file and refreshes that copy every
  boot while it is still a version an image shipped. A disk install keeps
  /etc across A/B updates, so a factory copy would stay at the version the
  node first booted; a link would follow /usr but dangle in the persistent
  /etc after a fallback to the previous UKI, whose /usr has no
  /usr/lib/bluefin, and sshd would refuse to start. An operator's own file
  of that name is left alone.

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
      install -Dm0644 dropin-src/*.conf -t "%{install-root}/usr/lib/bluefin/sshd_config.d/"
