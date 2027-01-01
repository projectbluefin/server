kind: script
description: |
  Minimal image set for throwaway CI update-test builds (1.<run>.1 / 1.<run>.2).
  Builds only the artifacts consumed by boot-test's update, rollback, and
  unsigned-config refusal checks: usr/usr-verity partitions, LTS disk and
  netboot UKIs, the OS DDI, the netboot ESP, the ZFS and NVIDIA sysexts, and
  signed SHA256SUMS(.gpg). Never published; releases build
  oci/bluefin-server-image.bst.

(@):
- include/image.yml

build-depends:
- base/base-stack.bst
- freedesktop-sdk.bst:public-stacks/runtime-gnu.bst
- freedesktop-sdk.bst:components/dosfstools.bst
- freedesktop-sdk.bst:components/findutils.bst
- freedesktop-sdk.bst:components/gzip.bst
- freedesktop-sdk.bst:components/mtools.bst
- freedesktop-sdk.bst:components/sed.bst
- freedesktop-sdk.bst:components/systemd.bst
- freedesktop-sdk.bst:components/gnupg.bst
- bluefin-server/keys/image-signing-keys.bst
- filename: oci/bluefin-server-usr.bst
  config:
    location: /usr-image
- filename: oci/bluefin-server-boot.bst
  config:
    location: /boot-out
- filename: bluefin-server/os-sd-boot-signed.bst
  config:
    location: /sd-boot
- filename: oci/zfs-sysext.bst
  config:
    location: /sysext/zfs
- filename: oci/nvidia-open-595-sysext.bst
  config:
    location: /sysext/nvidia-open-595
- filename: oci/nvidia-container-toolkit-sysext.bst
  config:
    location: /sysext/nvidia-container-toolkit

variables:
  image-name: bluefin-server_%{image-version}
  netboot-name: bluefin-server-netboot_%{image-version}
  disk-uki: bluefin-server-%{image-version}.efi
  efi-arch: x64
  (?):
  - arch == "aarch64":
      efi-arch: aa64

environment:
  SYSTEMD_REPART_MKFS_OPTIONS_VFAT: --invariant

config:
  commands:
  - mkdir -p /tmp /var/tmp

  - |
    set -eu
    h="$(cat /usr-image/%{image-name}.usrhash)"
    uuid() { printf '%s-%s-%s-%s-%s' "${1:0:8}" "${1:8:4}" "${1:12:4}" "${1:16:4}" "${1:20:12}"; }
    uuid "${h:0:32}" > /tmp/usr.uuid
    uuid "${h:32:32}" > /tmp/usr-verity.uuid
    out="%{install-root}"
    cp /usr-image/%{image-name}.usr.raw "${out}/bluefin-server_%{image-version}_$(cat /tmp/usr.uuid).usr.raw"
    cp /usr-image/%{image-name}.usr-verity.raw "${out}/bluefin-server_%{image-version}_$(cat /tmp/usr-verity.uuid).usr-verity.raw"
    cp /boot-out/%{disk-uki} /boot-out/%{netboot-name}.efi "${out}/"
    cp -r /boot-out/efi-keys "${out}/"

  - |
    set -eu
    esp=/tmp/ddi-esp
    install -Dm644 /boot-out/%{disk-uki} "${esp}/EFI/Linux/%{disk-uki}"
    install -Dm644 -t "${esp}/bluefin/repart.d" /boot-out/repart.d/*.conf
    sed -i 's|^CopyBlocks=auto|CopyBlocks=/dev/disk/by-loop-ref/rootdisk.raw-part1|' "${esp}/bluefin/repart.d/20-usr-a.conf"
    sed -i 's|^CopyBlocks=auto|CopyBlocks=/dev/disk/by-loop-ref/rootdisk.raw-part2|' "${esp}/bluefin/repart.d/21-usr-verity-a.conf"
    grep -q '^CopyBlocks=/dev/disk/by-loop-ref/rootdisk.raw-part1$' "${esp}/bluefin/repart.d/20-usr-a.conf"
    grep -q '^CopyBlocks=/dev/disk/by-loop-ref/rootdisk.raw-part2$' "${esp}/bluefin/repart.d/21-usr-verity-a.conf"
    d=/tmp/ddi.repart.d
    mkdir -p "${d}"
    printf '[Partition]\nType=usr\nLabel=bluefin_usr_%{image-version}\nUUID=%s\nCopyBlocks=/usr-image/%{image-name}.usr.raw\n' "$(cat /tmp/usr.uuid)" > "${d}/10-usr.conf"
    printf '[Partition]\nType=usr-verity\nLabel=bluefin_usr_verity_%{image-version}\nUUID=%s\nCopyBlocks=/usr-image/%{image-name}.usr-verity.raw\n' "$(cat /tmp/usr-verity.uuid)" > "${d}/20-usr-verity.conf"
    printf '[Partition]\nType=esp\nFormat=vfat\nCopyFiles=%s:/\nSizeMinBytes=128M\nSizeMaxBytes=128M\n' "${esp}" > "${d}/30-esp.conf"
    find "${esp}" -exec touch -h -d "@${SOURCE_DATE_EPOCH}" {} +
    systemd-repart --empty=create --size=auto --offline=yes --dry-run=no \
      --seed=6f1b0fe2-3c2a-4f2e-9f0a-b1e5e7a5e003 \
      --definitions="${d}" "%{install-root}/%{image-name}.raw"

  - |
    set -eu
    esp=/tmp/netboot-esp
    sdboot=/sd-boot/usr/lib/systemd/boot/efi/systemd-boot%{efi-arch}.efi.signed
    arch_upper="$(echo '%{efi-arch}' | tr a-z A-Z)"
    install -Dm644 "${sdboot}" "${esp}/EFI/BOOT/BOOT${arch_upper}.EFI"
    install -Dm644 "${sdboot}" "${esp}/EFI/systemd/systemd-boot%{efi-arch}.efi"
    install -Dm644 /boot-out/%{netboot-name}.efi "${esp}/EFI/Linux/%{netboot-name}.efi"
    install -Dm644 -t "${esp}/loader/keys/auto" /boot-out/efi-keys/*.auth
    mkdir -p "${esp}/loader/credentials"
    printf 'timeout 3\nconsole-mode keep\nsecure-boot-enroll if-safe\n' > "${esp}/loader/loader.conf"
    d=/tmp/netboot.repart.d
    mkdir -p "${d}"
    printf '[Partition]\nType=esp\nFormat=vfat\nCopyFiles=%s:/\nSizeMinBytes=160M\n' "${esp}" > "${d}/10-esp.conf"
    find "${esp}" -exec touch -h -d "@${SOURCE_DATE_EPOCH}" {} +
    systemd-repart --empty=create --size=auto --offline=yes --dry-run=no \
      --seed=6f1b0fe2-3c2a-4f2e-9f0a-b1e5e7a5e002 \
      --definitions="${d}" "%{install-root}/%{netboot-name}.esp.raw"

  - |
    set -eu
    cp /sysext/zfs/zfs_%{image-version}.raw.zst \
       /sysext/nvidia-open-595/nvidia-open-595_%{image-version}.raw.zst \
       /sysext/nvidia-container-toolkit/nvidia-container-toolkit-*.raw.zst "%{install-root}/"

  - |
    set -eu
    cd "%{install-root}"
    sha256sum --binary *.raw *.efi *.raw.zst > SHA256SUMS
    cat SHA256SUMS
    export GNUPGHOME=/tmp/gnupg
    mkdir -m 0700 -p "${GNUPGHOME}"
    gpg --batch --quiet --import /boot-keys/sysupdate-signing.asc
    gpg --batch --yes --pinentry-mode loopback --passphrase '' \
      --detach-sign --output SHA256SUMS.gpg SHA256SUMS
    gpgv --keyring /boot-keys/import-pubring.pgp SHA256SUMS.gpg SHA256SUMS
    install -Dm644 /boot-keys/import-pubring.pgp sysupdate-keys/import-pubring.pgp
