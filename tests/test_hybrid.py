import json

import pytest

from agent_e2e.cli import main, parse_args
from agent_e2e.hybrid import EVAL_QUERIES, HybridIndex, LiveSearch, chunks, evaluate, write_eval


def test_chunks_keep_page_metadata_and_lagging_page():
    items = list(chunks())
    assert items and all(
        {"page_id", "title", "updated", "space", "file", "line", "end", "hierarchy", "fingerprint"}
        <= set(item)
        for item in items
    )
    assert all(item["line"] <= item["end"] for item in items)
    index = HybridIndex.build()
    assert set(index.pages) == {"KB-101", "KB-102", "KB-103", "KB-104", "KB-105", "KB-106"}
    assert "KB-105" not in index.page_best and "KB-105" in index.lagging
    assert all("KB-105" != item["page_id"] for item in index.chunks)


def test_live_cql_space_filter_and_unreachable():
    index = HybridIndex.build()
    pages, reachable, _note = index.live.cql_search(
        'type=page AND space=STUDIO AND text~"returns receipt"', 10
    )
    assert reachable and pages[0]["page_id"] == "KB-105"
    assert all(page["page_id"] != "KB-106" for page in pages)
    gallery, reachable, _note = index.live.cql_search(
        'type=page AND space=GALLERY AND text~"gallery tenant"', 10
    )
    assert reachable and gallery and gallery[0]["page_id"] == "KB-106"
    offline = LiveSearch(index.pages, reachable=False)
    assert offline.cql_search('space=STUDIO AND text~"draft"') == ([], False, "unreachable")


def test_hybrid_routes_cql_page_fallback_and_rerank():
    index = HybridIndex.build()
    fresh_query = "returns policy within 30 days receipt"
    vector_results, vector_meta = index.search(fresh_query, 5, no_cql=True)
    assert all(result["page_id"] != "KB-105" for result in vector_results)
    assert vector_meta["cql_used"] is False and vector_meta["cql_note"] == ""
    hybrid_results, hybrid_meta = index.search(fresh_query, 5)
    fresh = [result for result in hybrid_results if result["source"] == "cql_page"]
    assert fresh and fresh[0]["page_id"] == "KB-105" and fresh[0]["score"] is None
    assert hybrid_meta["cql_used"] is True

    ambiguous = "studio workspace tenant layout"
    vector_results, _ = index.search(ambiguous, 3, no_cql=True)
    hybrid_results, _ = index.search(ambiguous, 3)
    assert vector_results[0]["page_id"] == "KB-106"
    assert hybrid_results[0]["page_id"] == "KB-103"
    reranked, _ = index.search(ambiguous, 3, rerank=True)
    assert reranked and all(result["source"] == "rerank" for result in reranked)
    assert all(isinstance(result["score"], (int, float)) for result in reranked)

    offline = HybridIndex.build(reachable=False)
    results, meta = offline.search(fresh_query, 3)
    assert all(result["source"] != "cql_page" for result in results)
    assert meta["cql_used"] is False and meta["cql_note"] == "unreachable"


def test_rrf_fuses_two_rankings():
    fused = HybridIndex.rrf([0, 1, 2], [2, 0])
    assert fused[0][0] == 0 and fused[0][1] > fused[1][1]
    assert [item for item, _score in fused] == [0, 2, 1]


def test_ablation_is_deterministic_and_writes_reports(tmp_path):
    report = evaluate()
    assert report["corpus"] == {"pages": 6, "chunks": 9, "lagging": ["KB-105"]}
    assert set(report["variants"]) == {"vector", "hybrid", "hybrid+rerank"}
    assert len(report["queries"]) == len(EVAL_QUERIES)
    assert report["variants"]["vector"]["fresh_page_found"] == 0
    assert report["variants"]["hybrid"]["fresh_page_found"] == 1
    assert report["variants"]["hybrid"]["top1"] > report["variants"]["vector"]["top1"]
    assert report["variants"]["hybrid"]["top1"] > report["variants"]["hybrid+rerank"]["top1"]
    assert report == evaluate()
    paths = write_eval(report, tmp_path)
    assert json.loads(paths["json"].read_text(encoding="utf-8")) == report
    markdown = paths["markdown"].read_text(encoding="utf-8")
    assert "Hybrid retrieval ablation" in markdown and "| hybrid |" in markdown
    page = paths["html"].read_text(encoding="utf-8")
    assert "Hybrid retrieval ablation" in page and "<script" not in page


def test_hybrid_cli_search_and_eval(tmp_path, capsys):
    assert main(["hybrid-search", "returns policy within 30 days receipt", "--no-cql"]) == 0
    without_cql = json.loads(capsys.readouterr().out)
    assert all(result["source"] != "cql_page" for result in without_cql["results"])
    assert main(["hybrid-search", "returns policy within 30 days receipt"]) == 0
    with_cql = json.loads(capsys.readouterr().out)
    assert any(result["source"] == "cql_page" for result in with_cql["results"])
    assert main(["hybrid-eval", "--out", str(tmp_path)]) == 0
    assert (tmp_path / "report.md").is_file() and (tmp_path / "hybrid-eval.json").is_file()
    with pytest.raises(SystemExit):
        parse_args(["hybrid-search", "query", "--k", "11"])
