import json
import shutil

import pytest

from agent_e2e.cli import main
from agent_e2e.shards import FLAKY
from agent_e2e.triage import POLICIES, diagnose_flaky


def _row(**overrides):
    row = {
        "id": "CASE-01",
        "status": "failed",
        "reason": "product-review",
        "cleanup": "verified",
        "signals": {"requestfailed": 0, "server_error": 0, "pageerror": 0},
        "failures": [
            {
                "attempt": 1,
                "id": "op-001",
                "kind": "check_text",
                "label": "Total",
                "source": "test_x.py:5",
                "error": "AssertionError",
                "error_category": "assertion",
                "step": "verify",
            }
        ],
    }
    row.update(overrides)
    return row


@pytest.mark.parametrize(
    "row,category,policy",
    [
        (
            {
                "status": "unstable",
                "reason": "locator-review",
                "failures": [
                    {
                        "kind": "click",
                        "label": "Add print",
                        "source": "test.py:8",
                        "error": "TimeoutError",
                        "error_category": "timeout",
                    }
                ],
            },
            "locator drift",
            "allow-locator-candidate",
        ),
        (
            {
                "status": "failed",
                "reason": "interaction-review",
                "failures": [
                    {
                        "kind": "click",
                        "label": "Next page",
                        "source": "test.py:6",
                        "error": "Error",
                        "error_category": "intercepted",
                    }
                ],
            },
            "readiness race",
            "readiness-only-review",
        ),
        (
            {"signals": {"requestfailed": 2, "server_error": 0, "pageerror": 0}},
            "dropped request",
            "suspend-issue",
        ),
        (
            {
                "status": "failed",
                "reason": "execution",
                "failures": [
                    {
                        "kind": "open",
                        "label": "Open page",
                        "source": "test.py:4",
                        "error": "Error",
                        "error_category": "network",
                    }
                ],
                "signals": {"requestfailed": 1, "server_error": 1, "pageerror": 0},
            },
            "environment outage",
            "suspend-issue",
        ),
        (
            {"reason": "fixture", "cleanup": "failed", "status": "blocked"},
            "API fixture",
            "block-release-check-cleanup",
        ),
        (
            {"reason": "blocked", "status": "blocked", "failures": []},
            "collection or infrastructure failure",
            "block-wave",
        ),
    ],
)
def test_diagnose_flaky_categories_and_policies(row, category, policy):
    diagnosis = diagnose_flaky(_row(**row), None)
    assert diagnosis.category == category
    assert diagnosis.repair_policy == policy == POLICIES[category]
    assert 0.0 < diagnosis.confidence <= 1.0
    assert diagnosis.first_failure
    assert diagnosis.to_dict()["category"] == category
    assert diagnosis.evidence


def test_product_regression_keeps_red_policy():
    diagnosis = diagnose_flaky(_row(), None)
    assert diagnosis.category == "product regression"
    assert diagnosis.repair_policy == "keep-red-forbid-assertion-edit"
    assert diagnosis.evidence[0]["label"] == "Total"


def test_maintenance_integrates_flaky_diagnosis_and_suspension(tmp_path):
    suite = tmp_path / "suite"
    suite.mkdir()
    for name in ("test_search.py", "test_search.yaml"):
        shutil.copyfile(FLAKY / name, suite / name)
    code = main(
        [
            "maintain",
            "--suite",
            str(suite),
            "--variant",
            "dropped",
            "--workers",
            "1",
            "--shards",
            "1",
            "--probe",
            "1",
            "--rounds",
            "0",
            "--out",
            str(tmp_path / "out"),
        ]
    )
    assert code == 1
    root = next((tmp_path / "out").glob("maintenance-*"))
    state = json.loads((root / "maintenance.json").read_text(encoding="utf-8"))
    assert state["status"] == "blocked" and state["summary"]["suspended"] == 1
    issue = state["issues"][0]
    assert issue["result"] == "suspended"
    assert issue["diagnosis"]["category"] == "dropped request"
    assert issue["diagnosis"]["repair_policy"] == "suspend-issue"
    assert issue["diagnosis"]["evidence"]
    brief = json.loads((root / issue["folder"] / "brief.json").read_text(encoding="utf-8"))
    assert brief["diagnosis"]["category"] == "dropped request"
    progress = (root / "progress.md").read_text(encoding="utf-8")
    assert "dropped request" in progress and "suspend-issue" in progress
