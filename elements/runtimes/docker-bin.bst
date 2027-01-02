kind: manual
description: |
  Maintained upstream static Docker engine and real CLI, private containerd/runc,
  RootlessKit, slirp4netns, Compose and Buildx. All release assets are sha256-pinned
  for each architecture. The inspected bakery docker image uses /usr/bin/containerd
  and global rootful units, so cannot merge beside kubeadm; reuse its upstream
  artifact chain with a private /usr/lib/bluefin tree. Nothing is installed in the base.

(@):
- include/arch.yml
- include/runtimes.yml

build-depends:
- base/base-stack.bst

variables:
  strip-binaries: ""

sources:
- kind: tar
  url: https://download.docker.com/linux/static/stable/x86_64/docker-%{docker-version}.tgz
  ref: 6813af07af22b513006ef8c5a06ce9de8e19342274fdd300999ebd11ef5501d9
  base-dir: docker
  directory: docker
- kind: tar
  url: https://download.docker.com/linux/static/stable/x86_64/docker-rootless-extras-%{docker-version}.tgz
  ref: 6d5c1ca19b94d47a7fe07af0156fb1a228728880d2a45baaa013afa39bf2d200
  base-dir: docker-rootless-extras
  directory: docker-rootless-extras
- kind: remote
  url: github:rootless-containers/slirp4netns/releases/download/v%{slirp4netns-version}/slirp4netns-x86_64
  ref: ceb1be636223078d3f7bac59ac65dc316b4d8b04291ba2781553c52b8199309a
  directory: slirp4netns
  filename: slirp4netns
- kind: remote
  url: github:docker/compose/releases/download/v%{docker-compose-version}/docker-compose-linux-x86_64
  ref: cf2713394ca63900da5d00e0be12045634cea93a504e1ab2f2ae24eed7f2d359
  directory: plugins
  filename: docker-compose
- kind: remote
  url: github:docker/buildx/releases/download/v%{docker-buildx-version}/buildx-v%{docker-buildx-version}.linux-amd64
  ref: 903090816da68f8bc1a2ff5346dd163a5adacfce4548d003c75df42cd47a9bf4
  directory: plugins
  filename: docker-buildx

(?):
- arch == "aarch64":
    sources:
    - kind: tar
      url: https://download.docker.com/linux/static/stable/aarch64/docker-%{docker-version}.tgz
      ref: 99b00c61e432feedd1c723fb95c9d8b639e7d46948d527346764f467611d205f
      base-dir: docker
      directory: docker
    - kind: tar
      url: https://download.docker.com/linux/static/stable/aarch64/docker-rootless-extras-%{docker-version}.tgz
      ref: 9cdadfde2a77c27308ed06d0b610e9ddaf8b21449cb38f99f674020de91fc932
      base-dir: docker-rootless-extras
      directory: docker-rootless-extras
    - kind: remote
      url: github:rootless-containers/slirp4netns/releases/download/v%{slirp4netns-version}/slirp4netns-aarch64
      ref: 10e7e8e39dd0a88b6d867b3167a98b5fb84209ba5262ad4e33ba49a389ae8d05
      directory: slirp4netns
      filename: slirp4netns
    - kind: remote
      url: github:docker/compose/releases/download/v%{docker-compose-version}/docker-compose-linux-aarch64
      ref: e169103deb35aa6633a78eca0a2a0658275d573dd689a33c839c71badfa00cce
      directory: plugins
      filename: docker-compose
    - kind: remote
      url: github:docker/buildx/releases/download/v%{docker-buildx-version}/buildx-v%{docker-buildx-version}.linux-arm64
      ref: 05c88e0f9152825e609a1cdb391faf14d5f94d23d071eaecb87bae69d98da8b8
      directory: plugins
      filename: docker-buildx

config:
  install-commands:
  - |
    set -eu
    root="%{install-root}/usr/lib/bluefin/docker"
    install -d "$root/bin" "$root/lib/docker/cli-plugins"
    for b in docker dockerd docker-init docker-proxy containerd containerd-shim-runc-v2 ctr runc; do
      install -m0755 "docker/$b" "$root/bin/$b"
    done
    for b in rootlesskit dockerd-rootless.sh; do
      install -m0755 "docker-rootless-extras/$b" "$root/bin/$b"
    done
    install -m0755 slirp4netns/slirp4netns "$root/bin/slirp4netns"
    install -m0755 plugins/docker-compose plugins/docker-buildx "$root/lib/docker/cli-plugins/"
