"""Event-driven :testing channel verification: .github/workflows/verify-testing.yml.

- Runs on completed main `Build image artifacts` runs and manual dispatch,
  never on pull_request or merge_group.
- Deduplicates against the live :testing OCI manifest revision so stale runs
  skip cleanly without spinning up QEMU. Every main push that builds publishes
  :testing, docs-only commits included, so those are verified too.
- Holds no secrets and only grants issues: write to the isolated status job.
- Pins every action by full 40-char SHA and matches promote-stable.yml's oras pin.
- Fails the status job if an upgrade job is unexpectedly skipped when a
  stable baseline exists.
- Tests nothing, and reports a failure, when resolve or its provenance check
  fails.
"""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_PATH = ROOT / ".github" / "workflows" / "verify-testing.yml"
PROMOTE_PATH = ROOT / ".github" / "workflows" / "promote-stable.yml"
WORKFLOW = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
PROMOTE = yaml.safe_load(PROMOTE_PATH.read_text(encoding="utf-8"))
JOBS = WORKFLOW["jobs"]
BASH = shutil.which("bash") or "/bin/bash"


def triggers(wf: dict) -> dict:
    # PyYAML reads bare `on` as boolean True.
    return wf.get("on", wf.get(True))


def oras_step(job: dict) -> dict:
    matches = [s for s in job["steps"] if str(s.get("uses", "")).startswith("oras-project/setup-oras@")]
    assert len(matches) == 1
    return matches[0]


def test_triggers_workflow_run_and_dispatch_only() -> None:
    on = triggers(WORKFLOW)
    assert set(on) == {"workflow_run", "workflow_dispatch"}
    assert on["workflow_run"] == {
        "workflows": ["Build image artifacts"],
        "types": ["completed"],
        "branches": ["main"],
    }
    assert WORKFLOW["concurrency"]["cancel-in-progress"] is True
    group = WORKFLOW["concurrency"]["group"]
    assert "verify-testing-ignored-" in group
    assert "github.event.workflow_run.conclusion == 'success'" in group
    assert "workflow_dispatch" in group
    resolve_if = JOBS["resolve"]["if"]
    assert '["push", "workflow_dispatch"]' in resolve_if
    assert "github.event.workflow_run.head_repository.full_name == github.repository" in resolve_if
    assert "last_green_sha" not in json.dumps(WORKFLOW)
    verify_step = next(
        s for s in JOBS["resolve"]["steps"]
        if "gh attestation verify" in s.get("run", "")
    )
    assert verify_step["if"] == "${{ steps.pick.outputs.run == 'true' }}"
    assert "--signer-workflow" in verify_step["run"]
    assert "--source-ref refs/heads/main" in verify_step["run"]


def test_least_privilege_secret_free_and_sha_pinned() -> None:
    assert WORKFLOW["permissions"] == {"contents": "read"}
    assert "secrets." not in json.dumps(WORKFLOW)
    assert "environment" not in json.dumps(WORKFLOW)

    assert JOBS["resolve"]["permissions"] == {"contents": "read", "packages": "read"}
    assert JOBS["status"]["permissions"] == {"issues": "write"}
    for name in ("e2e", "e2e-upgrade", "e2e-upgrade-sysexts"):
        assert "permissions" not in JOBS[name], name

    for name, job in JOBS.items():
        if "uses" in job:
            assert job["uses"].startswith("./.github/workflows/"), (name, job["uses"])
            continue
        assert isinstance(job.get("timeout-minutes"), int), name
        for step in job.get("steps", []):
            uses = step.get("uses")
            if uses:
                assert re.fullmatch(r"[^@]+@[0-9a-f]{40}", uses), (name, uses)
                if uses.startswith("actions/checkout@"):
                    assert step.get("with", {}).get("persist-credentials") is False, name


def test_oras_pin_matches_promote_stable() -> None:
    expected = oras_step(PROMOTE["jobs"]["select"])
    for name in ("resolve", "e2e-upgrade", "e2e-upgrade-sysexts"):
        assert oras_step(JOBS[name]) == expected, name


def test_e2e_job_calls_reusable_e2e_opt_in() -> None:
    assert JOBS["e2e"]["uses"] == "./.github/workflows/e2e-opt-in.yml"
    assert JOBS["e2e"]["with"] == {"release": "${{ needs.resolve.outputs.tag }}"}
    assert JOBS["e2e"]["if"] == (
        "${{ !cancelled() && needs.resolve.result == 'success' && needs.resolve.outputs.run == 'true' }}"
    )


def test_upgrade_jobs_match_promote_stable_contract() -> None:
    for name in ("e2e-upgrade", "e2e-upgrade-sysexts"):
        job = JOBS[name]
        assert job["needs"] == "resolve"
        assert "needs.resolve.outputs.previous_tag != ''" in job["if"]
        # Outputs survive a failed provenance step, so run == 'true' alone would test it.
        assert "needs.resolve.result == 'success'" in job["if"]
        runs = "\n".join(s.get("run", "") for s in job["steps"])
        assert "bash scripts/dogfood-upgrade.sh dist/stable dist/testing" in runs
    sysexts_step = next(
        s for s in JOBS["e2e-upgrade-sysexts"]["steps"]
        if "dogfood-upgrade.sh" in s.get("run", "")
    )
    assert sysexts_step["env"]["DOGFOOD_UPGRADE_SYSEXTS"] == "1"
    assert sysexts_step["env"]["DOGFOOD_UPGRADE_ROLLBACK"] == "1"


def test_resolve_input_reaches_shell_via_env_and_validates_tag() -> None:
    pick = next(s for s in JOBS["resolve"]["steps"] if s.get("id") == "pick")
    assert "${{" not in pick["run"]
    assert pick["env"]["REQUESTED"] == "${{ inputs.release }}"
    tag_re = re.search(r'\[\[ "\$\{REQUESTED\}" =~ (\S+) \]\]', pick["run"])
    assert tag_re
    pattern = tag_re.group(1)
    for good in ("v26.12.5952", "v1.2.3"):
        assert subprocess.run([BASH, "-c", f'REQUESTED="{good}"; [[ "$REQUESTED" =~ {pattern} ]]']).returncode == 0
    for bad in ("main", "v1;rm", "26.12.1", "v1/../x"):
        assert subprocess.run([BASH, "-c", f'REQUESTED="{bad}"; [[ "$REQUESTED" =~ {pattern} ]]']).returncode != 0


def _write_fake_bin(tmp_path: Path, name: str, body: str) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    path = bin_dir / name
    path.write_text(f"#!/usr/bin/env bash\nset -euo pipefail\n{body}\n", encoding="utf-8")
    path.chmod(0o755)


@pytest.mark.parametrize(
    ("head_sha", "manifest_sha", "expected_run"),
    [
        ("deadbeef" * 5, "deadbeef" * 5, "true"),
        ("11111111" * 5, "deadbeef" * 5, "false"),
    ],
)
def test_resolve_deduplicates_against_manifest_revision(
    tmp_path: Path, head_sha: str, manifest_sha: str, expected_run: str
) -> None:
    pick = next(s for s in JOBS["resolve"]["steps"] if s.get("id") == "pick")
    output = tmp_path / "gh_output"
    _write_fake_bin(
        tmp_path,
        "oras",
        f'printf \'{{"annotations":{{"org.opencontainers.image.version":"26.12.5952","org.opencontainers.image.revision":"{manifest_sha}"}}}}\\n\'',
    )
    _write_fake_bin(
        tmp_path,
        "gh",
        'if [ "$1" = "release" ]; then echo "v26.12.5800"; else echo "aaaaaaa"; fi',
    )
    env = {
        **os.environ,
        "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}",
        "GITHUB_OUTPUT": str(output),
        "GITHUB_REPOSITORY_OWNER": "projectbluefin",
        "GH_TOKEN": "dummy",
        "GH_REPO": "projectbluefin/server",
        "EVENT_NAME": "workflow_run",
        "HEAD_SHA": head_sha,
        "REQUESTED": "",
    }
    res = subprocess.run([BASH, "-c", pick["run"]], env=env, capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stdout + res.stderr
    lines = dict(line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines())
    assert lines["run"] == expected_run
    if expected_run == "true":
        assert lines["tag"] == "v26.12.5952"
        assert lines["version"] == "26.12.5952"
        assert lines["sha"] == manifest_sha
        assert lines["previous_tag"] == "v26.12.5800"


@pytest.mark.parametrize(
    ("e2e", "upg", "upgs", "prev_tag", "expected_failed"),
    [
        ("success", "success", "success", "v26.12.5800", "false"),
        ("success", "skipped", "skipped", "", "false"),
        ("failure", "success", "success", "v26.12.5800", "true"),
        ("success", "skipped", "success", "v26.12.5800", "true"),
        ("success", "success", "cancelled", "v26.12.5800", "true"),
    ],
)
def test_status_reports_failures_and_unexpected_skips(
    tmp_path: Path, e2e: str, upg: str, upgs: str, prev_tag: str, expected_failed: str
) -> None:
    step = next(s for s in JOBS["status"]["steps"] if "tracking-issue.sh" in s.get("run", ""))
    scripts_dir = tmp_path / ".github" / "scripts"
    scripts_dir.mkdir(parents=True)
    record = tmp_path / "record.txt"
    tracker = scripts_dir / "tracking-issue.sh"
    tracker.write_text(
        f'#!/usr/bin/env bash\nprintf "%s|%s|%s|%s\\n" "$FAILED" "$1" "$2" "$3" > "{record}"\n',
        encoding="utf-8",
    )
    tracker.chmod(0o755)
    env = {
        **os.environ,
        "GH_TOKEN": "dummy",
        "GH_REPO": "projectbluefin/server",
        "GITHUB_SERVER_URL": "https://github.com",
        "GITHUB_REPOSITORY": "projectbluefin/server",
        "VERSION": "26.12.5952",
        "SHA": "deadbeef" * 5,
        "PREV_TAG": prev_tag,
        "RESOLVE_RESULT": "success",
        "E2E_RESULT": e2e,
        "UPGRADE_RESULT": upg,
        "UPGRADE_SYSEXTS_RESULT": upgs,
        "RUN_URL": "https://github.com/projectbluefin/server/actions/runs/12345",
    }
    res = subprocess.run([BASH, "-c", step["run"]], cwd=tmp_path, env=env, capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stdout + res.stderr
    failed, title, subject, later = record.read_text(encoding="utf-8").strip().split("|")
    assert failed == expected_failed
    assert title == "Testing verification failing"
    assert "v26.12.5952" in subject
    if prev_tag:
        assert f"compare/{prev_tag}..." in subject
    else:
        assert "compare/" not in subject
    assert later == "a later testing verification run"


def test_status_runs_when_resolve_fails_but_not_when_it_skips() -> None:
    cond = JOBS["status"]["if"]
    assert "needs.resolve.outputs.run == 'true' ||" in cond
    assert """contains(fromJSON('["failure", "cancelled"]'), needs.resolve.result)""" in cond


@pytest.mark.parametrize(
    ("resolve", "version", "sha", "prev_tag", "expected_subject"),
    [
        # The provenance check failed: the outputs were already written.
        (
            "failure",
            "26.12.5952",
            "deadbeef",
            "v26.12.5800",
            "Testing verification of v26.12.5952 "
            "(https://github.com/projectbluefin/server/compare/v26.12.5800...deadbeef) [resolve:failure]",
        ),
        # The manifest could not be read, or the job timed out: no outputs.
        ("failure", "", "", "", "Testing verification [resolve:failure]"),
        ("cancelled", "", "", "", "Testing verification [resolve:cancelled]"),
    ],
)
def test_status_reports_a_failed_resolve(
    tmp_path: Path, resolve: str, version: str, sha: str, prev_tag: str, expected_subject: str
) -> None:
    step = next(s for s in JOBS["status"]["steps"] if "tracking-issue.sh" in s.get("run", ""))
    assert step["env"]["RESOLVE_RESULT"] == "${{ needs.resolve.result }}"
    scripts_dir = tmp_path / ".github" / "scripts"
    scripts_dir.mkdir(parents=True)
    record = tmp_path / "record.txt"
    (scripts_dir / "tracking-issue.sh").write_text(
        f'printf "%s|%s\\n" "$FAILED" "$2" > "{record}"\n', encoding="utf-8"
    )
    env = {
        **os.environ,
        "GITHUB_SERVER_URL": "https://github.com",
        "GITHUB_REPOSITORY": "projectbluefin/server",
        "VERSION": version,
        "SHA": sha,
        "PREV_TAG": prev_tag,
        "RESOLVE_RESULT": resolve,
        "E2E_RESULT": "skipped",
        "UPGRADE_RESULT": "skipped",
        "UPGRADE_SYSEXTS_RESULT": "skipped",
        "RUN_URL": "https://github.com/projectbluefin/server/actions/runs/12345",
    }
    res = subprocess.run([BASH, "-c", step["run"]], cwd=tmp_path, env=env, capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stdout + res.stderr
    assert record.read_text(encoding="utf-8").strip() == f"true|{expected_subject}"
