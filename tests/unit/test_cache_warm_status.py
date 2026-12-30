"""The weekly cache warm reports its own failures."""

from pathlib import Path

import yaml

WORKFLOW = Path(__file__).resolve().parents[2] / ".github/workflows/cache-warm.yml"


def test_scheduled_failure_is_tracked():
    jobs = yaml.safe_load(WORKFLOW.read_text())["jobs"]
    status = jobs["status"]
    assert set(status["needs"]) == set(jobs) - {"status"}
    assert "github.event_name == 'schedule'" in status["if"]
    assert status["permissions"]["issues"] == "write"
    assert "tracking-issue.sh" in status["steps"][-1]["run"]
