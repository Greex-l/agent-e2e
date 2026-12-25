"""Portable, local reports. The HTML uses no external scripts or fonts."""

import html
import json
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path

from .app import WEB


def save_json(path: Path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def execution_markdown(data: dict) -> str:
    """Human-readable execution log with plan steps, operations and evidence paths."""
    lines = [
        "# Execution log",
        "",
        f"- Environment: {data.get('environment', '?')}",
        f"- Attempts: {len(data.get('attempts', []))}",
        f"- Exits: {data.get('exits', [])}",
        f"- Result: {'passed' if data.get('ok') else 'review required'}",
        "",
    ]
    for number, attempt in enumerate(data.get("attempts", []), 1):
        lines.append(
            f"## Attempt {number} · exit {attempt.get('exit', '?')} · "
            f"{attempt.get('seconds', 0)} s · {attempt.get('folder', f'attempt-{number:02}')}"
        )
        records = attempt.get("cases", [])
        if not records:
            lines.extend(["", "No cases recorded.", ""])
        for record in records:
            plan = record.get("plan") or {}
            lines.append("")
            lines.append(
                f"### {plan.get('id', '?')} · {plan.get('title', record.get('test', '?'))} "
                f"· {record.get('status', 'blocked')}"
            )
            if plan.get("owner"):
                lines.append(f"- Owner: {plan['owner']}")
            if plan.get("feature"):
                lines.append(f"- Feature: {plan['feature']}")
            if record.get("exception"):
                lines.append(f"- Exception: {record['exception']}")
            folder = attempt.get("folder", f"attempt-{number:02}")
            steps = plan.get("steps") or []
            for step in steps:
                lines.append("")
                lines.append(f"#### {step.get('id', '?')} · {step.get('text', '')}")
                operations = [
                    op for op in record.get("ops", []) if op.get("step") == step.get("id")
                ]
                if not operations:
                    lines.append("- No recorded operation.")
                for op in operations:
                    detail = (
                        f"- {op.get('id', '?')} `{op.get('kind', '?')}` "
                        f"{op.get('label', '')} at {op.get('source', '?')} · {op.get('status', '?')}"
                    )
                    if op.get("error"):
                        detail += f" · {op['error']}"
                    if op.get("error_category"):
                        detail += f" ({op['error_category']})"
                    lines.append(detail)
                    if "expected" in op or "actual" in op:
                        lines.append(
                            f"  - expected `{op.get('expected', '—')}` · "
                            f"actual `{op.get('actual', '—')}`"
                        )
                    if op.get("after_dom"):
                        lines.append(f"  - evidence `{folder}/{op['after_dom']}`")
                    elif op.get("after"):
                        lines.append(f"  - screenshot `{folder}/{op['after']}`")
            extra = [
                op
                for op in record.get("ops", [])
                if op.get("step") not in {step.get("id") for step in steps}
            ]
            if extra:
                lines.append("")
                lines.append("#### Unassigned operations")
                for op in extra:
                    lines.append(
                        f"- {op.get('id', '?')} `{op.get('kind', '?')}` "
                        f"{op.get('label', '')} · {op.get('status', '?')}"
                    )
        lines.append("")
    lines.extend(["## Case summary", ""])
    for case in data.get("cases", []):
        owner = f" · owner {case['owner']}" if case.get("owner") else ""
        history = " → ".join(case.get("history", []))
        lines.append(f"- {case.get('case', '—')} · {case.get('status', '?')} · {history}{owner}")
        for failure in case.get("failures", []):
            lines.append(
                f"  - {failure.get('step', '?')} / {failure.get('operation', '?')} · "
                f"{failure.get('kind', '?')} at {failure.get('source', '?')} · "
                f"[evidence]({failure.get('evidence', 'events.jsonl')})"
            )
    if not data.get("cases"):
        lines.append("No cases recorded. Inspect pytest collection and process exit codes.")
    lines.append("")
    return "\n".join(lines)


def render(out: Path, data: dict):
    save_json(out / "run.json", data)
    heading = "Passed" if data["ok"] else "Review required"
    lines = [f"# {heading}", "", f"Attempts: {len(data['attempts'])}", ""]
    for case in data["cases"]:
        lines.append(f"- {case['case']} · {case['status']} · {' → '.join(case['history'])}")
        for error in case["failures"]:
            detail = (
                f"  - {error['step']} / {error['operation']} · {error['kind']} at {error['source']}"
            )
            if error.get("error_category"):
                detail += f" · {error['error_category']}"
            lines.append(detail + f" · [evidence]({error['evidence']})")
    if not data["cases"]:
        lines.append("No cases recorded. Inspect pytest collection and process exit codes.")
    lines.extend(["", f"pytest exits: {data['exits']}", ""])
    (out / "summary.md").write_text("\n".join(lines), encoding="utf-8")
    (out / "execution.md").write_text(execution_markdown(data), encoding="utf-8")
    template = (WEB / "report.html").read_text(encoding="utf-8")
    # Avoid untrusted case labels closing the inert JSON script element.
    encoded = json.dumps(data, ensure_ascii=True).replace("<", r"\u003c")
    (out / "index.html").write_text(template.replace("{{data}}", encoded), encoding="utf-8")


def publish_latest(out: Path, kind: str, keep: int = 5):
    """Point ``latest/`` at this report and prune older sibling reports."""
    if not re.fullmatch(r"[a-z]+", kind):
        raise ValueError("Report kind must be a lowercase word")
    if not 1 <= keep <= 100:
        raise ValueError("Report retention must be between 1 and 100")
    out = Path(out).resolve()
    parent = out.parent
    latest = parent / "latest"
    if latest.exists():
        shutil.rmtree(latest)
    latest.mkdir(parents=True)
    report = out.name
    target = html.escape(f"../{report}/index.html", quote=True)
    links = [
        f'<a href="../{html.escape(report)}/index.html">index.html</a>',
        f'<a href="../{html.escape(report)}/execution.md">execution.md</a>',
    ]
    if (out / "summary.md").is_file():
        links.append(f'<a href="../{html.escape(report)}/summary.md">summary.md</a>')
    if (out / "progress.md").is_file():
        links.append(f'<a href="../{html.escape(report)}/progress.md">progress.md</a>')
    (latest / "index.html").write_text(
        "<!doctype html><html lang='en'><meta charset='utf-8'>"
        f"<meta http-equiv='refresh' content='0; url={target}'>"
        f"<title>Latest report</title><p>Latest report: {links[0]}</p>"
        f"<p>{' · '.join(links)}</p></html>",
        encoding="utf-8",
    )
    save_json(
        latest / "pointer.json",
        {
            "kind": kind,
            "report": report,
            "updated": datetime.now(UTC).isoformat(timespec="seconds"),
        },
    )
    for name in ("summary.md", "progress.md", "execution.md"):
        source = out / name
        if source.is_file():
            shutil.copyfile(source, latest / name)
    pattern = re.compile(rf"^{re.escape(kind)}-\d{{8}}-\d{{6}}-[0-9a-f]{{6}}$")
    siblings = sorted(
        (item for item in parent.iterdir() if item.is_dir() and pattern.fullmatch(item.name)),
        key=lambda item: item.name,
        reverse=True,
    )
    keep_names = {item.name for item in siblings[:keep]}
    keep_names.add(report)
    removed = []
    for item in siblings:
        if item.name in keep_names or item.resolve() == out:
            continue
        shutil.rmtree(item)
        removed.append(item.name)
    return {"latest": latest, "removed": removed}
