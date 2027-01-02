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
    # bootstrap rebuild; apply drbd/Kbuild's exact unified diffs with cached
    # perl (handling both `patch -p0 </dev/null` and `--output <out> <orig>`).
    install -d /tmp/bin
    cat > /tmp/bin/patch <<'EOF'
    #!/usr/bin/env perl
    use strict;
    use warnings;

    my $out_file;
    my @pos;
    while (@ARGV) {
      my $arg = shift @ARGV;
      if ($arg eq '--output' || $arg eq '-o') {
        $out_file = shift @ARGV;
        die "patch shim: missing argument for $arg\n" unless defined $out_file;
      } elsif ($arg =~ /^--(?:output|reject-file)=/) {
        $out_file = substr($arg, 9) if $arg =~ /^--output=/;
      } elsif ($arg eq '--batch' || $arg eq '--forward' || $arg eq '--silent'
               || $arg eq '--verbose' || $arg eq '-p0') {
        next;
      } elsif ($arg =~ /^-/) {
        die "patch shim: unsupported flag $arg\n";
      } else {
        push @pos, $arg;
      }
    }

    # Preflight `patch -p0 </dev/null`.
    exit 0 if @pos == 0;
    die "patch shim: expected --output <out> <orig> [<patch>]\n"
      unless defined $out_file && @pos >= 1 && @pos <= 2;

    my ($orig, $patch_file) = @pos;
    open my $orig_fh, '<', $orig or die "patch shim: open $orig: $!\n";
    my @src = <$orig_fh>;
    close $orig_fh;

    my @diff;
    if (defined $patch_file) {
      open my $pfh, '<', $patch_file or die "patch shim: open $patch_file: $!\n";
      @diff = <$pfh>;
      close $pfh;
    } else {
      @diff = <STDIN>;
    }

    my @out;
    my $cur = 0;
    my $i = 0;
    my $hunks = 0;
    while ($i < @diff) {
      if ($diff[$i] =~ /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/) {
        $hunks++;
        my ($old_start, $old_n, $new_n) = ($1, defined($2) ? $2 : 1, defined($4) ? $4 : 1);
        my $pos_idx = $old_start > 0 ? $old_start - 1 : 0;
        die "patch shim: hunk overlap or out of order in $orig at line $old_start\n"
          if $pos_idx < $cur || $pos_idx > @src;
        push @out, @src[$cur .. $pos_idx - 1] if $pos_idx > $cur;
        $cur = $pos_idx;
        $i++;
        while ($old_n > 0 || $new_n > 0) {
          die "patch shim: truncated hunk in $orig\n" if $i >= @diff;
          my $line = $diff[$i++];
          my $op = substr($line, 0, 1);
          my $text = substr($line, 1);
          if ($op eq '\\') {
            next;
          } elsif ($op eq ' ') {
            die "patch shim: context mismatch in $orig at line " . ($cur + 1) . "\n"
              unless $cur < @src && $src[$cur] eq $text;
            push @out, $src[$cur++];
            $old_n--;
            $new_n--;
          } elsif ($op eq '-') {
            die "patch shim: delete mismatch in $orig at line " . ($cur + 1) . "\n"
              unless $cur < @src && $src[$cur] eq $text;
            $cur++;
            $old_n--;
          } elsif ($op eq '+') {
            push @out, $text;
            $new_n--;
          } else {
            die "patch shim: unexpected hunk prefix '$op' in $orig\n";
          }
        }
      } else {
        $i++;
      }
    }
    die "patch shim: no hunks found for $orig\n" if @diff && $hunks == 0;
    push @out, @src[$cur .. $#src] if $cur < @src;

    open my $out_fh, '>', $out_file or die "patch shim: write $out_file: $!\n";
    print $out_fh @out;
    close $out_fh;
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
