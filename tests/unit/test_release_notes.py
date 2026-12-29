"""Unit tests for scripts/ci/release-notes.py."""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "ci" / "release-notes.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("release_notes", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


rn = _load_module()


def test_classify_commit_groups() -> None:
    assert rn.classify_commit("feat: new thing") == "Features"
    assert rn.classify_commit("feat(boot)!: breaking boot") == "Features"
    assert rn.classify_commit("fix(os-release): advertise base") == "Bug Fixes"
    assert rn.classify_commit("docs: update readme") == "Documentation"
    assert rn.classify_commit("chore(deps): update fedora:44 digest (#747)") == "Dependencies"
    assert rn.classify_commit("build(deps-dev): bump ruff") == "Dependencies"
    assert rn.classify_commit("deps: bump something") == "Dependencies"
    assert rn.classify_commit("test(check-image): confirm check") == "Other"
    assert rn.classify_commit("ci(track): open tracking issue") == "Other"


def test_render_changelog_orders_groups_and_preserves_commit_order() -> None:
    commits = [
        {"sha": "aaaaaaa111111111111111111111111111111111", "commit": {"message": "test: first other"}},
        {"sha": "bbbbbbb222222222222222222222222222222222", "commit": {"message": "chore(deps): dep one"}},
        {"sha": "ccccccc333333333333333333333333333333333", "commit": {"message": "docs(skills): doc one"}},
        {"sha": "ddddddd444444444444444444444444444444444", "commit": {"message": "fix: bug one"}},
        {"sha": "eeeeeee555555555555555555555555555555555", "commit": {"message": "feat: feat one\n\nLong body"}},
        {"sha": "fffffff666666666666666666666666666666666", "commit": {"message": "test: second other"}},
    ]
    out = rn.render_changelog(
        version="26.12.3358",
        sha="fffffff666666666666666666666666666666666",
        repo="projectbluefin/server",
        server_url="https://github.com",
        prev_tag="v26.12.3331",
        commits=commits,
    )
    expected = (
        "## Changelog\n\n"
        "### Features\n"
        "* [`eeeeeee`](https://github.com/projectbluefin/server/commit/eeeeeee555555555555555555555555555555555) feat: feat one\n\n"
        "### Bug Fixes\n"
        "* [`ddddddd`](https://github.com/projectbluefin/server/commit/ddddddd444444444444444444444444444444444) fix: bug one\n\n"
        "### Documentation\n"
        "* [`ccccccc`](https://github.com/projectbluefin/server/commit/ccccccc333333333333333333333333333333333) docs(skills): doc one\n\n"
        "### Dependencies\n"
        "* [`bbbbbbb`](https://github.com/projectbluefin/server/commit/bbbbbbb222222222222222222222222222222222) chore(deps): dep one\n\n"
        "### Other\n"
        "* [`aaaaaaa`](https://github.com/projectbluefin/server/commit/aaaaaaa111111111111111111111111111111111) test: first other\n"
        "* [`fffffff`](https://github.com/projectbluefin/server/commit/fffffff666666666666666666666666666666666) test: second other\n\n"
        "**Full Changelog**: https://github.com/projectbluefin/server/compare/v26.12.3331...v26.12.3358"
    )
    assert out == expected


def test_render_changelog_without_prev_tag_and_commits() -> None:
    sha = "1234567890abcdef1234567890abcdef12345678"
    out = rn.render_changelog(
        version="26.12.1",
        sha=sha,
        repo="projectbluefin/server",
        server_url="https://github.com",
        prev_tag=None,
        commits=[],
    )
    assert out == f"## Changelog\n\n* [`1234567`](https://github.com/projectbluefin/server/commit/{sha})"


def test_render_resources_image_sizes_zero_and_nonzero_deltas() -> None:
    sha = "0" * 40
    report = {
        "baseline": "26.11.3082",
        "metrics": {
            "os_ddi_raw": 541 * 2**20,
            "usr_raw": 270 * 2**20,
            "installer_raw": 922 * 2**20,
        },
        "delta": {
            "os_ddi_raw": 0,
            "usr_raw": -4 * 2**10,
            "installer_raw": 4 * 2**10,
        },
    }
    out = rn.render_resources(
        version="26.11.3142",
        sha=sha,
        repo="ProjectBluefin/server",
        server_url="https://github.com",
        report=report,
    )
    assert (
        "* **Image sizes**: OS DDI 541.0 MiB, /usr 270.0 MiB (-4.0 KiB (-0.0%)), "
        "USB installer 922.0 MiB (+4.0 KiB (+0.0%))"
    ) in out
    assert "* **OCI**: `ghcr.io/projectbluefin/bluefin-server:26.11.3142`" in out


def test_render_size_details_with_and_without_baseline() -> None:
    report_with_base = {
        "baseline": "26.12.3331",
        "metrics": {"usr_raw": 270 * 2**20},
        "delta": {"usr_raw": 0},
    }
    with_base = rn.render_size_details(report_with_base, "bluefin-server_26.12.3358.size.json")
    assert "<summary>Image & sysext sizes (vs 26.12.3331)</summary>" in with_base
    assert "| `usr_raw` | 270.0 MiB | 0 B (+0.0%) |" in with_base

    report_no_base = {"metrics": {"usr_raw": 270 * 2**20}}
    no_base = rn.render_size_details(report_no_base, "bluefin-server_26.12.3358.size.json")
    assert "<summary>Image & sysext sizes</summary>" in no_base
    assert "| `usr_raw` | 270.0 MiB |" in no_base


def test_cli_reads_stdin_commits_and_size_report(tmp_path: Path) -> None:
    report = tmp_path / "bluefin-server_26.12.3358.size.json"
    report.write_text(
        json.dumps(
            {
                "baseline": "26.12.3331",
                "metrics": {"os_ddi_raw": 541 * 2**20, "usr_raw": 270 * 2**20},
                "delta": {"os_ddi_raw": 0, "usr_raw": 0},
            }
        ),
        encoding="utf-8",
    )
    commits = [{"sha": "3c0618b81588974213325876d7d23d5b7236ff0d", "subject": "chore(deps): bump (#756)"}]
    res = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--version",
            "26.12.3358",
            "--sha",
            "3c0618b81588974213325876d7d23d5b7236ff0d",
            "--repo",
            "projectbluefin/server",
            "--prev-tag",
            "v26.12.3331",
            "--commits-json",
            "-",
            "--size-report",
            str(report),
        ],
        input=json.dumps(commits),
        text=True,
        capture_output=True,
        check=True,
    )
    assert res.stdout.startswith("## Changelog\n\n### Dependencies\n")
    assert "**Full Changelog**: https://github.com/projectbluefin/server/compare/v26.12.3331...v26.12.3358" in res.stdout
    assert "<details>\n<summary>Image & sysext sizes (vs 26.12.3331)</summary>" in res.stdout
    assert res.stdout.endswith("</details>\n")


def test_render_release_notes_with_intro_and_head_ref() -> None:
    sha = "3c0618b81588974213325876d7d23d5b7236ff0d"
    prev = "1111111111111111111111111111111111111111"
    commits = [{"sha": sha, "subject": "fix: tighten check"}]
    res = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--version",
            "26.12.5900",
            "--sha",
            sha,
            "--repo",
            "projectbluefin/server",
            "--intro",
            "Rolling `testing` channel build `26.12.5900` (`3c0618b`).",
            "--prev-tag",
            prev,
            "--head-ref",
            sha,
            "--commits-json",
            "-",
        ],
        input=json.dumps(commits),
        text=True,
        capture_output=True,
        check=True,
    )
    assert res.stdout.startswith("Rolling `testing` channel build `26.12.5900` (`3c0618b`).\n\n## Changelog\n")
    assert f"**Full Changelog**: https://github.com/projectbluefin/server/compare/{prev}...{sha}" in res.stdout


def test_render_timeline_both_single_and_only() -> None:
    sha = "044b28811c37953c7304aaf2f40be36a70cf6c06"
    both = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--version", "26.12.5743",
            "--sha", sha,
            "--repo", "projectbluefin/server",
            "--built-at", "2026-12-26T23:14:37Z",
            "--promoted-at", "2026-12-29T14:03:15Z",
        ],
        text=True,
        capture_output=True,
        check=True,
    )
    expected = "> **Promoted to `stable`:** 2026-12-29 14:03 UTC · **Built:** 2026-12-26 23:14 UTC (`044b288`, soaked 62h in `testing`)"
    assert both.stdout.startswith(expected + "\n\n## Changelog\n")

    only = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--version", "26.12.5743",
            "--sha", sha,
            "--repo", "projectbluefin/server",
            "--built-at", "2026-12-26T23:14:37Z",
            "--promoted-at", "2026-12-29T14:03:15Z",
            "--timeline-only",
        ],
        text=True,
        capture_output=True,
        check=True,
    )
    assert only.stdout == expected + "\n"

    promoted_only = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--version", "26.12.5743",
            "--sha", sha,
            "--repo", "projectbluefin/server",
            "--promoted-at", "2026-12-29T14:03:15Z",
            "--timeline-only",
        ],
        text=True,
        capture_output=True,
        check=True,
    )
    assert promoted_only.stdout == "> **Promoted to `stable`:** 2026-12-29 14:03 UTC (`044b288`)\n"

    built_only = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--version", "26.12.5743",
            "--sha", sha,
            "--repo", "projectbluefin/server",
            "--built-at", "2026-12-26T23:14:37Z",
            "--timeline-only",
        ],
        text=True,
        capture_output=True,
        check=True,
    )
    assert built_only.stdout == "> **Built:** 2026-12-26 23:14 UTC (`044b288`)\n"
