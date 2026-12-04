"""Contracts for nft-compatible iptables shipped in the base image (#655).

Without an iptables binary on the host, Tailscale falls back to its native
nftables backend and creates native `table ip nat` and `table ip filter`
tables. Cilium's bundled iptables (nf_tables backend) cannot reconcile rules
into those tables (`table 'nat' is incompatible, use 'nft' tool`), breaking
pod egress masquerading and iptables reconciliation. Shipping FSDK's
components/iptables.bst (xtables-nft-multi) in os-base.bst lets host tools
and Cilium share the same nf_tables compatibility tables.
"""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
OS_BASE = ROOT / "elements" / "bluefin-server" / "os-base.bst"
INITRD_STACK = ROOT / "elements" / "bluefin-server" / "initrd" / "initrd-stack.bst"
PRUNE_COMMON = ROOT / "files" / "prune" / "common.list"
PRUNE_USR = ROOT / "files" / "prune" / "usr.list"
COMPONENT = "freedesktop-sdk.bst:components/iptables.bst"
COMMANDS = (
    "iptables",
    "iptables-restore",
    "iptables-save",
    "ip6tables",
    "ip6tables-restore",
    "ip6tables-save",
)


def test_iptables_is_in_the_base_stack() -> None:
    depends = yaml.safe_load(OS_BASE.read_text(encoding="utf-8"))["depends"]
    assert COMPONENT in depends


def test_iptables_is_not_pulled_into_the_initrd() -> None:
    depends = yaml.safe_load(INITRD_STACK.read_text(encoding="utf-8"))["depends"]
    assert COMPONENT not in depends


def test_prune_lists_keep_iptables_and_its_libraries() -> None:
    for path in (PRUNE_COMMON, PRUNE_USR):
        entries = [
            line.strip()
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
        for token in ("iptables", "ip6tables", "xtables", "libmnl", "libnftnl"):
            assert not any(token in entry for entry in entries), f"{path.name} prunes {token}"


def test_fsdk_iptables_links_commands_to_xtables_nft_multi() -> None:
    fsdk = next(
        (ROOT / ".bst" / "staged-junctions").glob(
            "freedesktop-sdk.bst/*/elements/components/iptables.bst"
        ),
        None,
    )
    if fsdk is None:
        return
    text = fsdk.read_text(encoding="utf-8")
    assert "xtables-nft-multi" in text
    for cmd in COMMANDS:
        assert cmd in text, f"FSDK iptables.bst does not link {cmd}"
