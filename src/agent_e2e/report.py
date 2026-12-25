"""Portable, local reports. The HTML uses no external scripts or fonts."""

import json
from pathlib import Path

from .app import WEB


def save_json(path: Path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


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
    template = (WEB / "report.html").read_text(encoding="utf-8")
    # Avoid untrusted case labels closing the inert JSON script element.
    encoded = json.dumps(data, ensure_ascii=True).replace("<", r"\u003c")
    (out / "index.html").write_text(template.replace("{{data}}", encoded), encoding="utf-8")
