"""Contract checks for .github/workflows/promote-stable.yml."""

import json
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = yaml.safe_load((ROOT / ".github" / "workflows" / "promote-stable.yml").read_text(encoding="utf-8"))
JOBS = WORKFLOW["jobs"]


def triggers(wf: dict) -> dict:
    return wf.get("on", wf.get(True))


def test_triggers_are_tuesday_schedule_and_dispatch_only() -> None:
    on = triggers(WORKFLOW)
    assert set(on) == {"schedule", "workflow_dispatch"}
    assert on["schedule"] == [{"cron": "0 9 * * 2"}]


def test_permissions_are_least_privilege_and_secrets_scoped() -> None:
    assert WORKFLOW["permissions"] == {"contents": "read"}
    non_post_release = {k: v for k, v in JOBS.items() if k != "post-release"}
    assert "secrets." not in json.dumps(non_post_release)
    assert JOBS["post-release"]["environment"] == "release"
    assert JOBS["post-release"]["permissions"] == {"contents": "read"}
    assert JOBS["verify-provenance"]["permissions"] == {"contents": "read", "packages": "read"}
    assert JOBS["promote"]["environment"] == "release"
    assert JOBS["promote"]["permissions"] == {
        "contents": "write",
        "packages": "write",
        "id-token": "write",
        "attestations": "write",
        "artifact-metadata": "write",
    }
    assert JOBS["status"]["permissions"] == {"issues": "write"}
    for name in ("select", "e2e", "e2e-upgrade", "e2e-upgrade-sysexts"):
        assert "permissions" not in JOBS[name], name


def test_all_actions_are_sha_pinned_and_checkouts_drop_credentials() -> None:
    for name, job in JOBS.items():
        if "uses" in job:
            assert job["uses"].startswith("./.github/workflows/"), f"{name}: {job['uses']}"
            continue
        assert isinstance(job.get("timeout-minutes"), int), name
        for step in job.get("steps", []):
            uses = step.get("uses", "")
            if uses:
                assert re.fullmatch(r"[^@]+@[0-9a-f]{40}", uses), f"{name}: {uses}"
            if uses.startswith("actions/checkout@"):
                assert step.get("with", {}).get("persist-credentials") is False, name


def test_dispatch_inputs_pass_through_env_only() -> None:
    step = next(s for s in JOBS["select"]["steps"] if s.get("id") == "pick")
    assert "inputs." not in step["run"]
    assert step["env"]["REQUESTED"] == "${{ inputs.release }}"
    assert step["env"]["SOAK_HOURS"] == "${{ inputs.soak_hours || '48' }}"
    assert step["env"]["FORCE"] == "${{ inputs.force && 'true' || 'false' }}"
    assert step["env"]["REASON"] == "${{ inputs.reason }}"


def test_provenance_verification_pins_workflow_and_main_ref() -> None:
    run = "\n".join(s.get("run", "") for s in JOBS["verify-provenance"]["steps"])
    assert "gh attestation verify" in run
    assert '--signer-workflow "${GITHUB_REPOSITORY}/.github/workflows/build.yml"' in run
    assert "--source-ref refs/heads/main" in run
    assert "--predicate-type https://spdx.dev/Document/v2.3" in run


def test_promote_gates_on_provenance_e2e_and_upgrade() -> None:
    promote = JOBS["promote"]
    assert promote["needs"] == ["select", "verify-provenance", "e2e", "e2e-upgrade", "e2e-upgrade-sysexts"]
    cond = promote["if"]
    for part in (
        "!cancelled()",
        "needs.select.outputs.promote == 'true'",
        "needs.verify-provenance.result == 'success'",
        "needs.e2e.result == 'success'",
        "needs.e2e-upgrade.result == 'success'",
        "needs.e2e-upgrade-sysexts.result == 'success'",
    ):
        assert part in cond


def test_sysext_upgrade_checks_out_main_and_live_check_gates_on_latest() -> None:
    checkout = next(s for s in JOBS["e2e-upgrade-sysexts"]["steps"] if s.get("uses", "").startswith("actions/checkout@"))
    assert checkout["with"]["ref"] == "main"
    live = next(s for s in JOBS["promote"]["steps"] if s.get("name") == "Post-promotion live verification")
    assert live["if"] == "${{ steps.promote.outputs.latest == '--latest' }}"
    assert 'grep -qF "bluefin-server_${VERSION}." "${tmp}/SHA256SUMS"' in live["run"]


def test_dogfood_upgrade_probes_do_not_emit_premature_failed_sentinel() -> None:
    # dogfood-diskless.sh stops QEMU as soon as 'PROBE failed=' appears on ttyS1,
    # so DOGFOOD_EXTRA_PROBE snippets must let the harness emit it at the end.
    script = (ROOT / "scripts" / "dogfood-upgrade.sh").read_text(encoding="utf-8")
    for marker in ('cat > "${state}/verify.probe"', 'cat > "${state}/rollback-verify.probe"'):
        start = script.index(marker)
        end = script.index("\nEOF", start)
        assert "PROBE failed=" not in script[start:end], marker
