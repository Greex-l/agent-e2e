import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from uuid import uuid4

import pytest

from agent_e2e.author import prompt
from agent_e2e.cli import main
from agent_e2e.knowledge import (
    BlockedKnowledge,
    FakeKnowledgeProvider,
    KnowledgeRouter,
    KnowledgeUnavailable,
    LexicalBase,
    LiveKnowledge,
    SearchHit,
    build_knowledge_provider,
    normalize_hit,
    retrieval_report,
)
from agent_e2e.maintenance import diagnosis
from agent_e2e.providers import OpenAICompatible
from agent_e2e.remote_index import EmbeddingLibrary
from agent_e2e.retrieval import Library
from agent_e2e.shards import prepare


def _server(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    worker = Thread(target=server.serve_forever, args=(0.02,), daemon=True)
    worker.start()
    return server, worker


def _write_notes(root):
    root.mkdir(parents=True)
    (root / "offers.md").write_text(
        "# Offers\n\n## Receipt\nPAPER10 keeps the total at $36.00.\n", encoding="utf-8"
    )
    (root / "cleanup.md").write_text(
        "# Cleanup\n\n## Basket\nDelete the owned basket after a test.\n", encoding="utf-8"
    )
    return root


def test_search_hit_contract_legacy_dict_and_redaction():
    hit = normalize_hit(
        {
            "file": "notes.md",
            "line": 3,
            "text": "Keep the total at $36.00.",
            "bm25": 1.25,
            "url": "https://private.invalid/page",
            "token": "hidden-token",
        }
    )
    assert hit.file == "notes.md" and hit.line == hit.end == 3
    assert hit.source == "lexical" and hit.retrieval_route == "lexical"
    assert hit["file"] == "notes.md" and hit["text"].endswith("$36.00.")
    assert hit.get("bm25") == 1.25 and hit.reference == "notes.md#L3"
    data = hit.to_dict()
    assert data["fingerprint"] == hit.fingerprint and data["metadata"]["bm25"] == 1.25
    dumped = json.dumps(data)
    assert "private.invalid" not in dumped and "hidden-token" not in dumped
    guarded = SearchHit(
        file="a.md",
        line=1,
        end=2,
        text="text",
        metadata={"url": "https://x.invalid", "headers": {"Authorization": "Bearer secret"}},
    )
    assert "url" not in guarded.metadata and "headers" not in guarded.metadata

    payload = json.loads(prompt("discount total", "snapshot", [hit]))
    source = payload["sources"][0]
    assert source["ref"] == "notes.md#L3" and source["source"] == "lexical"
    assert source["retrieval_route"] == "lexical" and source["fingerprint"] == hit.fingerprint
    assert "private.invalid" not in json.dumps(payload)
    report = retrieval_report(None, [hit])
    assert report["status"] == "ok" and report["mode"] == "lexical"
    assert report["hits"][0]["file"] == "notes.md"


def test_lexical_provider_is_offline_and_cited(tmp_path):
    notes = _write_notes(tmp_path / "notes")
    provider = build_knowledge_provider(mode="lexical", root=notes)
    hits = provider.search("discount total $36", 3)
    assert hits and all(hit.source == "lexical" for hit in hits)
    top = hits[0]
    assert top.file == "offers.md" and top.line <= top.end
    assert top["bm25"] > 0 and top.metadata["routes"] == ["lexical"]
    report = provider.last_report
    assert report["status"] == "ok" and report["routes"] == ["lexical"]
    assert report["hits"][0]["retrieval_route"] == "lexical"


def test_embedding_and_remote_rerank_routes(tmp_path, monkeypatch):
    token = uuid4().hex
    seen = {"embeddings": [], "rerank": []}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen["embeddings" if self.path.endswith("/embeddings") else "rerank"].append(
                (self.path, self.headers.get("Authorization"), body)
            )
            if self.path.endswith("/embeddings"):
                texts = body["input"]
                data = [
                    {
                        "index": index,
                        "embedding": [1.0, 0.0]
                        if ("basket" in text.lower() or "cleanup" in text.lower())
                        else [0.0, 1.0],
                    }
                    for index, text in enumerate(texts)
                ]
                payload = {"data": data}
            else:
                count = len(body["documents"])
                payload = {
                    "results": [
                        {"index": index, "relevance_score": 1.0 / (index + 1)}
                        for index in reversed(range(count))
                    ]
                }
            encoded = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def log_message(self, *_):
            pass

    server, worker = _server(Handler)
    try:
        origin = f"http://127.0.0.1:{server.server_port}/v1"
        notes = _write_notes(tmp_path / "notes")
        client = OpenAICompatible(origin, token, timeout=3)
        index = EmbeddingLibrary.build(notes, client, "embed-demo", batch_size=1)
        db = tmp_path / "embed.npz"
        index.save(db)
        monkeypatch.setenv("AE_EMBEDDING_URL", origin)
        monkeypatch.setenv("AE_EMBEDDING_MODEL", "embed-demo")
        monkeypatch.setenv("AE_EMBEDDING_API_KEY", token)
        monkeypatch.setenv("AE_RERANK_URL", origin)
        monkeypatch.setenv("AE_RERANK_MODEL", "rerank-demo")
        monkeypatch.setenv("AE_RERANK_API_KEY", token)

        provider = build_knowledge_provider(mode="embedding", db=db)
        hits = provider.search("cleanup basket", 2)
        assert hits and all(hit.source == "embedding" for hit in hits)
        assert all(hit.retrieval_route == "lexical+embedding" for hit in hits)
        assert hits[0].file == "cleanup.md"
        assert provider.last_report["routes"] == ["lexical", "embedding"]
        assert provider.last_report["model"] == "embed-demo"
        assert any(item[0].endswith("/embeddings") for item in seen["embeddings"])
        assert token not in json.dumps(provider.last_report)

        reranked = build_knowledge_provider(mode="embedding", db=db, rerank=True)
        results = reranked.search("cleanup basket", 2)
        assert results and all(hit.source == "rerank" for hit in results)
        assert all(hit.retrieval_route.endswith("+rerank") for hit in results)
        assert all(hit.metadata["reranked"] is True for hit in results)
        assert reranked.last_report["rerank"] is True
        assert reranked.last_report["rerank_applied"] is True
        assert reranked.last_report["rerank_model"] == "rerank-demo"
        assert "rerank" in reranked.last_report["routes"]
        assert any(item[0].endswith("/rerank") for item in seen["rerank"])
        assert token not in json.dumps(reranked.last_report)
    finally:
        server.shutdown()
        worker.join()


def test_remote_failures_block_or_mark_fallback(tmp_path, monkeypatch):
    class Failing(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(500)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *_):
            pass

    server, worker = _server(Failing)
    try:
        origin = f"http://127.0.0.1:{server.server_port}/v1"
        monkeypatch.setenv("AE_RERANK_URL", origin)
        monkeypatch.setenv("AE_RERANK_MODEL", "rerank-demo")
        blocked = build_knowledge_provider(mode="lexical", rerank=True)
        with pytest.raises(KnowledgeUnavailable, match="Reranker blocked"):
            blocked.search("discount total")
        assert blocked.last_report["status"] == "blocked"
        assert blocked.last_report["fallback"] is None
        assert blocked.last_report["note"] == "RuntimeError"

        fallback = build_knowledge_provider(mode="lexical", rerank=True, allow_fallback=True)
        hits = fallback.search("discount total")
        assert hits and all("+fallback" in hit.retrieval_route for hit in hits)
        assert all("rerank:RuntimeError" == hit.metadata["fallback"] for hit in hits)
        assert fallback.last_report["status"] == "fallback"
        assert fallback.last_report["fallback"]["route"] == "rerank"

        class FakeClient:
            def embeddings(self, texts, model):
                return [[1.0, 0.0] if "basket" in text.lower() else [0.0, 1.0] for text in texts]

        notes = _write_notes(tmp_path / "notes")
        index = EmbeddingLibrary.build(notes, FakeClient(), "embed-demo")
        db = tmp_path / "embed.npz"
        index.save(db)
        monkeypatch.setenv("AE_EMBEDDING_URL", origin)
        monkeypatch.setenv("AE_EMBEDDING_MODEL", "embed-demo")
        blocked_embedding = build_knowledge_provider(mode="embedding", db=db)
        with pytest.raises(KnowledgeUnavailable, match="blocked"):
            blocked_embedding.search("cleanup basket")
        assert blocked_embedding.last_report["status"] == "blocked"
        recovered = build_knowledge_provider(mode="embedding", db=db, allow_fallback=True)
        lexical_hits = recovered.search("cleanup basket")
        assert lexical_hits and lexical_hits[0].source == "lexical"
        assert recovered.last_report["status"] == "fallback"
        assert recovered.last_report["fallback"]["route"] == "base"
        assert recovered.last_report["routes"] == ["lexical"]

        monkeypatch.delenv("AE_RERANK_URL", raising=False)
        monkeypatch.delenv("AE_RERANK_MODEL", raising=False)
        with pytest.raises(KnowledgeUnavailable, match="AE_RERANK_URL"):
            build_knowledge_provider(mode="lexical", rerank=True)
        assert main(["search", "discount", "--rerank"]) == 2
    finally:
        server.shutdown()
        worker.join()


def test_fake_provider_live_page_index_lag_rerank_and_outage(tmp_path):
    notes = tmp_path / "notes.json"
    notes.write_text(
        json.dumps(
            [
                {
                    "file": "offers.md",
                    "line": 4,
                    "end": 8,
                    "section": "Offer",
                    "text": "PAPER10 keeps the receipt total at $36.00.",
                },
                {
                    "file": "fresh.md",
                    "line": 2,
                    "end": 6,
                    "page_id": "KB-9",
                    "title": "Fresh returns",
                    "space": "STUDIO",
                    "section": "Returns policy",
                    "text": "Returns policy within 30 days receipt.",
                },
            ]
        ),
        encoding="utf-8",
    )
    live_pages = [
        {
            "page_id": "KB-9",
            "title": "Fresh returns",
            "space": "STUDIO",
            "file": "fresh.md",
            "line": 2,
            "end": 6,
            "section": "Returns policy",
            "text": "Returns policy within 30 days receipt.",
        }
    ]
    lagging = FakeKnowledgeProvider(json_file=notes, lagging_pages=["KB-9"])
    assert lagging.search("returns policy 30 days") == []
    assert (
        FakeKnowledgeProvider(json_file=notes, lagging_pages=["KB-9"]).search("PAPER10")[0].file
        == "offers.md"
    )

    provider = FakeKnowledgeProvider(
        json_file=notes, live_pages=live_pages, lagging_pages=["KB-9"], rerank=True
    )
    hits = provider.search("returns policy receipt", 3)
    assert hits and hits[0].file == "fresh.md" and hits[0].line == 2
    assert hits[0].source == "rerank"
    assert hits[0].metadata["page_id"] == "KB-9"
    assert provider.last_report["routes"] == ["lexical", "live", "rerank"]
    assert "kb://" not in json.dumps(provider.last_report)

    markdown = _write_notes(tmp_path / "md")
    local = FakeKnowledgeProvider(markdown=markdown)
    assert local.search("discount total")[0].file == "offers.md"
    unreachable = FakeKnowledgeProvider(markdown=markdown, unreachable=True)
    with pytest.raises(KnowledgeUnavailable, match="unreachable"):
        unreachable.search("discount")
    assert unreachable.last_report["status"] == "blocked"

    live_down = KnowledgeRouter(
        LexicalBase(Library.build(markdown)),
        live=LiveKnowledge({}, {}, reachable=False),
        mode="hybrid",
    )
    hits = live_down.search("discount total")
    assert hits and live_down.last_report["status"] == "fallback"
    assert live_down.last_report["fallback"]["route"] == "live"


def test_diagnosis_uses_same_provider_and_reports_retrieval(tmp_path):
    cases = prepare(None, tmp_path / "suite", 0)
    case = next(item for item in cases if item.key == "PRINT-01")
    row = {
        "reason": "locator-review",
        "history": ["failed"],
        "failures": [
            {
                "attempt": 1,
                "id": "op-001",
                "kind": "click",
                "label": "Add one print",
                "source": "test_offer.py:8",
                "error": "TimeoutError",
                "error_category": "timeout",
                "step": "choose",
            }
        ],
        "folder": "wave-01/shard-001",
        "status": "failed",
        "signals": {"requestfailed": 0, "server_error": 0, "pageerror": 0},
    }
    provider = build_knowledge_provider(mode="lexical")
    packet = diagnosis(row, case, tmp_path, provider)
    retrieval = packet["retrieval"]
    assert retrieval["mode"] == "lexical" and retrieval["status"] == "ok"
    assert retrieval["routes"] == ["lexical"]
    assert retrieval["hits"] and retrieval["hits"][0]["file"].endswith(".md")
    assert packet["sources"][0]["file"] == retrieval["hits"][0]["file"]
    assert "url" not in json.dumps(packet["sources"])
    assert packet["diagnosis"]["category"] == "locator drift"
    assert packet["diagnosis"]["repair_policy"] == "allow-locator-candidate"

    blocked = diagnosis(row, case, tmp_path, BlockedKnowledge("Set AE_RERANK_URL"))
    assert blocked["retrieval"]["status"] == "blocked"
    assert blocked["sources"] == []
    assert blocked["diagnosis"]["category"] == "locator drift"

    disabled = diagnosis(row, case, tmp_path, None)
    assert disabled["retrieval"]["status"] == "disabled"


def test_search_cli_uses_unified_provider_and_hybrid_live(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("AE_RERANK_URL", raising=False)
    notes = _write_notes(tmp_path / "notes")
    assert main(["search", "discount total", "--knowledge-root", str(notes)]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert rows and rows[0]["file"] == "offers.md"
    assert rows[0]["retrieval_route"] == "lexical" and rows[0]["source"] == "lexical"
    assert "url" not in json.dumps(rows)

    assert (
        main(["search", "returns policy within 30 days receipt", "--knowledge-mode", "hybrid"]) == 0
    )
    hybrid = json.loads(capsys.readouterr().out)
    assert any(row["source"] == "live" and row["file"] == "returns-policy.md" for row in hybrid)
    assert all(row["line"] <= row["end"] for row in hybrid)
