"""Offline unit tests for the collector.py embedded in 63-bluefin-node-info."""

import hashlib
import types
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "files" / "homelab" / "manifests" / "63-bluefin-node-info" / "10-bluefin-node-info.yaml"


def _load_collector(host: Path):
    docs = [d for d in yaml.safe_load_all(MANIFEST.read_text(encoding="utf-8")) if d]
    cm = next(d for d in docs if d["kind"] == "ConfigMap" and d["metadata"]["name"] == "bluefin-node-info-script")
    src = cm["data"]["collector.py"]
    mod = types.ModuleType("bluefin_node_info_collector")
    exec(compile(src, "collector.py", "exec"), mod.__dict__)
    mod.HOST = host
    return mod


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://github.com/projectbluefin/server/releases/download/testing/", "testing"),
        ("https://github.com/projectbluefin/server/releases/latest/download/", "stable"),
        ("https://github.com/projectbluefin/server/releases/download/stable-aarch64/", "stable-aarch64"),
        ("https://example.invalid/custom/", "custom"),
    ],
)
def test_map_channel_from_url(tmp_path: Path, url: str, expected: str) -> None:
    mod = _load_collector(tmp_path)
    assert mod.map_channel_from_url(url) == expected


def test_detect_persistent_testing_channel_and_sysexts(tmp_path: Path) -> None:
    _write(tmp_path / "usr/lib/os-release", "IMAGE_VERSION=26.12.6240\n")
    _write(
        tmp_path / "usr/lib/sysupdate-testing.d/10-usr.transfer",
        "[Source]\nPath=https://github.com/projectbluefin/server/releases/download/testing/\n",
    )
    _write(
        tmp_path / "usr/lib/sysupdate.d/10-usr.transfer",
        "[Source]\nPath=https://github.com/projectbluefin/server/releases/latest/download/\n",
    )
    _write(tmp_path / "usr/lib/sysupdate.d/amd-gpu.feature", "[Feature]\nEnabled=false\n")
    _write(tmp_path / "etc/sysupdate.d/amd-gpu.feature.d/50-homelab.conf", "[Feature]\nEnabled=true\n")
    _write(tmp_path / "etc/tmpfiles.d/bluefin-testing.conf", "L /run/sysupdate.d - - - - /usr/lib/sysupdate-testing.d\n")
    (tmp_path / "run").mkdir(parents=True, exist_ok=True)
    (tmp_path / "run/sysupdate.d").symlink_to("/usr/lib/sysupdate-testing.d")
    _write(tmp_path / "usr/lib/extension-release.d/extension-release.amd-gpu_26.12.6240", "IMAGE_VERSION=26.12.6240\n")
    _write(tmp_path / "var/lib/extensions/amd-gpu_26.12.6240.raw", "cur")
    _write(tmp_path / "var/lib/extensions/amd-gpu_26.12.6300.raw", "new")
    _write(tmp_path / "run/reboot-required", "")
    _write(tmp_path / "etc/reboot-lock", "")
    kr = tmp_path / "usr/lib/systemd/import-pubring.pgp"
    kr.parent.mkdir(parents=True, exist_ok=True)
    kr.write_bytes(b"test-keyring")

    mod = _load_collector(tmp_path)
    labels, annos = mod.collect()

    assert labels["bluefin.dev/version"] == "26.12.6240"
    assert labels["bluefin.dev/channel"] == "testing"
    assert labels["bluefin.dev/staged-version"] == "26.12.6300"
    assert labels["bluefin.dev/reboot-required"] == "true"
    assert labels["bluefin.dev/reboot-paused"] == "true"
    assert labels["sysext.bluefin.dev/amd-gpu"] == "26.12.6240"
    assert annos["bluefin.dev/channel-source"] == "/run/sysupdate.d -> /usr/lib/sysupdate-testing.d (persistent)"
    assert annos["bluefin.dev/sysupdate-features"] == "amd-gpu"
    assert annos["bluefin.dev/sysexts-merged"] == "amd-gpu=26.12.6240"
    assert annos["bluefin.dev/sysexts-staged"] == "amd-gpu_26.12.6300.raw"
    assert annos["bluefin.dev/keyring-sha256"] == hashlib.sha256(b"test-keyring").hexdigest()[:16]


def test_detect_legacy_channel_file_when_testing_dir_absent(tmp_path: Path) -> None:
    _write(tmp_path / "usr/lib/os-release", "IMAGE_VERSION=26.09.2\n")
    _write(
        tmp_path / "usr/lib/sysupdate.d/10-usr.transfer",
        "[Source]\nPath=https://github.com/projectbluefin/server/releases/latest/download/\n",
    )
    _write(tmp_path / "etc/bluefin/channel", "testing\n")

    mod = _load_collector(tmp_path)
    labels, annos = mod.collect()

    assert labels["bluefin.dev/channel"] == "testing"
    assert annos["bluefin.dev/channel-source"] == "/etc/bluefin/channel (legacy)"
    assert labels["bluefin.dev/staged-version"] is None
    assert labels["bluefin.dev/reboot-required"] == "false"
    assert labels["bluefin.dev/reboot-paused"] == "false"
