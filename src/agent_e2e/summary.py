"""Aggregate wave history without copying browser media between shards."""

import json
from collections import Counter
from pathlib import Path

from .app import WEB


def atomic(path: Path, payload: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(payload, encoding="utf-8")
    temp.replace(path)


def checkpoint(root: Path, state: dict, ci_summary: Path | None):
    waves = state["waves"]
    issues = state["issues"]
    rows = [r for w in waves for r in w["cases"]]
    summary = {
        k: state[k]
        for k in (
            "schema",
            "status",
            "goal",
            "streak",
            "workers",
            "repair_workers",
            "variant",
            "proposer",
            "seconds",
            "total",
        )
    }
    summary.update(
        waves=len(waves),
        issues=len(issues),
        repaired=sum(i["result"] == "verified" for i in issues),
        suspended=sum(i["result"] == "suspended" for i in issues),
        unstable=sum(i["status"] == "unstable" for i in issues),
        created=sum(r["created"] for r in rows),
        cleaned=sum(r["cleaned"] for r in rows),
        cleanup_verified=sum(r.get("cleanup") == "verified" for r in rows),
        cleanup_unknown=sum(r.get("cleanup") == "unknown" for r in rows),
        cleanup_failed=sum(r.get("cleanup") == "failed" for r in rows),
        final=dict(Counter(r["status"] for r in waves[-1]["cases"])) if waves else {},
    )
    state["summary"] = summary
    atomic(root / "maintenance.json", json.dumps(state, ensure_ascii=False, indent=2))
    if ci_summary:
        atomic(ci_summary, json.dumps(summary, indent=2))
    lines = [
        f"# Maintenance · {summary['status']}",
        "",
        f"Streak {state['streak']}/{state['goal']} · {state['total']} cases · {len(waves)} waves",
        "",
    ]
    for item in issues:
        lines.append(
            f"- {item['id']} · {item['status']} · {item['reason']} · {item['result']} "
            f"· [evidence]({item['folder']}/brief.json)"
        )
    atomic(root / "progress.md", "\n".join(lines) + "\n")
    data = json.dumps(state, ensure_ascii=True).replace("<", r"\u003c")
    atomic(
        root / "index.html",
        (WEB / "maintenance.html").read_text(encoding="utf-8").replace("{{payload}}", data),
    )
