""".github/scripts/keep-newer-junction-ref.sh: the junction tracker never rolls back.

Runs the script in a real git checkout with a committed pin and a different
ref in the working tree, as `bst source track` leaves it.
"""

import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / ".github" / "scripts" / "keep-newer-junction-ref.sh"
PINNED = "freedesktop-sdk-26.08.6-122-gf3747f83c180f2b47447afe314bba936aa6fa144"


def junction(ref: str) -> str:
    return f"kind: junction\n\nsources:\n- kind: git_repo\n  track: freedesktop-sdk-26.08*\n  ref: {ref}\n"


def run(tmp_path: Path, pinned: str, tracked: str) -> tuple[subprocess.CompletedProcess, str]:
    """Run the script; return its result and the junction file it leaves."""
    path = tmp_path / "elements" / "freedesktop-sdk.bst"
    path.parent.mkdir()
    path.write_text(junction(pinned))
    for args in (["init", "--quiet"], ["add", "elements"],
                 ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "--quiet", "-m", "base"]):
        subprocess.run(["git", *args], cwd=tmp_path, check=True)
    path.write_text(junction(tracked))
    result = subprocess.run(["bash", str(SCRIPT)], cwd=tmp_path, capture_output=True, text=True)
    return result, path.read_text()


@pytest.mark.parametrize("tracked", [
    "freedesktop-sdk-26.08.6-0-gc5c56baf",  # the tag the pin is built on (#844, #878)
    "freedesktop-sdk-26.08.6-99-gabc1234",  # fewer commits, though "99" > "122" as text
    "freedesktop-sdk-26.08.5-200-gabc1234",  # an older point release
])
def test_an_older_ref_is_undone(tmp_path: Path, tracked: str) -> None:
    result, left = run(tmp_path, PINNED, tracked)
    assert result.returncode == 0, result.stderr
    assert left == junction(PINNED)
    assert "Keeping freedesktop-sdk 26.08.6-122" in result.stdout


@pytest.mark.parametrize("tracked", [
    PINNED,
    "freedesktop-sdk-26.08.7-0-gabc1234",  # the next point release
    "freedesktop-sdk-26.08.10-0-gabc1234",
    "freedesktop-sdk-26.08.6-159-g54c4b504",  # further along the same release
    "freedesktop-sdk-27.08.0-0-gabc1234",
])
def test_a_ref_that_is_not_older_is_kept(tmp_path: Path, tracked: str) -> None:
    result, left = run(tmp_path, PINNED, tracked)
    assert result.returncode == 0, result.stderr
    assert left == junction(tracked)
    assert result.stdout == ""


@pytest.mark.parametrize(("pinned", "tracked", "which"), [
    ("f3747f83c180f2b47447afe314bba936aa6fa144", PINNED, "committed"),
    (PINNED, "freedesktop-sdk-26.08beta.1-0-gabc1234", "tracked"),
])
def test_a_ref_without_a_known_order_stops_the_run(tmp_path: Path, pinned: str, tracked: str, which: str) -> None:
    result, left = run(tmp_path, pinned, tracked)
    assert result.returncode != 0
    assert f"cannot order the {which} ref" in result.stderr
    assert left == junction(tracked)


def test_the_tracker_runs_it_between_tracking_and_proposing() -> None:
    text = (ROOT / ".github" / "workflows" / "track-junctions.yml").read_text()
    steps = ["just bst source track freedesktop-sdk.bst", "bash .github/scripts/keep-newer-junction-ref.sh",
             "check-release-version.py --fix", "bash .github/scripts/propose-pr.sh"]
    positions = [text.index(step) for step in steps]
    assert positions == sorted(positions)
