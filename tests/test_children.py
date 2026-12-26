import json
from pathlib import Path

import pytest

from agent_e2e.aggregate import aggregate, collect_reports
from agent_e2e.cli import main, parse_args
from agent_e2e.summary import write_child_manifest


def _maintenance_payload(status, counts):
    cases = [
        {"status": name}
        for name in ("passed", "failed", "blocked", "unstable")
        for _ in range(counts.get(name, 0))
    ]
    return {
        "schema": 1,
        "status": status,
        "total": len(cases),
        "summary": {
            "issues": 0,
            "repaired": 0,
            "suspended": 0,
            "waves": 1,
            "cleanup_verified": len(cases),
            "cleanup_unknown": 0,
            "cleanup_failed": 0,
        },
        "issues": [],
        "waves": [{"ok": status == "verified", "cases": cases}],
    }


def _child(
    root,
    *,
    commit="abc123",
    feature="shop",
    status="verified",
    counts=None,
    cleanup="verified",
    report=None,
    manifest_overrides=None,
):
    root.mkdir(parents=True, exist_ok=True)
    counts = counts or {"passed": 2}
    report_dir = root / "artifacts" / f"maintenance-{root.name}"
    report_dir.mkdir(parents=True)
    report_rel = report or f"artifacts/{report_dir.name}/maintenance.json"
    if report is None:
        payload = _maintenance_payload(
            status if status in {"verified", "blocked"} else "verified", counts
        )
        (report_dir / "maintenance.json").write_text(json.dumps(payload), encoding="utf-8")
    manifest = {
        "schema": 1,
        "commit": commit,
        "feature": feature,
        "status": status,
        "total": sum(counts.get(k, 0) for k in ("passed", "failed", "blocked", "unstable")),
        **{key: counts.get(key, 0) for key in ("passed", "failed", "blocked", "unstable")},
        "cleanup": {"status": cleanup, "verified": 1 if cleanup == "verified" else 0},
        "cleanup_status": cleanup,
        "report": report_rel,
    }
    manifest.update(manifest_overrides or {})
    (root / "child-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return root


def test_child_manifest_protocol_success_and_counts(tmp_path):
    collect = tmp_path / "collect"
    _child(collect / "alpha", counts={"passed": 2}, commit="abc123", feature="shop")
    _child(collect / "beta", counts={"passed": 1}, commit="abc123", feature="catalog")
    reports = collect_reports(collect)
    assert [path.name for path in reports] == ["alpha", "beta"]
    result = aggregate(
        reports,
        tmp_path / "out",
        expected_commit="abc123",
        require_manifests=True,
    )
    status = result["status"]
    assert status["build_result"] == "SUCCESS"
    assert status["total"] == 3 and status["passed"] == 3 and status["commit"] == "abc123"
    assert [row["feature"] for row in result["features"]] == ["shop", "catalog"]
    assert all(row["cleanup"] == "verified" for row in result["features"])


def test_child_manifest_rules_block_unstable_missing_and_mismatch(tmp_path):
    collect = tmp_path / "collect"
    _child(collect / "blocked", status="blocked", counts={"passed": 2})
    result = aggregate(
        collect_reports(collect),
        tmp_path / "out-blocked",
        require_manifests=True,
    )
    assert result["status"]["build_result"] != "SUCCESS"
    assert result["features"][0]["result"] == "UNSTABLE"

    unstable = tmp_path / "unstable-collect"
    _child(unstable / "mixed", status="verified", counts={"passed": 1, "unstable": 1})
    result = aggregate(
        collect_reports(unstable),
        tmp_path / "out-unstable",
        require_manifests=True,
    )
    assert result["status"]["build_result"] == "UNSTABLE"
    assert result["features"][0]["result"] == "UNSTABLE"

    missing = tmp_path / "missing-collect"
    (missing / "child").mkdir(parents=True)
    (missing / "child" / "run.json").write_text(
        json.dumps(
            {
                "schema": 1,
                "ok": True,
                "exits": [0],
                "attempts": [{"folder": "attempt-01", "cases": []}],
                "cases": [{"case": "C-1", "status": "passed"}],
            }
        ),
        encoding="utf-8",
    )
    result = aggregate(
        collect_reports(missing),
        tmp_path / "out-missing",
        require_manifests=True,
    )
    assert result["status"]["build_result"] == "FAILURE"
    assert result["features"][0]["error"] == "MissingManifest"
    assert (
        aggregate(collect_reports(missing), tmp_path / "out-legacy")["status"]["build_result"]
        == "SUCCESS"
    )

    mismatch = tmp_path / "mismatch"
    _child(mismatch / "child", counts={"passed": 2}, manifest_overrides={"passed": 1})
    result = aggregate(
        collect_reports(mismatch),
        tmp_path / "out-counts",
        require_manifests=True,
    )
    assert result["status"]["build_result"] == "FAILURE"
    assert result["features"][0]["error"] == "CountMismatch"

    summed_wrong = tmp_path / "sum-wrong"
    _child(
        summed_wrong / "child",
        counts={"passed": 1},
        manifest_overrides={"total": 2},
    )
    result = aggregate(
        collect_reports(summed_wrong),
        tmp_path / "out-sum",
        require_manifests=True,
    )
    assert result["status"]["build_result"] == "FAILURE"
    assert result["features"][0]["error"] == "CountMismatch"


def test_child_manifest_commit_cleanup_report_and_path_safety(tmp_path):
    commit_mismatch = tmp_path / "commit"
    _child(commit_mismatch / "child", commit="abc123")
    result = aggregate(
        collect_reports(commit_mismatch),
        tmp_path / "out-commit",
        expected_commit="def456",
        require_manifests=True,
    )
    assert result["status"]["build_result"] == "FAILURE"
    assert result["features"][0]["error"] == "CommitMismatch"

    inconsistent = tmp_path / "inconsistent"
    _child(inconsistent / "one", commit="aaa111")
    _child(inconsistent / "two", commit="bbb222")
    result = aggregate(
        collect_reports(inconsistent),
        tmp_path / "out-inconsistent",
        require_manifests=True,
    )
    assert result["status"]["build_result"] == "FAILURE"
    assert {row["error"] for row in result["features"]} == {"CommitMismatch"}

    cleanup_failed = tmp_path / "cleanup-failed"
    _child(cleanup_failed / "child", cleanup="failed")
    result = aggregate(
        collect_reports(cleanup_failed),
        tmp_path / "out-cleanup-failed",
        require_manifests=True,
    )
    assert result["status"]["build_result"] == "FAILURE"
    assert result["features"][0]["error"] == "CleanupFailed"

    cleanup_unknown = tmp_path / "cleanup-unknown"
    _child(cleanup_unknown / "child", cleanup="unknown")
    result = aggregate(
        collect_reports(cleanup_unknown),
        tmp_path / "out-cleanup-unknown",
        require_manifests=True,
    )
    assert result["status"]["build_result"] == "UNSTABLE"
    assert result["features"][0]["error"] == "CleanupUnknown"

    missing_report = tmp_path / "missing-report"
    _child(
        missing_report / "child",
        report="artifacts/missing/maintenance.json",
    )
    result = aggregate(
        collect_reports(missing_report),
        tmp_path / "out-missing-report",
        require_manifests=True,
    )
    assert result["status"]["build_result"] == "FAILURE"
    assert result["features"][0]["error"] == "MissingReport"
    assert (
        main(
            [
                "aggregate",
                "--collect-root",
                str(missing_report),
                "--out",
                str(tmp_path / "out-cli-missing"),
                "--require-manifests",
                "--expected-commit",
                "abc123",
            ]
        )
        == 1
    )

    traversal = tmp_path / "traversal"
    _child(traversal / "child", report="../escape.json")
    result = aggregate(
        collect_reports(traversal),
        tmp_path / "out-traversal",
        require_manifests=True,
    )
    assert result["status"]["build_result"] == "FAILURE"
    assert result["features"][0]["error"] == "InvalidManifest"


def test_write_child_manifest_and_maintain_integration(tmp_path, monkeypatch, capsys):
    collect = tmp_path / "collect" / "shop"
    report_root = collect / "artifacts" / "maintenance-20261226-000000-abcdef"
    report_root.mkdir(parents=True)
    state = {
        "schema": 1,
        "status": "verified",
        "total": 2,
        "waves": [
            {
                "name": "wave-01",
                "ok": True,
                "cases": [
                    {"status": "passed", "created": 1, "cleaned": 1, "cleanup": "verified"},
                    {"status": "passed", "created": 1, "cleaned": 1, "cleanup": "verified"},
                ],
            }
        ],
        "issues": [],
    }
    state["summary"] = {
        "final": {"passed": 2},
        "cleanup_verified": 2,
        "cleanup_unknown": 0,
        "cleanup_failed": 0,
    }
    manifest = write_child_manifest(
        collect / "child-manifest.json",
        state,
        report_root,
        commit="abc123",
        feature="shop",
    )
    assert manifest["report"] == "artifacts/maintenance-20261226-000000-abcdef/maintenance.json"
    assert manifest["total"] == 2 and manifest["passed"] == 2
    assert manifest["cleanup"]["status"] == "verified"
    payload = _maintenance_payload("verified", {"passed": 2})
    (report_root / "maintenance.json").write_text(json.dumps(payload), encoding="utf-8")
    result = aggregate(
        collect_reports(tmp_path / "collect"),
        tmp_path / "out-manifest",
        require_manifests=True,
        expected_commit="abc123",
    )
    assert result["status"]["build_result"] == "SUCCESS"

    batches = []

    def fake_wave(cases, root, name, options, timings, repeat=1):
        batch = {
            "name": name,
            "seconds": 0.1,
            "groups": 1,
            "problems": [],
            "ok": True,
            "cases": [
                {
                    "id": case.key,
                    "title": case.title,
                    "feature": case.feature,
                    "owner": "",
                    "status": "passed",
                    "history": ["passed"] * repeat,
                    "reason": "passed",
                    "folder": f"{name}/shard-001",
                    "failures": [],
                    "ms": 1,
                    "created": 1,
                    "cleaned": 1,
                    "cleanup": "verified",
                    "signals": {"server_error": 0, "requestfailed": 0, "pageerror": 0},
                }
                for case in cases
            ],
        }
        batches.append(batch)
        return batch

    monkeypatch.setattr("agent_e2e.maintenance.wave", fake_wave)
    child = tmp_path / "children" / "shop"
    code = main(
        [
            "maintain",
            "--variant",
            "base",
            "--workers",
            "1",
            "--shards",
            "1",
            "--baskets",
            "0",
            "--streak",
            "1",
            "--probe",
            "1",
            "--rounds",
            "0",
            "--out",
            str(child / "artifacts"),
            "--child-manifest",
            str(child / "child-manifest.json"),
            "--commit",
            "abc123",
            "--feature",
            "shop",
        ]
    )
    assert code == 0
    capsys.readouterr()
    manifest = json.loads((child / "child-manifest.json").read_text(encoding="utf-8"))
    assert manifest["status"] == "verified" and manifest["total"] == 3
    assert manifest["passed"] == 3 and manifest["cleanup"]["status"] == "verified"
    assert manifest["report"].startswith("artifacts/maintenance-")
    assert (
        main(
            [
                "aggregate",
                "--collect-root",
                str(tmp_path / "children"),
                "--out",
                str(tmp_path / "aggregate-final"),
                "--require-manifests",
                "--expected-commit",
                "abc123",
            ]
        )
        == 0
    )
    assert "Aggregate · SUCCESS" in capsys.readouterr().out


def test_ci_and_jenkins_child_manifest_chain(monkeypatch):
    from tools.ci import command

    monkeypatch.delenv("AE_COMMIT", raising=False)
    monkeypatch.setenv("GIT_COMMIT", "abc123")
    monkeypatch.setenv("AE_FEATURE", "catalog")
    monkeypatch.delenv("FEATURE", raising=False)
    args = command("maintain")
    assert args[args.index("--child-manifest") + 1] == "child-manifest.json"
    assert args[args.index("--commit") + 1] == "abc123"
    assert args[args.index("--feature") + 1] == "catalog"
    root = Path(__file__).resolve().parents[1]
    jenkins = (root / "Jenkinsfile").read_text(encoding="utf-8")
    assert "artifacts/**/maintenance.json" in jenkins and "child-manifest.json" in jenkins
    parallel = (root / "Jenkinsfile.parallel").read_text(encoding="utf-8")
    for token in (
        "mkdir -p",
        "VARIANT",
        "MODEL_PROVIDER",
        "REPAIR_WORKERS",
        "SHARDS",
        "GOAL",
        "PROBE",
        "PREPARE",
        "PYTHONPATH=src",
        "--require-manifests",
        "--expected-commit",
        "child-manifest.json",
    ):
        assert token in parallel


def test_maintain_child_manifest_requires_commit(tmp_path, monkeypatch):
    monkeypatch.delenv("GIT_COMMIT", raising=False)
    args = parse_args(
        [
            "maintain",
            "--variant",
            "base",
            "--out",
            str(tmp_path / "out"),
            "--child-manifest",
            str(tmp_path / "child-manifest.json"),
        ]
    )
    from agent_e2e.maintenance import maintain

    with pytest.raises(ValueError, match="commit"):
        maintain(tmp_path / "report", args)
