"""Docs-to-code contract tests for Bluefin Server operator documentation.

Ensures every shipped sysext, sysupdate feature/component, bluefinctl command,
and referenced systemd unit matches the repository, and prevents stale
regressions from re-entering docs/ or README.md.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCS_DIR = ROOT / "docs"
SYSEXTS_DOCS_DIR = DOCS_DIR / "sysexts"
SKILLS_DIR = DOCS_DIR / "skills"


def operator_doc_files() -> list[Path]:
    return sorted(
        p for p in DOCS_DIR.rglob("*.md")
        if SKILLS_DIR not in p.parents and p != SKILLS_DIR
        and p.name != "KERNEL_DECOUPLING_PLAN.md"
    )


def sysext_names() -> list[str]:
    elems = list((ROOT / "elements" / "oci").glob("*-sysext.bst"))
    elems += list((ROOT / "elements" / "runtimes").glob("*-sysext.bst"))
    return sorted(p.name.removesuffix("-sysext.bst") for p in elems)


def bluefin_host_commands() -> set[str]:
    src = (ROOT / "files" / "homelab" / "cluster" / "cmd" / "bluefin-host" / "main.go").read_text(encoding="utf-8")
    return set(re.findall(r'"([a-z0-9-]+)":\s+[a-z]+\.[A-Z]', src))


def known_unit_names() -> set[str]:
    units: set[str] = set()
    for base in (ROOT / "files", ROOT / "elements"):
        for suffix in ("*.service", "*.timer", "*.socket", "*.target", "*.path"):
            for path in base.rglob(suffix):
                units.add(path.name)
    return units


def test_all_shipped_sysexts_are_documented_on_index_and_subpage() -> None:
    index_text = (SYSEXTS_DOCS_DIR / "index.md").read_text(encoding="utf-8")
    subpages_text = "\n".join(
        p.read_text(encoding="utf-8")
        for p in sorted(SYSEXTS_DOCS_DIR.glob("*.md"))
        if p.name != "index.md"
    )
    names = sysext_names()
    assert len(names) == 18, f"expected 18 sysexts, found {names}"
    for name in names:
        assert name in index_text, f"{name} missing from docs/sysexts/index.md"
        assert name in subpages_text, f"{name} missing from docs/sysexts/*.md subpages"


def test_all_sysupdate_features_and_components_are_documented() -> None:
    sysext_docs = "\n".join(p.read_text(encoding="utf-8") for p in SYSEXTS_DOCS_DIR.glob("*.md"))
    operator_docs = "\n".join(p.read_text(encoding="utf-8") for p in operator_doc_files())
    for feature in sorted((ROOT / "files" / "os" / "sysupdate.d").glob("*.feature")):
        if feature.stem == "kernel-mainline":
            assert feature.stem in operator_docs, f"feature {feature.stem} missing from operator docs"
        else:
            assert feature.stem in sysext_docs, f"feature {feature.stem} missing from docs/sysexts/"
    for comp_dir in sorted((ROOT / "files" / "os").glob("sysupdate.*.d")):
        comp = comp_dir.name.removeprefix("sysupdate.").removesuffix(".d")
        assert f"component:{comp}" in sysext_docs, f"component:{comp} missing from docs/sysexts/"


def test_documented_bluefin_host_subcommands_exist() -> None:
    valid = bluefin_host_commands()
    assert valid, "failed to parse bluefin-host commands"
    for doc in operator_doc_files():
        text = doc.read_text(encoding="utf-8")
        for cmd in re.findall(r"bluefin-host\s+([a-z0-9-]+)", text):
            assert cmd in valid, f"{doc}: unknown bluefin-host command '{cmd}'"


def test_documented_bluefin_units_exist() -> None:
    units = known_unit_names()
    for doc in operator_doc_files():
        text = doc.read_text(encoding="utf-8")
        for unit in re.findall(r"\b(bluefin-[a-z0-9-]+\.(?:service|timer|socket|target|path))\b", text):
            assert unit in units, f"{doc}: documented unit '{unit}' not found in repo"


def test_operator_docs_contain_no_banned_regressions() -> None:
    banned_patterns = [
        (r"homebrew-integration", "deleted homebrew-integration sysext"),
        (r"exo-prime", "internal lab hostname"),
        (r"user=jorge", "personal username"),
        (r"bluefin\.install-home-server=1", "wrong karg syntax (use systemd.set_credential=)"),
        (r"\bbluefinctl\b", "removed in favor of private /usr/libexec/bluefin-host"),
    ]
    for doc in operator_doc_files():
        text = doc.read_text(encoding="utf-8")
        for pattern, reason in banned_patterns:
            assert not re.search(pattern, text), f"{doc}: contains banned pattern ({reason}): {pattern}"
        for fence in re.findall(r"```(?:sh|bash)?\n(.*?)```", text, flags=re.DOTALL):
            assert not re.search(r"\bwhich\s+", fence), f"{doc}: uses 'which' in shell block (use 'command -v')"


def test_readme_picture_fallback_and_beta_status() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "bluefin-server-logo-light.svg" in readme, "README <picture> needs light-mode <img> fallback"
    assert "## Release status: Beta" in readme
    assert "## Release status: Alpha" not in readme
