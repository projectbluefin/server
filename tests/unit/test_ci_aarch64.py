"""The opt-in aarch64 build produces an image set without touching the release path.

- It runs only on manual dispatch: the aarch64 cache and dogfood paths are not
  ready to gate pull requests or releases.
- It builds with `-o arch aarch64` on a native ARM runner (project.conf pins
  the BuildStream sandbox arch to the requested arch).
- It uploads an aarch64-named image set and never publishes it.
"""


from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "build-aarch64.yml"


def load() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def test_aarch64_build_is_manual_only() -> None:
    wf = load()
    # PyYAML reads the bare `on` key as boolean True.
    on = wf.get("on", wf.get(True))
    assert on == {"workflow_dispatch": None}, on
    assert wf["permissions"] == {"contents": "read"}


def test_build_runs_on_native_arm_with_the_aarch64_arch_option() -> None:
    job = load()["jobs"]["build"]
    assert job["runs-on"] == "ubuntu-24.04-arm"
    assert job["environment"] == "${{ github.ref == 'refs/heads/main' && 'bst-cache' || '' }}"
    assert job["env"] == {"BST_FLAGS": "-o arch aarch64"}
    assert job["permissions"] == {"contents": "read"}


def test_aarch64_build_pushes_key_free_outputs_on_main_only() -> None:
    job = load()["jobs"]["build"]
    push = next(step for step in job["steps"] if step.get("name") == "Push key-free SDK and dev-kernel outputs to CAS")
    assert push["if"] == "github.ref == 'refs/heads/main'"
    assert push["continue-on-error"] is True
    assert push["env"]["CASD_CLIENT_CERT"] == "${{ vars.CASD_CLIENT_CERT }}"
    assert push["env"]["CASD_CLIENT_KEY"] == "${{ github.ref == 'refs/heads/main' && secrets.CASD_CLIENT_KEY || '' }}"
    assert "BOOT_KEYS_TARBALL" not in str(job) and "SYSUPDATE_SIGNING_KEY" not in str(job)
    assert "bash scripts/kernel-cache.sh seed shared" in push["run"]
    assert "bash scripts/kernel-cache.sh seed dev" in push["run"]


def test_aarch64_build_exports_and_uploads_but_never_publishes() -> None:
    job = load()["jobs"]["build"]
    commands = [step.get("run", "") for step in job["steps"]]
    assert any("just validate" in command for command in commands)
    assert any("just export-image" in command for command in commands)
    assert not any("publish-release" in command for command in commands)
    upload = next(step for step in job["steps"] if step.get("uses", "").startswith("actions/upload-artifact@"))
    assert "${{ steps.version.outputs.version }}" in upload["with"]["name"]
    assert "aarch64" in upload["with"]["name"]
    assert upload["with"]["path"] == "dist/diskless/"


def test_actionlint_declares_the_arm_runner_label() -> None:
    config = yaml.safe_load((ROOT / ".github" / "actionlint.yaml").read_text(encoding="utf-8"))
    labels = config["self-hosted-runner"]["labels"]
    assert "ubuntu-24.04-arm" in labels


def test_roadmap_records_the_opt_in_ci_build() -> None:
    roadmap = (ROOT / "docs" / "skills" / "architecture-roadmap.md").read_text(encoding="utf-8")
    row = next(line for line in roadmap.splitlines() if "aarch64 build axis" in line)
    assert "build-aarch64.yml" in row
    assert "FSDK artifacts" in row and "dogfood" in row
