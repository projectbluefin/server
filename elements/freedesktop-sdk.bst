kind: junction

sources:
- kind: git_repo
  url: gitlab:freedesktop-sdk/freedesktop-sdk.git
  # Follow the active release branch, not a version-tag glob: a tag glob
  # resolves to the latest tag and would roll back commits pinned after it.
  track: release/26.08
# renovate: datasource=git-refs depName=https://gitlab.com/freedesktop-sdk/freedesktop-sdk.git
  ref: freedesktop-sdk-26.08.6-122-gf3747f83c180f2b47447afe314bba936aa6fa144
- kind: patch_queue
  path: patches/freedesktop-sdk

config:
  options:
    target_arch: '%{arch}'
    (?):
    - arch == 'x86_64':
        bootstrap_build_arch: 'x86_64'
    - arch == 'aarch64':
        bootstrap_build_arch: 'aarch64'

  overrides:
    # Our public module signing certificate; FSDK's kernel trusts it and
    # turns on lockdown (see bluefin-server/keys/linux-module-cert.bst).
    components/linux-module-cert.bst: bluefin-server/keys/linux-module-cert.bst
