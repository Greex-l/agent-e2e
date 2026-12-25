import json

import pytest

from agent_e2e.aggregate import aggregate, collect_reports
from agent_e2e.cli import main


def write_run(folder, ok, statuses, exits=None):
    folder.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": 1,
        "ok": ok,
        "exits": exits if exits is not None else ([0] if ok else [1]),
        "attempts": [{"folder": "attempt-01", "cases": []}],
        "cases": [
            {"case": f"C-{index}", "status": status} for index, status in enumerate(statuses)
        ],
    }
    (folder / "run.json").write_text(json.dumps(payload), encoding="utf-8")
    return folder


def write_maintenance(folder, status, final):
    folder.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": 1,
        "status": status,
        "total": len(final),
        "summary": {
            "issues": 1,
            "repaired": 0,
            "suspended": 1 if status == "blocked" else 0,
            "waves": 1,
        },
        "issues": [],
        "waves": [{"ok": status == "verified", "cases": [{"status": value} for value in final]}],
    }
    (folder / "maintenance.json").write_text(json.dumps(payload), encoding="utf-8")
    return folder


def test_aggregate_mixed_reports_and_missing_failure(tmp_path):
    passed = write_run(tmp_path / "run-a", True, ["passed", "passed"])
    mixed = write_run(tmp_path / "run-b", False, ["passed", "failed"], exits=[1])
    blocked = write_maintenance(tmp_path / "maint-c", "blocked", ["passed", "failed"])
    result = aggregate([passed, mixed, blocked], tmp_path / "out")
    status = result["status"]
    assert status["build_result"] == "UNSTABLE"
    assert status["reports"] == 3 and status["total"] == 6
    assert status["passed"] == 4 and status["failed"] == 2 and status["suspended"] == 1
    assert [row["result"] for row in result["features"]] == ["SUCCESS", "UNSTABLE", "UNSTABLE"]
    assert [row["kind"] for row in result["features"]] == ["run", "run", "maintenance"]
    for name in ("status.json", "features.json", "report.md", "index.html"):
        assert (tmp_path / "out" / name).is_file()
    assert json.loads((tmp_path / "out" / "status.json").read_text(encoding="utf-8")) == status
    assert "Review required" in (tmp_path / "out" / "index.html").read_text(encoding="utf-8")

    missing = aggregate([passed, tmp_path / "missing"], tmp_path / "out-missing")
    assert missing["status"]["build_result"] == "FAILURE"
    assert missing["features"][1]["result"] == "FAILURE"
    assert missing["features"][1]["error"] == "FileNotFoundError"

    verified = write_maintenance(tmp_path / "maint-ok", "verified", ["passed", "passed"])
    good = aggregate([passed, verified], tmp_path / "out-good")
    assert good["status"]["build_result"] == "SUCCESS"


def test_aggregate_labels_escaping_and_collect_root(tmp_path, capsys):
    first = write_run(tmp_path / "collect" / "alpha", True, ["passed"])
    write_run(tmp_path / "collect" / "beta", True, ["passed", "passed"])
    assert collect_reports(tmp_path / "collect") == [first, tmp_path / "collect" / "beta"]
    payload = "</script><script>window.bad=true</script>"
    result = aggregate([first], tmp_path / "out", [payload])
    page = (tmp_path / "out" / "index.html").read_text(encoding="utf-8")
    assert payload not in page and "</script><script>" not in page
    assert result["features"][0]["label"] == payload
    with pytest.raises(ValueError, match="label"):
        aggregate([first], tmp_path / "out-labels", ["one", "two"])
    assert (
        main(
            [
                "aggregate",
                "--collect-root",
                str(tmp_path / "collect"),
                "--out",
                str(tmp_path / "cli"),
            ]
        )
        == 0
    )
    assert "Aggregate · SUCCESS" in capsys.readouterr().out
    assert main(["aggregate", "--out", str(tmp_path / "empty")]) == 2
