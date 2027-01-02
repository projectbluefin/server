kind: manual
description: |
  DRBD 9 kernel modules (drbd.ko, drbd_transport_tcp.ko), built out of tree
  against the LTS kernel build tree at /usr/src/linux-<release> with
  SPAAS=false (offline sandbox).

  Modules land unsigned and zstd-compressed in
  /usr/lib/modules/<release>/extra/drbd/; drbd/drbd-signed.bst signs them so
  rotating the module key does not rebuild DRBD.

  No runtime `depends:` on purpose: drbd/drbd-signed.bst and
  oci/drbd-sysext.bst stage this artifact at a private location.

build-depends:
- base/base-stack.bst
- freedesktop-sdk.bst:public-stacks/buildsystem-make.bst
- freedesktop-sdk.bst:components/diffutils.bst
- freedesktop-sdk.bst:components/gzip.bst
- freedesktop-sdk.bst:components/perl.bst
- kernel/linux-lts.bst
- freedesktop-sdk.bst:components/elfutils.bst
- freedesktop-sdk.bst:components/kmod.bst
- freedesktop-sdk.bst:components/zstd.bst

environment:
  WANT_DRBD_REPRODUCIBLE_BUILD: '1'

variables:
  # renovate: datasource=github-tags depName=LINBIT/drbd extractVersion=^drbd-(?<version>9\.3\.\d+)$
  drbd-version: "9.3.5"
  strip-binaries: ''
  optimize-debug: False

sources:
- kind: tar
  url: linbit_pkg:drbd/9/drbd-%{drbd-version}.tar.gz
  ref: 9153b96feb3c9e47ad3de31c2eb0f8b5f6ae0486ff6fcad55a3738cb75831ea1

config:
  build-commands:
  - |
    set -eu
    kver="$(ls "%{indep-libdir}/modules")"
    if [ "$(echo "${kver}" | wc -w)" -ne 1 ]; then
      echo "ERROR: expected exactly one kernel in %{indep-libdir}/modules, found: ${kver}" >&2
      exit 1
    fi
    ksrc="%{prefix}/src/linux-${kver}"
    if [ ! -f "${ksrc}/Module.symvers" ]; then
      echo "ERROR: ${ksrc} is not a kernel build tree (no Module.symvers)" >&2
      exit 1
    fi

    # components/patch.bst is not cached in FSDK CAS and triggers a GCC
    # bootstrap rebuild; satisfy drbd/Makefile's `patch -p0 </dev/null`
    # preflight while failing closed if a non-empty compat.patch ever runs.
    install -d /tmp/bin
    cat > /tmp/bin/patch <<'EOF'
    #!/bin/sh
    if [ "$#" -eq 1 ] && [ "$1" = "-p0" ]; then
      exit 0
    fi
    echo "ERROR: non-empty compat.patch requires GNU patch (args: $*)" >&2
    exit 1
    EOF
    chmod +x /tmp/bin/patch
    export PATH="/tmp/bin:${PATH}"

    make -C drbd -j%{max-jobs} KDIR="${ksrc}" SPAAS=false

  install-commands:
  - |
    set -eu
    kver="$(ls "%{indep-libdir}/modules")"
    dest="%{install-root}%{indep-libdir}/modules/${kver}/extra/drbd"
    install -d "${dest}"
    for m in drbd drbd_transport_tcp; do
      ko="drbd/build-current/${m}.ko"
      if [ ! -f "${ko}" ]; then
        echo "ERROR: expected module ${ko} was not built" >&2
        exit 1
      fi
      strip --strip-debug "${ko}"
      zstd -19 -q "${ko}" -o "${dest}/${m}.ko.zst"
    done

    for entry in "%{install-root}"/* "%{install-root}"/.[!.]*; do
      [ -e "${entry}" ] || [ -L "${entry}" ] || continue
      if [ "${entry}" != "%{install-root}%{prefix}" ]; then
        echo "ERROR: installed outside %{prefix}: ${entry#%{install-root}}" >&2
        exit 1
      fi
    done
