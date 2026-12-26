kind: import
description: |
  Blacklist amdgpu from udev autoload on the base image; the opt-in amdgpu
  firmware sysext loads it explicitly after /usr/lib/firmware/amdgpu merges.

sources:
  - kind: local
    path: files/os/modprobe.d

config:
  target: /usr/lib/modprobe.d
