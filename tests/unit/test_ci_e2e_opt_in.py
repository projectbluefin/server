"""The weekly opt-in feature e2e run: .github/workflows/e2e-opt-in.yml and scripts/ci/e2e-opt-in.sh.

- The workflow's matrix runs exactly the script's scenarios, and every
  scenario runs a dogfood script that exists.
- The nvidia scenario runs dogfood-nvidia.sh once per driver flavour in the
  set, never on the Container Toolkit sysext, and fails when the set has no
  driver sysext.
- A scenario stops at its first failing call and names it in an error
  annotation.
- The run tests a published release as published: the set is verified
  against the committed release keyring, the harness is the release's tag,
  and the workflow holds no secret and no write token outside its
  issues-only status job.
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
SCRIPT = ROOT / "scripts" / "ci" / "e2e-opt-in.sh"
WORKFLOW = yaml.safe_load((ROOT / ".github" / "workflows" / "e2e-opt-in.yml").read_text(encoding="utf-8"))
JOBS = WORKFLOW["jobs"]
BASH = shutil.which("bash") or "/bin/bash"


def script(*args: str, cwd: Path = ROOT) -> subprocess.CompletedProcess[str]:
    return subprocess.run([BASH, str(SCRIPT), *args], cwd=cwd, capture_output=True, text=True, check=False)


def scenarios() -> list[str]:
    return script("--scenarios").stdout.split()


def release_set(tmp_path: Path, *names: str) -> Path:
    d = tmp_path / "release"
    d.mkdir()
    for name in names:
        (d / name).touch()
    return d


def test_matrix_runs_every_scenario() -> None:
    assert scenarios()
    assert JOBS["e2e"]["strategy"]["matrix"]["scenario"] == scenarios()
    assert JOBS["e2e"]["strategy"]["fail-fast"] is False
    promote = yaml.safe_load((ROOT / ".github" / "workflows" / "promote-stable.yml").read_text(encoding="utf-8"))
    assert promote["jobs"]["e2e"]["uses"] == "./.github/workflows/e2e-opt-in.yml"
    assert promote["jobs"]["e2e"]["with"] == {"release": "${{ needs.select.outputs.tag }}"}


def test_every_scenario_runs_an_existing_dogfood_script(tmp_path: Path) -> None:
    d = release_set(tmp_path, "nvidia-open-595_1.2.raw.zst")
    out = script("--list", str(d))
    assert out.returncode == 0, out.stderr
    listed = [line.split(": ", 1) for line in out.stdout.splitlines()]
    assert sorted({name for name, _ in listed}) == sorted(scenarios())
    for _, call in listed:
        path, *args = call.split()
        assert (ROOT / path).is_file(), path
        assert args[0] == str(d)


def test_nvidia_runs_each_driver_flavour_and_not_the_toolkit(tmp_path: Path) -> None:
    d = release_set(tmp_path, "nvidia-open-595_1.2.raw.zst", "nvidia-open-610_1.2.raw.zst",
                    "nvidia-container-toolkit-1.20.1.raw.zst")
    calls = [line for line in script("--list", str(d)).stdout.splitlines() if line.startswith("nvidia: ")]
    assert calls == [
        f"nvidia: scripts/dogfood-nvidia.sh {d} {d}/nvidia-open-595_1.2.raw.zst",
        f"nvidia: scripts/dogfood-nvidia.sh {d} {d}/nvidia-open-610_1.2.raw.zst",
    ]


def test_nvidia_fails_without_a_driver_sysext(tmp_path: Path) -> None:
    d = release_set(tmp_path, "nvidia-container-toolkit-1.20.1.raw.zst")
    out = script("nvidia", str(d))
    assert out.returncode != 0
    assert "no nvidia-open-*_<version>.raw.zst" in out.stderr


def test_unknown_scenario_and_bad_usage_exit_2(tmp_path: Path) -> None:
    assert script("bogus", str(tmp_path)).returncode == 2
    assert script().returncode == 2
    assert script("mdns").returncode == 2
    assert script("--list").returncode == 2


def fake_dogfood(tmp_path: Path, rc_by_script: dict[str, int]) -> tuple[Path, Path]:
    cwd = tmp_path / "work"
    (cwd / "scripts").mkdir(parents=True)
    log = tmp_path / "calls.log"
    for name, rc in rc_by_script.items():
        (cwd / "scripts" / name).write_text(f'echo "{name} $*" >> "{log}"\nexit {rc}\n', encoding="utf-8")
    return cwd, log


def test_scenario_runs_its_calls_and_stops_at_the_first_failure(tmp_path: Path) -> None:
    d = release_set(tmp_path, "nvidia-open-595_1.2.raw.zst", "nvidia-open-610_1.2.raw.zst")
    cwd, log = fake_dogfood(tmp_path, {"dogfood-nvidia.sh": 1})
    out = script("nvidia", str(d), cwd=cwd)
    assert out.returncode == 1
    assert log.read_text().splitlines() == [f"dogfood-nvidia.sh {d} {d}/nvidia-open-595_1.2.raw.zst"]
    assert re.search(r"::error title=e2e \(nvidia\)::scripts/dogfood-nvidia\.sh \S+ \S+595\S+ failed", out.stdout)


def test_scenario_passes_when_its_script_passes(tmp_path: Path) -> None:
    d = release_set(tmp_path)
    cwd, log = fake_dogfood(tmp_path, {"dogfood-mdns.sh": 0})
    summary = tmp_path / "summary.md"
    out = subprocess.run(
        [BASH, str(SCRIPT), "mdns", str(d)],
        cwd=cwd,
        env={**os.environ, "GITHUB_STEP_SUMMARY": str(summary)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert out.returncode == 0, out.stdout + out.stderr
    assert log.read_text().splitlines() == [f"dogfood-mdns.sh {d}"]
    assert "::notice title=e2e (mdns)::passed" in out.stdout
    rows = summary.read_text(encoding="utf-8").splitlines()
    assert rows[:2] == ["| Scenario | Result | Wall time |", "| --- | --- | ---: |"]
    assert len(rows) == 3 and re.fullmatch(r"\| mdns \| passed \| \d+m \d\ds \|", rows[2])


def test_helm_is_pinned_by_version_and_checksum() -> None:
    text = SCRIPT.read_text(encoding="utf-8")
    assert re.search(r"^HELM_VERSION=v\d+\.\d+\.\d+$", text, re.MULTILINE)
    assert re.search(r"^HELM_SHA256=[0-9a-f]{64}$", text, re.MULTILINE)
    assert 'sha256sum -c -' in text


def test_workflow_tests_the_release_as_published() -> None:
    steps = JOBS["e2e"]["steps"]
    checkout = next(s for s in steps if str(s.get("uses", "")).startswith("actions/checkout@"))
    assert checkout["with"]["ref"] == "${{ needs.release.outputs.sha }}"
    runs = "\n".join(s.get("run", "") for s in steps)
    assert 'oras pull -o dist/release "ghcr.io/${GITHUB_REPOSITORY_OWNER,,}/bluefin-server:${VERSION}"' in runs
    assert 'publish-release.sh verify dist/release "${VERSION}" files/os/sysupdate-keys/import-pubring.gpg' in runs
    assert runs.index("publish-release.sh verify") < runs.index('e2e-opt-in.sh "${SCENARIO}"')


def test_guest_logs_are_uploaded_without_the_release_image_symlinks(tmp_path: Path) -> None:
    upload = next(s for s in JOBS["e2e"]["steps"] if s.get("uses", "").startswith("actions/upload-artifact@"))
    assert upload["if"] == "${{ always() }}"
    evidence = {
        "dist/dogfood-mdns/a.log",
        "dist/dogfood-mdns/result.txt",
        "dist/dogfood-mdns/a-set/dogfood-serial.log",
        "dist/dogfood-mdns/b-set/dogfood-serial.log",
        "dist/dogfood-homelab-cluster/cp-set/dogfood-serial.log",
        "dist/dogfood-homelab-cluster/node-set/dogfood-serial.log",
        "dist/e2e-mdns.flaked.json",
        "dist/dogfood-attempt1/dogfood-mdns/a.log",
    }
    images = {"dist/release/bluefin-server_1.2.raw", "dist/release/kubeadm_1.2.raw.zst"}
    excluded = {"dist/dogfood-mdns/disk.raw", "dist/dogfood-mdns/serve/unrelated.log"}
    for path in evidence | images | excluded:
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.touch()
    for guest in ("a", "b"):
        for image in images:
            link = tmp_path / "dist/dogfood-mdns" / f"{guest}-set" / Path(image).name
            link.symlink_to(tmp_path / image)
            excluded.add(str(link.relative_to(tmp_path)))
    matched = {str(p.relative_to(tmp_path)) for pattern in upload["with"]["path"].splitlines()
               for p in tmp_path.glob(pattern)}
    assert evidence <= matched
    assert not excluded & matched


def test_job_outlasts_the_homelab_installer_script_budget() -> None:
    script = (ROOT / "scripts/dogfood-homelab-installer.sh").read_text(encoding="utf-8")
    budget = re.search(r"\$\{DOGFOOD_BUDGET:-(\d+)\}", script)
    assert budget
    # 15 minutes for the download, the host tools and the log upload.
    assert JOBS["e2e"]["timeout-minutes"] * 60 >= int(budget[1]) + 900


def test_e2e_step_retries_once_and_marks_flake(tmp_path: Path) -> None:
    step = next(s for s in JOBS["e2e"]["steps"] if s.get("name", "").startswith("End to end"))

    def run_case(outcomes: list[int]) -> tuple[subprocess.CompletedProcess[str], Path, Path]:
        work = tmp_path / f"case-{'-'.join(map(str, outcomes))}"
        (work / "scripts" / "ci").mkdir(parents=True)
        (work / "dist" / "dogfood-mdns").mkdir(parents=True)
        (work / "dist" / "dogfood-mdns" / "a.log").write_text("attempt1", encoding="utf-8")
        counter = work / "count"
        summary = work / "summary.md"
        script_path = work / "scripts" / "ci" / "e2e-opt-in.sh"
        codes = " ".join(str(c) for c in outcomes)
        script_path.write_text(
            f'#!/usr/bin/env bash\n'
            f'if [ "${{1:-}}" = "--scenarios" ]; then echo mdns; exit 0; fi\n'
            f'codes=({codes})\n'
            f'n=$(cat "{counter}" 2>/dev/null || echo 0)\n'
            f'echo $((n+1)) > "{counter}"\n'
            f'exit "${{codes[$n]}}"\n',
            encoding="utf-8",
        )
        script_path.chmod(0o755)
        res = subprocess.run(
            [BASH, "-c", step["run"]],
            cwd=work,
            env={**os.environ, "SCENARIO": "mdns", "GITHUB_STEP_SUMMARY": str(summary)},
            capture_output=True,
            text=True,
            check=False,
        )
        return res, work, summary

    # Attempt 1 passes: no retry, no flake marker.
    res_ok, work_ok, _ = run_case([0])
    assert res_ok.returncode == 0
    assert not (work_ok / "dist" / "e2e-mdns.flaked.json").exists()

    # Attempt 1 fails, attempt 2 passes: warning, flake marker, preserved logs.
    res_flake, work_flake, summary_flake = run_case([1, 0])
    assert res_flake.returncode == 0
    assert "::warning title=e2e flake (mdns)::passed on retry 2" in res_flake.stdout
    marker = json.loads((work_flake / "dist" / "e2e-mdns.flaked.json").read_text(encoding="utf-8"))
    assert marker == {"scenario": "mdns", "attempts": 2, "outcome": "flake"}
    assert (work_flake / "dist" / "dogfood-attempt1" / "dogfood-mdns" / "a.log").is_file()
    assert "Flake:" in summary_flake.read_text(encoding="utf-8")

    # Both attempts fail: hard failure.
    res_fail, work_fail, _ = run_case([1, 1])
    assert res_fail.returncode != 0
    assert not (work_fail / "dist" / "e2e-mdns.flaked.json").exists()


def test_promote_stable_rejects_unexpected_upgrade_skips_and_tracks_flakes() -> None:
    promote = yaml.safe_load((ROOT / ".github" / "workflows" / "promote-stable.yml").read_text(encoding="utf-8"))
    promote_if = promote["jobs"]["promote"]["if"]
    assert "needs.e2e-upgrade.result == 'skipped' && needs.select.outputs.previous_tag == ''" in promote_if
    assert "needs.e2e-upgrade-sysexts.result == 'skipped' && needs.select.outputs.previous_tag == ''" in promote_if
    status = promote["jobs"]["status"]
    assert "needs.select.outputs.forced == 'true'" in status["if"]
    step_names = [s.get("name") for s in status["steps"]]
    assert "Download e2e flake markers" in step_names
    assert "Track flaky e2e scenarios" in step_names
    assert "Record forced promotion audit issue" in step_names


@pytest.mark.parametrize(
    ("e2e", "download", "flaked", "expected"),
    [
        ("success", "success", False, "false"),
        ("success", "success", True, "true"),
        ("failure", "success", True, "true"),
        # A partial download that still retrieved a flake marker still reports the flake.
        ("success", "failure", True, "true"),
        # Failed, cancelled, or skipped marker downloads cannot prove there were no retries.
        ("success", "failure", False, None),
        ("success", "cancelled", False, None),
        ("success", "skipped", False, None),
        # No candidate this week, or a scenario failed outright: the issue stays as it is.
        ("skipped", "success", False, None),
        ("failure", "success", False, None),
        ("cancelled", "success", False, None),
    ],
)
def test_promote_stable_closes_the_flake_issue_only_after_a_clean_e2e_run(
    tmp_path: Path, e2e: str, download: str, flaked: bool, expected: str | None
) -> None:
    promote = yaml.safe_load((ROOT / ".github" / "workflows" / "promote-stable.yml").read_text(encoding="utf-8"))
    steps = promote["jobs"]["status"]["steps"]
    download_step = next(s for s in steps if s.get("name") == "Download e2e flake markers")
    assert download_step.get("id")
    step = next(s for s in steps if s.get("name") == "Track flaky e2e scenarios")
    assert step["env"]["E2E_RESULT"] == "${{ needs.e2e.result }}"
    assert step["env"]["DOWNLOAD_OUTCOME"] == f"${{{{ steps.{download_step['id']}.outcome }}}}"
    record = tmp_path / "record.txt"
    tracker = tmp_path / ".github" / "scripts" / "tracking-issue.sh"
    tracker.parent.mkdir(parents=True)
    tracker.write_text(f'printf "%s" "$FAILED" > "{record}"\n', encoding="utf-8")
    if flaked:
        logs = tmp_path / "e2e-artifacts" / "e2e-logs-mdns"
        logs.mkdir(parents=True)
        (logs / "e2e-mdns.flaked.json").write_text("{}", encoding="utf-8")
    res = subprocess.run(
        [BASH, "-c", step["run"]],
        cwd=tmp_path,
        env={
            **os.environ,
            "E2E_RESULT": e2e,
            "DOWNLOAD_OUTCOME": download,
            "RUN_URL": "https://example.com/run",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    assert (record.read_text(encoding="utf-8") if record.exists() else None) == expected


def test_workflow_is_read_only_and_secret_free() -> None:
    assert WORKFLOW["permissions"] == {"contents": "read"}
    assert "secrets." not in json.dumps(WORKFLOW)
    for name, job in JOBS.items():
        assert "permissions" not in job, name
        assert isinstance(job.get("timeout-minutes"), int), name
    on = WORKFLOW.get("on", WORKFLOW.get(True))
    assert set(on) == {"workflow_dispatch", "workflow_call"}, "never on pull_request: it runs a published release"


def test_dispatch_input_reaches_the_shell_through_env_only() -> None:
    resolve = next(s for s in JOBS["release"]["steps"] if s.get("name") == "Resolve the release")
    assert "inputs." not in resolve["run"]
    assert resolve["env"]["REQUESTED"] == "${{ inputs.release }}"
    tag_check = re.search(r"\[\[ \"\$\{tag\}\" =~ (\S+) \]\]", resolve["run"])
    assert tag_check, "the tag is validated before use"
    env = {**os.environ}
    for good in ("v26.10.1349", "v1.2.3"):
        assert subprocess.run([BASH, "-c", f'tag={good}; [[ "$tag" =~ {tag_check.group(1)} ]]'], env=env).returncode == 0
    for bad in ("main", "v1;rm", "26.10.1", "v1/../x"):
        assert subprocess.run([BASH, "-c", f'tag="{bad}"; [[ "$tag" =~ {tag_check.group(1)} ]]'], env=env).returncode != 0
