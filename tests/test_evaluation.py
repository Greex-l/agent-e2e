import json

import pytest

from agent_e2e.cli import main
from agent_e2e.evaluation import evaluate_provider, load_queries, quality_gate, write_report
from agent_e2e.knowledge import FakeKnowledgeProvider


def test_golden_retrieval_evaluation_metrics_and_gate_with_local_notes(tmp_path):
    notes = tmp_path / "notes.json"
    notes.write_text(
        json.dumps(
            [
                {
                    "file": "offers.md",
                    "line": 2,
                    "end": 3,
                    "page_id": "KB-101",
                    "text": "PAPER10 keeps the discount total at $36.00.",
                },
                {
                    "file": "cleanup.md",
                    "line": 2,
                    "end": 3,
                    "page_id": "KB-102",
                    "text": "Delete the owned basket and verify 404.",
                },
            ]
        ),
        encoding="utf-8",
    )
    provider = FakeKnowledgeProvider(json_file=notes)
    report = evaluate_provider(
        provider,
        [
            {"query": "PAPER10 total", "expected": ["KB-101"]},
            {"query": "owned basket 404", "expected": ["KB-102"]},
        ],
        3,
    )
    assert report["metrics"]["top1"] == 1.0
    gate = quality_gate(report, min_hit_at_k=1.0, min_mrr=1.0, max_blocked=0)
    assert gate["ok"]
    paths = write_report(report, gate, tmp_path / "out")
    payload = json.loads(paths["json"].read_text(encoding="utf-8"))
    assert payload["quality_gate"]["ok"] and paths["html"].is_file()


def test_evaluation_cli_runs_synthetic_golden_set(tmp_path, capsys):
    assert main(["retrieval-eval", "--out", str(tmp_path)]) == 0
    output = capsys.readouterr().out
    assert "Retrieval evaluation" in output
    assert (tmp_path / "retrieval-eval.json").is_file()


def test_evaluation_rejects_bad_query_set_and_gate_thresholds(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps([{"query": "x", "expected": []}]), encoding="utf-8")
    with pytest.raises(ValueError):
        load_queries(bad)
    with pytest.raises(ValueError):
        quality_gate({"metrics": {"hit_at_k": 0, "mrr": 0, "blocked": 0}}, min_mrr=2)
