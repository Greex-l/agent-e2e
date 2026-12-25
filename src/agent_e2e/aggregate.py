"""Merge child run or maintenance reports into one offline aggregate report."""

import json
from collections import Counter
from pathlib import Path

from .app import WEB
from .report import save_json
from .summary import atomic


def collect_reports(root: Path) -> list[Path]:
    root = Path(root)
    if not root.is_dir():
        raise ValueError("--collect-root must be an existing directory")
    found = []
    for child in sorted(root.iterdir()):
        if child.is_dir() and (
            (child / "maintenance.json").is_file() or (child / "run.json").is_file()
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


def _row(path: Path, label: str | None) -> dict:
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
    try:
        data = _load(path)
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
        return row
    if "cases" in data and "attempts" in data:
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
        return row
    row["error"] = "UnknownReport"
    return row


def aggregate(reports: list[Path], out: Path, labels: list[str] | None = None) -> dict:
    reports = [Path(report) for report in reports]
    if not reports:
        raise ValueError("Provide at least one report")
    labels = list(labels or [])
    if len(labels) > len(reports):
        raise ValueError("Provide at most one --label per report")
    rows = [
        _row(report, labels[index] if index < len(labels) else None)
        for index, report in enumerate(reports)
    ]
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
