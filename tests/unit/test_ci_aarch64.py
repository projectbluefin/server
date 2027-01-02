"""The weekly aarch64 workflow publishes stable OCI images without blocking x86_64.

- It runs on a Tuesday schedule (after promote-stable.yml) and manual dispatch,
  never on pull_request, merge_group, or push to main.
- `select` resolves the current x86_64 stable tag (skipping when already on GHCR)
  or selects a dev build on manual dispatch.
- `build` runs on a native ARM runner with `-o arch aarch64`, using `release`
  signing keys only when publishing and `bst-cache` only on main dev dispatches.
- `publish` checks the exported set, verifies it with `--arch aarch64`, pushes
  to `ghcr.io/<owner>/bluefin-server-aarch64` with provenance/SBOM attestations,
  and updates the rolling `stable-aarch64` GitHub Release OTA feed.
"""

import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "build-aarch64.yml"


def load() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def test_aarch64_triggers_weekly_schedule_and_dispatch_only() -> None:
    wf = load()
    # PyYAML reads the bare `on` key as boolean True.
    on = wf.get("on", wf.get(True))
    assert set(on) == {"schedule", "workflow_dispatch"}, on
    assert on["schedule"] == [{"cron": "0 14 * * 2"}]
    inputs = on["workflow_dispatch"]["inputs"]
    assert inputs["publish"]["type"] == "boolean"
    assert inputs["publish"]["default"] is False
    assert inputs["release"]["default"] == ""
    assert wf["permissions"] == {"contents": "read"}


def test_select_job_is_read_only_and_uses_pinned_oras() -> None:
    job = load()["jobs"]["select"]
    assert job["runs-on"] == "ubuntu-26.04"
    assert job["permissions"] == {"contents": "read", "packages": "read"}
    assert "secrets." not in json.dumps(job)
    assert "environment" not in job
    oras = [s for s in job["steps"] if s.get("uses", "").startswith("oras-project/setup-oras@")]
    assert len(oras) == 1
    assert "checksum" in oras[0]["with"]
    # Inputs go through env:, not inline ${{ }} in run:.
    pick = next(s for s in job["steps"] if s.get("id") == "pick")
    assert "${{" not in pick["run"]
    assert "bluefin-server-aarch64" in pick["run"]


def test_build_runs_on_native_arm_with_scoped_environments() -> None:
    job = load()["jobs"]["build"]
    assert job["needs"] == "select"
    assert job["if"] == "${{ !cancelled() && needs.select.outputs.run == 'true' }}"
    assert job["runs-on"] == "ubuntu-26.04-arm"
    assert job["environment"] == (
        "${{ needs.select.outputs.publish == 'true' && 'release' "
        "|| (github.ref == 'refs/heads/main' && 'bst-cache' || '') }}"
    )
    assert job["env"] == {"BST_FLAGS": "-o arch aarch64"}
    assert job["permissions"] == {"contents": "read"}
    keys = next(s for s in job["steps"] if s.get("name") == "Install signing keys")
    assert keys["if"] == "needs.select.outputs.publish == 'true'"
    for secret in ("BOOT_KEYS_TARBALL", "SYSUPDATE_SIGNING_KEY"):
        assert keys["env"][secret] == f"${{{{ needs.select.outputs.publish == 'true' && secrets.{secret} || '' }}}}"


def test_aarch64_build_pushes_key_free_outputs_on_main_dev_only() -> None:
    job = load()["jobs"]["build"]
    push = next(step for step in job["steps"] if step.get("name") == "Push key-free SDK and dev-kernel outputs to CAS")
    assert push["if"] == "needs.select.outputs.publish != 'true' && github.ref == 'refs/heads/main'"
    assert push["continue-on-error"] is True
    assert push["env"]["CASD_CLIENT_CERT"] == "${{ vars.CASD_CLIENT_CERT }}"
    assert push["env"]["CASD_CLIENT_KEY"] == (
        "${{ needs.select.outputs.publish != 'true' && github.ref == 'refs/heads/main' && secrets.CASD_CLIENT_KEY || '' }}"
    )
    assert "bash scripts/kernel-cache.sh seed shared" in push["run"]
    assert "bash scripts/kernel-cache.sh seed dev" in push["run"]


def test_publish_job_pushes_attested_ghcr_and_ota_channel() -> None:
    wf = load()
    build_cmds = [step.get("run", "") for step in wf["jobs"]["build"]["steps"]]
    assert any("just validate" in c for c in build_cmds)
    assert any("just export-image" in c for c in build_cmds)
    upload = next(s for s in wf["jobs"]["build"]["steps"] if s.get("uses", "").startswith("actions/upload-artifact@"))
    assert "aarch64" in upload["with"]["name"]
    assert upload["with"]["path"] == "dist/diskless/"

    pub = wf["jobs"]["publish"]
    assert pub["needs"] == ["select", "build"]
    assert pub["if"] == "${{ !cancelled() && needs.select.outputs.publish == 'true' && needs.build.result == 'success' }}"
    assert pub["runs-on"] == "ubuntu-26.04"
    assert pub["permissions"] == {
        "contents": "write",
        "packages": "write",
        "id-token": "write",
        "attestations": "write",
        "artifact-metadata": "write",
    }
    assert "secrets." not in json.dumps(pub)
    assert "environment" not in pub
    runs = "\n".join(s.get("run", "") for s in pub["steps"])
    assert "python3 .github/scripts/check-image.py dist/diskless" in runs
    assert "publish-release.sh verify" in runs and "--arch aarch64" in runs
    assert "publish-release.sh oci" in runs and "bluefin-server-aarch64" in runs
    ota_cmd = 'publish-release.sh release-channel dist/diskless "${VERSION}" stable-aarch64'
    assert ota_cmd in runs
    assert "tag-channel" in runs and "stable" in runs and "latest" in runs
    assert runs.index(ota_cmd) < runs.index("tag-channel")
    assert "publish-release.sh release " not in runs
    assert "gh release create" not in runs
    attest = [s for s in pub["steps"] if s.get("uses", "").startswith("actions/attest@")]
    assert len(attest) == 3 and all(s["with"]["push-to-registry"] is True for s in attest)
    assert attest[-1]["with"]["predicate-type"] == "https://slsa.dev/verification_summary/v1"


def test_boot_smoke_is_advisory_read_only_and_parallel_with_publish() -> None:
    wf = load()
    smoke = wf["jobs"]["boot-smoke"]
    assert smoke["needs"] == ["select", "build"]
    assert smoke["continue-on-error"] is True
    assert smoke["runs-on"] == "ubuntu-26.04-arm"
    assert smoke["permissions"] == {"contents": "read"}
    assert "secrets." not in json.dumps(smoke)
    assert "environment" not in smoke
    assert isinstance(smoke.get("timeout-minutes"), int)
    runs = "\n".join(s.get("run", "") for s in smoke["steps"])
    assert "scripts/ci/boot-smoke-aarch64.sh dist/diskless" in runs


def test_actionlint_declares_the_arm_runner_label() -> None:
    config = yaml.safe_load((ROOT / ".github" / "actionlint.yaml").read_text(encoding="utf-8"))
    labels = config["self-hosted-runner"]["labels"]
    assert "ubuntu-26.04-arm" in labels


def test_roadmap_records_the_weekly_aarch64_publish() -> None:
    roadmap = (ROOT / "docs" / "skills" / "architecture-roadmap.md").read_text(encoding="utf-8")
    row = next(line for line in roadmap.splitlines() if "aarch64 build axis" in line)
    assert "build-aarch64.yml" in row
    assert "FSDK artifacts" in row and "dogfood" in row


def test_status_job_tracks_scheduled_failures() -> None:
    job = load()["jobs"]["status"]
    assert set(job["needs"]) == {"select", "build", "publish", "boot-smoke"}
    assert job["if"] == "${{ !cancelled() && github.event_name == 'schedule' }}"
    assert job["permissions"] == {"issues": "write"}
    assert "secrets." not in json.dumps(job)
    assert "Weekly aarch64 build failing" in job["steps"][1]["run"]
