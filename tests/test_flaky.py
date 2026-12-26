import json
import shutil

import pytest

from agent_e2e.cli import main
from agent_e2e.runner import run_suite
from agent_e2e.shards import FLAKY, inspect_group, prepare
from agent_e2e.triage import diagnose_flaky


def test_flaky_suite_passes_on_base(tmp_path):
    cases = prepare(FLAKY, tmp_path / "suite", 0)
    assert {case.key for case in cases} == {
        "FLAKY-SEARCH",
        "FLAKY-PAGE",
        "FLAKY-READY",
        "FLAKY-OUTAGE",
    }
    data = run_suite([str(case.file) for case in cases], tmp_path / "base", capture=False)
    assert data["ok"] and len(data["cases"]) == 4


@pytest.mark.parametrize(
    ("case_id", "variant", "reason", "timeout", "root_cause"),
    [
        ("FLAKY-READY", "slow", "interaction-review", 700, "readiness race"),
        ("FLAKY-SEARCH", "dropped", "product-review", 1000, "dropped request"),
        ("FLAKY-PAGE", "pagination", "product-review", 1000, "product regression"),
        ("FLAKY-OUTAGE", "error500", "execution", 1000, "environment outage"),
    ],
)
def test_flaky_variants_classify_expected_reason(
    tmp_path, case_id, variant, reason, timeout, root_cause
):
    cases = prepare(FLAKY, tmp_path / "suite", 0)
    case = next(item for item in cases if item.key == case_id)
    data = run_suite(
        [str(case.file)],
        tmp_path / variant,
        variant=variant,
        timeout=timeout,
        capture=False,
    )
    assert not data["ok"]
    row = inspect_group([case], data, variant)[0]
    assert row["status"] == "failed" and row["reason"] == reason
    assert diagnose_flaky(row, case).category == root_cause


def test_drift_classifies_as_locator_review(tmp_path):
    cases = prepare(None, tmp_path / "demo", 0)
    case = next(item for item in cases if item.key == "PRINT-01")
    data = run_suite(
        [str(case.file)], tmp_path / "drift", variant="drift", timeout=800, capture=False
    )
    assert not data["ok"]
    row = inspect_group([case], data, "drift")[0]
    assert row["reason"] == "locator-review"


def test_interaction_issue_is_suspended_without_repair(tmp_path):
    suite = tmp_path / "slow-suite"
    suite.mkdir()
    for name in ("test_ready.py", "test_ready.yaml"):
        shutil.copyfile(FLAKY / name, suite / name)
    code = main(
        [
            "maintain",
            "--suite",
            str(suite),
            "--variant",
            "slow",
            "--workers",
            "1",
            "--shards",
            "1",
            "--probe",
            "1",
            "--rounds",
            "1",
            "--out",
            str(tmp_path / "out"),
        ]
    )
    assert code == 1
    root = next((tmp_path / "out").glob("maintenance-*"))
    state = json.loads((root / "maintenance.json").read_text(encoding="utf-8"))
    assert state["status"] == "blocked"
    assert state["summary"]["suspended"] == 1 and state["summary"]["repaired"] == 0
    issue = state["issues"][0]
    assert issue["reason"] == "interaction-review" and issue["result"] == "suspended"
