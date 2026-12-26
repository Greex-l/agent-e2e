"""Aggregate wave history without copying browser media between shards."""

import json
import os
from collections import Counter
from datetime import UTC, datetime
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
        retrieval = item.get("retrieval") or {}
        routes = "+".join(retrieval.get("routes") or []) or "none"
        refs = ", ".join(item.get("references") or []) or "none"
        diagnosis = item.get("diagnosis") or {}
        category = diagnosis.get("category") or "unknown"
        policy = diagnosis.get("repair_policy") or "suspend-issue"
        lines.append(
            f"- {item['id']} · {item['status']} · {item['reason']} · {item['result']} "
            f"· diagnosis {category} ({policy}) "
            f"· retrieval {retrieval.get('status', 'disabled')}/{retrieval.get('mode', 'none')} "
            f"({routes}) · refs {refs} · [evidence]({item['folder']}/brief.json)"
        )
    atomic(root / "progress.md", "\n".join(lines) + "\n")
    data = json.dumps(state, ensure_ascii=True).replace("<", r"\u003c")
    atomic(
        root / "index.html",
        (WEB / "maintenance.html").read_text(encoding="utf-8").replace("{{payload}}", data),
    )


def _relative_report(target: Path, root: Path) -> str:
    try:
        relative = os.path.relpath(
            (Path(root) / "maintenance.json").resolve(), target.parent.resolve()
        )
    except ValueError:
        relative = f"{Path(root).name}/maintenance.json"
    relative = relative.replace("\\", "/")
    if (
        relative.startswith("../")
        or relative == ".."
        or relative.startswith("/")
        or ":" in relative
    ):
        relative = f"{Path(root).name}/maintenance.json"
    return relative


def write_child_manifest(path: Path, state: dict, root: Path, *, commit: str, feature: str = ""):
    """Write the count-only child manifest consumed by the parent aggregate."""
    summary = state.get("summary") or {}
    final = summary.get("final") or {}
    counts = {key: int(final.get(key, 0)) for key in ("passed", "failed", "blocked", "unstable")}
    cleanup = {
        "verified": int(summary.get("cleanup_verified", 0)),
        "unknown": int(summary.get("cleanup_unknown", 0)),
        "failed": int(summary.get("cleanup_failed", 0)),
    }
    if cleanup["failed"]:
        cleanup_status = "failed"
    elif cleanup["unknown"]:
        cleanup_status = "unknown"
    elif cleanup["verified"]:
        cleanup_status = "verified"
    else:
        cleanup_status = "none"
    cleanup["status"] = cleanup_status
    manifest = {
        "schema": 1,
        "commit": str(commit).strip()[:64],
        "feature": str(feature).strip()[:80],
        "status": str(state.get("status") or "running"),
        "total": sum(counts.values()),
        **counts,
        "cleanup": cleanup,
        "cleanup_status": cleanup_status,
        "report": _relative_report(Path(path), root),
        "updated": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    atomic(Path(path), json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    return manifest
