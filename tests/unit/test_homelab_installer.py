"""The USB installer's Homelab profiles, remote config fetch, and URL cache.

Advanced minimal still has no profile-specific provisioning; Home Server
uses a separate argument variable and does not change the Homelab helpers."""


import http.server
import json
import os
import re
import stat
import subprocess
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest
import yaml

from _systemd import SystemdFile

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "files" / "os" / "libexec" / "bluefin-homelab-install"
UNIT = ROOT / "files" / "os" / "creds" / "systemd" / "system" / "bluefin-homelab-install.service"
DROPIN = ROOT / "files" / "os" / "systemd" / "system" / "systemd-sysinstall.service.d" / "10-bluefin-installer.conf"
BOOT = ROOT / "elements" / "oci" / "bluefin-server-boot.bst"
CREDS_ELEMENT = ROOT / "elements" / "bluefin-server" / "os-creds-prov.bst"
IMAGE_ELEMENT = ROOT / "elements" / "oci" / "bluefin-server-image.bst"
ENV_FILE = "/run/bluefin-homelab-install/sysinstall.env"
UNATTENDED_CRED = "systemd.unit-dropin.systemd-sysinstall.service"

VALID_CP_BU = (
    "variant: fcos\n"
    "version: 1.7.0\n"
    "storage:\n"
    "  files:\n"
    "    - path: /etc/bluefin/homelab.conf\n"
    "      contents:\n"
    "        inline: |\n"
    "          HOMELAB_ROLE=control-plane\n"
)

VALID_NODE_BU = (
    "variant: fcos\n"
    "version: 1.7.0\n"
    "storage:\n"
    "  files:\n"
    "    - path: /etc/bluefin/homelab.conf\n"
    "      contents:\n"
    "        inline: |\n"
    "          HOMELAB_ROLE=node\n"
)

VALID_CP_IGN = json.dumps({
    "ignition": {"version": "3.6.0"},
    "storage": {
        "files": [
            {
                "path": "/etc/bluefin/homelab.conf",
                "contents": {"source": "data:,HOMELAB_ROLE%3Dcontrol-plane%0A"},
            }
        ]
    },
})

VALID_NODE_IGN = json.dumps({
    "ignition": {"version": "3.6.0"},
    "storage": {
        "files": [
            {
                "path": "/etc/bluefin/homelab.conf",
                "contents": {"source": "data:,HOMELAB_ROLE%3Dnode%0A"},
            }
        ]
    },
})


class Installer:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.creds = tmp / "creds"
        self.creds.mkdir()
        self.out = tmp / "run"
        self.out.mkdir()
        self.stick = tmp / "stick"
        (self.stick / "repart.d" / "10-esp.conf.d").mkdir(parents=True)
        self.esp_creds = tmp / "esp-creds"
        self.esp_creds.mkdir()
        for role in ("control-plane", "node"):
            (self.stick / f"homelab-{role}.bu").write_text("variant: fcos\nversion: 1.7.0\n", encoding="utf-8")

    def run(
        self,
        role: str,
        stdin: str = "",
        extra_env: dict[str, str] | None = None,
        creds_files: dict[str, str] | None = None,
        skip_net_wait: bool = True,
        **creds: str,
    ) -> subprocess.CompletedProcess[str]:
        (self.creds / "bluefin.install-homelab").write_text(role, encoding="utf-8")
        for name, value in creds.items():
            (self.creds / name.replace("_", "-").replace("--", ".")).write_text(value, encoding="utf-8")
        if creds_files:
            for name, value in creds_files.items():
                (self.creds / name).write_text(value, encoding="utf-8")
        env = {
            **os.environ,
            "CREDENTIALS_DIRECTORY": str(self.creds),
            "RUNTIME_DIRECTORY": str(self.out),
            "BLUEFIN_INSTALLER_HOMELAB": str(self.stick),
            "BLUEFIN_INSTALLER_ESP_CREDS": str(self.esp_creds),
            "BLUEFIN_SKIP_NET_WAIT": "1" if skip_net_wait else "0",
        }
        if extra_env:
            env.update(extra_env)
        return subprocess.run(["bash", str(SCRIPT)], env=env, input=stdin, capture_output=True, text=True, check=False)

    def args(self) -> list[str]:
        text = (self.out / "sysinstall.env").read_text(encoding="utf-8")
        assert text.startswith("BLUEFIN_INSTALL_ARGS=") and text.count("\n") == 1
        return text.removeprefix("BLUEFIN_INSTALL_ARGS=").split()

    def cache_lines(self) -> list[str]:
        p = self.stick / "config-urls"
        return p.read_text(encoding="utf-8").splitlines() if p.exists() else []


class SmartHTTPServer:
    """Minimal HTTP server serving static files and smart-HTTP git repos via git http-backend."""

    def __init__(self, static_root: Path, git_root: Path) -> None:
        self.static_root = static_root
        self.git_root = git_root

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                pass

            def _handle_git(self) -> None:
                path, _, query = self.path.partition("?")
                rel = path.removeprefix("/git")
                env = {
                    **os.environ,
                    "GIT_PROJECT_ROOT": str(git_root),
                    "GIT_HTTP_EXPORT_ALL": "1",
                    "PATH_INFO": rel,
                    "QUERY_STRING": query,
                    "REQUEST_METHOD": self.command,
                    "CONTENT_TYPE": self.headers.get("Content-Type", ""),
                }
                content_length = int(self.headers.get("Content-Length", "0") or "0")
                body = self.rfile.read(content_length) if content_length > 0 else b""
                proc = subprocess.run(["git", "http-backend"], input=body, env=env, capture_output=True, check=False)
                raw = proc.stdout
                sep = b"\r\n\r\n" if b"\r\n\r\n" in raw else b"\n\n"
                head, _, payload = raw.partition(sep)
                status = 200
                headers: list[tuple[str, str]] = []
                for line in head.decode("latin1").splitlines():
                    if ":" not in line:
                        continue
                    k, v = line.split(":", 1)
                    k, v = k.strip(), v.strip()
                    if k.lower() == "status":
                        status = int(v.split()[0])
                    else:
                        headers.append((k, v))
                self.send_response(status)
                for k, v in headers:
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def _handle_static(self) -> None:
                rel = self.path.partition("?")[0].lstrip("/")
                if rel == "truncated.bu":
                    body = b"variant: fcos\nversion: 1.7.0\nstorage:\n  files: []\n"
                    self.send_response(200)
                    self.send_header("Content-Length", "5000")
                    self.end_headers()
                    self.wfile.write(body)
                    self.wfile.flush()
                    self.close_connection = True
                    return
                target = (static_root / rel).resolve()
                if not str(target).startswith(str(static_root.resolve())) or not target.is_file():
                    self.send_response(404)
                    self.end_headers()
                    return
                data = target.read_bytes()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:
                if self.path.startswith("/git/"):
                    self._handle_git()
                else:
                    self._handle_static()

            def do_POST(self) -> None:
                if self.path.startswith("/git/"):
                    self._handle_git()
                else:
                    self.send_response(405)
                    self.end_headers()

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=5)


def make_bare_repo(tmp: Path, name: str, files: dict[str, str], symlinks: dict[str, str] | None = None) -> Path:
    work = tmp / f"work-{name}"
    work.mkdir()
    git_root = tmp / "git-repos"
    git_root.mkdir(exist_ok=True)
    bare = git_root / f"{name}.git"
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.invalid",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.invalid",
    }
    subprocess.run(["git", "init", "-b", "main", str(work)], check=True, env=env, capture_output=True)
    for rel, content in files.items():
        (work / rel).write_text(content, encoding="utf-8")
    if symlinks:
        for rel, target in symlinks.items():
            (work / rel).symlink_to(target)
    subprocess.run(["git", "-C", str(work), "add", "-A"], check=True, env=env, capture_output=True)
    subprocess.run(["git", "-C", str(work), "commit", "-m", "init"], check=True, env=env, capture_output=True)
    subprocess.run(["git", "clone", "--bare", str(work), str(bare)], check=True, env=env, capture_output=True)
    return bare


@pytest.fixture
def installer(tmp_path: Path) -> Installer:
    return Installer(tmp_path)


@pytest.fixture
def server(tmp_path: Path) -> Iterator[SmartHTTPServer]:
    static = tmp_path / "static"
    static.mkdir()
    git_root = tmp_path / "git-repos"
    git_root.mkdir()
    srv = SmartHTTPServer(static, git_root)
    srv.start()
    try:
        yield srv
    finally:
        srv.stop()


def test_control_plane_install_adds_the_seed_and_the_template(installer: Installer) -> None:
    result = installer.run("control-plane", stdin="0\n")
    assert result.returncode == 0, result.stderr
    assert installer.args() == [
        f"--definitions={installer.stick}/repart.d",
        f"--load-credential=ignition.config:{installer.stick}/homelab-control-plane.bu",
    ]
    assert not (installer.out / "passphrase").exists()


def test_empty_cache_enter_selects_offline_builtin_template(installer: Installer) -> None:
    result = installer.run("control-plane", stdin="\n")
    assert result.returncode == 0, result.stderr
    assert f"--load-credential=ignition.config:{installer.stick}/homelab-control-plane.bu" in installer.args()


def test_unattended_skips_all_prompts_and_uses_builtin_template(installer: Installer) -> None:
    result = installer.run("node", stdin="", creds_files={UNATTENDED_CRED: "[Service]\n"})
    assert result.returncode == 0, result.stderr
    assert installer.args() == [
        f"--definitions={installer.stick}/repart.d",
        f"--load-credential=ignition.config:{installer.stick}/homelab-node.bu",
    ]
    assert "Select the Ignition/Butane configuration source" not in result.stdout
    assert "Join passphrase:" not in result.stdout


def test_eof_cancels_cleanly_with_stdout_notice(installer: Installer) -> None:
    result = installer.run("control-plane", stdin="")
    assert result.returncode != 0
    assert not (installer.out / "sysinstall.env").exists()
    assert "Installation cancelled" in result.stdout


def test_quit_cancels_cleanly(installer: Installer) -> None:
    result = installer.run("control-plane", stdin="q\n")
    assert result.returncode != 0
    assert not (installer.out / "sysinstall.env").exists()
    assert "Installation cancelled" in result.stdout


def test_node_install_takes_the_passphrase_credential_without_asking(installer: Installer) -> None:
    result = installer.run("node", stdin="0\n", **{"bluefin-cluster--passphrase": "orbit maple candle river"})
    assert result.returncode == 0, result.stderr
    passphrase = installer.out / "passphrase"
    assert installer.args() == [
        f"--definitions={installer.stick}/repart.d",
        f"--load-credential=ignition.config:{installer.stick}/homelab-node.bu",
        f"--load-credential=bluefin-cluster.passphrase:{passphrase}",
    ]
    assert passphrase.read_text(encoding="utf-8") == "orbit maple candle river"
    assert stat.S_IMODE(passphrase.stat().st_mode) == 0o600
    assert "Join passphrase:" not in result.stdout
    assert "orbit" not in result.stdout + result.stderr


def test_node_install_asks_for_the_passphrase_on_the_console(installer: Installer) -> None:
    result = installer.run("node", stdin="0\norbit-maple-candle-river\n")
    assert result.returncode == 0, result.stderr
    assert "Join passphrase:" in result.stdout
    assert "homelab-node.bu on this stick" in result.stdout
    assert (installer.out / "passphrase").read_text(encoding="utf-8") == "orbit-maple-candle-river"
    assert installer.args()[-1] == f"--load-credential=bluefin-cluster.passphrase:{installer.out}/passphrase"


def test_an_empty_answer_leaves_the_passphrase_to_the_template(installer: Installer) -> None:
    result = installer.run("node", stdin="0\n\n")
    assert result.returncode == 0, result.stderr
    assert not (installer.out / "passphrase").exists()
    assert not [a for a in installer.args() if "passphrase" in a]


def test_an_unknown_role_or_a_stick_without_templates_fails(installer: Installer) -> None:
    assert installer.run("worker", stdin="0\n").returncode != 0
    (installer.stick / "homelab-node.bu").unlink()
    missing = installer.run("node", stdin="0\n\n")
    assert missing.returncode != 0
    assert "homelab-node.bu is missing from the installer" in missing.stderr
    assert f"contents of {installer.stick}:" in missing.stderr
    assert "homelab-control-plane.bu" in missing.stderr


def test_empty_template_or_missing_directory_logs_installer_state(installer: Installer) -> None:
    template = installer.stick / "homelab-node.bu"
    template.write_text("", encoding="utf-8")
    empty = installer.run("node", stdin="\n")
    assert empty.returncode != 0
    assert "0 bytes" in empty.stderr
    assert "homelab-node.bu is missing from the installer" in empty.stderr

    installer.stick = installer.stick / "absent"
    absent = installer.run("node", stdin="\n")
    assert absent.returncode != 0
    assert f"directory {installer.stick} does not exist" in absent.stderr
    assert "homelab-node.bu is missing from the installer" in absent.stderr


def test_empty_or_missing_repart_dir_fails_with_diagnostics(installer: Installer) -> None:
    (installer.stick / "repart.d" / "10-esp.conf.d").rmdir()
    empty = installer.run("control-plane")
    assert empty.returncode != 0
    assert "repart.d is missing or empty on the installer" in empty.stderr
    assert f"contents of {installer.stick}:" in empty.stderr

    (installer.stick / "repart.d").rmdir()
    missing = installer.run("control-plane")
    assert missing.returncode != 0
    assert "repart.d is missing or empty on the installer" in missing.stderr

    (installer.stick / "repart.d").write_text("not a dir\n", encoding="utf-8")
    not_dir = installer.run("control-plane")
    assert not_dir.returncode != 0
    assert "repart.d is missing or empty on the installer" in not_dir.stderr


def test_truncated_download_is_rejected_and_not_cached(installer: Installer, server: SmartHTTPServer) -> None:
    url = f"{server.base_url}/truncated.bu"
    result = installer.run("control-plane", stdin=f"n\n{url}\nyes\n0\n")
    assert result.returncode == 0, result.stderr
    assert "Failed to fetch" in result.stdout
    assert "curl exit 18" in result.stdout
    assert "Validated config:" not in result.stdout
    assert installer.cache_lines() == []
    assert f"--load-credential=ignition.config:{installer.stick}/homelab-control-plane.bu" in installer.args()


def test_curl_tls_error_shows_error_and_ca_hint(installer: Installer, tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_curl = bin_dir / "curl"
    fake_curl.write_text("#!/usr/bin/bash\necho 'SSL certificate problem: self-signed' >&2\nexit 60\n", encoding="utf-8")
    fake_curl.chmod(0o755)
    result = installer.run(
        "control-plane",
        stdin="n\nhttps://example.invalid/cp.bu\n0\n",
        extra_env={"PATH": f"{bin_dir}:{os.environ['PATH']}"},
    )
    assert result.returncode == 0, result.stderr
    assert "Failed to fetch" in result.stdout
    assert "curl exit 60" in result.stdout
    assert "Hint: For TLS errors" in result.stdout


@pytest.mark.parametrize(
    "bad_url",
    [
        "ftp://example.com/homelab.bu",
        "ssh://git@example.com/repo.git",
        "git@example.com:repo.git",
        "-o/tmp/evil",
        "https://user:pass@example.com/homelab.bu",
        "https://example.com/homelab.bu#frag",
        "https://example.com/has space.bu",
        "https://example.com/ctrl\x07char.bu",
        "https:///no-host.bu",
        "https://example.com:notaport/homelab.bu",
    ],
)
def test_invalid_urls_are_rejected(installer: Installer, bad_url: str) -> None:
    result = installer.run("control-plane", stdin=f"n\n{bad_url}\n0\n")
    assert result.returncode == 0, result.stderr
    assert "Invalid URL:" in result.stdout
    assert installer.cache_lines() == []
    assert f"--load-credential=ignition.config:{installer.stick}/homelab-control-plane.bu" in installer.args()


def test_raw_bu_fetch_with_quoted_version_crlf_and_inline_tab(installer: Installer, server: SmartHTTPServer) -> None:
    content = (
        "---\r\n"
        "variant: 'fcos'\r\n"
        'version: "1.7.0"\r\n'
        "storage:\r\n"
        "  files:\r\n"
        "    - path: /etc/bluefin/homelab.conf\r\n"
        "      contents:\r\n"
        "        inline: |\r\n"
        "          HOMELAB_ROLE=control-plane\r\n"
        "          \t# indented tab inside inline block\r\n"
    )
    (server.static_root / "homelab-control-plane.bu").write_text(content, encoding="utf-8")
    url = f"{server.base_url}/homelab-control-plane.bu"
    result = installer.run("control-plane", stdin=f"n\n{url}\nyes\n")
    assert result.returncode == 0, result.stderr
    assert "Validated config:" in result.stdout
    assert f"--load-credential=ignition.config:{installer.out}/fetched.bu" in installer.args()
    assert installer.cache_lines() == [url]


@pytest.mark.parametrize("ext", [".yaml", ".YML"])
def test_raw_yaml_and_yml_extensions_use_curl(installer: Installer, server: SmartHTTPServer, ext: str) -> None:
    name = f"custom-cp{ext}"
    (server.static_root / name).write_text(VALID_CP_BU, encoding="utf-8")
    url = f"{server.base_url}/{name}"
    result = installer.run("control-plane", stdin=f"n\n{url}\nyes\n")
    assert result.returncode == 0, result.stderr
    assert f"Fetching {url}" in result.stdout
    assert installer.cache_lines() == [url]


def test_query_string_url_fetches_but_is_not_cached(installer: Installer, server: SmartHTTPServer) -> None:
    (server.static_root / "homelab-control-plane.bu").write_text(VALID_CP_BU, encoding="utf-8")
    url = f"{server.base_url}/homelab-control-plane.bu?token=supersecret"
    result = installer.run("control-plane", stdin=f"n\n{url}\nyes\n")
    assert result.returncode == 0, result.stderr
    assert "not saved to the USB stick" in result.stdout
    assert installer.cache_lines() == []


def test_declined_http_never_fetches(installer: Installer, server: SmartHTTPServer) -> None:
    (server.static_root / "homelab-control-plane.bu").write_text(VALID_CP_BU, encoding="utf-8")
    url = f"{server.base_url}/homelab-control-plane.bu"
    result = installer.run("control-plane", stdin=f"n\n{url}\nno\n0\n")
    assert result.returncode == 0, result.stderr
    assert "Cancelled plain HTTP fetch." in result.stdout
    assert "Fetching " not in result.stdout
    assert installer.cache_lines() == []


def test_raw_ign_validation_accepts_valid_and_rejects_bad(installer: Installer, server: SmartHTTPServer) -> None:
    (server.static_root / "bad.ign").write_text('{"foo":"bar"}', encoding="utf-8")
    (server.static_root / "homelab-node.ign").write_text(VALID_NODE_IGN, encoding="utf-8")
    bad_url = f"{server.base_url}/bad.ign"
    good_url = f"{server.base_url}/homelab-node.ign"
    result = installer.run("node", stdin=f"n\n{bad_url}\nyes\nn\n{good_url}\nyes\nmy-pass\n")
    assert result.returncode == 0, result.stderr
    assert "Ignition JSON is invalid" in result.stdout
    assert f"Press Enter alone if {good_url}" in result.stdout
    assert "on this stick" not in result.stdout
    assert installer.cache_lines() == [good_url]


def test_html_nul_and_oversized_configs_are_rejected(installer: Installer, server: SmartHTTPServer) -> None:
    (server.static_root / "page.bu").write_text("<!DOCTYPE html><html><body>oops</body></html>", encoding="utf-8")
    (server.static_root / "nul.bu").write_bytes(b"variant: fcos\nversion: 1.7.0\n\x00")
    (server.static_root / "big.bu").write_text(VALID_CP_BU + ("#" * 600_000), encoding="utf-8")
    (server.static_root / "tab.bu").write_text("\tvariant: fcos\nversion: 1.7.0\n", encoding="utf-8")
    stdin = (
        f"n\n{server.base_url}/page.bu\nyes\n"
        f"n\n{server.base_url}/nul.bu\nyes\n"
        f"n\n{server.base_url}/big.bu\nyes\n"
        f"n\n{server.base_url}/tab.bu\nyes\n"
        "0\n"
    )
    result = installer.run("control-plane", stdin=stdin)
    assert result.returncode == 0, result.stderr
    assert "looks like HTML" in result.stdout
    assert "NUL bytes" in result.stdout
    assert "leading tab" in result.stdout
    assert installer.cache_lines() == []


def test_git_fetch_bu_and_ign_fallback(installer: Installer, server: SmartHTTPServer) -> None:
    make_bare_repo(
        installer.tmp,
        "homelab",
        {
            "homelab-control-plane.bu": VALID_CP_BU,
            "homelab-node.ign": VALID_NODE_IGN,
        },
    )
    repo_url = f"{server.base_url}/git/homelab.git"
    cp_res = installer.run("control-plane", stdin=f"n\n{repo_url}\nyes\n")
    assert cp_res.returncode == 0, cp_res.stderr
    assert "homelab-control-plane.bu" in cp_res.stdout
    assert installer.cache_lines() == [repo_url]

    # Node boot reuses cached [1] Git repo URL by default and falls back to .ign.
    node_res = installer.run("node", stdin="\nyes\npass123\n")
    assert node_res.returncode == 0, node_res.stderr
    assert "Choice [1]:" in node_res.stdout
    assert f"({repo_url} (homelab-node.ign))" in node_res.stdout or "homelab-node.ign" in node_res.stdout
    assert (installer.out / "fetched.bu").read_text(encoding="utf-8") == VALID_NODE_IGN


def test_git_fetch_rejects_symlink_and_oversized_blob(installer: Installer, server: SmartHTTPServer) -> None:
    make_bare_repo(
        installer.tmp,
        "sym",
        {"target.bu": VALID_NODE_BU},
        symlinks={"homelab-node.bu": "target.bu"},
    )
    make_bare_repo(
        installer.tmp,
        "big",
        {"homelab-node.bu": VALID_NODE_BU + ("#" * 600_000)},
    )
    stdin = (
        f"n\n{server.base_url}/git/sym.git\nyes\n"
        f"n\n{server.base_url}/git/big.git\nyes\n"
        "0\n\n"
    )
    result = installer.run("node", stdin=stdin)
    assert result.returncode == 0, result.stderr
    assert "Refusing symlink homelab-node.bu" in result.stdout
    assert "outside the allowed range" in result.stdout


def test_role_mismatch_guard_requires_yes_both_directions(installer: Installer, server: SmartHTTPServer) -> None:
    (server.static_root / "cp.bu").write_text(VALID_CP_BU, encoding="utf-8")
    (server.static_root / "cp.ign").write_text(VALID_CP_IGN, encoding="utf-8")
    (server.static_root / "node.bu").write_text(VALID_NODE_BU, encoding="utf-8")

    # Node rejects CP .bu and .ign unless confirmed with yes.
    r1 = installer.run(
        "node",
        stdin=f"n\n{server.base_url}/cp.bu\nyes\nno\nn\n{server.base_url}/cp.ign\nyes\nyes\npass\n",
    )
    assert r1.returncode == 0, r1.stderr
    assert r1.stdout.count("Role mismatch detected!") == 2
    assert "Skipped config due to role mismatch." in r1.stdout

    # Control plane rejects node .bu unless confirmed.
    r2 = installer.run("control-plane", stdin=f"n\n{server.base_url}/node.bu\nyes\nno\n0\n")
    assert r2.returncode == 0, r2.stderr
    assert "Role mismatch detected!" in r2.stdout
    assert f"--load-credential=ignition.config:{installer.stick}/homelab-control-plane.bu" in installer.args()


def test_non_blocking_warnings_for_ssh_placeholder_and_esp_cred(installer: Installer, server: SmartHTTPServer) -> None:
    (installer.esp_creds / "ignition.config.cred").write_text("dummy", encoding="utf-8")
    (server.static_root / "cp.bu").write_text(
        "variant: fcos\nversion: 1.7.0\npasswd:\n  users:\n    - name: root\n      ssh_authorized_keys:\n        - \"# REPLACE\"\n",
        encoding="utf-8",
    )
    result = installer.run("control-plane", stdin=f"n\n{server.base_url}/cp.bu\nyes\n")
    assert result.returncode == 0, result.stderr
    assert "ignition.config.cred already exists" in result.stdout
    assert '"# REPLACE" SSH key placeholder' in result.stdout
    assert "does not mention HOMELAB_ROLE" in result.stdout


def test_cache_sanitization_dedup_mru_cap_and_role_safe_default(installer: Installer, server: SmartHTTPServer) -> None:
    # Seed cache with CRLF, comments, ANSI/control chars, duplicates, and >10 items.
    raw_lines = [
        "# comment line\r\n",
        "\r\n",
        "https://bad.example/\x1b[31mred.bu\r\n",
        "https://cp.example/homelab-control-plane.bu\r\n",
        "https://cp.example/homelab-control-plane.bu\r\n",
    ] + [f"https://example.com/repo-{i}.git\r\n" for i in range(12)]
    (installer.stick / "config-urls").write_bytes("".join(raw_lines).encode("utf-8"))

    # On node boot, [1] is homelab-control-plane.bu -> default MUST be [0].
    res_node = installer.run("node", stdin="\n\n")
    assert res_node.returncode == 0, res_node.stderr
    assert "Choice [0]:" in res_node.stdout
    assert "\x1b[31m" not in res_node.stdout

    # On control-plane boot, [1] matches role -> default MUST be [1].
    # Use e) Edit on entry 1 to point at our local server and verify MRU + cap 10.
    (server.static_root / "edited-cp.bu").write_text(VALID_CP_BU, encoding="utf-8")
    edited_url = f"{server.base_url}/edited-cp.bu"
    res_cp = installer.run("control-plane", stdin=f"e\n1\n{edited_url}\nyes\n")
    assert res_cp.returncode == 0, res_cp.stderr
    assert "Choice [1]:" in res_cp.stdout
    lines = installer.cache_lines()
    assert lines[0] == edited_url
    assert len(lines) == 10
    assert len(set(lines)) == 10


@pytest.mark.parametrize("name,ext,role,expect_mismatch", [
    ("homelab-control-plane", "bu", "control-plane", False),
    ("homelab-control-plane", "ign", "control-plane", False),
    ("homelab-node", "bu", "node", False),
    ("homelab-node", "ign", "node", False),
    ("homelab-control-plane", "bu", "node", True),
    ("homelab-control-plane", "ign", "node", True),
    ("homelab-node", "bu", "control-plane", True),
    ("homelab-node", "ign", "control-plane", True),
])
def test_stock_templates_role_mismatch_check(
    installer: Installer,
    server: SmartHTTPServer,
    name: str,
    ext: str,
    role: str,
    expect_mismatch: bool,
) -> None:
    tmpl = ROOT / "files" / "homelab" / "templates" / f"{name}.{ext}"
    (server.static_root / tmpl.name).write_bytes(tmpl.read_bytes())
    url = f"{server.base_url}/{tmpl.name}"
    if expect_mismatch:
        stdin = f"n\n{url}\nyes\nno\n0\n" + ("\n" if role == "node" else "")
    else:
        stdin = f"n\n{url}\nyes\n" + ("\n" if role == "node" else "")
    result = installer.run(role, stdin=stdin)
    assert result.returncode == 0, result.stderr
    assert ("Role mismatch detected!" in result.stdout) is expect_mismatch


def test_edit_accepts_leading_zero_index_without_octal_error(installer: Installer, server: SmartHTTPServer) -> None:
    urls = [f"https://example.com/repo-{i}.git\n" for i in range(9)]
    (installer.stick / "config-urls").write_text("".join(urls), encoding="utf-8")
    (server.static_root / "edited.bu").write_text(VALID_CP_BU, encoding="utf-8")
    url = f"{server.base_url}/edited.bu"
    result = installer.run("control-plane", stdin=f"e\n08\n{url}\nyes\n")
    assert result.returncode == 0, result.stderr
    assert installer.cache_lines()[0] == url


def test_ensure_network_ip_mdns_dns_and_timeout(installer: Installer, server: SmartHTTPServer, tmp_path: Path) -> None:
    (server.static_root / "cp.bu").write_text(VALID_CP_BU, encoding="utf-8")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    resolv = tmp_path / "resolv.conf"
    path_env = f"{bin_dir}:{os.environ['PATH']}"

    systemctl = bin_dir / "systemctl"
    systemctl.write_text("#!/usr/bin/bash\nexit 0\n", encoding="utf-8")
    systemctl.chmod(0o755)
    networkctl = bin_dir / "networkctl"
    networkctl.write_text("#!/usr/bin/bash\necho '2 enp0s3 ether routable configured'\n", encoding="utf-8")
    networkctl.chmod(0o755)

    # IP literal succeeds without resolv.conf.
    ip_url = f"{server.base_url}/cp.bu"
    r_ip = installer.run(
        "control-plane",
        stdin=f"n\n{ip_url}\nyes\n",
        skip_net_wait=False,
        extra_env={"PATH": path_env, "BLUEFIN_NET_TIMEOUT": "1", "BLUEFIN_RESOLV_CONF": str(resolv)},
    )
    assert r_ip.returncode == 0, r_ip.stderr
    assert "Bringing up wired network (DHCP)..." in r_ip.stdout

    # .local host succeeds when systemd-resolved is active even without nameserver.
    fake_curl = bin_dir / "curl"
    fake_curl.write_text(
        f"#!/usr/bin/bash\nout=''\nwhile [ $# -gt 0 ]; do [ \"$1\" = -o ] && {{ out=\"$2\"; shift 2; }} || shift; done\nprintf '%s' '{VALID_CP_BU}' > \"$out\"\n",
        encoding="utf-8",
    )
    fake_curl.chmod(0o755)
    r_local = installer.run(
        "control-plane",
        stdin="n\nhttps://git.local/cp.bu\n",
        skip_net_wait=False,
        extra_env={"PATH": path_env, "BLUEFIN_NET_TIMEOUT": "1", "BLUEFIN_RESOLV_CONF": str(resolv)},
    )
    assert r_local.returncode == 0, r_local.stderr
    assert "Validated config:" in r_local.stdout

    # Regular hostname fails resolver wait without nameserver, then operator falls back to 0.
    r_nodns = installer.run(
        "control-plane",
        stdin="n\nhttps://git.example.com/cp.bu\n0\n",
        skip_net_wait=False,
        extra_env={"PATH": path_env, "BLUEFIN_NET_TIMEOUT": "1", "BLUEFIN_RESOLV_CONF": str(resolv)},
    )
    assert r_nodns.returncode == 0, r_nodns.stderr
    assert "Resolver did not become ready" in r_nodns.stdout

    # With nameserver present, regular hostname succeeds.
    resolv.write_text("nameserver 192.0.2.1\n", encoding="utf-8")
    r_dns = installer.run(
        "control-plane",
        stdin="n\nhttps://git.example.com/cp.bu\n",
        skip_net_wait=False,
        extra_env={"PATH": path_env, "BLUEFIN_NET_TIMEOUT": "1", "BLUEFIN_RESOLV_CONF": str(resolv)},
    )
    assert r_dns.returncode == 0, r_dns.stderr
    assert "Validated config:" in r_dns.stdout

    # No routable link times out cleanly and allows offline fallback.
    networkctl.write_text("#!/usr/bin/bash\necho '2 enp0s3 ether no-carrier unbound'\n", encoding="utf-8")
    r_nolink = installer.run(
        "control-plane",
        stdin="n\nhttps://git.example.com/cp.bu\n0\n",
        skip_net_wait=False,
        extra_env={"PATH": path_env, "BLUEFIN_NET_TIMEOUT": "1", "BLUEFIN_RESOLV_CONF": str(resolv)},
    )
    assert r_nolink.returncode == 0, r_nolink.stderr
    assert "did not become routable" in r_nolink.stdout


def test_ca_bundle_merge_and_malformed_ca_fallback(installer: Installer, tmp_path: Path) -> None:
    sys_ca = tmp_path / "sys-ca.crt"
    sys_ca.write_text("-----BEGIN CERTIFICATE-----\nSYS\n-----END CERTIFICATE-----\n", encoding="utf-8")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_curl = bin_dir / "curl"
    curl_log = tmp_path / "curl.log"
    fake_curl.write_text(
        f"""#!/usr/bin/bash
printf 'CA=%s\\n' "${{CURL_CA_BUNDLE:-}}" >> "{curl_log}"
out=""
while [ $# -gt 0 ]; do
  if [ "$1" = "-o" ]; then out="$2"; shift 2; else shift; fi
done
printf '%s' '{VALID_CP_BU}' > "$out"
""",
        encoding="utf-8",
    )
    fake_curl.chmod(0o755)
    path_env = f"{bin_dir}:{os.environ['PATH']}"

    (installer.stick / "ca.crt").write_text(
        "-----BEGIN CERTIFICATE-----\nLAN\n-----END CERTIFICATE-----\n", encoding="utf-8"
    )
    r1 = installer.run(
        "control-plane",
        stdin="n\nhttps://example.invalid/cp.bu\n",
        extra_env={"PATH": path_env, "BLUEFIN_SYSTEM_CA_BUNDLE": str(sys_ca)},
    )
    assert r1.returncode == 0, r1.stderr
    assert "Using custom LAN CA certificate" in r1.stdout
    bundle = (installer.out / "ca-bundle.crt").read_text(encoding="utf-8")
    assert "SYS" in bundle and "LAN" in bundle
    assert f"CA={installer.out}/ca-bundle.crt" in curl_log.read_text(encoding="utf-8")

    # Malformed CA falls back to system CAs without failing.
    (installer.stick / "ca.crt").write_text("not a cert", encoding="utf-8")
    r2 = installer.run(
        "control-plane",
        stdin="n\nhttps://example.invalid/cp.bu\n",
        extra_env={"PATH": path_env, "BLUEFIN_SYSTEM_CA_BUNDLE": str(sys_ca)},
    )
    assert r2.returncode == 0, r2.stderr
    assert "invalid or oversized" in r2.stdout


def test_mount_remount_rw_ro_and_readonly_media_fallback(installer: Installer, server: SmartHTTPServer, tmp_path: Path) -> None:
    (server.static_root / "homelab-control-plane.bu").write_text(VALID_CP_BU, encoding="utf-8")
    url = f"{server.base_url}/homelab-control-plane.bu"

    ok_bin = tmp_path / "bin-ok"
    ok_bin.mkdir()
    mount_log = tmp_path / "mount.log"
    fake_mount_ok = ok_bin / "mount"
    fake_mount_ok.write_text(f'#!/usr/bin/bash\nprintf "%s\\n" "$*" >> "{mount_log}"\nexit 0\n', encoding="utf-8")
    fake_mount_ok.chmod(0o755)
    r_ok = installer.run(
        "control-plane",
        stdin=f"n\n{url}\nyes\n",
        extra_env={"BLUEFIN_INSTALLER_MOUNT": "/run/bluefin/installer", "PATH": f"{ok_bin}:{os.environ['PATH']}"},
    )
    assert r_ok.returncode == 0, r_ok.stderr
    calls = mount_log.read_text(encoding="utf-8").splitlines()
    assert "-o remount,rw,nosuid,nodev,noexec /run/bluefin/installer" in calls
    assert "-o remount,ro,nosuid,nodev,noexec /run/bluefin/installer" in calls
    assert installer.cache_lines() == [url]

    ro_bin = tmp_path / "bin-ro"
    ro_bin.mkdir()
    fake_mount_ro = ro_bin / "mount"
    fake_mount_ro.write_text("#!/usr/bin/bash\nexit 32\n", encoding="utf-8")
    fake_mount_ro.chmod(0o755)
    r_ro = installer.run(
        "control-plane",
        stdin=f"n\n{url}\nyes\n",
        extra_env={"BLUEFIN_INSTALLER_MOUNT": "/run/bluefin/installer", "PATH": f"{ro_bin}:{os.environ['PATH']}"},
    )
    assert r_ro.returncode == 0, r_ro.stderr
    assert "read-only" in r_ro.stdout
    assert f"--load-credential=ignition.config:{installer.out}/fetched.bu" in installer.args()


def test_config_urls_never_copied_to_installed_node() -> None:
    text = IMAGE_ELEMENT.read_text(encoding="utf-8")
    match = re.search(r"50-bluefin-homelab\.conf.*?(?=\n\s*#)", text, re.S)
    assert "CopyFiles=/run/bluefin/installer/bluefin/extensions:/bluefin/extensions" in text
    assert "CopyFiles=/run/bluefin/installer/bluefin/homelab" not in text
    assert match is None or "config-urls" not in match.group(0)


def test_unit_runs_only_from_a_homelab_entry_before_sysinstall() -> None:
    unit = SystemdFile(UNIT)
    assert unit.value("Unit", "ConditionCredential") == "bluefin.install-homelab"
    assert "systemd-sysinstall.service" in unit.words("Unit", "Before")
    assert unit.value("Service", "RemainAfterExit") == "yes"
    assert unit.value("Service", "RuntimeDirectory") == "bluefin-homelab-install"
    assert set(unit.values("Service", "ImportCredential")) == {
        "bluefin.install-homelab",
        "bluefin-cluster.passphrase",
        UNATTENDED_CRED + "*",
    }
    assert "install -Dm0755 libexec-src/bluefin-homelab-install" in CREDS_ELEMENT.read_text(encoding="utf-8")
    assert SCRIPT.stat().st_mode & stat.S_IXUSR


def test_sysinstall_appends_independent_profile_arguments_before_the_target() -> None:
    dropin = SystemdFile(DROPIN)
    exec_start = dropin.values("Service", "ExecStart")[-1]
    assert exec_start.split()[-3:] == [
        "$BLUEFIN_INSTALL_ARGS", "$BLUEFIN_HOME_SERVER_INSTALL_ARGS", "$BLUEFIN_INSTALL_TARGET"
    ]
    # Empty profile variables add no argv; advanced minimal keeps its root
    # first-boot credential. Home's template alone masks that root prompt.
    [argv] = dropin.commands()
    assert argv[-1] == "--set-credential=bluefin.prompt-root-password:1"
    assert "BLUEFIN_INSTALL_ARGS=" in dropin.words("Service", "Environment")
    assert f"-{ENV_FILE}" in dropin.values("Service", "EnvironmentFile")
    assert "bluefin-homelab-install.service" in dropin.words("Unit", "Requires")
    assert "bluefin-homelab-install.service" in dropin.words("Unit", "After")
    disk_unit = SystemdFile(
        ROOT / "files" / "os" / "creds" / "systemd" / "system" / "bluefin-installer-disk.service"
    )
    assert "bluefin-homelab-install.service" in disk_unit.words("Unit", "Requires")
    assert "bluefin-homelab-install.service" in disk_unit.words("Unit", "After")
    assert "RuntimeDirectory=bluefin-homelab-install" in UNIT.read_text(encoding="utf-8")
    assert ENV_FILE.endswith("/sysinstall.env")


def boot_variable(name: str) -> str:
    return " ".join(yaml.safe_load(BOOT.read_text(encoding="utf-8"))["variables"][name].split())


def test_all_three_installer_profiles_mask_userspace_wait_online() -> None:
    text = BOOT.read_text(encoding="utf-8")
    installer_words = boot_variable("installer-cmdline").split()
    assert "rd.systemd.mask=systemd-networkd-wait-online.service" in installer_words
    assert "systemd.mask=systemd-networkd-wait-online.service" in installer_words
    # Homelab profiles derive directly from %{installer-cmdline}
    assert re.search(
        r'printf \'usrhash=%s %s %s systemd\.set_credential=bluefin\.install-homelab:%s\' \\\n'
        r'\s+"\$\{usrhash\}" "%\{installer-cmdline\}" "%\{common-cmdline\}" "\$\{role\}"',
        text,
    )
    # Netboot and disk UKIs do not have userspace wait-online masked
    netboot_words = boot_variable("netboot-cmdline").split()
    disk_words = boot_variable("disk-cmdline").split()
    assert "systemd.mask=systemd-networkd-wait-online.service" not in netboot_words
    assert "systemd.mask=systemd-networkd-wait-online.service" not in disk_words
