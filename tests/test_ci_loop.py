import json
import shutil
from pathlib import Path

import pytest

from agent_e2e.ci_loop import load_resolutions, run_ci_loop
from agent_e2e.cli import main

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "ci-loop"


def _copy_example(tmp_path):
    target = tmp_path / "examples"
    shutil.copytree(EXAMPLE, target)
    return target


def test_ci_loop_queues_retry_then_passed_and_requires_regression(tmp_path):
    out = tmp_path / "out"
    result = run_ci_loop(
        EXAMPLE / "initial",
        out,
        expected_commit="demo1234",
    )
    assert result["status"] == "queued"
    assert result["reason"] == "local-verify-pending"
    assert result["initial"]["aggregate"]["build_result"] == "UNSTABLE"
    assert result["initial"]["queue"] == 1
    item = result["queue"][0]
    assert item["case"] == "PRINT-01"
    assert item["retry_then_passed"] is True
    assert item["repair_scope"] == "locator-only"
    assert item["diagnosis"]["category"] == "locator drift"
    assert item["result"] == "pending"
    assert (out / "queue.json").is_file()
    assert (out / "gate.json").is_file()
    report = (out / "report.md").read_text(encoding="utf-8")
    assert "queued" in report and "PRINT-01" in report
    assert (out / "aggregate-initial" / "report.md").is_file()


def test_ci_loop_verified_requires_zero_rerun_and_clean_after(tmp_path):
    out = tmp_path / "out"
    code = main(
        [
            "ci-loop",
            "--collect-root",
            str(EXAMPLE / "initial"),
            "--resolutions",
            str(EXAMPLE / "resolutions.json"),
            "--after-collect-root",
            str(EXAMPLE / "after"),
            "--expected-commit",
            "demo1234",
            "--out",
            str(out),
        ]
    )
    assert code == 0
    result = json.loads((out / "gate.json").read_text(encoding="utf-8"))
    assert result["status"] == "verified"
    assert result["verified"] is True
    assert result["gate"]["zero_rerun_verified"] is True
    assert result["after"]["aggregate"]["build_result"] == "SUCCESS"
    assert result["after"]["queue"] == 0
    assert result["resolutions"]["verified"] == ["PRINT-01"]


def test_ci_loop_suspended_blocks_even_with_clean_after(tmp_path):
    out = tmp_path / "out"
    result = run_ci_loop(
        EXAMPLE / "initial",
        out,
        expected_commit="demo1234",
        resolutions=EXAMPLE / "suspended.json",
        after_collect_root=EXAMPLE / "after",
    )
    assert result["status"] == "blocked"
    assert result["reason"] == "suspended-issue"
    assert result["verified"] is False
    assert result["resolutions"]["suspended"] == ["PRINT-01"]
    assert result["after"] is None


def test_ci_loop_verified_without_after_is_not_green(tmp_path):
    result = run_ci_loop(
        EXAMPLE / "initial",
        tmp_path / "out",
        expected_commit="demo1234",
        resolutions=EXAMPLE / "resolutions.json",
    )
    assert result["status"] == "awaiting-regression"
    assert result["reason"] == "full-regression-required"
    assert result["verified"] is False


def test_ci_loop_parent_contract_failure_blocks(tmp_path):
    examples = _copy_example(tmp_path)
    manifest = examples / "initial" / "alpha" / "child-manifest.json"
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    payload["total"] = 2
    manifest.write_text(json.dumps(payload), encoding="utf-8")
    result = run_ci_loop(examples / "initial", tmp_path / "out")
    assert result["status"] == "blocked"
    assert result["reason"] == "parent-contract-failure"
    assert result["initial"]["aggregate"]["build_result"] == "FAILURE"
    assert result["queue"] == []


def test_ci_loop_rejects_non_locator_verified_and_rerun(tmp_path):
    examples = _copy_example(tmp_path)
    report_file = (
        examples / "initial" / "alpha" / "artifacts" / "maintenance-alpha" / "maintenance.json"
    )
    report = json.loads(report_file.read_text(encoding="utf-8"))
    issue = report["issues"][0]
    issue["reason"] = "product-review"
    issue["diagnosis"] = {
        "category": "product regression",
        "confidence": 0.8,
        "first_failure": "check_text",
        "evidence": [],
        "repair_policy": "keep-red-forbid-assertion-edit",
    }
    report_file.write_text(json.dumps(report), encoding="utf-8")
    result = run_ci_loop(
        examples / "initial",
        tmp_path / "out-rejected",
        expected_commit="demo1234",
        resolutions=examples / "resolutions.json",
    )
    assert result["status"] == "blocked"
    assert result["reason"] == "resolution-rejected"
    assert result["resolutions"]["rejected"] == [
        {"case": "PRINT-01", "reason": "non-locator-verified"}
    ]

    bad = tmp_path / "rerun.json"
    bad.write_text(
        json.dumps(
            {
                "schema": 1,
                "resolutions": [
                    {
                        "case": "PRINT-01",
                        "result": "verified",
                        "attempts": 1,
                        "reruns": 1,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="reruns=0"):
        load_resolutions(bad)
    assert (
        main(
            [
                "ci-loop",
                "--collect-root",
                str(EXAMPLE / "initial"),
                "--out",
                str(tmp_path / "cli"),
                "--resolutions",
                str(bad),
            ]
        )
        == 2
    )
