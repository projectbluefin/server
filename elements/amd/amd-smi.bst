kind: manual
description: |
  AMD System Management Interface (amd-smi) library, Python wrapper, and CLI
  from ROCm/amdsmi.

(@):
- include/arch.yml
- include/amd-smi.yml

build-depends:
- base/base-stack.bst
- freedesktop-sdk.bst:public-stacks/buildsystem-cmake.bst
- freedesktop-sdk.bst:components/binutils.bst
- freedesktop-sdk.bst:components/ninja.bst
- freedesktop-sdk.bst:components/python3.bst
- amd/libdrm-amdgpu.bst

depends:
- amd/libdrm-amdgpu.bst
- freedesktop-sdk.bst:components/python3.bst

sources:
- kind: tar
  url: github:ROCm/amdsmi/archive/refs/tags/rocm-%{amd-smi-version}.tar.gz
  ref: '%{amd-smi-sha256}'

config:
  configure-commands:
  - |
    python3 - <<'PY'
    import re
    from pathlib import Path

    path = Path("include/amd_smi/impl/amdgpu_drm.h")
    text = path.read_text(encoding="utf-8")
    patched, count = re.subn(
        r"/\* FIXME wrong namespace! \*/\nstruct drm_color_ctm_3x4 \{[^}]*\};\n\n?",
        "",
        text,
        count=1,
    )
    if count != 1:
        raise SystemExit(f"expected 1 struct drm_color_ctm_3x4 block in {path}, found {count}")
    path.write_text(patched, encoding="utf-8")

    # goamdsmi_shim unconditionally calls ESMI-only symbols even when
    # ENABLE_ESMI_LIB=OFF; we only need libamd_smi, Python wrapper, and CLI.
    cmake_path = Path("CMakeLists.txt")
    cmake_text = cmake_path.read_text(encoding="utf-8")
    cmake_patched, count = re.subn(r"(?m)^add_subdirectory\(goamdsmi_shim\)\n", "", cmake_text, count=1)
    if count != 1:
        raise SystemExit(f"expected 1 add_subdirectory(goamdsmi_shim) in {cmake_path}, found {count}")
    cmake_path.write_text(cmake_patched, encoding="utf-8")
    PY
  - |
    cmake -B _build -G Ninja \
      -DENABLE_ESMI_LIB=OFF \
      -DENABLE_LDCONFIG=OFF \
      -DBUILD_WRAPPER=OFF \
      -DBUILD_CLI=ON \
      -DBUILD_TESTS=OFF \
      -DCMAKE_POLICY_VERSION_MINIMUM=3.5 \
      -DCMAKE_INSTALL_PREFIX=%{prefix} \
      -DCMAKE_INSTALL_LIBDIR=%{libdir}
  build-commands:
  - cmake --build _build -j %{max-jobs}
  install-commands:
  - DESTDIR="%{install-root}" cmake --install _build
  - |
    python3 - <<'PY'
    from pathlib import Path

    path = Path("%{install-root}%{datadir}/amd_smi/amdsmi/amdsmi_wrapper.py")
    text = path.read_text(encoding="utf-8")
    target = "            lib = ctypes.CDLL(location)\n            return lib, location\n"
    replacement = (
        "            class _OptionalSymbolLib:\n"
        "                def __init__(self, inner):\n"
        "                    self._inner = inner\n"
        "                def __getitem__(self, name):\n"
        "                    return getattr(self, name)\n"
        "                def __getattr__(self, name):\n"
        "                    if name.startswith('__') and name.endswith('__'):\n"
        "                        raise AttributeError(name)\n"
        "                    try:\n"
        "                        return getattr(self._inner, name)\n"
        "                    except AttributeError:\n"
        "                        if not name.startswith('amdsmi_'):\n"
        "                            raise\n"
        "                        # ENABLE_ESMI_LIB=OFF omits CPU/ESMI symbols; return AMDSMI_STATUS_NOT_SUPPORTED (2).\n"
        "                        def _unsupported(*_args, **_kwargs):\n"
        "                            return 2\n"
        "                        self.__dict__[name] = _unsupported\n"
        "                        return _unsupported\n"
        "            lib = _OptionalSymbolLib(ctypes.CDLL(location))\n"
        "            return lib, location\n"
    )
    if text.count(target) != 1:
        raise SystemExit(f"expected 1 CDLL load block in {path}, found {text.count(target)}")
    path.write_text(text.replace(target, replacement, 1), encoding="utf-8")
    PY
