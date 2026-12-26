kind: manual
description: |
  FSDK-native Podman with its complete runtime closure, never a nested engine in
  Homebrew. The junction pins Podman 6.1, conmon, crun, netavark, aardvark-dns,
  passt, fuse-overlayfs and containers-common. Private paths keep kubeadm's runc
  and containerd untouched. Only shared libraries and engine helpers are copied;
  no second systemd, shell, account database or host /usr/bin provider ships.

build-depends:
- base/base-stack.bst
- freedesktop-sdk.bst:components/findutils.bst
- freedesktop-sdk.bst:components/patchelf.bst
- filename: freedesktop-sdk.bst:components/podman.bst
  config:
    location: /podman
- filename: freedesktop-sdk.bst:components/aardvark-dns.bst
  config:
    location: /podman

sources:
- kind: local
  path: files/runtimes/podman
  directory: runtime-src

variables:
  strip-binaries: ""

config:
  install-commands:
  - |
    set -eu
    root="%{install-root}/usr/lib/bluefin/podman"
    install -d "$root/bin" "$root/lib" "$root/libexec/podman" "$root/share/containers"
    for b in podman crun pasta passt fuse-overlayfs catatonit nft; do
      install -m0755 "/podman%{bindir}/$b" "$root/bin/$b"
    done
    install -m0755 "/podman%{bindir}/conmon" "$root/libexec/podman/conmon"
    for b in netavark aardvark-dns quadlet rootlessport; do
      install -m0755 "/podman%{libexecdir}/podman/$b" "$root/libexec/podman/$b"
    done
    # Dereference soname links into this private library directory. Host ABI is
    # exactly the same pinned FSDK; no foreign loader or shared /usr libs merge.
    find "/podman%{libdir}" -maxdepth 1 \( -type f -o -type l \) -name '*.so*' \
      -exec cp -L -t "$root/lib" {} +
    # Private binaries and libraries must work without the wrapper's loader
    # environment (e.g. rootless pause.pid re-exec after clearenv(), conmon
    # --exit-command /proc/self/exe, and OCI runtime helpers).
    for bin in "$root"/bin/*; do
      [ -f "$bin" ] || continue
      if [ -n "$(patchelf --print-needed "$bin" 2>/dev/null || true)" ]; then
        patchelf --set-rpath '$ORIGIN/../lib' "$bin"
      fi
    done
    # crun self-clones into memfd:crun_cloned (CVE-2019-5736), invalidating
    # $ORIGIN on re-exec; fall back to the fixed sysext library directory.
    patchelf --set-rpath '$ORIGIN/../lib:/usr/lib/bluefin/podman/lib' "$root/bin/crun"
    for bin in "$root"/libexec/podman/*; do
      [ -f "$bin" ] || continue
      if [ -n "$(patchelf --print-needed "$bin" 2>/dev/null || true)" ]; then
        patchelf --set-rpath '$ORIGIN/../../lib' "$bin"
      fi
    done
    for library in "$root"/lib/*.so*; do
      [ -f "$library" ] || continue
      case "${library##*/}" in
        ld-linux*|libc.so*) continue ;;
      esac
      if [ -n "$(patchelf --print-needed "$library" 2>/dev/null || true)" ]; then
        chmod u+w "$library"
        patchelf --set-rpath '$ORIGIN' "$library"
      fi
    done
    # Verify key binaries carry relative RPATHs and load private libraries
    # without LD_LIBRARY_PATH (crun self-clones into memfd:crun_cloned, so its
    # LD_LIBRARY_PATH-unset execution via /usr/lib/bluefin/podman/lib is
    # verified on the booted OS in scripts/dogfood-sysexts.sh).
    test "$(patchelf --print-rpath "$root/bin/podman")" = '$ORIGIN/../lib'
    test "$(patchelf --print-rpath "$root/bin/crun")" = '$ORIGIN/../lib:/usr/lib/bluefin/podman/lib'
    test "$(patchelf --print-rpath "$root/libexec/podman/conmon")" = '$ORIGIN/../../lib'
    (unset LD_LIBRARY_PATH; "$root/bin/podman" --version >/dev/null)
    (unset LD_LIBRARY_PATH; "$root/libexec/podman/conmon" --version >/dev/null)
    cp -a "/podman%{datadir}/containers/." "$root/share/containers/"
    # FSDK's containers-common installs default policy and registry configs under
    # share/containers (leaving /etc/containers with empty skeleton directories).
    # Verify every source path referenced by tmpfiles.conf exists and is populated.
    for f in policy.json registries.conf; do
      test -f "$root/share/containers/$f"
    done
    for d in registries.d registries.conf.d; do
      test -d "$root/share/containers/$d"
      test -n "$(ls -A "$root/share/containers/$d")"
    done
    install -m0644 runtime-src/containers.conf "$root/containers.conf"
    install -m0644 runtime-src/storage.conf "$root/storage.conf"
    install -m0644 runtime-src/tmpfiles.conf "$root/tmpfiles.conf"
    install -m0755 runtime-src/podman "$root/podman"
