"""The jq step in oci/bluefin-server-image.bst that finalizes the SBOM.

collect_manifest (buildstream-plugins-community) writes one DESCRIBES
relationship per package, and FSDK bootstrap elements reached through two
junction paths come out twice. The step collapses copies that are identical
(same version) to one, and re-keys copies that genuinely differ (a different
version, such as fsdk-containers' pcre2 built under our SPDXID) to a fresh
SPDXID so the SBOM lists the real second copy instead of hiding it. A
relationship is a duplicate only if all three of its fields match.
collect_manifest also emits a DESCRIBES from the document to each package;
re-keying a copy changes its SPDXID, so the step rebuilds a document->package
DESCRIBES for every package that survives the collapse and dedupes them.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
IMAGE = ROOT / "elements" / "oci" / "bluefin-server-image.bst"

pytestmark = pytest.mark.skipif(shutil.which("jq") is None, reason="needs jq")


def program() -> str:
    (command,) = [c for c in yaml.safe_load(IMAGE.read_text(encoding="utf-8"))["config"]["commands"]
                  if "/sbom/bluefin-server.spdx.json" in c]
    match = re.search(r"'(\.creationInfo\.created = \$created.*?)'", command, re.DOTALL)
    assert match, "the jq program starts by stamping creationInfo.created"
    return match[1]


def finalize(doc: dict, fsdk_version: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.run(["jq", "--arg", "created", "2011-11-11T11:11:11Z",
                           "--arg", "fsdk_version", fsdk_version, program()],
                          input=json.dumps(doc), capture_output=True, text=True)


def package(spdxid: str, version: str = "1") -> dict:
    return {"SPDXID": spdxid, "name": spdxid, "versionInfo": version, "filesAnalyzed": False}


def describes(spdxid: str, kind: str = "DESCRIBES", source: str = "SPDXRef-DOCUMENT") -> dict:
    return {"spdxElementId": source, "relationshipType": kind, "relatedSpdxElement": spdxid}


def test_identical_packages_and_relationships_collapse() -> None:
    a, b = package("SPDXRef-a-0"), package("SPDXRef-b-0")
    doc = {"SPDXID": "SPDXRef-DOCUMENT", "packages": [b, a, b],
           "relationships": [describes("SPDXRef-a-0"), describes("SPDXRef-b-0"),
                             describes("SPDXRef-a-0")]}
    result = finalize(doc)
    assert result.returncode == 0, result.stderr
    out = json.loads(result.stdout)
    assert out["creationInfo"]["created"] == "2011-11-11T11:11:11Z"
    assert out["packages"] == [a, b]
    assert out["relationships"] == [describes("SPDXRef-a-0"), describes("SPDXRef-b-0")]


def test_relationships_to_one_element_are_kept_when_they_differ() -> None:
    # unique_by(.relatedSpdxElement) used to keep only one of these.
    rels = [describes("SPDXRef-a-0"), describes("SPDXRef-a-0", kind="CONTAINS"),
            describes("SPDXRef-a-0", source="SPDXRef-b-0")]
    result = finalize({"SPDXID": "SPDXRef-DOCUMENT", "packages": [package("SPDXRef-a-0"), package("SPDXRef-b-0")],
                       "relationships": rels})
    assert result.returncode == 0, result.stderr
    rels_out = json.loads(result.stdout)["relationships"]
    # The three distinct relationship types/sources to a are still kept...
    assert describes("SPDXRef-a-0") in rels_out
    assert describes("SPDXRef-a-0", kind="CONTAINS") in rels_out
    assert describes("SPDXRef-a-0", source="SPDXRef-b-0") in rels_out
    # ...and the rebuilt document->package DESCRIBES for the surviving package.
    assert describes("SPDXRef-b-0") in rels_out


def test_second_copy_under_shared_spdxid_is_kept_rekeyed() -> None:
    # fsdk-containers pins its own FSDK, so brew-nspawn brings a second pcre2
    # (a different version) under our SPDXID. The build keeps both copies now:
    # the first under the base ID, the second re-keyed so the SBOM lists the
    # real second copy instead of hiding it. Tracked in projectbluefin/server#599.
    doc = {"SPDXID": "SPDXRef-DOCUMENT", "packages": [package("SPDXRef-a-0", "1"), package("SPDXRef-a-0", "2")],
           "relationships": [describes("SPDXRef-a-0")]}
    result = finalize(doc)
    assert result.returncode == 0, result.stderr
    out = json.loads(result.stdout)["packages"]
    assert out == [{"SPDXID": "SPDXRef-a-0", "name": "SPDXRef-a-0",
                    "versionInfo": "1", "filesAnalyzed": False},
                   {"SPDXID": "SPDXRef-a-0-0", "name": "SPDXRef-a-0",
                    "versionInfo": "2", "filesAnalyzed": False}]
    # The re-keyed second copy keeps its document->package DESCRIBES, so tools
    # that follow those links see both copies instead of only the first.
    rels_out = json.loads(result.stdout)["relationships"]
    assert describes("SPDXRef-a-0") in rels_out
    assert describes("SPDXRef-a-0-0") in rels_out


def test_identical_copies_collapse_to_one() -> None:
    # Most FSDK bootstrap copies are identical across the two junctions; they
    # must still collapse so the SBOM does not balloon with duplicates.
    doc = {"SPDXID": "SPDXRef-DOCUMENT", "packages": [package("SPDXRef-a-0", "1"), package("SPDXRef-a-0", "1"),
                        package("SPDXRef-b-0", "3")],
           "relationships": [describes("SPDXRef-a-0"), describes("SPDXRef-b-0")]}
    result = finalize(doc)
    assert result.returncode == 0, result.stderr
    out = json.loads(result.stdout)["packages"]
    assert out == [package("SPDXRef-a-0", "1"), package("SPDXRef-b-0", "3")]
    assert len({p["SPDXID"] for p in out}) == len(out)


def test_fsdk_junction_release_is_listed_and_described() -> None:
    doc = {"SPDXID": "SPDXRef-DOCUMENT", "packages": [package("SPDXRef-a-0")],
           "relationships": [describes("SPDXRef-a-0")]}
    result = finalize(doc, "26.08.3")
    assert result.returncode == 0, result.stderr
    out = json.loads(result.stdout)
    (fsdk,) = [p for p in out["packages"] if p["SPDXID"] == "SPDXRef-freedesktop-sdk.bst-0"]
    assert fsdk == {
        "SPDXID": "SPDXRef-freedesktop-sdk.bst-0", "filesAnalyzed": False, "name": "freedesktop-sdk",
        "downloadLocation": "https://gitlab.com/freedesktop-sdk/freedesktop-sdk.git",
        "versionInfo": "26.08.3", "sourceInfo": "git_repo",
        "externalRefs": [{"referenceCategory": "OTHER", "referenceType": "bst-element",
                          "referenceLocator": "freedesktop-sdk.bst"}]}
    assert describes("SPDXRef-freedesktop-sdk.bst-0") in out["relationships"]


def test_fsdk_version_is_parsed_from_the_pinned_junction_ref() -> None:
    (command,) = [c for c in yaml.safe_load(IMAGE.read_text(encoding="utf-8"))["config"]["commands"]
                  if "/sbom/bluefin-server.spdx.json" in c]
    assert "/fsdk-junction/freedesktop-sdk.bst" in command
    assert "exit 1" in command
    ref = re.search(r"^\s*ref:\s*(\S+)", (ROOT / "elements" / "freedesktop-sdk.bst").read_text(), re.M)
    assert ref and re.match(r"freedesktop-sdk-(\d+\.\d+(?:\.\d+)?)", ref[1])
