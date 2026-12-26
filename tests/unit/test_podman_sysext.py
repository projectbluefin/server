"""Contract for Quadlet and rootless user units in the Podman sysext."""

import os
import re
import subprocess
from pathlib import Path

import yaml

from _systemd import Tmpfile, tmpfiles

ROOT = Path(__file__).resolve().parents[2]
PODMAN_FILES = ROOT / "files" / "runtimes" / "podman"
RUNTIME_BST = ROOT / "elements" / "runtimes" / "podman-runtime.bst"
SYSEXT_BST = ROOT / "elements" / "runtimes" / "podman-sysext.bst"

NEW_USER_UNITS = (
    "podman-auto-update.service",
    "podman-auto-update.timer",
    "podman-clean-transient.service",
    "podman-kube@.service",
    "podman-restart.service",
    "podman-user-wait-network-online.service",
)


def test_podman_runtime_stages_quadlet():
    text = RUNTIME_BST.read_text(encoding="utf-8")
    assert "quadlet" in text
    assert 'install -m0755 "/podman%{libexecdir}/podman/$b" "$root/libexec/podman/$b"' in text


def test_podman_sysext_installs_user_units_and_generator():
    text = SYSEXT_BST.read_text(encoding="utf-8")
    for unit in NEW_USER_UNITS:
        assert f"sysext-src/{unit}" in text
    assert '"$lib/systemd/user/"' in text
    assert 'install -m0755 sysext-src/podman-user-generator "$lib/systemd/user-generators/podman-user-generator"' in text


def test_user_units_invoke_private_podman_wrapper():
    for unit in NEW_USER_UNITS:
        text = (PODMAN_FILES / unit).read_text(encoding="utf-8")
        assert "/usr/bin/podman" not in text, f"{unit} must not reference /usr/bin/podman"
        if unit.endswith(".service") and unit != "podman-user-wait-network-online.service":
            assert "/usr/lib/bluefin/podman/podman" in text


def test_preset_disables_all_non_template_podman_user_units():
    preset = (PODMAN_FILES / "80-bluefin-podman.preset").read_text(encoding="utf-8").splitlines()
    for unit in (
        "bluefin-podman.socket",
        "bluefin-podman.service",
        "podman-auto-update.timer",
        "podman-auto-update.service",
        "podman-clean-transient.service",
        "podman-restart.service",
    ):
        assert f"disable {unit}" in preset


def test_podman_user_generator_rewrites_podman_binary_path(tmp_path: Path):
    fake_quadlet = tmp_path / "quadlet"
    fake_quadlet.write_text(
        """#!/bin/sh
set -eu
[ "$1" = "-user" ]
out="$2"
cat > "$out/demo.service" <<'EOF'
[Service]
ExecStartPre=/usr/bin/podman image exists alpine
ExecStart=/usr/bin/podman run --rm alpine
ExecStop=/usr/bin/podman stop -t 10 demo
ExecStopPost=-/usr/bin/podman rm -v -f -i demo
EOF
""",
        encoding="utf-8",
    )
    fake_quadlet.chmod(0o755)

    out_dir = tmp_path / "out"
    early_dir = tmp_path / "early"
    late_dir = tmp_path / "late"
    for d in (out_dir, early_dir, late_dir):
        d.mkdir()

    env = os.environ.copy()
    env["BLUEFIN_PODMAN_QUADLET"] = str(fake_quadlet)
    subprocess.run(
        [str(PODMAN_FILES / "podman-user-generator"), str(out_dir), str(early_dir), str(late_dir)],
        env=env,
        check=True,
    )

    generated = (out_dir / "demo.service").read_text(encoding="utf-8")
    assert "/usr/bin/podman" not in generated
    assert "ExecStartPre=/usr/lib/bluefin/podman/podman image exists alpine" in generated
    assert "ExecStart=/usr/lib/bluefin/podman/podman run --rm alpine" in generated
    assert "ExecStop=/usr/lib/bluefin/podman/podman stop -t 10 demo" in generated
    assert "ExecStopPost=-/usr/lib/bluefin/podman/podman rm -v -f -i demo" in generated


def test_podman_user_generator_rewrites_despite_quadlet_failure(tmp_path: Path):
    fake_quadlet = tmp_path / "quadlet"
    fake_quadlet.write_text(
        "#!/bin/sh\n"
        "set -eu\n"
        '[ "$1" = "-user" ]\n'
        'out="$2"\n'
        "printf '%s\\n' '[Service]' 'ExecStart=-/usr/bin/podman run --rm alpine' > \"$out/demo.service\"\n"
        "exit 3\n",
        encoding="utf-8",
    )
    fake_quadlet.chmod(0o755)

    out_dir = tmp_path / "out"
    out_dir.mkdir()
    env = os.environ.copy()
    env["BLUEFIN_PODMAN_QUADLET"] = str(fake_quadlet)
    result = subprocess.run(
        [str(PODMAN_FILES / "podman-user-generator"), str(out_dir)],
        env=env,
        check=False,
    )
    assert result.returncode == 3
    generated = (out_dir / "demo.service").read_text(encoding="utf-8")
    assert "ExecStart=-/usr/lib/bluefin/podman/podman run --rm alpine" in generated


def test_podman_user_generator_stdout_mode_propagates_quadlet_failure(tmp_path: Path):
    fake_quadlet = tmp_path / "quadlet"
    fake_quadlet.write_text(
        "#!/bin/sh\n"
        "set -eu\n"
        '[ "$1" = "-user" ]\n'
        "printf '%s\\n' '[Service]' 'ExecStart=-/usr/bin/podman run --rm alpine'\n"
        "exit 3\n",
        encoding="utf-8",
    )
    fake_quadlet.chmod(0o755)

    env = os.environ.copy()
    env["BLUEFIN_PODMAN_QUADLET"] = str(fake_quadlet)
    result = subprocess.run(
        [str(PODMAN_FILES / "podman-user-generator"), "-dryrun"],
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 3
    assert "ExecStart=-/usr/lib/bluefin/podman/podman run --rm alpine" in result.stdout


def test_podman_user_generator_works_without_findutils_and_preserves_symlinks(tmp_path: Path):
    import shutil

    fake_quadlet = tmp_path / "quadlet"
    mkdir_bin = shutil.which("mkdir")
    ln_bin = shutil.which("ln")
    assert mkdir_bin is not None and ln_bin is not None
    fake_quadlet.write_text(
        f"""#!/bin/sh
set -eu
[ "$1" = "-user" ]
out="$2"
printf '%s\\n' '[Service]' 'ExecStart=/usr/bin/podman run --rm alpine' 'ExecStop=/usr/bin/podman stop -t 10 demo' > "$out/demo.service"
"{mkdir_bin}" -p "$out/default.target.wants"
"{ln_bin}" -s ../demo.service "$out/default.target.wants/demo.service"
""",
        encoding="utf-8",
    )
    fake_quadlet.chmod(0o755)

    # Minimal PATH without find or awk, matching base /usr.
    min_bin = tmp_path / "min-bin"
    min_bin.mkdir()
    for tool in ("sh", "sed", "mktemp", "rm"):
        src = shutil.which(tool)
        assert src is not None, f"missing host tool {tool}"
        (min_bin / tool).symlink_to(src)

    out_dir = tmp_path / "out"
    out_dir.mkdir()
    env = {"PATH": str(min_bin), "BLUEFIN_PODMAN_QUADLET": str(fake_quadlet)}
    result = subprocess.run(
        [str(min_bin / "sh"), str(PODMAN_FILES / "podman-user-generator"), str(out_dir)],
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    generated = (out_dir / "demo.service").read_text(encoding="utf-8")
    assert "/usr/bin/podman" not in generated
    assert "ExecStart=/usr/lib/bluefin/podman/podman run --rm alpine" in generated
    assert "ExecStop=/usr/lib/bluefin/podman/podman stop -t 10 demo" in generated
    assert (out_dir / "default.target.wants" / "demo.service").is_symlink()


def test_podman_wrapper_handles_unset_home_and_remote_mode(tmp_path: Path):
    fake_podman = tmp_path / "fake-podman"
    fake_podman.write_text(
        "#!/bin/sh\n"
        "printf 'CONF=%s\\n' \"${CONTAINERS_STORAGE_CONF:-}\"\n"
        "printf 'ARGV=%s\\n' \"$*\"\n",
        encoding="utf-8",
    )
    fake_podman.chmod(0o755)
    wrapper = PODMAN_FILES / "podman"

    def run_wrapper(args: list[str], extra_env: dict[str, str]) -> str:
        env = {"BLUEFIN_PODMAN_BIN": str(fake_podman), **extra_env}
        res = subprocess.run([str(wrapper), *args], env=env, capture_output=True, text=True, check=True)
        return res.stdout

    # Unset HOME / XDG_CONFIG_HOME / CONTAINER_HOST: must not fail and passes --module.
    out = run_wrapper(["--version"], {})
    assert "CONF=/usr/lib/bluefin/podman/storage.conf\n" in out
    assert "ARGV=--module /usr/lib/bluefin/podman/containers.conf --version\n" in out

    # CONTAINER_HOST enables remote mode: omit --module.
    out = run_wrapper(["info"], {"CONTAINER_HOST": "unix:///run/user/1000/bluefin-podman/api.sock"})
    assert "ARGV=info\n" in out

    # Leading --remote=false overrides CONTAINER_HOST: restore --module.
    out = run_wrapper(["--remote=false", "info"], {"CONTAINER_HOST": "unix:///run/user/1000/bluefin-podman/api.sock"})
    assert "ARGV=--module /usr/lib/bluefin/podman/containers.conf --remote=false info\n" in out

    # Leading -r / --remote enables remote mode: omit --module.
    assert "ARGV=-r info\n" in run_wrapper(["-r", "info"], {})
    assert "ARGV=--remote info\n" in run_wrapper(["--remote", "info"], {})
    assert "ARGV=--remote=1 info\n" in run_wrapper(["--remote=1", "info"], {})

    # Endpoint flags and env vars (even empty) mirror podman IsRemote().
    assert "ARGV=--connection box info\n" in run_wrapper(["--connection", "box", "info"], {})
    assert "ARGV=-c box info\n" in run_wrapper(["-c", "box", "info"], {})
    assert "ARGV=-cbox info\n" in run_wrapper(["-cbox", "info"], {})
    assert "ARGV=--url unix:///x info\n" in run_wrapper(["--url", "unix:///x", "info"], {})
    assert "ARGV=--host=unix:///x info\n" in run_wrapper(["--host=unix:///x", "info"], {})
    assert "ARGV=--context prod info\n" in run_wrapper(["--context", "prod", "info"], {})
    assert "ARGV=info\n" in run_wrapper(["info"], {"CONTAINER_CONNECTION": "box"})
    assert "ARGV=info\n" in run_wrapper(["info"], {"CONTAINER_HOST": ""})

    # Flags taking a separate value before --remote / --remote=false.
    assert "ARGV=--log-level debug --remote info\n" in run_wrapper(["--log-level", "debug", "--remote", "info"], {})
    out = run_wrapper(
        ["--log-level", "debug", "--remote=false", "info"],
        {"CONTAINER_HOST": "unix:///run/user/1000/bluefin-podman/api.sock"},
    )
    assert "ARGV=--module /usr/lib/bluefin/podman/containers.conf --log-level debug --remote=false info\n" in out

    # Subcommand -r (e.g. rm -r) must NOT be mistaken for remote mode.
    out = run_wrapper(["rm", "-r", "demo"], {})
    assert "ARGV=--module /usr/lib/bluefin/podman/containers.conf rm -r demo\n" in out


def test_podman_tmpfiles_copies_defaults_from_share_containers() -> None:
    rules = tmpfiles(PODMAN_FILES / "tmpfiles.conf")
    assert rules == [
        Tmpfile("d", "/etc/containers", "0755", "root", "root", "-", "-"),
        Tmpfile("C", "/etc/containers/policy.json", "0644", "root", "root", "-", "/usr/lib/bluefin/podman/share/containers/policy.json"),
        Tmpfile("C", "/etc/containers/registries.conf", "0644", "root", "root", "-", "/usr/lib/bluefin/podman/share/containers/registries.conf"),
        Tmpfile("C", "/etc/containers/registries.d", "-", "root", "root", "-", "/usr/lib/bluefin/podman/share/containers/registries.d"),
        Tmpfile("C", "/etc/containers/registries.conf.d", "-", "root", "root", "-", "/usr/lib/bluefin/podman/share/containers/registries.conf.d"),
    ]
    runtime_text = RUNTIME_BST.read_text(encoding="utf-8")
    assert 'cp -a "/podman%{datadir}/containers/." "$root/share/containers/"' in runtime_text
    assert "/podman/etc/containers" not in runtime_text
    for expected in (
        'test -f "$root/share/containers/$f"',
        'test -d "$root/share/containers/$d"',
        'test -n "$(ls -A "$root/share/containers/$d")"',
    ):
        assert expected in runtime_text


def test_podman_runtime_sets_relative_rpath_for_all_dynamic_binaries_and_libs(tmp_path: Path):
    element = yaml.safe_load(RUNTIME_BST.read_text(encoding="utf-8"))
    install_script = element["config"]["install-commands"][0]

    fake_podman = tmp_path / "podman-stage"
    install_root = tmp_path / "install-root"
    bindir = fake_podman / "usr" / "bin"
    libexecdir = fake_podman / "usr" / "libexec" / "podman"
    libdir = fake_podman / "usr" / "lib" / "x86_64-linux-gnu"
    datadir = fake_podman / "usr" / "share" / "containers"
    for d in (
        bindir,
        libexecdir,
        libdir,
        datadir,
        datadir / "registries.d",
        datadir / "registries.conf.d",
    ):
        d.mkdir(parents=True)

    # Stub binaries: podman/crun/conmon also verify --version runs with LD_LIBRARY_PATH unset.
    version_stub = (
        "#!/bin/sh\n"
        'if [ -n "${LD_LIBRARY_PATH:-}" ]; then\n'
        '  echo "LD_LIBRARY_PATH must be unset" >&2\n'
        "  exit 9\n"
        "fi\n"
        '[ "${1:-}" = "--version" ] || exit 8\n'
        "echo stub 1.0\n"
    )
    dynamic_bins = ("podman", "crun", "pasta", "passt", "fuse-overlayfs", "nft", "conmon")
    for name in dynamic_bins:
        p = bindir / name
        p.write_text(version_stub, encoding="utf-8")
        p.chmod(0o755)
    # Static binary (catatonit) has no DT_NEEDED and must be skipped without failing set -eu.
    catatonit = bindir / "catatonit"
    catatonit.write_text("#!/bin/sh\n# STATIC\n", encoding="utf-8")
    catatonit.chmod(0o755)

    for name in ("netavark", "aardvark-dns", "quadlet"):
        p = libexecdir / name
        p.write_text("#!/bin/sh\n# DYNAMIC\n", encoding="utf-8")
        p.chmod(0o755)
    rootlessport = libexecdir / "rootlessport"
    rootlessport.write_text("#!/bin/sh\n# STATIC\n", encoding="utf-8")
    rootlessport.chmod(0o755)

    # Shared libraries: regular dynamic libs (including read-only and symlinked sonames),
    # plus glibc special files (ld-linux, libc.so.6, ASCII linker script) that must be skipped.
    (libdir / "libgpgme.so.45.0.0").write_text("DYNAMIC_LIB\n", encoding="utf-8")
    (libdir / "libgpgme.so.45.0.0").chmod(0o444)
    (libdir / "libgpgme.so.45").symlink_to("libgpgme.so.45.0.0")
    (libdir / "libassuan.so.9").write_text("DYNAMIC_LIB\n", encoding="utf-8")
    (libdir / "libcrun.so.0").write_text("DYNAMIC_LIB\n", encoding="utf-8")
    (libdir / "ld-linux-x86-64.so.2").write_text("DYNAMIC_LIB\n", encoding="utf-8")
    (libdir / "ld-linux-aarch64.so.1").write_text("DYNAMIC_LIB\n", encoding="utf-8")
    (libdir / "libc.so.6").write_text("DYNAMIC_LIB\n", encoding="utf-8")
    (libdir / "libc.so").write_text("/* GNU ld script */\n", encoding="utf-8")
    (libdir / "libm.so").write_text("/* GNU ld script */\n", encoding="utf-8")

    (datadir / "seccomp.json").write_text("{}\n", encoding="utf-8")
    (datadir / "policy.json").write_text("{}\n", encoding="utf-8")
    (datadir / "registries.conf").write_text("[registries]\n", encoding="utf-8")
    (datadir / "registries.d" / "default.yaml").write_text("default-docker:\n", encoding="utf-8")
    (datadir / "registries.conf.d" / "000-shortnames.conf").write_text("[aliases]\n", encoding="utf-8")

    # Fake patchelf records --set-rpath calls and serves --print-needed / --print-rpath.
    tool_bin = tmp_path / "tool-bin"
    tool_bin.mkdir()
    rpath_state = tmp_path / "rpath-state"
    rpath_state.mkdir()
    rpath_log = tmp_path / "rpath.log"
    fake_patchelf = tool_bin / "patchelf"
    fake_patchelf.write_text(
        f"""#!/bin/sh
set -eu
state="{rpath_state}"
log="{rpath_log}"
key() {{ printf '%s' "$1" | tr '/' '_'; }}
case "$1" in
  --print-needed)
    target="$2"
    if grep -qE 'STATIC|GNU ld script' "$target" 2>/dev/null; then
      echo "patchelf: cannot find section '.dynamic'" >&2
      exit 1
    fi
    echo "libc.so.6"
    ;;
  --set-rpath)
    rpath="$2"
    target="$3"
    [ -w "$target" ] || {{ echo "not writable: $target" >&2; exit 1; }}
    printf '%s\\n' "$rpath" > "$state/$(key "$target")"
    printf '%s %s\\n' "$rpath" "$target" >> "$log"
    ;;
  --print-rpath)
    target="$2"
    cat "$state/$(key "$target")" 2>/dev/null || true
    ;;
  *)
    echo "unexpected patchelf args: $*" >&2
    exit 2
    ;;
esac
""",
        encoding="utf-8",
    )
    fake_patchelf.chmod(0o755)

    (tmp_path / "runtime-src").symlink_to(PODMAN_FILES)

    rendered = re.sub(
        r'(?<=["\s])/podman(?=[/%])',
        str(fake_podman),
        install_script,
    )
    rendered = (
        rendered.replace("%{install-root}", str(install_root))
        .replace("%{bindir}", "/usr/bin")
        .replace("%{libexecdir}", "/usr/libexec")
        .replace("%{libdir}", "/usr/lib/x86_64-linux-gnu")
        .replace("%{datadir}", "/usr/share")
    )

    env = os.environ.copy()
    env["PATH"] = f"{tool_bin}:{env.get('PATH', '/usr/bin:/bin')}"
    env["LD_LIBRARY_PATH"] = "/should/be/unset/for/smoke/check"
    res = subprocess.run(
        ["/bin/sh", "-c", rendered],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr

    root = install_root / "usr" / "lib" / "bluefin" / "podman"
    patched: dict[str, str] = {}
    for line in rpath_log.read_text(encoding="utf-8").splitlines():
        rpath, target = line.split(" ", 1)
        rel = str(Path(target).relative_to(root))
        patched[rel] = rpath

    for name in ("podman", "pasta", "passt", "fuse-overlayfs", "nft"):
        assert patched[f"bin/{name}"] == "$ORIGIN/../lib"
    assert patched["bin/crun"] == "$ORIGIN/../lib:/usr/lib/bluefin/podman/lib"
    assert "bin/catatonit" not in patched

    for name in ("conmon", "netavark", "aardvark-dns", "quadlet"):
        assert patched[f"libexec/podman/{name}"] == "$ORIGIN/../../lib"
    assert "libexec/podman/rootlessport" not in patched

    for name in ("libgpgme.so.45.0.0", "libgpgme.so.45", "libassuan.so.9", "libcrun.so.0"):
        assert patched[f"lib/{name}"] == "$ORIGIN"
    for skipped in ("ld-linux-x86-64.so.2", "ld-linux-aarch64.so.1", "libc.so.6", "libc.so", "libm.so"):
        assert f"lib/{skipped}" not in patched
