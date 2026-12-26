"""Reproducible golden-query evaluation for any KnowledgeProvider route."""

import html
import json
from pathlib import Path
from typing import Any

from .knowledge import KnowledgeUnavailable, normalize_hit

DEFAULT_QUERIES = [
    {"query": "discount total PAPER10", "expected": ["KB-101"]},
    {"query": "cleanup owned basket verify 404", "expected": ["KB-102"]},
    {"query": "create draft studio workspace", "expected": ["KB-103"]},
    {"query": "pagination duplicate rows", "expected": ["KB-104"]},
    {"query": "returns policy within 30 days", "expected": ["KB-105"]},
]


def load_queries(path: Path | None = None) -> list[dict[str, Any]]:
    if path is None:
        return [dict(item) for item in DEFAULT_QUERIES]
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("Retrieval evaluation queries are unreadable JSON") from exc
    if isinstance(value, dict):
        value = value.get("queries")
    if not isinstance(value, list):
        raise ValueError("Retrieval evaluation queries must be a list")
    rows = []
    for item in value:
        if not isinstance(item, dict):
            raise ValueError("Retrieval evaluation query must be an object")
        query = item.get("query")
        expected = item.get("expected")
        if (
            not isinstance(query, str)
            or not query.strip()
            or not isinstance(expected, list)
            or not expected
            or any(not isinstance(value, str) or not value.strip() for value in expected)
        ):
            raise ValueError("Each retrieval query needs text and expected references")
        rows.append({"query": query.strip(), "expected": [value.strip() for value in expected]})
    if not rows:
        raise ValueError("Retrieval evaluation query set is empty")
    return rows


def _references(hit) -> set[str]:
    values = {hit.file, hit.reference, f"{hit.file}#L{hit.line}-L{hit.end}"}
    for key in ("page_id", "title"):
        value = hit.metadata.get(key)
        if value:
            values.add(str(value))
    return values


def evaluate_provider(provider, queries: list[dict[str, Any]], limit: int = 5) -> dict[str, Any]:
    if type(limit) is not int or not 1 <= limit <= 20:
        raise ValueError("Retrieval evaluation limit must be between 1 and 20")
    rows = []
    for item in queries:
        expected = set(item["expected"])
        status = "ok"
        note = ""
        try:
            hits = [normalize_hit(hit) for hit in provider.search(item["query"], limit)]
        except KnowledgeUnavailable as exc:
            hits = []
            status = "blocked"
            note = str(exc)[:160]
        except Exception as exc:
            hits = []
            status = "blocked"
            note = type(exc).__name__
        rank = next(
            (position for position, hit in enumerate(hits, 1) if _references(hit) & expected),
            None,
        )
        rows.append(
            {
                "query": item["query"],
                "expected": sorted(expected),
                "rank": rank,
                "top1": rank == 1,
                "hit_at_k": rank is not None and rank <= limit,
                "mrr": round(1.0 / rank, 6) if rank else 0.0,
                "status": status,
                "note": note,
                "hits": [hit.to_dict(text_limit=240) for hit in hits],
            }
        )
    total = max(1, len(rows))
    blocked = sum(row["status"] == "blocked" for row in rows)
    report = {
        "schema": 1,
        "mode": str(getattr(provider, "mode", "unknown")),
        "model": str(getattr(provider, "model", "")),
        "limit": limit,
        "queries": rows,
        "metrics": {
            "queries": len(rows),
            "top1": round(sum(row["top1"] for row in rows) / total, 6),
            "hit_at_k": round(sum(row["hit_at_k"] for row in rows) / total, 6),
            "mrr": round(sum(row["mrr"] for row in rows) / total, 6),
            "blocked": blocked,
        },
        "retrieval": getattr(provider, "last_report", {}),
    }
    return report


def quality_gate(
    report: dict[str, Any], *, min_hit_at_k: float = 0.0, min_mrr: float = 0.0, max_blocked: int = 0
) -> dict[str, Any]:
    for value, name in ((min_hit_at_k, "min_hit_at_k"), (min_mrr, "min_mrr")):
        if not 0.0 <= value <= 1.0:
            raise ValueError(f"{name} must be between 0 and 1")
    if type(max_blocked) is not int or max_blocked < 0:
        raise ValueError("max_blocked must be a non-negative integer")
    metrics = report["metrics"]
    reasons = []
    if metrics["hit_at_k"] < min_hit_at_k:
        reasons.append("hit_at_k-below-threshold")
    if metrics["mrr"] < min_mrr:
        reasons.append("mrr-below-threshold")
    if metrics["blocked"] > max_blocked:
        reasons.append("blocked-queries-exceeded")
    return {
        "ok": not reasons,
        "reasons": reasons,
        "thresholds": {
            "min_hit_at_k": min_hit_at_k,
            "min_mrr": min_mrr,
            "max_blocked": max_blocked,
        },
    }


def write_report(report: dict[str, Any], gate: dict[str, Any], out: Path) -> dict[str, Path]:
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / "retrieval-eval.json"
    payload = {**report, "quality_gate": gate}
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    metrics = report["metrics"]
    lines = [
        "# Retrieval evaluation",
        "",
        f"Mode: {report['mode']} · model: {report['model'] or 'none'} · limit: {report['limit']}",
        "",
        "| Queries | Top-1 | Hit@K | MRR | Blocked | Gate |",
        "| ---: | ---: | ---: | ---: | ---: | --- |",
        f"| {metrics['queries']} | {metrics['top1']} | {metrics['hit_at_k']} | {metrics['mrr']} "
        f"| {metrics['blocked']} | {'PASS' if gate['ok'] else 'BLOCKED'} |",
        "",
        "| Query | Expected | Rank | Status |",
        "| --- | --- | ---: | --- |",
    ]
    for row in report["queries"]:
        lines.append(
            f"| {row['query']} | {', '.join(row['expected'])} | "
            f"{row['rank'] or '—'} | {row['status']} |"
        )
    markdown_path = out / "report.md"
    markdown_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    rows = "".join(
        f"<tr><td>{html.escape(row['query'])}</td>"
        f"<td>{html.escape(', '.join(row['expected']))}</td>"
        f"<td>{row['rank'] or '—'}</td><td>{html.escape(row['status'])}</td></tr>"
        for row in report["queries"]
    )
    html_path = out / "index.html"
    html_path.write_text(
        "<!doctype html><html lang='en'><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Retrieval evaluation</title>"
        "<style>body{font:16px/1.5 system-ui;margin:6vh auto;width:min(92%,980px);"
        "background:#f1f5f4;color:#17343a}table{border-collapse:collapse;width:100%;"
        "background:#fff;margin:18px 0}th,td{border:1px solid #d5dfdf;padding:8px;text-align:left}"
        "th{background:#e7efed}</style>"
        "<h1>Retrieval evaluation</h1>"
        f"<p>Mode {html.escape(report['mode'])} · Top-1 {metrics['top1']} · "
        f"Hit@K {metrics['hit_at_k']} · MRR {metrics['mrr']} · "
        f"Gate {'PASS' if gate['ok'] else 'BLOCKED'}</p>"
        "<table><tr><th>Query</th><th>Expected</th><th>Rank</th><th>Status</th></tr>"
        f"{rows}</table></html>",
        encoding="utf-8",
    )
    return {"json": json_path, "markdown": markdown_path, "html": html_path}
