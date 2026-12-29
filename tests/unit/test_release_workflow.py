"""The release job and its pull-request rehearsal run the same publish path."""


import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = yaml.safe_load((ROOT / ".github" / "workflows" / "build.yml").read_text(encoding="utf-8"))
CACHE_JOBS = yaml.safe_load((ROOT / ".github" / "workflows" / "cache-warm.yml").read_text(encoding="utf-8"))["jobs"]
PROMOTE_JOBS = yaml.safe_load((ROOT / ".github" / "workflows" / "promote-stable.yml").read_text(encoding="utf-8"))["jobs"]
E2E_JOBS = yaml.safe_load((ROOT / ".github" / "workflows" / "e2e-opt-in.yml").read_text(encoding="utf-8"))["jobs"]
JOBS = WORKFLOW["jobs"]
RELEASE = JOBS["release"]
DRY_RUN = JOBS["release-dry-run"]


def steps(job: dict, uses_prefix: str) -> list[dict]:
    return [s for s in job.get("steps", []) if s.get("uses", "").startswith(uses_prefix)]


def named_step(job: dict, name: str) -> dict:
    return next(s for s in job["steps"] if s.get("name") == name)


def step_names(job: dict) -> list[str]:
    return [s.get("name", "") for s in job["steps"]]


def publish_commands(job: dict) -> list[str]:
    commands = []
    for step in job["steps"]:
        for line in step.get("run", "").splitlines():
            if "scripts/publish-release.sh" in line:
                commands.append(line.split("scripts/publish-release.sh", 1)[1].split()[0])
    return commands


def test_both_jobs_publish_through_the_script_only() -> None:
    assert publish_commands(RELEASE) == ["verify", "oci", "release-channel", "tag-channel"]
    assert publish_commands(DRY_RUN) == ["verify", "oci", "release-channel", "tag-channel"]
    for job in (RELEASE, DRY_RUN):
        runs = "\n".join(s.get("run", "") for s in job["steps"])
        assert "oras push" not in runs
        assert "gh release create" not in runs


def test_oras_is_pinned_identically_in_both_jobs() -> None:
    promote = PROMOTE_JOBS["promote"]
    select = PROMOTE_JOBS["select"]
    upgrade = PROMOTE_JOBS["e2e-upgrade"]
    upgrade_sysexts = PROMOTE_JOBS["e2e-upgrade-sysexts"]
    e2e_release = E2E_JOBS["release"]
    e2e = E2E_JOBS["e2e"]
    pins = [
        json.dumps({"uses": s["uses"], "with": s["with"]}, sort_keys=True)
        for job in (RELEASE, DRY_RUN, select, upgrade, upgrade_sysexts, promote, e2e_release, e2e)
        for s in steps(job, "oras-project/setup-oras@")
    ]
    assert len(pins) == 8
    assert len(set(pins)) == 1
    assert "checksum" in json.loads(pins[0])["with"]


def test_build_and_dry_run_publish_to_testing_channel() -> None:
    for job in (RELEASE, DRY_RUN):
        run_steps = [s.get("run", "") for s in job["steps"]]
        oci_idx = next(i for i, r in enumerate(run_steps) if "publish-release.sh oci" in r)
        rel_idx = next(i for i, r in enumerate(run_steps) if "publish-release.sh release-channel" in r)
        tag_idx = next(i for i, r in enumerate(run_steps) if "publish-release.sh tag-channel" in r)
        assert "--no-channel" in run_steps[oci_idx]
        assert "testing" in run_steps[rel_idx]
        assert "testing" in run_steps[tag_idx]
        # Rolling testing GitHub pre-release updates before the mutable :testing OCI tag moves.
        assert oci_idx < rel_idx < tag_idx


def test_build_boot_test_and_dry_run_check_out_the_triggering_commit() -> None:
    # Not the branch tip: main runs queue, so a tip checkout could pair one
    # commit's image set with a later commit's boot-test harness.
    for name in ("boot-test-preflight", "build", "boot-test", "release-dry-run"):
        checkout = steps(JOBS[name], "actions/checkout@")[0]["with"]
        assert checkout["ref"] == "${{ github.event.pull_request.head.sha || github.sha }}", name
        assert checkout["repository"] == "${{ github.event.pull_request.head.repo.full_name || github.repository }}", name


def test_no_checkout_persists_credentials() -> None:
    for path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        jobs = yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"]
        for name, job in jobs.items():
            for step in steps(job, "actions/checkout@"):
                assert step.get("with", {}).get("persist-credentials") is False, f"{path.name}:{name}"


def test_signing_secrets_only_reach_main_only_environments() -> None:
    # `release` accepts only main; `bst-cache` accepts main and
    # `gh-readonly-queue/main/*` (merge_group). Pull requests and nightly runs
    # get no environment at all, and signing secrets stay gated on release==true.
    build = JOBS["build"]
    assert build["environment"] == (
        "${{ needs.changes.outputs.release == 'true' && 'release' "
        "|| (github.event_name == 'merge_group' && 'bst-cache' || '') }}"
    )
    install = next(s for s in build["steps"] if s.get("name") == "Install signing keys")
    for secret in ("BOOT_KEYS_TARBALL", "SYSUPDATE_SIGNING_KEY"):
        assert install["env"][secret] == f"${{{{ needs.changes.outputs.release == 'true' && secrets.{secret} || '' }}}}"
    for seeder in ("sdk-cache", "kernel-cache"):
        assert CACHE_JOBS[seeder]["environment"] == "bst-cache"
    assert "post-release" not in JOBS
    post_release = PROMOTE_JOBS["post-release"]
    assert post_release["environment"] == "release"
    assert post_release["needs"] == ["promote"]
    assert post_release["if"] == "${{ !cancelled() && needs.promote.result == 'success' }}"
    assert "BOOT_KEYS_TARBALL" not in json.dumps(post_release)
    assert "SYSUPDATE_SIGNING_KEY" not in json.dumps(post_release)
    assert "secrets." not in json.dumps(PROMOTE_JOBS["promote"])
    for jobs in (JOBS, CACHE_JOBS, PROMOTE_JOBS):
        for name, job in jobs.items():
            if name not in ("build", "post-release", "promote", "sdk-cache", "kernel-cache"):
                assert "secrets." not in json.dumps(job), name
                assert "environment" not in job, name


def test_tracker_app_key_only_reaches_the_trackers_environment() -> None:
    for workflow, job_name in (("track-junctions.yml", "track-junctions"), ("track-binaries.yml", "propose")):
        jobs = yaml.safe_load((ROOT / ".github" / "workflows" / workflow).read_text(encoding="utf-8"))["jobs"]
        for name, job in jobs.items():
            if name == job_name:
                assert job["environment"] == "trackers", workflow
                assert "permissions" not in job, f"{workflow}: GITHUB_TOKEN stays read-only"
                mint = steps(job, "actions/create-github-app-token@")
                assert len(mint) == 1, workflow
                assert mint[0]["with"]["permission-contents"] == "write"
                assert mint[0]["with"]["permission-pull-requests"] == "write"
                # Minted after every step that runs repository code.
                names = [s.get("name") for s in job["steps"]]
                # The PR step follows it; track-binaries may add a trailing
                # failure-report step that never sees the token.
                trailing = {"Fail if any component could not be applied"}
                tail = [n for n in names[names.index(mint[0]["name"]) + 1 :] if n not in trailing]
                assert len(tail) == 1, workflow
            else:
                assert "secrets." not in json.dumps(job), f"{workflow}:{name}"


def test_dry_run_is_read_only_and_secret_free() -> None:
    assert "github.event_name == 'pull_request'" in DRY_RUN["if"]
    assert DRY_RUN["permissions"] == {"contents": "read"}
    assert "secrets." not in json.dumps(DRY_RUN)
    assert "@sha256:" in DRY_RUN["services"]["registry"]["image"]
    oci = [s["run"] for s in DRY_RUN["steps"] if "publish-release.sh oci" in s.get("run", "")]
    assert oci and "--plain-http" in oci[0] and "--pull-back" in oci[0]
    render = [s["run"] for s in DRY_RUN["steps"] if "publish-release.sh release" in s.get("run", "")]
    assert render and render[0].rstrip().endswith("--dry-run")


def test_release_attests_files_and_oci_artifact() -> None:
    attest = steps(RELEASE, "actions/attest@")
    assert len({s["uses"] for s in attest}) == 1
    subjects = [s["with"] for s in attest]
    assert sum("subject-checksums" in w and "sbom-path" not in w for w in subjects) == 1
    assert sum("subject-checksums" in w and "sbom-path" in w for w in subjects) == 1
    oci = [w for w in subjects if "subject-digest" in w]
    assert len(oci) == 2 and all(w["push-to-registry"] is True for w in oci)
    assert RELEASE["permissions"]["id-token"] == "write"
    assert RELEASE["permissions"]["attestations"] == "write"
    assert not any("id-token" in (job.get("permissions") or {}) for name, job in JOBS.items() if name != "release")


def test_pushes_to_main_never_cancel_a_release_run() -> None:
    concurrency = WORKFLOW["concurrency"]
    assert concurrency["cancel-in-progress"] == "${{ github.event_name == 'pull_request' }}"


def test_boot_test_uploads_every_harness_log_directory() -> None:
    upload = next(s for s in WORKFLOW["jobs"]["boot-test"]["steps"] if s.get("name") == "Upload boot logs")
    paths = upload["with"]["path"].split()
    for d in ("dist/dogfood-install/", "dist/dogfood-installer/"):
        assert any(p.startswith(d) for p in paths), d


def test_release_publishes_only_a_built_and_boot_tested_set() -> None:
    # A skipped or failed build, boot-test or image-check must block publication.
    cond = RELEASE["if"]
    assert "!failure()" not in cond
    for part in (
        "!cancelled()",
        "needs.changes.outputs.release == 'true'",
        "needs.build.result == 'success'",
        "needs.boot-test-result.result == 'success'",
        "needs.image-check.result == 'success'",
    ):
        assert part in cond
    assert RELEASE["needs"] == ["changes", "build", "boot-test-result", "image-check"]


def test_boot_test_result_is_the_one_gate_of_every_bucket() -> None:
    # Matrix legs report one check each; boot-test-result turns them into
    # one result. Skipped like boot-test when nothing was built, so it can
    # be a required check; otherwise it fails unless every bucket passed.
    gate = JOBS["boot-test-result"]
    assert gate["needs"] == ["build", "boot-test"]
    assert gate["if"] == JOBS["boot-test"]["if"] == "${{ !cancelled() && needs.build.result == 'success' }}"
    assert gate["permissions"] == {}
    assert gate["runs-on"] == "ubuntu-26.04" and isinstance(gate["timeout-minutes"], int)
    (step,) = gate["steps"]
    assert "uses" not in step
    assert step["env"] == {"RESULT": "${{ needs.boot-test.result }}"}
    for result, rc in (("success", 0), ("failure", 1), ("cancelled", 1), ("skipped", 1)):
        out = subprocess.run(["bash", "-c", step["run"]], env={**os.environ, "RESULT": result}, check=False)
        assert out.returncode == rc, result
    for name, job in JOBS.items():
        if name not in ("boot-test", "boot-test-result"):
            assert "boot-test" not in job.get("needs", []), f"{name} must gate on boot-test-result"


@pytest.mark.parametrize("seeder", ["sdk-cache", "kernel-cache"])
def test_a_failed_kernel_cache_seed_is_reported(seeder: str) -> None:
    seed = next(s for s in CACHE_JOBS[seeder]["steps"] if s.get("id") == "seed")
    assert seed.get("continue-on-error", False) is False


def test_release_uses_the_job_token_only() -> None:
    assert "secrets." not in json.dumps(RELEASE)


def test_release_does_not_create_versioned_github_releases() -> None:
    assert "taggable" not in json.dumps(RELEASE)
    assert "taggable" not in json.dumps(DRY_RUN)
    assert "Create GitHub Release" not in step_names(RELEASE)
    assert "Render the GitHub Release" not in step_names(DRY_RUN)


def test_image_check_measures_the_set_against_the_latest_release(tmp_path: Path) -> None:
    job = JOBS["image-check"]
    download = named_step(job, "Download the latest release's /usr image and size report")
    assert "gh release download --pattern '*.size.json' --dir baseline" in download["run"]
    order = step_names(job)
    assert order.index("Check image references") < order.index("Measure image sizes") < order.index("Upload the size report")
    measure = named_step(job, "Measure image sizes")
    assert measure["env"] == {"VERSION": "${{ needs.build.outputs.version }}"}
    upload = named_step(job, "Upload the size report")
    assert upload["uses"].startswith("actions/upload-artifact@")
    assert upload["with"]["name"] == "image-size" and upload["with"]["path"] == "size-report/"

    # The step itself, on a one-file set and the latest release's files.
    (tmp_path / "scripts" / "ci").mkdir(parents=True)
    shutil.copy(ROOT / "scripts" / "ci" / "image-sizes.py", tmp_path / "scripts" / "ci")
    shutil.copytree(ROOT / "files" / "os" / "repart.d", tmp_path / "files" / "os" / "repart.d")
    uuid = "d3107d37-a9da-32cf-3c19-49fa3b0cb1df"
    (tmp_path / "dist" / "diskless").mkdir(parents=True)
    (tmp_path / "dist" / "diskless" / f"bluefin-server_0.42_{uuid}.usr.raw").write_bytes(b"u" * 300)
    (tmp_path / "baseline").mkdir()
    (tmp_path / "baseline" / f"bluefin-server_26.10.1_{uuid}.usr.raw").write_bytes(b"u" * 200)
    (tmp_path / "baseline" / "bluefin-server_26.10.1.size.json").write_text(
        json.dumps({"image_version": "26.10.1", "metrics": {"usr_raw": 100}})
    )
    env = {k: v for k, v in os.environ.items() if k != "GITHUB_STEP_SUMMARY"} | {"VERSION": "0.42"}
    subprocess.run(["bash", "-c", measure["run"]], cwd=tmp_path, env=env, check=True, capture_output=True)
    report = json.loads((tmp_path / "size-report" / "bluefin-server_0.42.size.json").read_text())
    assert (report["image_version"], report["baseline"], report["delta"]) == ("0.42", "26.10.1", {"usr_raw": 200})


def test_release_and_dry_run_publish_the_size_report() -> None:
    # Next to the set before `verify`, which allows it outside SHA256SUMS.
    # The rehearsal runs without it when image-check failed.
    for job in (RELEASE, DRY_RUN):
        download = named_step(job, "Download the size report")
        assert download["uses"].startswith("actions/download-artifact@")
        assert download["with"] == {"name": "image-size", "path": "dist/diskless"}
        order = step_names(job)
        assert order.index("Download image artifacts") < order.index("Download the size report") < order.index("Verify the release set")
    assert "if" not in named_step(RELEASE, "Download the size report")
    assert named_step(DRY_RUN, "Download the size report")["if"] == "needs.image-check.result == 'success'"
    assert DRY_RUN["needs"] == ["build", "image-check"]


def test_release_moves_the_testing_tag_last() -> None:
    # OCI push and its attestations run before updating the rolling testing
    # GitHub pre-release, and the mutable :testing OCI channel tag moves last.
    order = step_names(RELEASE)
    assert order[-2:] == ["Update rolling testing GitHub pre-release", "Move testing OCI channel tag"]
    assert order.index("Push OCI artifact") < order.index("Update rolling testing GitHub pre-release")


def test_trivy_sarif_upload_is_main_only_isolated_and_advisory() -> None:
    job = JOBS["trivy-sarif-upload"]
    assert job["needs"] == ["changes", "image-check"]
    assert job["if"] == "${{ !cancelled() && github.event_name == 'push' && github.ref == 'refs/heads/main' && needs.image-check.result == 'success' }}"
    assert job["continue-on-error"] is True
    assert job["permissions"] == {"security-events": "write"}
    assert "secrets." not in json.dumps(job)
    upload = next(s for s in job["steps"] if str(s.get("uses", "")).startswith("github/codeql-action/upload-sarif@"))
    scorecard = yaml.safe_load((ROOT / ".github" / "workflows" / "scorecard.yml").read_text(encoding="utf-8"))
    sc_upload = next(
        s for j in scorecard["jobs"].values() for s in j.get("steps", [])
        if str(s.get("uses", "")).startswith("github/codeql-action/upload-sarif@")
    )
    assert upload["uses"] == sc_upload["uses"]
