kind: script
description: |
  Signed UKIs for Bluefin Server (LTS and opt-in mainline kernels + systemd-native initrd).

  Outputs:
    bluefin-server-netboot_<ver>.efi           diskless (LTS): pulls bluefin-server_<ver>.raw into RAM
                                               (UEFI HTTP boot origin, or the import.pull
                                               credential), dm-verity /usr, tmpfs root
    bluefin-server-netboot-mainline_<ver>.efi  diskless (opt-in mainline kernel)
    bluefin-server-<ver>.efi                   installed (LTS): A/B usr slot found by the partition
                                               UUIDs dm-verity derives from usrhash,
                                               persistent root found by gpt-auto
    bluefin-server_mainline-<ver>.efi          installed (opt-in mainline kernel)
    bluefin-server-installer_<ver>.efi
                                      USB installer: usr from the installer medium's
                                      bluefin-installer-* partitions, tmpfs root,
                                      boots into system-install.target (systemd-sysinstall);
                                      first/default profile: Bluefin Server (minimal);
                                      additional profiles: Home Server and
                                      Homelab control plane/node
    efi-keys/{PK,KEK,db}.auth         Secure Boot enrollment payloads
    repart.d/                         disk layout: ESP, usr A/B + verity, root.
                                      Slot A is copied from the running image
                                      (CopyBlocks=auto; rewritten to explicit
                                      loop partitions in the OS DDI's ESP copy)
                                      with the UUIDs dm-verity derives from
                                      usrhash, for
                                      systemd-sysinstall --definitions=

  All five pin usrhash= of the same /usr image and are signed with DB, so
  Secure Boot locks their command lines.

(@):
- include/arch.yml
- include/image.yml

build-depends:
- base/base-stack.bst
- freedesktop-sdk.bst:public-stacks/runtime-gnu.bst
- freedesktop-sdk.bst:components/cpio.bst
- freedesktop-sdk.bst:components/findutils.bst
- freedesktop-sdk.bst:components/kmod.bst
- freedesktop-sdk.bst:components/sed.bst
- freedesktop-sdk.bst:components/systemd.bst
- freedesktop-sdk.bst:components/systemd-ukify.bst
- freedesktop-sdk.bst:components/zstd.bst
- freedesktop-sdk.bst:components/_private/sbsigntools.bst
- bluefin-server/keys/secure-boot-keys.bst
- filename: bluefin-server/keys/efi-keys.bst
  config:
    location: /efi-keys
- filename: bluefin-server/initrd/initrd-filesystem.bst
  config:
    location: /initrd
- filename: bluefin-server/kernel-modules.bst
  config:
    location: /kmods
- filename: bluefin-server/kernel-modules-mainline.bst
  config:
    location: /kmods-mainline
- filename: bluefin-server/os-release.bst
  config:
    location: /osrel
- filename: oci/bluefin-server-usr.bst
  config:
    location: /usr-image
- filename: bluefin-server/os-repart.bst
  config:
    location: /repart
- filename: bluefin-server/prune-lists.bst
  config:
    location: /prune

variables:
  image-name: bluefin-server_%{image-version}
  initrd-zstd-level: "19"
  build-mainline: "true"
  # terminfo entries the initrd keeps for its emergency shell (console, serial
  # getty, and common SSH-era terminals); the other ~3000 are dropped.
  initrd-terminfo: >-
    ansi dumb linux vt100 vt102 vt220 xterm xterm-256color
    screen screen-256color tmux tmux-256color alacritty foot wezterm
  initrd-modules: >-
    virtio_net virtio_blk virtio_pci virtio_scsi virtio_rng
    e1000 e1000e igb igc ixgbe i40e ice r8169 tg3 bnxt_en atlantic
    mlx4_en mlx5_core r8152 cdc_ether ax88179_178a usbnet
    xhci_pci ehci_pci nvme ahci sd_mod
    loop dm_mod dm_verity erofs overlay xfs
    tpm_crb tpm_tis efivarfs vfat nls_cp437 nls_iso8859_1
  common-cmdline: >-
    mount.usr=/dev/mapper/usr mount.usrfstype=erofs mount.usrflags=ro
    lockdown=integrity
  serial-console: ttyS0,115200
  # Set by the ignition_allow_unsigned option (project.conf) below.
  netboot-ignition-cmdline: ""
  netboot-cmdline: >-
    root=tmpfs
    rd.systemd.pull=raw,machine,verify=signature,blockdev,bootorigin:rootdisk:%{image-name}.raw
    systemd.verity_usr_data=/dev/disk/by-loop-ref/rootdisk.raw-part1
    systemd.verity_usr_hash=/dev/disk/by-loop-ref/rootdisk.raw-part2
    systemd.default_device_timeout_sec=300
    rd.systemd.mask=systemd-repart.service systemd.mask=systemd-repart.service
    systemd.mask=boot.automount systemd.mask=boot.mount
    %{netboot-ignition-cmdline}
    console=tty0 console=%{serial-console}
  disk-cmdline: >-
    rw
    rd.systemd.mask=systemd-networkd-wait-online.service
    console=tty0 console=%{serial-console}
  # The installer medium opens its own usr/verity by partition label, not by
  # the usrhash-derived UUIDs: those belong to installed usr slots, so an
  # existing install (or the disk being installed) is never picked up as the
  # installer's /usr. The labels carry no version: with one,
  # bluefin-installer-usr-verity_<ver> would pass GPT's 36-character limit.
  # So attach one installer stick at a time: with two, by-partlabel points
  # at either, and a stick of another version fails usrhash verification.
  # The installer is offline: neither the initrd nor the booted stick may
  # wait for network-online (netboot needs it, the installer never does; the
  # userspace wait would fail after ~2 min and print over the sysinstall
  # prompt).
  # tty0 comes last so /dev/console, where systemd-sysinstall.service draws
  # its interface, is the monitor. firstboot.keymap is a well-known
  # systemd-firstboot credential: with it set, firstboot does not ask for a
  # keymap (a list of 100+ layouts), and sysinstall copies it to the target.
  installer-cmdline: >-
    root=tmpfs
    systemd.verity_usr_data=/dev/disk/by-partlabel/bluefin-installer-usr
    systemd.verity_usr_hash=/dev/disk/by-partlabel/bluefin-installer-usr-verity
    rd.systemd.mask=systemd-repart.service systemd.mask=systemd-repart.service
    rd.systemd.mask=systemd-networkd-wait-online.service systemd.mask=systemd-networkd-wait-online.service
    systemd.mask=boot.automount systemd.mask=boot.mount
    systemd.unit=system-install.target
    systemd.setenv=BLUEFIN_INSTALL_KERNEL=/run/bluefin/installer/bluefin/bluefin-server-%{image-version}.efi
    systemd.set_credential=firstboot.keymap:us
    quiet loglevel=4 systemd.show_status=error console=%{serial-console} console=tty0

# Transitional, netboot UKI only: bluefin.ignition.allow-unsigned lets a
# node apply an unsigned bluefin-node.ign (a 404 for bluefin-node.ign.gpg)
# until Booty signs per-node configs with the Ignition config key
# (projectbluefin/server#327); UEFI HTTP Boot with Secure Boot has no other
# way to pass the credential. A bad signature, or a .gpg that fails with
# anything but 404, still fails the boot closed. An on-path attacker can
# still force the unsigned path by answering 404, so this is not yet
# protection against on-path attackers.
(?):
- arch == "aarch64":
    variables:
      serial-console: ttyAMA0,115200
- arch == "x86_64":
    build-depends:
      (>):
      - filename: bluefin-server/initrd/initrd-microcode.bst
        config:
          location: /ucode
- ignition_allow_unsigned:
    variables:
      netboot-ignition-cmdline: systemd.set_credential=bluefin.ignition.allow-unsigned:1
- update_test_only:
    variables:
      initrd-zstd-level: "3"
      build-mainline: "false"

config:
  commands:
  - mkdir -p /tmp /var/tmp

  - |
    set -eu
    h="$(cat /usr-image/%{image-name}.usrhash)"
    uuid() { printf '%s-%s-%s-%s-%s' "${1:0:8}" "${1:8:4}" "${1:12:4}" "${1:16:4}" "${1:20:12}"; }
    d="%{install-root}/repart.d"
    mkdir -p "${d}"
    cp /repart/usr/lib/repart.d/*.conf "${d}/"
    printf 'UUID=%s\n' "$(uuid "${h:0:32}")" >> "${d}/20-usr-a.conf"
    printf 'UUID=%s\n' "$(uuid "${h:32:32}")" >> "${d}/21-usr-verity-a.conf"
    # Installed disks may leave slot B out when space runs out (Priority=); the
    # installer must refuse a disk that is too small for both slots.
    sed -i '/^Priority=/d' "${d}/30-usr-b.conf" "${d}/31-usr-verity-b.conf"
    if grep -H '^Priority=' "${d}"/*.conf; then
      echo "ERROR: the installer's repart.d must not set Priority=" >&2
      exit 1
    fi
    head -n 20 "${d}"/*.conf

  - |
    set -eu
    cd /initrd
    ls -la /initrd
    for d in bin lib; do
      [ -e "${d}" ] || ln -s "usr/${d}" "${d}"
    done
    ln -sfn usr/lib/systemd/systemd init
    mkdir -p etc run sys proc dev tmp var sysroot
    ln -sfn ../usr/lib/os-release etc/initrd-release
    rm -f etc/machine-id
    systemd-sysusers --root=/initrd
    wants=usr/lib/systemd/system
    mkdir -p "${wants}/initrd.target.wants" "${wants}/network-online.target.wants"
    ln -sf ../systemd-networkd.service "${wants}/initrd.target.wants/systemd-networkd.service"
    ln -sf ../systemd-resolved.service "${wants}/initrd.target.wants/systemd-resolved.service"
    ln -sf ../imports.target "${wants}/initrd.target.wants/imports.target"
    ln -sf ../bluefin-populate-etc.service "${wants}/initrd.target.wants/bluefin-populate-etc.service"
    ln -sf ../bluefin-ignition-kargs.service "${wants}/initrd.target.wants/bluefin-ignition-kargs.service"
    ln -sf ../systemd-networkd-wait-online.service "${wants}/network-online.target.wants/systemd-networkd-wait-online.service"
    for tool in systemd-importd systemd-pull; do
      [ -x "usr/lib/systemd/${tool}" ] || { echo "ERROR: initrd lacks ${tool}" >&2; exit 1; }
    done
    for tool in systemd-dissect varlinkctl systemd-tmpfiles; do
      [ -x "usr/bin/${tool}" ] || { echo "ERROR: initrd lacks ${tool}" >&2; exit 1; }
    done
    [ -x usr/lib/systemd/systemd-veritysetup ] || { echo "ERROR: initrd lacks systemd-veritysetup" >&2; exit 1; }
    # bluefin-boot-diagnostics (failure summary, RAM check) and what it runs.
    for tool in libexec/bluefin-boot-diagnostics bin/bash bin/curl bin/stat bin/timeout bin/tee; do
      [ -x "usr/${tool}" ] || { echo "ERROR: initrd lacks ${tool}" >&2; exit 1; }
    done
    rm -rf usr/share/man usr/share/doc usr/share/info usr/include usr/lib/*/pkgconfig
    find . -name '*.a' -delete
    sh /prune/prune.sh /initrd /prune/common.list /prune/initrd.list
    keep=""
    for t in %{initrd-terminfo}; do
      keep="${keep} -name ${t} -o"
    done
    find usr/share/terminfo -mindepth 2 ! \( ${keep} -false \) -exec rm -f {} +
    for t in %{initrd-terminfo}; do
      [ -e "usr/share/terminfo/$(printf '%.1s' "${t}")/${t}" ] || { echo "ERROR: initrd lacks terminfo ${t}" >&2; exit 1; }
    done
    build_initrd() {
      kmod_root="$1"
      tag="$2"
      kver="$(ls "${kmod_root}/usr/lib/modules")"
      [ "$(echo "${kver}" | wc -w)" = 1 ]
      src="${kmod_root}/usr/lib/modules/${kver}"
      dst="/initrd/usr/lib/modules/${kver}"
      rm -rf /initrd/usr/lib/modules
      mkdir -p "${dst}"
      for m in %{initrd-modules}; do
        modprobe -d "${kmod_root}/usr" -S "${kver}" --show-depends "${m}" 2>/dev/null || true
      done | sed -n 's/^insmod \([^ ]*\).*/\1/p' | sort -u > "/tmp/initrd-modules-${tag}.txt"
      while read -r path; do
        rel="${path#${kmod_root}/usr/lib/modules/${kver}/}"
        install -Dm644 "${src}/${rel}" "${dst}/${rel}"
      done < "/tmp/initrd-modules-${tag}.txt"
      cp "${src}"/modules.order "${src}"/modules.builtin* "${dst}/"
      depmod -b /initrd/usr "${kver}"
      echo "initrd (${tag}, ${kver}) modules: $(wc -l < "/tmp/initrd-modules-${tag}.txt")"
      for need in loop dm-verity erofs virtio_net; do
        grep -q "/${need}\.ko" "/tmp/initrd-modules-${tag}.txt" || grep -q "/${need}.ko" "${src}/modules.builtin" || {
          echo "ERROR: initrd (${tag}) lacks ${need}" >&2; exit 1; }
      done
      install -Dm644 "${src}/vmlinuz" "/tmp/vmlinuz-${tag}"
      du -sh /initrd
      # cpio records mtimes; everything created above carries the build time.
      find /initrd -mindepth 1 -exec touch -h -d "@${SOURCE_DATE_EPOCH}" {} +
      # Staging and the clamp reset mtimes; PID 1 must not reset a valid RTC to 2011.
      touch -d "@$(cat /initrd/usr/lib/clock-epoch)" /initrd/usr/lib/clock-epoch
      (cd /initrd && find . -mindepth 1 -printf '%P\n' | LC_ALL=C sort | cpio -o -H newc --reproducible --quiet | zstd -%{initrd-zstd-level} -T0 -q > "/tmp/initrd-${tag}.cpio.zst")
      ls -lh "/tmp/initrd-${tag}.cpio.zst"
    }
    build_initrd /kmods lts
    if [ "%{build-mainline}" = true ]; then
      build_initrd /kmods-mainline mainline
    fi

  - |
    set -eu
    mkdir -p "%{install-root}/efi-keys"
    usrhash="$(cat /usr-image/%{image-name}.usrhash)"
    uki() {
      name="$1"
      tag="$2"
      kmod_root="$3"
      cmdline="$4"
      shift 4
      printf 'usrhash=%s %s %s' "${usrhash}" "${cmdline}" "%{common-cmdline}" > "/tmp/${name}.cmdline"
      echo "${name}: $(cat "/tmp/${name}.cmdline")"
      if [ "%{arch}" = "x86_64" ]; then
        [ -f /ucode/ucode.cpio ] || { echo "ERROR: missing /ucode/ucode.cpio on x86_64" >&2; exit 1; }
        set -- --microcode=/ucode/ucode.cpio "$@"
      fi
      ukify build \
        --linux="/tmp/vmlinuz-${tag}" \
        --initrd="/tmp/initrd-${tag}.cpio.zst" \
        --cmdline=@"/tmp/${name}.cmdline" \
        --uname="$(ls "${kmod_root}/usr/lib/modules")" \
        --signtool=systemd-sbsign \
        --no-sign-kernel \
        --secureboot-private-key=/boot-keys/DB.key \
        --secureboot-certificate=/boot-keys/DB.crt \
        "$@" \
        --output="%{install-root}/${name}.efi"
      sbverify --cert /boot-keys/DB.crt "%{install-root}/${name}.efi"
    }
    sed 's/^PRETTY_NAME=.*/PRETTY_NAME="Bluefin Server %{image-version} (LTS)"/' \
      /osrel/usr/lib/os-release > /tmp/lts.osrel
    sed 's/^PRETTY_NAME=.*/PRETTY_NAME="Bluefin Server %{image-version} (Mainline)"/' \
      /osrel/usr/lib/os-release > /tmp/mainline.osrel
    uki bluefin-server-netboot_%{image-version} lts /kmods "%{netboot-cmdline}" \
      --os-release=@/tmp/lts.osrel
    uki bluefin-server-%{image-version} lts /kmods "%{disk-cmdline}" \
      --os-release=@/tmp/lts.osrel
    if [ "%{build-mainline}" = true ]; then
      uki bluefin-server-netboot-mainline_%{image-version} mainline /kmods-mainline "%{netboot-cmdline}" \
        --os-release=@/tmp/mainline.osrel
      uki bluefin-server_mainline-%{image-version} mainline /kmods-mainline "%{disk-cmdline}" \
        --os-release=@/tmp/mainline.osrel
    fi
    # Profile zero remains the minimal installer. Home Server is an explicit
    # opt-in profile; its own os-release gives it a distinct menu title.
    printf 'ID=minimal\n' > /tmp/minimal.profile
    sed 's/^PRETTY_NAME=.*/PRETTY_NAME="Bluefin Home Server"/' \
      /osrel/usr/lib/os-release > /tmp/home-server.osrel
    printf 'ID=home-server\n' > /tmp/home-server.profile
    printf 'usrhash=%s %s %s systemd.set_credential=bluefin.install-home-server:1' \
      "${usrhash}" "%{installer-cmdline}" "%{common-cmdline}" > /tmp/home-server.cmdline
    ukify build --profile=@/tmp/home-server.profile --cmdline=@/tmp/home-server.cmdline \
      --os-release=@/tmp/home-server.osrel --output=/tmp/home-server.efi
    for role in control-plane node; do
      printf 'usrhash=%s %s %s systemd.set_credential=bluefin.install-homelab:%s' \
        "${usrhash}" "%{installer-cmdline}" "%{common-cmdline}" "${role}" > "/tmp/homelab-${role}.cmdline"
      printf 'ID=homelab-%s\nTITLE=Homelab: %s\n' "${role}" "${role/-/ }" > "/tmp/homelab-${role}.profile"
      echo "installer profile homelab-${role}: $(cat "/tmp/homelab-${role}.cmdline")"
      ukify build --profile=@"/tmp/homelab-${role}.profile" \
        --cmdline=@"/tmp/homelab-${role}.cmdline" --os-release=@/osrel/usr/lib/os-release \
        --output="/tmp/homelab-${role}.efi"
    done
    uki bluefin-server-installer_%{image-version} lts /kmods "%{installer-cmdline}" \
      --profile=@/tmp/minimal.profile --os-release=@/osrel/usr/lib/os-release \
      --join-profile=/tmp/home-server.efi \
      --join-profile=/tmp/homelab-control-plane.efi --join-profile=/tmp/homelab-node.efi
    cp /efi-keys/usr/share/bluefin-server/efi-keys/*.auth "%{install-root}/efi-keys/"
    ls -l "%{install-root}"
