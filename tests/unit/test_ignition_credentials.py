"""Executed coverage for bluefin-ignition-credentials.

bluefin-ignition-credentials stages an Ignition config from a system credential
or, for a network-booted node, from bluefin-node.ign next to the UKI. The
node config used to be applied with no signature: an on-path attacker on the
(often plain-HTTP) provisioning network got root despite the signed boot
chain. The signature is now the gate, whatever the transport: a config next to
the UKI is applied only if bluefin-node.ign.gpg verifies against the Ignition
config keyring in the initrd (never the release keyring that authenticates
SHA256SUMS), or, unsigned (the .gpg is a 404, nothing else), with the
bluefin.ignition.allow-unsigned credential, which the netboot UKI sets while
the ignition_allow_unsigned build option is on (projectbluefin/server#327).
Runs against local HTTP and HTTPS servers and throwaway GnuPG keys; no
files/boot-keys are needed.
"""


import functools
import os
import shutil
import stat
import subprocess
import threading
from http.server import (
    BaseHTTPRequestHandler,
    SimpleHTTPRequestHandler,
    ThreadingHTTPServer,
)
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "files" / "initrd-ignition" / "usr" / "libexec" / "bluefin-ignition-credentials"
UNIT = ROOT / "files" / "initrd-ignition" / "usr" / "lib" / "systemd" / "system" / "bluefin-ignition-credentials.service"
ELEMENTS = ROOT / "elements" / "bluefin-server" / "initrd"
BOOT = ROOT / "elements" / "oci" / "bluefin-server-boot.bst"
PROJECT = ROOT / "project.conf"
DEFAULT_KEYRING = "/usr/lib/bluefin/ignition-pubring.pgp"
needs_tools = pytest.mark.skipif(
    not all(shutil.which(t) for t in ("curl", "gpg", "gpgv", "openssl")),
    reason="needs curl, gpg, gpgv and openssl",
)

# The release keyring's paths; a private user and mount namespace lets a test
# put a keyring there that the script must never use.
KEYRING_DIRS = ("/etc/systemd", "/usr/lib/systemd")


def _can_bind_keyring_dirs() -> bool:
    if not shutil.which("unshare") or not all(os.path.isdir(d) for d in KEYRING_DIRS):
        return False
    mounts = " && ".join(f"mount -t tmpfs none {d}" for d in KEYRING_DIRS)
    probe = subprocess.run(
        ["unshare", "--user", "--map-root-user", "--mount", "sh", "-c", mounts], capture_output=True
    )
    return probe.returncode == 0


needs_mount_ns = pytest.mark.skipif(not _can_bind_keyring_dirs(), reason="needs unprivileged user and mount namespaces")

CONFIG = """\
{"ignition":{"version":"3.6.0"},"systemd":{"units":[{"name":"x.service","enabled":true,"contents":"[Unit]\\n[Service]\\nExecStart=/bin/true\\n[Install]\\nWantedBy=multi-user.target\\n"}]}}
"""


def test_ships_in_the_initrd_stack_and_is_executable_bash() -> None:
    import yaml

    stack = yaml.safe_load((ELEMENTS / "initrd-stack.bst").read_text(encoding="utf-8"))["depends"]
    assert "bluefin-server/initrd/initrd-ignition-stack.bst" in stack
    doc = yaml.safe_load((ELEMENTS / "initrd-ignition-stack.bst").read_text(encoding="utf-8"))
    assert doc["kind"] == "stack"
    assert "bluefin-server/initrd/initrd-ignition.bst" in doc["depends"]
    assert "bluefin-server/initrd/initrd-ignition-keys.bst" in doc["depends"]
    assert SCRIPT.read_text(encoding="utf-8").startswith("#!/usr/bin/bash\n")
    assert SCRIPT.stat().st_mode & stat.S_IXUSR
    subprocess.run(["bash", "-n", str(SCRIPT)], check=True)


@pytest.fixture(scope="module")
def keys(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    base = tmp_path_factory.mktemp("gpg")
    out = {}
    for name in ("config", "release", "stranger"):
        home = base / name
        home.mkdir(mode=0o700)
        env = dict(os.environ, GNUPGHOME=str(home))
        subprocess.run(
            ["gpg", "--batch", "--quiet", "--passphrase", "", "--quick-gen-key",
             f"{name} <{name}@example.invalid>", "ed25519", "sign", "never"],
            check=True, env=env, capture_output=True,
        )
        ring = base / f"{name}.pgp"
        subprocess.run(["gpg", "--batch", "--export", "--output", str(ring)], check=True, env=env, capture_output=True)
        out[name] = home
        out[f"{name}-ring"] = ring
    return out


class Handler(SimpleHTTPRequestHandler):
    """Serves a directory; FAIL maps a request path (or "METHOD path", for one
    method only) to an HTTP status, or to "drop" to close the connection
    without a response."""

    FAIL: dict[str, int | str] = {}

    def log_message(self, *args) -> None:
        pass

    def _override(self) -> bool:
        action = self.FAIL.get(f"{self.command} {self.path}", self.FAIL.get(self.path))
        if action is None:
            return False
        if action == "drop":
            self.close_connection = True
            self.connection.shutdown(2)
        else:
            self.send_error(int(action))
        return True

    def do_GET(self) -> None:
        if not self._override():
            super().do_GET()

    def do_HEAD(self) -> None:
        if not self._override():
            super().do_HEAD()


def _serve(root: Path, fail: dict[str, int | str], cert_dir: Path | None) -> tuple[ThreadingHTTPServer, str]:
    import ssl

    handler = type("H", (Handler,), {"FAIL": fail})
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(handler, directory=str(root)))
    scheme = "http"
    if cert_dir is not None:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(certfile=str(cert_dir / "cert.pem"), keyfile=str(cert_dir / "key.pem"))
        httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
        scheme = "https"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, f"{scheme}://127.0.0.1:{httpd.server_address[1]}"


@pytest.fixture()
def origin(tmp_path: Path):
    """A plain-HTTP boot server: (url, served directory, FAIL overrides)."""
    srv = tmp_path / "srv"
    srv.mkdir()
    fail: dict[str, int | str] = {}
    httpd, url = _serve(srv, fail, None)
    yield url, srv, fail
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture()
def tls_origin(tmp_path: Path):
    """The same over HTTPS; curl trusts its self-signed cert via CURL_CA_BUNDLE."""
    srv = tmp_path / "tls-srv"
    srv.mkdir()
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-keyout", "key.pem", "-out", "cert.pem",
         "-days", "1", "-nodes", "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1"],
        check=True, cwd=tmp_path, capture_output=True,
    )
    httpd, url = _serve(srv, {}, tmp_path)
    yield url, srv
    httpd.shutdown()
    httpd.server_close()


def _publish(directory: Path, *, config: str = CONFIG, sign_key: Path | None = None) -> None:
    (directory / "bluefin-server-netboot.efi").write_text("uki", encoding="utf-8")
    (directory / "bluefin-node.ign").write_text(config, encoding="utf-8")
    if sign_key is not None:
        subprocess.run(
            ["gpg", "--batch", "--yes", "--detach-sign", "--output",
             str(directory / "bluefin-node.ign.gpg"), str(directory / "bluefin-node.ign")],
            check=True, env=dict(os.environ, GNUPGHOME=str(sign_key)), capture_output=True,
        )


def run(
    tmp_path: Path,
    *,
    origin_url: str | None = None,
    creds: dict[str, str] | None = None,
    keyring: Path | None = None,
    keyring_dirs: tuple[Path, Path] | None = None,
    extra_env: dict[str, str] | None = None,
) -> tuple[int, str, str | None]:
    """Run bluefin-ignition-credentials. Returns (returncode, combined output,
    the staged user.ign contents or None if nothing was staged). keyring_dirs
    are bound over KEYRING_DIRS in a private mount namespace."""
    out = tmp_path / "run" / "ignition"
    out.mkdir(parents=True)
    env = dict(os.environ, BLUEFIN_IGNITION_OUT=str(out / "user.ign"), CURL_CA_BUNDLE=str(tmp_path / "cert.pem"))
    env.pop("CREDENTIALS_DIRECTORY", None)
    env.pop("BLUEFIN_IGNITION_KEYRING", None)
    # Never read the test host's DMI: a CI runner or dev box can itself be a Linode.
    env["BLUEFIN_DMI_VENDOR"] = "/nonexistent"
    env.update(extra_env or {})
    if keyring is not None:
        env["BLUEFIN_IGNITION_KEYRING"] = str(keyring)
    if creds:
        cred_dir = tmp_path / "creds"
        cred_dir.mkdir(exist_ok=True)
        for name, value in creds.items():
            (cred_dir / name).write_text(value, encoding="utf-8")
        env["CREDENTIALS_DIRECTORY"] = str(cred_dir)
    if origin_url is not None:
        # A stand-in for /usr/libexec/bluefin-boot-origin: it reports the URL the
        # node booted from (the UKI URL; the config lives next to it).
        bo = tmp_path / "boot-origin"
        bo.write_text(f'#!/usr/bin/bash\nprintf "%s\\n" "{origin_url}"\n', encoding="utf-8")
        bo.chmod(0o755)
        env["BLUEFIN_BOOT_ORIGIN"] = str(bo)
    cmd = [str(SCRIPT)]
    if keyring_dirs is not None:
        binds = " && ".join(f'mount --bind "${i + 1}" {d}' for i, d in enumerate(KEYRING_DIRS))
        cmd = ["unshare", "--user", "--map-root-user", "--mount", "sh", "-c", f'{binds} && exec "$3"',
               "sh", *map(str, keyring_dirs), str(SCRIPT)]
    result = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=120)
    user_ign = out / "user.ign"
    contents = user_ign.read_text(encoding="utf-8") if user_ign.exists() else None
    return result.returncode, result.stdout + result.stderr, contents


UKI = "/bluefin-server-netboot.efi"
ALLOW = {"bluefin.ignition.allow-unsigned": "1"}


@needs_tools
def test_signed_config_over_plain_http_is_staged_verbatim(tmp_path: Path, origin, keys) -> None:
    url, srv, _ = origin
    _publish(srv, sign_key=keys["config"])
    rc, log, contents = run(tmp_path, origin_url=url + UKI, keyring=keys["config-ring"])
    assert rc == 0, log
    assert contents == CONFIG, "the verified bytes are staged, not re-fetched"
    assert f"gpgv-verified against {keys['config-ring']}" in log
    assert 'gpgv: Good signature from "config' in log, "gpgv's report reaches the journal"


@needs_tools
def test_signed_config_over_https_is_staged_verbatim(tmp_path: Path, tls_origin, keys) -> None:
    url, srv = tls_origin
    _publish(srv, sign_key=keys["config"])
    rc, log, contents = run(tmp_path, origin_url=url + UKI, keyring=keys["config-ring"])
    assert rc == 0, log
    assert contents == CONFIG


@needs_tools
def test_the_signing_helper_signs_what_a_node_accepts(tmp_path: Path, origin, keys) -> None:
    # scripts/sign-node-config.sh is the documented operator procedure.
    url, srv, _ = origin
    _publish(srv)
    secret = tmp_path / "ignition-signing.asc"
    secret.write_bytes(subprocess.run(
        ["gpg", "--batch", "--armor", "--export-secret-keys"],
        check=True, capture_output=True, env=dict(os.environ, GNUPGHOME=str(keys["config"])),
    ).stdout)
    subprocess.run(["bash", str(ROOT / "scripts" / "sign-node-config.sh"), str(secret), str(srv / "bluefin-node.ign")],
                   check=True, capture_output=True)
    rc, log, contents = run(tmp_path, origin_url=url + UKI, keyring=keys["config-ring"])
    assert rc == 0, log
    assert contents == CONFIG


@needs_tools
def test_http_origin_without_a_config_boots_with_nothing_to_apply(tmp_path: Path, origin, keys) -> None:
    url, _, _ = origin
    rc, log, contents = run(tmp_path, origin_url=url + UKI, keyring=keys["config-ring"])
    assert rc == 0, log
    assert contents is None
    assert "nothing to apply" in log


@needs_tools
@pytest.mark.parametrize(
    "damage,reason",
    [
        ("release-key", "No public key"),
        ("other-key", "No public key"),
        ("config-changed", "BAD signature"),
        ("signature-truncated", "gpgv: "),
    ],
)
def test_a_signature_that_does_not_verify_is_refused(tmp_path: Path, origin, keys, damage: str, reason: str) -> None:
    # release-key: a config signed with the key that signs SHA256SUMS is not a
    # config the Ignition config keyring vouches for.
    url, srv, _ = origin
    signer = {"release-key": "release", "other-key": "stranger"}.get(damage, "config")
    _publish(srv, sign_key=keys[signer])
    if damage == "config-changed":
        (srv / "bluefin-node.ign").write_text(CONFIG.replace("/bin/true", "/bin/sh"), encoding="utf-8")
    if damage == "signature-truncated":
        sig = srv / "bluefin-node.ign.gpg"
        sig.write_bytes(sig.read_bytes()[:-8])
    rc, log, contents = run(tmp_path, origin_url=url + UKI, creds=ALLOW, keyring=keys["config-ring"])
    assert rc == 1, log
    assert contents is None
    assert "does not verify" in log
    assert reason in log, "the journal says why gpgv refused"


@needs_tools
@pytest.mark.parametrize("scheme", ["http", "HTTP"])
def test_an_unsigned_config_is_refused_without_the_opt_out(tmp_path: Path, origin, keys, scheme: str) -> None:
    url, srv, _ = origin
    _publish(srv)
    rc, log, contents = run(tmp_path, origin_url=url.replace("http", scheme, 1) + UKI, keyring=keys["config-ring"])
    assert rc == 1, log
    assert contents is None
    assert "bluefin.ignition.allow-unsigned is not set" in log


@needs_tools
def test_an_unsigned_config_is_staged_verbatim_with_the_opt_out(tmp_path: Path, origin, keys) -> None:
    url, srv, _ = origin
    _publish(srv)
    rc, log, contents = run(tmp_path, origin_url=url + UKI, creds=ALLOW, keyring=keys["config-ring"])
    assert rc == 0, log
    assert contents == CONFIG
    assert "UNAUTHENTICATED" in log


@needs_tools
@pytest.mark.parametrize("failure", [500, 503, 403, 405])
def test_a_config_lookup_that_fails_is_not_a_missing_config(tmp_path: Path, origin, keys, failure) -> None:
    # Only a 404 means "no config here". A boot server that errors (or one
    # that refuses the method, 405) must not bring the node up unconfigured.
    url, srv, fail = origin
    _publish(srv, sign_key=keys["config"])
    fail["/bluefin-node.ign"] = failure
    rc, log, contents = run(tmp_path, origin_url=url + UKI, creds=ALLOW, keyring=keys["config-ring"])
    assert rc == 1, log
    assert contents is None
    assert f"returned HTTP {failure}" in log
    assert "nothing to apply" not in log


@needs_tools
@pytest.mark.slow
def test_a_config_lookup_that_times_out_is_not_a_missing_config(tmp_path: Path, origin, keys) -> None:
    url, srv, fail = origin
    _publish(srv, sign_key=keys["config"])
    fail["/bluefin-node.ign"] = "drop"
    rc, log, contents = run(tmp_path, origin_url=url + UKI, creds=ALLOW, keyring=keys["config-ring"])
    assert rc == 1, log
    assert contents is None
    assert "curl exit" in log
    assert "nothing to apply" not in log


@needs_tools
def test_a_server_that_refuses_head_still_serves_a_signed_config(tmp_path: Path, origin, keys) -> None:
    # The lookup is a GET: a boot server that answers HEAD with 405 works.
    url, srv, fail = origin
    _publish(srv, sign_key=keys["config"])
    fail["HEAD /bluefin-node.ign"] = 405
    rc, log, contents = run(tmp_path, origin_url=url + UKI, keyring=keys["config-ring"])
    assert rc == 0, log
    assert contents == CONFIG


@needs_tools
@pytest.mark.slow
@pytest.mark.parametrize("failure", [500, "drop"])
def test_a_signature_that_cannot_be_fetched_is_not_a_missing_one(tmp_path: Path, origin, keys, failure) -> None:
    url, srv, fail = origin
    _publish(srv, sign_key=keys["config"])
    fail["/bluefin-node.ign.gpg"] = failure
    rc, log, contents = run(tmp_path, origin_url=url + UKI, creds=ALLOW, keyring=keys["config-ring"])
    assert rc == 1, log
    assert contents is None


@needs_tools
@pytest.mark.parametrize("kind", ["missing", "dangling-symlink", "directory"])
def test_an_unreadable_keyring_refuses_a_signed_config(tmp_path: Path, origin, keys, kind: str) -> None:
    url, srv, _ = origin
    _publish(srv, sign_key=keys["config"])
    ring = tmp_path / "ignition-pubring.pgp"
    if kind == "dangling-symlink":
        ring.symlink_to(tmp_path / "gone.pgp")
    if kind == "directory":
        ring.mkdir()
    rc, log, contents = run(tmp_path, origin_url=url + UKI, keyring=ring)
    assert rc == 1, log
    assert contents is None
    assert f"Ignition config keyring {ring} is missing or unreadable" in log
    assert "gpgv:" not in log, "no other keyring is tried"


@needs_tools
@needs_mount_ns
@pytest.mark.skipif(os.path.exists(DEFAULT_KEYRING), reason=f"{DEFAULT_KEYRING} exists on this host")
def test_the_release_keyring_never_verifies_a_node_config(tmp_path: Path, origin, keys) -> None:
    # Domain separation: with the release keyring in both places
    # systemd-importd reads it from, a config signed with the release key is
    # still refused. The script reads only its own keyring, absent here.
    url, srv, _ = origin
    _publish(srv, sign_key=keys["release"])
    etc, usr = tmp_path / "etc-systemd", tmp_path / "usr-lib-systemd"
    etc.mkdir()
    usr.mkdir()
    for d in (etc, usr):
        shutil.copy(keys["release-ring"], d / "import-pubring.pgp")
    rc, log, contents = run(tmp_path, origin_url=url + UKI, creds=ALLOW, keyring_dirs=(etc, usr))
    assert rc == 1, log
    assert contents is None
    assert f"Ignition config keyring {DEFAULT_KEYRING} is missing or unreadable" in log
    assert "gpgv:" not in log


def test_the_initrd_ships_the_ignition_config_keyring_from_the_key_set() -> None:
    import yaml

    doc = yaml.safe_load((ELEMENTS / "initrd-ignition-keys.bst").read_text(encoding="utf-8"))
    assert doc["kind"] == "import"
    assert doc["sources"] == [{"kind": "local", "path": "files/boot-keys/ignition-pubring.pgp"}]
    assert doc["config"]["target"] + "/ignition-pubring.pgp" == DEFAULT_KEYRING
    assert f'"${{BLUEFIN_IGNITION_KEYRING:-{DEFAULT_KEYRING}}}"' in SCRIPT.read_text(encoding="utf-8")


def test_only_the_netboot_uki_accepts_an_unsigned_node_config_by_default() -> None:
    # Transitional until Booty signs per-node configs (#327): UEFI HTTP Boot
    # with Secure Boot cannot pass the opt-out except on the UKI's own
    # command line. One build option, on by default, puts it there; installed
    # and installer boots never get it.
    import yaml

    option = yaml.safe_load(PROJECT.read_text(encoding="utf-8"))["options"]["ignition_allow_unsigned"]
    assert option["type"] == "bool"
    assert option["default"] is True, "flip to False once Booty signs node configs (booty-integration.md)"

    text = BOOT.read_text(encoding="utf-8")
    doc = yaml.safe_load(text)
    variables = doc["variables"]
    assert variables["netboot-ignition-cmdline"] == ""
    assert "%{netboot-ignition-cmdline}" in variables["netboot-cmdline"].split()
    allow_unsigned = {
        "ignition_allow_unsigned": {
            "variables": {
                "netboot-ignition-cmdline": "systemd.set_credential=bluefin.ignition.allow-unsigned:1"
            }
        }
    }
    assert allow_unsigned in doc["(?)"]
    for branch in doc["(?)"]:
        if branch == allow_unsigned:
            continue
        assert "netboot-ignition-cmdline" not in str(branch), branch
    assert text.count("bluefin.ignition.allow-unsigned:1") == 1
    for name in ("common-cmdline", "disk-cmdline", "installer-cmdline"):
        assert "ignition" not in variables[name], name
    assert text.count("%{netboot-cmdline}") == 2
    assert 'uki bluefin-server-netboot_%{image-version} lts /kmods "%{netboot-cmdline}"' in text
    assert 'uki bluefin-server-netboot-mainline_%{image-version} mainline /kmods-mainline "%{netboot-cmdline}"' in text
    assert "ImportCredential=bluefin.ignition.allow-unsigned" in UNIT.read_text(encoding="utf-8").splitlines()


@needs_tools
def test_ignition_config_credential_is_staged_inline(tmp_path: Path) -> None:
    rc, log, contents = run(tmp_path, creds={"ignition.config": CONFIG})
    assert rc == 0, log
    assert contents == CONFIG


@needs_tools
@pytest.mark.parametrize("url", ["http://10.0.2.2:8765/bluefin-node.ign", "https://10.0.2.2/bluefin-node.ign"])
def test_config_url_credential_is_staged_as_replace(tmp_path: Path, url: str) -> None:
    rc, log, contents = run(tmp_path, creds={"ignition.config.url": url})
    assert rc == 0, log
    assert contents is not None
    assert '"replace":{"source":"' + url + '"}' in contents


@needs_tools
def test_no_credential_and_no_boot_origin_is_a_no_op(tmp_path: Path) -> None:
    rc, log, contents = run(tmp_path)
    assert rc == 0, log
    assert contents is None
    assert "nothing to apply" in log


class Metadata(BaseHTTPRequestHandler):
    """A Linode Metadata service stand-in. USER_DATA is the body served for
    /v1/user-data (None: HTTP 404); TOKEN_STATUS is the status of the token PUT."""

    USER_DATA: bytes | None = None
    TOKEN_STATUS = 200
    SEEN: list[tuple[str, str, str | None]] = []

    def log_message(self, *args) -> None:
        pass

    def do_PUT(self) -> None:
        self.SEEN.append(("PUT", self.path, None))
        if self.path != "/v1/token" or self.TOKEN_STATUS != 200:
            self.send_error(self.TOKEN_STATUS if self.path == "/v1/token" else 404)
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"tok-123")

    def do_GET(self) -> None:
        self.SEEN.append(("GET", self.path, self.headers.get("Metadata-Token")))
        if self.path != "/v1/user-data" or self.headers.get("Metadata-Token") != "tok-123" or self.USER_DATA is None:
            self.send_error(404)
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(self.USER_DATA)


@pytest.fixture()
def metadata():
    handler = type("M", (Metadata,), {"SEEN": []})
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield handler, f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def _linode(tmp_path: Path, url: str, vendor: str = "Linode") -> dict[str, str]:
    dmi = tmp_path / "sys_vendor"
    dmi.write_text(vendor + "\n", encoding="utf-8")
    return {"BLUEFIN_LINODE_METADATA": url, "BLUEFIN_DMI_VENDOR": str(dmi)}


OPT_IN = {"bluefin.ignition.platform": "linode"}


@needs_tools
def test_linode_user_data_is_decoded_and_staged(tmp_path: Path, metadata) -> None:
    import base64

    handler, url = metadata
    handler.USER_DATA = base64.b64encode(CONFIG.encode())
    rc, log, contents = run(tmp_path, creds=OPT_IN, extra_env=_linode(tmp_path, url))
    assert rc == 0, log
    assert contents == CONFIG
    assert "Linode Metadata service" in log
    assert handler.SEEN[0][:2] == ("PUT", "/v1/token")


@needs_tools
def test_a_credential_wins_over_linode_metadata(tmp_path: Path, metadata) -> None:
    import base64

    handler, url = metadata
    handler.USER_DATA = base64.b64encode(b'{"ignition":{"version":"3.6.0"},"x":1}')
    rc, log, contents = run(tmp_path, creds={"ignition.config": CONFIG, **OPT_IN}, extra_env=_linode(tmp_path, url))
    assert rc == 0, log
    assert contents == CONFIG
    assert handler.SEEN == []


@needs_tools
def test_a_non_linode_host_never_contacts_the_metadata_service(tmp_path: Path, metadata) -> None:
    handler, url = metadata
    rc, log, contents = run(tmp_path, creds=OPT_IN, extra_env=_linode(tmp_path, url, vendor="QEMU"))
    assert rc == 0, log
    assert contents is None
    assert handler.SEEN == []


@needs_tools
def test_linode_without_user_data_is_nothing_to_apply(tmp_path: Path, metadata) -> None:
    _, url = metadata
    rc, log, contents = run(tmp_path, creds=OPT_IN, extra_env=_linode(tmp_path, url))
    assert rc == 0, log
    assert contents is None
    assert "no user data" in log


@needs_tools
def test_linode_user_data_that_is_not_base64_is_refused(tmp_path: Path, metadata) -> None:
    handler, url = metadata
    handler.USER_DATA = b"{not base64!"
    rc, log, contents = run(tmp_path, creds=OPT_IN, extra_env=_linode(tmp_path, url))
    assert rc != 0
    assert contents is None
    assert "not base64" in log


@needs_tools
def test_a_failing_linode_token_request_fails_the_boot(tmp_path: Path, metadata) -> None:
    handler, url = metadata
    handler.TOKEN_STATUS = 500
    rc, log, contents = run(tmp_path, creds=OPT_IN, extra_env=_linode(tmp_path, url))
    assert rc != 0
    assert contents is None
    assert "Metadata token" in log


@needs_tools
@pytest.mark.parametrize("creds", [{}, {"bluefin.ignition.platform": "aws"}, {"bluefin.ignition.platform": ""}])
def test_a_linode_without_the_opt_in_never_contacts_the_metadata_service(tmp_path: Path, metadata, creds) -> None:
    import base64

    handler, url = metadata
    handler.USER_DATA = base64.b64encode(CONFIG.encode())
    rc, log, contents = run(tmp_path, creds=creds or None, extra_env=_linode(tmp_path, url))
    assert rc == 0, log
    assert contents is None
    assert handler.SEEN == []


def test_the_linode_opt_in_credential_is_imported_and_starts_the_service() -> None:
    unit = UNIT.read_text(encoding="utf-8").splitlines()
    assert "ImportCredential=bluefin.ignition.platform" in unit
    assert "ConditionCredential=|bluefin.ignition.platform" in unit


@needs_tools
@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_a_failed_stage_of_linode_user_data_fails_the_boot(tmp_path: Path, metadata) -> None:
    import base64

    handler, url = metadata
    handler.USER_DATA = base64.b64encode(CONFIG.encode())
    ro = tmp_path / "readonly"
    ro.mkdir()
    ro.chmod(0o555)
    try:
        env = _linode(tmp_path, url) | {"BLUEFIN_IGNITION_OUT": str(ro / "user.ign")}
        rc, log, contents = run(tmp_path, creds=OPT_IN, extra_env=env)
    finally:
        ro.chmod(0o755)
    assert rc != 0, log
    assert contents is None
    assert "staging Linode user data" in log
