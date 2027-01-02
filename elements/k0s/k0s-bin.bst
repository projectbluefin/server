kind: manual
description: |
  Import the upstream k0s release binary for the build architecture.

  The release tag comes from include/k0s.yml (%{k0s-upstream-tag}); only the
  SHA256 of each architecture's binary is restated here, taken from that
  release's sha256sums.txt asset.

# %{k0s-upstream-tag} — the upstream release tag, URL-escaped. Single source
# of truth for the k0s version axis; see include/k0s.yml.
(@):
  - include/arch.yml
  - include/k0s.yml

build-depends:
  # Base runtime providing /bin/sh and install in the sandbox.
  - base/base-stack.bst

variables:
  # Do not try to strip the pre-built upstream binary.
  strip-binaries: ""

sources:
  - kind: remote
    url: github:k0sproject/k0s/releases/download/%{k0s-upstream-tag}/k0s-%{k0s-upstream-tag}-amd64
    ref: db366ea4f8b0a36e1e55f64d76e5a42f2f33ac4c4e419e9811060ea420121cb4

(?):
  - arch == "aarch64":
      sources:
        - kind: remote
          url: github:k0sproject/k0s/releases/download/%{k0s-upstream-tag}/k0s-%{k0s-upstream-tag}-arm64
          ref: 852866515e79f82405b902f798b62eaac37fa694cc60a0add995a2094827740f

config:
  install-commands:
    - install -D -m 0755 k0s-%{k0s-upstream-tag}-%{go-arch} "%{install-root}/usr/bin/k0s"
