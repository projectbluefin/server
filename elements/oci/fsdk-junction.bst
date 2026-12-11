kind: import
description: |
  The pinned freedesktop-sdk junction file, staged so that
  oci/bluefin-server-image.bst can record the exact FSDK point release in the
  release SBOM from its ref.

sources:
- kind: local
  path: elements/freedesktop-sdk.bst
