"""Validate exploration handoff artifacts before they can feed authoring."""

import json
from pathlib import Path
from typing import Any


def validate_handoff(directory: str | Path, case_id: str | None = None) -> dict[str, Any]:
    """Check that an exploration run finished cleanly and wrote usable handoff files."""
    root = Path(directory)
    if not root.is_dir():
        raise ValueError("Exploration output directory is missing")
    trace_path = root / "trace.jsonl"
    report_path = root / "report.md"
    if not trace_path.is_file():
        raise ValueError("Exploration trace.jsonl is missing")
    if not report_path.is_file():
        raise ValueError("Exploration report.md is missing")
    records = []
    for line in trace_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError("Exploration trace contains invalid JSON") from exc
        if not isinstance(record, dict):
            raise ValueError("Exploration trace entries must be objects")
        records.append(record)
    if not records:
        raise ValueError("Exploration trace is empty")
    starts = [record for record in records if record.get("node") == "start"]
    if not starts or not starts[0].get("case"):
        raise ValueError("Exploration trace has no start record")
    recorded_case = str(starts[0]["case"])
    if case_id is not None and recorded_case != case_id:
        raise ValueError("Exploration trace case does not match")
    finals = [
        record for record in records if record.get("node") == "finalize" and "reason" in record
    ]
    if not finals:
        raise ValueError("Exploration did not finalize")
    reason = finals[-1].get("reason")
    if reason != "done":
        raise ValueError(f"Exploration handoff is not done: {reason}")
    tool_records = [
        record for record in records if record.get("node") == "tool" and record.get("op")
    ]
    if not tool_records:
        raise ValueError("Exploration trace has no tool actions")
    report_text = report_path.read_text(encoding="utf-8")
    status_line = next(
        (line for line in report_text.splitlines() if line.strip().startswith("- status:")),
        "",
    )
    if "**done**" not in status_line:
        raise ValueError("Exploration report status is not done")
    archive = root / "cli_source" / recorded_case / "cli_generated.md"
    if not archive.is_file():
        raise ValueError("Exploration archive cli_generated.md is missing")
    archive_text = archive.read_text(encoding="utf-8")
    if "```" not in archive_text:
        raise ValueError("Exploration archive contains no action blocks")
    steps = sum(1 for record in records if record.get("node") == "explore" and "step" in record)
    return {
        "case_id": recorded_case,
        "status": "done",
        "steps": steps,
        "actions": len(tool_records),
        "report": report_path,
        "trace": trace_path,
        "archive": archive,
        "snapshot": archive_text,
    }
