#!/usr/bin/env python3
"""Render short, curt GitHub release notes for one Bluefin Server release."""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

GROUP_ORDER = ("Features", "Bug Fixes", "Documentation", "Dependencies", "Other")

_FEAT_RE = re.compile(r"^feat(\([^)]*\))?!?:")
_FIX_RE = re.compile(r"^fix(\([^)]*\))?!?:")
_DOCS_RE = re.compile(r"^docs(\([^)]*\))?!?:")
_DEPS_RE = re.compile(r"^(?:(?:chore|build)\(deps[^)]*\)|deps(\([^)]*\))?)!?:")

SUMMARY_METRICS = (
    ("os_ddi_raw", "OS DDI"),
    ("usr_raw", "/usr"),
    ("installer_raw", "USB installer"),
)


def _load_image_sizes() -> tuple[
    Callable[[int], str],
    Callable[[int, int], str],
    Callable[[dict[str, Any]], str],
]:
    path = Path(__file__).with_name("image-sizes.py")
    spec = importlib.util.spec_from_file_location("image_sizes", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.human, module.change, module.render


_human, _change, _render = _load_image_sizes()


def classify_commit(subject: str) -> str:
    """Map a conventional-commit subject line to its Changelog section."""
    if _FEAT_RE.match(subject):
        return "Features"
    if _FIX_RE.match(subject):
        return "Bug Fixes"
    if _DOCS_RE.match(subject):
        return "Documentation"
    if _DEPS_RE.match(subject):
        return "Dependencies"
    return "Other"


def _extract_subject(item: dict[str, Any]) -> str:
    if "subject" in item:
        return str(item["subject"]).splitlines()[0].strip()
    message = str(item.get("commit", {}).get("message", ""))
    return message.splitlines()[0].strip() if message else ""


def render_changelog(
    *,
    version: str,
    sha: str,
    repo: str,
    server_url: str,
    prev_tag: str | None,
    commits: list[dict[str, Any]],
    head_ref: str | None = None,
) -> str:
    """Render the ## Changelog section."""
    base_url = f"{server_url.rstrip('/')}/{repo}"
    grouped: dict[str, list[str]] = {group: [] for group in GROUP_ORDER}
    for item in commits:
        commit_sha = str(item["sha"])
        subject = _extract_subject(item)
        group = classify_commit(subject)
        entry = f"* [`{commit_sha[:7]}`]({base_url}/commit/{commit_sha}) {subject}".rstrip()
        grouped[group].append(entry)

    lines = ["## Changelog", ""]
    has_entries = False
    for group in GROUP_ORDER:
        entries = grouped[group]
        if not entries:
            continue
        has_entries = True
        lines.append(f"### {group}")
        lines.extend(entries)
        lines.append("")

    if prev_tag:
        target = head_ref or f"v{version}"
        lines.append(f"**Full Changelog**: {base_url}/compare/{prev_tag}...{target}")
    elif not has_entries:
        lines.append(f"* [`{sha[:7]}`]({base_url}/commit/{sha})")

    return "\n".join(lines).rstrip()


def render_resources(
    *,
    version: str,
    sha: str,
    repo: str,
    server_url: str,
    report: dict[str, Any] | None,
) -> str:
    """Render the ## Resources section."""
    base_url = f"{server_url.rstrip('/')}/{repo}"
    docs = f"{base_url}/blob/{sha}/docs/skills"
    owner_lower = repo.split("/", 1)[0].lower()

    lines = ["## Resources", ""]
    if report is not None:
        metrics: dict[str, int] = report.get("metrics", {})
        delta: dict[str, int] = report.get("delta") or {}
        items: list[str] = []
        for key, label in SUMMARY_METRICS:
            if key not in metrics:
                continue
            item = f"{label} {_human(metrics[key])}"
            if key in delta and delta[key] != 0:
                item += f" ({_change(metrics[key], delta[key])})"
            items.append(item)
        if items:
            lines.append(f"* **Image sizes**: {', '.join(items)}")

    lines.append(f"* **OCI**: `ghcr.io/{owner_lower}/bluefin-server:{version}`")
    lines.append(
        f"* **Verification**: `SHA256SUMS`, `SHA256SUMS.gpg`, and `bluefin-server_{version}.spdx.json` SBOM "
        f"([signature verification]({docs}/systemd-sysupdate-verification.md))"
    )
    lines.append(
        f"* **Guides**: [USB installer]({docs}/usb-installer.md) · "
        f"[Boot & install]({docs}/ddi-installer.md) · "
        f"[Extensions (`systemd-sysext`)]({docs}/systemd-sysext-extensions.md) · "
        f"[Homelab profiles]({docs}/homelab-profile.md)"
    )
    return "\n".join(lines)


def render_size_details(report: dict[str, Any], report_filename: str) -> str:
    """Render the collapsed <details> size table."""
    baseline = report.get("baseline")
    summary = f"Image & sysext sizes (vs {baseline})" if baseline else "Image & sysext sizes"
    table = _render(report).rstrip()
    return "\n".join(
        [
            "<details>",
            f"<summary>{summary}</summary>",
            "",
            f"Measured by CI; `{report_filename}` has the exact bytes (informational, not covered by `SHA256SUMS`).",
            "",
            table,
            "</details>",
        ]
    )


def _parse_iso_utc(raw: str) -> datetime:
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def render_timeline(
    *,
    sha: str,
    built_at: str | None = None,
    promoted_at: str | None = None,
) -> str | None:
    """Render the single-line build/promotion timestamp banner."""
    if promoted_at and built_at:
        promoted_dt = _parse_iso_utc(promoted_at)
        built_dt = _parse_iso_utc(built_at)
        hours = max(0, int((promoted_dt - built_dt).total_seconds() // 3600))
        return (
            f"> **Promoted to `stable`:** {promoted_dt.strftime('%Y-%m-%d %H:%M UTC')} "
            f"· **Built:** {built_dt.strftime('%Y-%m-%d %H:%M UTC')} "
            f"(`{sha[:7]}`, soaked {hours}h in `testing`)"
        )
    if promoted_at:
        promoted_dt = _parse_iso_utc(promoted_at)
        return f"> **Promoted to `stable`:** {promoted_dt.strftime('%Y-%m-%d %H:%M UTC')} (`{sha[:7]}`)"
    if built_at:
        built_dt = _parse_iso_utc(built_at)
        return f"> **Built:** {built_dt.strftime('%Y-%m-%d %H:%M UTC')} (`{sha[:7]}`)"
    return None


def render_release_notes(
    *,
    version: str,
    sha: str,
    repo: str,
    server_url: str = "https://github.com",
    prev_tag: str | None = None,
    head_ref: str | None = None,
    intro: str | None = None,
    built_at: str | None = None,
    promoted_at: str | None = None,
    commits: list[dict[str, Any]] | None = None,
    report: dict[str, Any] | None = None,
    report_filename: str | None = None,
) -> str:
    """Render complete release notes."""
    sections: list[str] = []
    timeline = render_timeline(sha=sha, built_at=built_at, promoted_at=promoted_at)
    if timeline:
        sections.append(timeline)
    if intro:
        sections.append(intro)
    sections.extend([
        render_changelog(
            version=version,
            sha=sha,
            repo=repo,
            server_url=server_url,
            prev_tag=prev_tag,
            head_ref=head_ref,
            commits=commits or [],
        ),
        render_resources(
            version=version,
            sha=sha,
            repo=repo,
            server_url=server_url,
            report=report,
        ),
    ])
    if report is not None:
        filename = report_filename or f"bluefin-server_{version}.size.json"
        sections.append(render_size_details(report, filename))
    return "\n\n".join(sections) + "\n"


def _load_commits(path: str | None) -> list[dict[str, Any]]:
    if not path:
        return []
    raw = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
    data = json.loads(raw) if raw.strip() else []
    if not isinstance(data, list):
        raise ValueError("commits JSON must be an array")
    return data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True, help="Release version (without v prefix)")
    parser.add_argument("--sha", required=True, help="Target commit SHA")
    parser.add_argument("--repo", required=True, help="GitHub repository (owner/name)")
    parser.add_argument("--server-url", default="https://github.com", help="GitHub server URL")
    parser.add_argument("--prev-tag", default=None, help="Previous release tag (e.g. v26.12.3331)")
    parser.add_argument("--head-ref", default=None, help="Head ref for the Full Changelog compare link (default: v<version>)")
    parser.add_argument("--intro", default=None, help="Optional intro paragraph placed above ## Changelog")
    parser.add_argument("--built-at", default=None, help="ISO-8601 UTC build timestamp")
    parser.add_argument("--promoted-at", default=None, help="ISO-8601 UTC promotion timestamp")
    parser.add_argument("--timeline-only", action="store_true", help="Print only the build/promotion timeline line")
    parser.add_argument("--commits-json", default=None, help="Path to commits JSON array, or - for stdin")
    parser.add_argument("--size-report", type=Path, default=None, help="Path to bluefin-server_<ver>.size.json")
    args = parser.parse_args(argv)

    if args.timeline_only:
        timeline = render_timeline(sha=args.sha, built_at=args.built_at or None, promoted_at=args.promoted_at or None)
        if timeline:
            sys.stdout.write(timeline + "\n")
        return 0

    commits = _load_commits(args.commits_json)
    report: dict[str, Any] | None = None
    report_filename: str | None = None
    if args.size_report is not None:
        report = json.loads(args.size_report.read_text(encoding="utf-8"))
        report_filename = args.size_report.name

    sys.stdout.write(
        render_release_notes(
            version=args.version,
            sha=args.sha,
            repo=args.repo,
            server_url=args.server_url,
            prev_tag=args.prev_tag or None,
            head_ref=args.head_ref or None,
            intro=args.intro or None,
            built_at=args.built_at or None,
            promoted_at=args.promoted_at or None,
            commits=commits,
            report=report,
            report_filename=report_filename,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
