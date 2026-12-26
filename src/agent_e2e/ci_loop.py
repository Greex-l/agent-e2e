"""Local CI report-driven maintenance gate and queue simulator.

The loop consumes existing child reports/manifests, validates the parent
contract with ``aggregate``, derives a maintenance queue, applies locally
recorded verification resolutions and requires a clean post-maintenance parent
run before it can report ``verified``. It never executes browser tests itself.
"""

import json
from pathlib import Path, PurePosixPath

from .aggregate import aggregate, collect_reports
from .knowledge import clean_metadata
from .report import save_json


def _report_file(report_dir: Path) -> Path | None:
    manifest_file = report_dir / "child-manifest.json"
    if manifest_file.is_file():
        try:
            manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            manifest = None
        if isinstance(manifest, dict):
            relative = manifest.get("report")
            if isinstance(relative, str) and relative.strip():
                parts = PurePosixPath(relative).parts
                if (
                    parts
                    and "\\" not in relative
                    and ":" not in relative
                    and not relative.startswith("/")
                    and not any(part in {"..", ""} for part in parts)
                ):
                    candidate = (report_dir / relative).resolve()
                    try:
                        if candidate.is_relative_to(report_dir.resolve()) and candidate.is_file():
                            return candidate
                    except OSError:
                        pass
    for name in ("maintenance.json", "run.json"):
        candidate = report_dir / name
        if candidate.is_file():
            return candidate
    return None


def _repair_scope(reason: str, diagnosis: dict) -> str:
    category = str(diagnosis.get("category") or "")
    policy = str(diagnosis.get("repair_policy") or "")
    if (
        reason == "locator-review"
        or category == "locator drift"
        or policy == "allow-locator-candidate"
    ):
        return "locator-only"
    return "suspend-only"


def _maintenance_items(child: str, data: dict) -> list[dict]:
    waves = data.get("waves") or []
    last = waves[-1].get("cases", []) if waves else []
    rows = {
        str(case.get("id") or case.get("case")): case for case in last if isinstance(case, dict)
    }
    queue: list[dict] = []
    for issue in data.get("issues") or []:
        if not isinstance(issue, dict) or issue.get("result") == "verified":
            continue
        case_id = str(issue.get("id") or issue.get("case") or "")
        if not case_id:
            continue
        row = rows.get(case_id, {})
        history = row.get("history") or []
        diagnosis = clean_metadata(issue.get("diagnosis") or {})
        status = str(issue.get("status") or row.get("status") or "blocked")
        reason = str(issue.get("reason") or row.get("reason") or "unknown")
        retry_then_passed = (
            status == "unstable"
            or row.get("status") == "unstable"
            or ("failed" in history and bool(history) and history[-1] == "passed")
        )
        queue.append(
            {
                "case": case_id,
                "title": row.get("title"),
                "feature": issue.get("feature") or row.get("feature"),
                "child": child,
                "source_kind": "maintenance",
                "status": status,
                "reason": reason,
                "history": [str(item) for item in history],
                "retry_then_passed": bool(retry_then_passed),
                "diagnosis": diagnosis,
                "references": clean_metadata(issue.get("references") or []),
                "retrieval": clean_metadata(issue.get("retrieval") or {}),
                "prior_result": issue.get("result") or "review",
                "repair_scope": _repair_scope(reason, diagnosis),
                "result": "pending",
            }
        )
    if not queue:
        for case in last:
            if not isinstance(case, dict) or case.get("status") == "passed":
                continue
            case_id = str(case.get("id") or case.get("case") or "")
            if not case_id:
                continue
            history = [str(item) for item in (case.get("history") or [])]
            status = str(case.get("status") or "blocked")
            reason = str(case.get("reason") or status)
            retry_then_passed = status == "unstable" or (
                "failed" in history and bool(history) and history[-1] == "passed"
            )
            queue.append(
                {
                    "case": case_id,
                    "title": case.get("title"),
                    "feature": case.get("feature"),
                    "child": child,
                    "source_kind": "maintenance",
                    "status": status,
                    "reason": reason,
                    "history": history,
                    "retry_then_passed": bool(retry_then_passed),
                    "diagnosis": {},
                    "references": [],
                    "retrieval": {},
                    "prior_result": "wave-review",
                    "repair_scope": _repair_scope(reason, {}),
                    "result": "pending",
                }
            )
    return queue


def _run_items(child: str, data: dict) -> list[dict]:
    queue: list[dict] = []
    for case in data.get("cases") or []:
        if not isinstance(case, dict):
            continue
        case_id = str(case.get("case") or case.get("id") or "")
        if not case_id:
            continue
        status = str(case.get("status") or "blocked")
        history = [str(item) for item in (case.get("history") or [])]
        retry_then_passed = "failed" in history and bool(history) and history[-1] == "passed"
        if status == "passed" and not retry_then_passed:
            continue
        reason = str(case.get("reason") or status)
        diagnosis = clean_metadata(case.get("diagnosis") or {})
        queue.append(
            {
                "case": case_id,
                "title": case.get("title"),
                "feature": case.get("feature"),
                "child": child,
                "source_kind": "run",
                "status": status,
                "reason": reason,
                "history": history,
                "retry_then_passed": bool(retry_then_passed or status == "unstable"),
                "diagnosis": diagnosis,
                "references": clean_metadata(case.get("references") or []),
                "retrieval": clean_metadata(case.get("retrieval") or {}),
                "prior_result": None,
                "repair_scope": _repair_scope(reason, diagnosis),
                "result": "pending",
            }
        )
    return queue


def queue_from_reports(reports: list[Path]) -> list[dict]:
    queue: list[dict] = []
    seen: set[str] = set()
    for report_dir in reports:
        report_file = _report_file(Path(report_dir))
        if report_file is None:
            continue
        try:
            data = json.loads(report_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            continue
        if not isinstance(data, dict) or data.get("schema") != 1:
            continue
        child = Path(report_dir).name
        if "waves" in data and "issues" in data:
            items = _maintenance_items(child, data)
        elif "cases" in data and "attempts" in data:
            items = _run_items(child, data)
        else:
            items = []
        for item in items:
            if item["case"] in seen:
                raise ValueError(f"Duplicate queued case id: {item['case']}")
            seen.add(item["case"])
            queue.append(item)
    return queue


def load_resolutions(path: Path) -> list[dict]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema") != 1:
        raise ValueError("Expected resolutions JSON schema 1")
    entries = data.get("resolutions")
    if not isinstance(entries, list):
        raise ValueError("Resolutions file needs a resolutions list")
    resolutions = []
    seen: set[str] = set()
    for raw in entries:
        if not isinstance(raw, dict):
            raise ValueError("Each resolution must be an object")
        case = raw.get("case")
        result = raw.get("result")
        if not isinstance(case, str) or not case.strip() or len(case) > 200:
            raise ValueError("Each resolution needs a case id")
        case = case.strip()
        if case in seen:
            raise ValueError(f"Duplicate resolution for case: {case}")
        seen.add(case)
        if result not in {"verified", "suspended"}:
            raise ValueError("Resolution result must be verified or suspended")
        entry = {"case": case, "result": result}
        if result == "verified":
            attempts = raw.get("attempts")
            reruns = raw.get("reruns")
            if type(attempts) is not int or attempts != 1:
                raise ValueError("Verified resolutions require attempts=1")
            if type(reruns) is not int or reruns != 0:
                raise ValueError("Verified resolutions require reruns=0")
            entry.update(attempts=attempts, reruns=reruns)
        note = raw.get("note") or raw.get("reason")
        if isinstance(note, str) and note.strip():
            entry["note"] = note.strip()[:200]
        resolutions.append(entry)
    return resolutions


def _apply_resolutions(queue: list[dict], resolutions: list[dict]) -> list[dict]:
    by_case = {item["case"]: item for item in queue}
    rejected: list[dict] = []
    for entry in resolutions:
        item = by_case.get(entry["case"])
        if item is None:
            rejected.append({"case": entry["case"], "reason": "unknown-case"})
            continue
        if entry["result"] == "verified" and item["repair_scope"] != "locator-only":
            rejected.append({"case": entry["case"], "reason": "non-locator-verified"})
            continue
        item["resolution"] = entry
        item["result"] = entry["result"]
    return rejected


def _cell(value) -> str:
    return str(value or "").replace("|", "\\|").replace("\n", " ")[:160]


def _aggregate_line(label: str, status: dict | None) -> str:
    if not status:
        return f"- {label}: not supplied"
    return (
        f"- {label}: {status.get('build_result')} · total {status.get('total', 0)} "
        f"· passed {status.get('passed', 0)} · failed {status.get('failed', 0)} "
        f"· blocked {status.get('blocked', 0)} · unstable {status.get('unstable', 0)}"
    )


def _write_report(path: Path, result: dict) -> None:
    queue = result["queue"]
    lines = [
        f"# Local CI maintenance loop · {result['status']}",
        "",
        f"- Reason: {result['reason']}",
        f"- Expected commit: {result.get('expected_commit') or 'not pinned'}",
        _aggregate_line("Initial parent", result["initial"]["aggregate"]),
        _aggregate_line(
            "After parent",
            result["after"]["aggregate"] if result.get("after") else None,
        ),
        f"- Queue: {len(queue)} · verified {len(result['resolutions']['verified'])} "
        f"· suspended {len(result['resolutions']['suspended'])} "
        f"· pending {len(result['resolutions']['pending'])} "
        f"· rejected {len(result['resolutions']['rejected'])}",
        "",
        "## Maintenance queue",
        "",
    ]
    if queue:
        lines.extend(
            [
                "| Case | Child | Status | Reason | Scope | Retry-then-passed | Result |",
                "| --- | --- | --- | --- | --- | --- | --- |",
            ]
        )
        for item in queue:
            lines.append(
                f"| {_cell(item['case'])} | {_cell(item['child'])} | {_cell(item['status'])} "
                f"| {_cell(item['reason'])} | {_cell(item['repair_scope'])} "
                f"| {item['retry_then_passed']} | {_cell(item['result'])} |"
            )
    else:
        lines.append("- Queue is empty.")
    if result["resolutions"]["rejected"]:
        lines.extend(["", "## Rejected resolutions", ""])
        for item in result["resolutions"]["rejected"]:
            lines.append(f"- {_cell(item['case'])} · {_cell(item['reason'])}")
    if result.get("after"):
        lines.extend(
            [
                "",
                "## Post-maintenance regression",
                "",
                f"- After queue: {result['after']['queue']} items",
                f"- Verified: {result['verified']}",
            ]
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_ci_loop(
    collect_root: Path,
    out: Path,
    *,
    expected_commit: str | None = None,
    resolutions: Path | None = None,
    after_collect_root: Path | None = None,
) -> dict:
    collect_root = Path(collect_root)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    reports = collect_reports(collect_root)
    if not reports:
        raise ValueError("No child reports found under --collect-root")
    resolutions_entries = load_resolutions(resolutions) if resolutions else None
    initial = aggregate(
        reports,
        out / "aggregate-initial",
        expected_commit=expected_commit,
        require_manifests=True,
    )
    initial_status = initial["status"]
    queue: list[dict] = []
    if initial_status["build_result"] != "FAILURE":
        queue = queue_from_reports(reports)
    after_status = None
    after_queue: list[dict] = []
    rejected: list[dict] = []
    status = "blocked"
    reason = ""
    if initial_status["build_result"] == "FAILURE":
        reason = "parent-contract-failure"
    elif not queue:
        if initial_status["build_result"] == "SUCCESS":
            status = "verified"
            reason = "parent-clean"
        else:
            reason = "parent-not-success"
    elif initial_status["build_result"] == "SUCCESS":
        reason = "report-contract-mismatch"
    elif resolutions_entries is None:
        status = "queued"
        reason = "local-verify-pending"
    else:
        rejected = _apply_resolutions(queue, resolutions_entries)
        suspended = [item for item in queue if item["result"] == "suspended"]
        pending = [item for item in queue if item["result"] == "pending"]
        if rejected:
            reason = "resolution-rejected"
        elif suspended:
            reason = "suspended-issue"
        elif pending:
            status = "queued"
            reason = "local-verify-pending"
        elif after_collect_root is None:
            status = "awaiting-regression"
            reason = "full-regression-required"
        else:
            after_reports = collect_reports(Path(after_collect_root))
            if not after_reports:
                reason = "after-reports-missing"
            else:
                after = aggregate(
                    after_reports,
                    out / "aggregate-after",
                    expected_commit=expected_commit,
                    require_manifests=True,
                )
                after_status = after["status"]
                if after_status["build_result"] != "FAILURE":
                    after_queue = queue_from_reports(after_reports)
                initial_commit = initial_status.get("commit")
                after_commit = after_status.get("commit")
                if after_status["build_result"] != "SUCCESS":
                    reason = "regression-not-clean"
                elif after_queue:
                    reason = "regression-queue-not-empty"
                elif initial_commit and after_commit and initial_commit != after_commit:
                    reason = "commit-changed"
                else:
                    status = "verified"
                    reason = "all-resolved-and-regression-clean"
    verified_cases = [item["case"] for item in queue if item["result"] == "verified"]
    suspended_cases = [item["case"] for item in queue if item["result"] == "suspended"]
    pending_cases = [item["case"] for item in queue if item["result"] == "pending"]
    result = {
        "schema": 1,
        "status": status,
        "reason": reason,
        "verified": status == "verified",
        "expected_commit": expected_commit,
        "initial": {"aggregate": initial_status, "queue": len(queue)},
        "after": ({"aggregate": after_status, "queue": len(after_queue)} if after_status else None),
        "queue": queue,
        "resolutions": {
            "provided": resolutions_entries is not None,
            "verified": verified_cases,
            "suspended": suspended_cases,
            "pending": pending_cases,
            "rejected": rejected,
        },
        "gate": {
            "requires_manifests": True,
            "zero_rerun_verified": all(
                item.get("resolution", {}).get("reruns") == 0
                for item in queue
                if item["result"] == "verified"
            )
            and all(item["result"] == "verified" for item in queue)
            if queue
            else False,
            "parent_clean_required": True,
        },
    }
    save_json(out / "queue.json", queue)
    save_json(out / "gate.json", result)
    _write_report(out / "report.md", result)
    return result
