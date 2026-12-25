"""Handoff report and append-only exploration trace."""

import json
import time
from pathlib import Path
from typing import Any


class Trace:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def log(self, node: str, **detail: Any) -> None:
        record = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "node": node, **detail}
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")


def write_report(state: dict[str, Any], out_path: Path) -> Path:
    case_id = state["case_id"]
    finish = state.get("finish_reason") or "incomplete"
    summary = state.get("finish_summary") or ""
    login_note = state.get("login_note") or ""
    pages: list[dict[str, str | None]] = state.get("pages_visited") or []
    ops: list[dict[str, Any]] = state.get("ops_log") or []
    scratchpad: list[str] = state.get("scratchpad") or []
    step_tag = state.get("step_tag") or ""

    lines: list[str] = [f"# Exploration handoff report {case_id}", ""]
    lines.append(f"## Result\n\n- status: **{finish}**" + (f" — {summary}" if summary else ""))
    lines.append(f"- login: {login_note or 'not configured'}")
    if step_tag:
        lines.append(f"- last section: {step_tag}")
    if pages:
        lines.append("\n## Pages visited\n")
        lines.append("| URL | Title |")
        lines.append("| --- | --- |")
        for page in pages:
            lines.append(f"| {page.get('url') or '?'} | {page.get('title') or '?'} |")
    if ops:
        lines.append("\n## Action sequence\n")
        for entry in ops:
            mark = "ok" if entry.get("ok") else "FAIL"
            target = entry.get("target") or ""
            lines.append(f"- #{entry.get('op')} `{entry.get('action')}` {target} -> {mark}")
    if scratchpad:
        lines.append("\n## Key observations\n")
        lines.extend(f"- {item}" for item in scratchpad)
    runner = state.get("runner")
    if runner is not None and getattr(runner, "artifacts", None):
        lines.append("\n## Evidence artifacts\n")
        lines.extend(f"- {item}" for item in runner.artifacts)
    lines.append("\n## Suggested next steps\n")
    lines.append(
        "- Follow `cli_source/<KEY>/cli_generated.md` blocks in order; one block group per step.\n"
        "- Prefer direct URLs and confirm observations from the key observations above.\n"
        "- Treat the archive as provenance only and never import it from tests."
    )
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out_path
