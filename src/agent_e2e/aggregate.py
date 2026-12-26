"""Merge child run or maintenance reports into one offline aggregate report."""

import json
from collections import Counter
from pathlib import Path, PurePosixPath

from .app import WEB
from .report import save_json
from .summary import atomic

MANIFEST_NAME = "child-manifest.json"
COUNT_KEYS = ("total", "passed", "failed", "blocked", "unstable")
CLEANUP_STATES = {"verified", "unknown", "failed", "none"}


def collect_reports(root: Path) -> list[Path]:
    root = Path(root)
    if not root.is_dir():
        raise ValueError("--collect-root must be an existing directory")
    found = []
    for child in sorted(root.iterdir()):
        if child.is_dir() and (
            (child / "maintenance.json").is_file()
            or (child / "run.json").is_file()
            or (child / MANIFEST_NAME).is_file()
        ):
            found.append(child)
    return found


def _load(path: Path):
    if path.is_dir():
        if (path / "maintenance.json").is_file():
            file = path / "maintenance.json"
        elif (path / "run.json").is_file():
            file = path / "run.json"
        else:
            raise ValueError("Report directory has no run.json or maintenance.json")
    else:
        file = path
    data = json.loads(file.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema") != 1:
        raise ValueError("Expected report JSON schema 1")
    return data


def _manifest_error(data) -> str | None:
    if not isinstance(data, dict) or data.get("schema") != 1:
        return "InvalidManifest"
    if not isinstance(data.get("commit"), str) or not data["commit"].strip():
        return "InvalidManifest"
    if not isinstance(data.get("feature"), str) or not data["feature"].strip():
        return "InvalidManifest"
    if not isinstance(data.get("status"), str) or not data["status"].strip():
        return "InvalidManifest"
    for key in COUNT_KEYS:
        value = data.get(key)
        if type(value) is not int or value < 0:
            return "InvalidManifest"
    if data["total"] != sum(data[key] for key in ("passed", "failed", "blocked", "unstable")):
        return "CountMismatch"
    cleanup = data.get("cleanup")
    if not isinstance(cleanup, dict) or cleanup.get("status") not in CLEANUP_STATES:
        return "InvalidManifest"
    for key in ("verified", "unknown", "failed"):
        if key in cleanup and (type(cleanup[key]) is not int or cleanup[key] < 0):
            return "InvalidManifest"
    report = data.get("report")
    if not isinstance(report, str) or not report.strip():
        return "InvalidManifest"
    if "\\" in report or ":" in report or report.startswith("/"):
        return "InvalidManifest"
    parts = PurePosixPath(report).parts
    if not parts or any(part in {"..", ""} for part in parts):
        return "InvalidManifest"
    return None


def _row(
    path: Path,
    label: str | None,
    *,
    require_manifest: bool = False,
    expected_commit: str | None = None,
) -> dict:
    path = Path(path)
    name = path.name or path.stem or "report"
    row = {
        "label": (label or name)[:120],
        "kind": "unknown",
        "result": "FAILURE",
        "total": 0,
        "passed": 0,
        "failed": 0,
        "blocked": 0,
        "unstable": 0,
        "passrate": 0.0,
        "suspended": 0,
        "repaired": 0,
        "source": path.name or str(path),
    }
    folder = path if path.is_dir() else None
    manifest_file = None
    if folder is not None and (folder / MANIFEST_NAME).is_file():
        manifest_file = folder / MANIFEST_NAME
    elif path.is_file() and path.name == MANIFEST_NAME:
        folder = path.parent
        manifest_file = path
    if require_manifest and manifest_file is None:
        row["error"] = "MissingManifest"
        return row
    manifest = None
    if manifest_file is not None:
        try:
            manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            row["error"] = "InvalidManifest"
            return row
        problem = _manifest_error(manifest)
        if problem:
            row["error"] = problem
            return row
    source_path = path
    if manifest is not None:
        report_file = folder / Path(*PurePosixPath(manifest["report"]).parts)
        try:
            if not report_file.resolve().is_relative_to(folder.resolve()):
                row["error"] = "InvalidManifest"
                return row
        except OSError:
            row["error"] = "InvalidManifest"
            return row
        if not report_file.is_file():
            row["error"] = "MissingReport"
            return row
        source_path = report_file
        row["commit"] = manifest["commit"]
        row["feature"] = manifest["feature"]
        row["cleanup"] = manifest["cleanup"].get("status")
    try:
        data = _load(source_path)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        row["error"] = type(exc).__name__
        return row
    if "waves" in data and "issues" in data:
        row["kind"] = "maintenance"
        waves = data.get("waves") or []
        last = waves[-1]["cases"] if waves else []
        counts = Counter(case.get("status", "blocked") for case in last)
        total = len(last) if last else int(data.get("total") or 0)
        summary = data.get("summary") or {}
        row.update(
            total=total,
            passed=counts.get("passed", 0),
            failed=counts.get("failed", 0),
            blocked=counts.get("blocked", 0),
            unstable=counts.get("unstable", 0),
            suspended=int(summary.get("suspended") or 0),
            repaired=int(summary.get("repaired") or 0),
        )
        row["passrate"] = round(row["passed"] / total, 3) if total else 0.0
        if data.get("status") == "verified" and total > 0 and row["passed"] == total:
            row["result"] = "SUCCESS"
        elif waves and total > 0:
            row["result"] = "UNSTABLE"
    elif "cases" in data and "attempts" in data:
        row["kind"] = "run"
        cases = data.get("cases") or []
        counts = Counter(case.get("status", "blocked") for case in cases)
        total = len(cases)
        row.update(
            total=total,
            passed=counts.get("passed", 0),
            failed=counts.get("failed", 0),
            blocked=counts.get("blocked", 0),
            unstable=counts.get("unstable", 0),
        )
        row["passrate"] = round(row["passed"] / total, 3) if total else 0.0
        exits = data.get("exits") or []
        if (
            data.get("ok") is True
            and total > 0
            and row["passed"] == total
            and exits == [0] * len(exits)
        ):
            row["result"] = "SUCCESS"
        elif total > 0 and exits and all(exit_code in (0, 1) for exit_code in exits):
            row["result"] = "UNSTABLE"
    else:
        row["error"] = "UnknownReport"
    if manifest is not None:
        if any(manifest[key] != row[key] for key in COUNT_KEYS):
            row["result"] = "FAILURE"
            row["error"] = "CountMismatch"
        if manifest["unstable"] > 0 and row["result"] == "SUCCESS":
            row["result"] = "UNSTABLE"
            row["error"] = row.get("error") or "CountMismatch"
        cleanup_status = manifest["cleanup"].get("status")
        if cleanup_status == "failed":
            row["result"] = "FAILURE"
            row["error"] = row.get("error") or "CleanupFailed"
        elif cleanup_status in {"unknown", "none"} and row["result"] == "SUCCESS":
            row["result"] = "UNSTABLE"
            row["error"] = row.get("error") or "CleanupUnknown"
        elif manifest["status"] == "blocked" and row["result"] == "SUCCESS":
            row["result"] = "UNSTABLE"
            row["error"] = row.get("error") or "ChildBlocked"
        elif manifest["status"] not in {"verified", "blocked"} and row["result"] == "SUCCESS":
            row["result"] = "FAILURE"
            row["error"] = row.get("error") or "ChildIncomplete"
        if (manifest["failed"] > 0 or manifest["blocked"] > 0) and row["result"] == "SUCCESS":
            row["result"] = "FAILURE"
            row["error"] = row.get("error") or "CountMismatch"
        if expected_commit and manifest["commit"] != expected_commit:
            row["result"] = "FAILURE"
            row["error"] = "CommitMismatch"
    return row


def aggregate(
    reports: list[Path],
    out: Path,
    labels: list[str] | None = None,
    *,
    expected_commit: str | None = None,
    require_manifests: bool = False,
) -> dict:
    reports = [Path(report) for report in reports]
    if not reports:
        raise ValueError("Provide at least one report")
    labels = list(labels or [])
    if len(labels) > len(reports):
        raise ValueError("Provide at most one --label per report")
    rows = [
        _row(
            report,
            labels[index] if index < len(labels) else None,
            require_manifest=require_manifests,
            expected_commit=expected_commit,
        )
        for index, report in enumerate(reports)
    ]
    commits = {row.get("commit") for row in rows if row.get("commit")}
    if len(commits) > 1:
        for row in rows:
            if row.get("commit"):
                row["result"] = "FAILURE"
                row["error"] = row.get("error") or "CommitMismatch"
    if any(row["result"] == "FAILURE" for row in rows):
        build_result = "FAILURE"
    elif any(row["result"] == "UNSTABLE" for row in rows):
        build_result = "UNSTABLE"
    else:
        build_result = "SUCCESS"
    totals = {
        key: sum(row[key] for row in rows)
        for key in ("total", "passed", "failed", "blocked", "unstable")
    }
    status = {
        "schema": 1,
        "build_result": build_result,
        "reports": len(rows),
        **totals,
        "passrate": round(totals["passed"] / totals["total"], 3) if totals["total"] else 0.0,
        "suspended": sum(row["suspended"] for row in rows),
        "repaired": sum(row["repaired"] for row in rows),
    }
    if len(commits) == 1:
        status["commit"] = next(iter(commits))
    if expected_commit:
        status["expected_commit"] = expected_commit
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    save_json(out / "status.json", status)
    save_json(out / "features.json", rows)
    heading = {"SUCCESS": "Passed", "UNSTABLE": "Review required"}.get(build_result, "Failed")
    lines = [
        f"# Aggregate · {heading}",
        "",
        f"Reports: {status['reports']} · Total: {status['total']} · Passed: {status['passed']} "
        f"· Failed: {status['failed']} · Blocked: {status['blocked']} "
        f"· Unstable: {status['unstable']}",
        "",
        "| Report | Kind | Result | Total | Passed | Failed | Blocked | Unstable |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in rows:
        lines.append(
            f"| {row['label']} | {row['kind']} | {row['result']} | {row['total']} "
            f"| {row['passed']} | {row['failed']} | {row['blocked']} | {row['unstable']} |"
        )
    (out / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    payload = json.dumps({"status": status, "features": rows}, ensure_ascii=True).replace(
        "<", r"\u003c"
    )
    template = (WEB / "aggregate.html").read_text(encoding="utf-8")
    atomic(out / "index.html", template.replace("{{payload}}", payload))
    return {
        "status": status,
        "features": rows,
        "paths": {"html": out / "index.html", "markdown": out / "report.md"},
    }
