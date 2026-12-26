import io
import json
from pathlib import Path

from agent_e2e.cli import parse_args
from agent_e2e.mcp_server import McpReportServer, handle_message, run_stdio


def _write_report(tmp_path):
    root = tmp_path / "maintenance"
    review = root / "review-0001"
    review.mkdir(parents=True)
    report = {
        "schema": 1,
        "status": "blocked",
        "goal": 3,
        "streak": 0,
        "total": 2,
        "summary": {
            "issues": 2,
            "repaired": 0,
            "suspended": 1,
            "cleanup_verified": 2,
            "cleanup_unknown": 0,
            "cleanup_failed": 0,
        },
        "waves": [
            {
                "ok": False,
                "cases": [
                    {
                        "id": "PRINT-01",
                        "title": "Apply a studio discount",
                        "feature": "checkout",
                        "status": "unstable",
                        "history": ["failed", "passed"],
                        "reason": "locator-review",
                        "failures": [{"kind": "click", "error": "TimeoutError"}],
                        "cleanup": "verified",
                    },
                    {
                        "id": "PRINT-02",
                        "title": "Check total",
                        "feature": "checkout",
                        "status": "failed",
                        "history": ["failed"],
                        "reason": "product-review",
                        "failures": [{"kind": "check_text", "error": "AssertionError"}],
                        "cleanup": "verified",
                    },
                ],
            }
        ],
        "issues": [
            {
                "id": "PRINT-01",
                "feature": "checkout",
                "wave": "wave-01",
                "folder": "review-0001",
                "reason": "locator-review",
                "status": "unstable",
                "result": "review",
                "references": ["offers.md#L12"],
                "retrieval": {"mode": "lexical", "status": "ok", "routes": ["lexical"]},
                "diagnosis": {
                    "category": "locator drift",
                    "confidence": 0.9,
                    "first_failure": "click · Add one print",
                    "evidence": [],
                    "repair_policy": "allow-locator-candidate",
                },
                "attempts": [],
            },
            {
                "id": "PRINT-02",
                "feature": "checkout",
                "folder": "review-0002",
                "reason": "product-review",
                "status": "failed",
                "result": "suspended",
                "references": [],
                "diagnosis": {
                    "category": "product regression",
                    "confidence": 0.8,
                    "first_failure": "check_text · Total · AssertionError",
                    "evidence": [],
                    "repair_policy": "keep-red-forbid-assertion-edit",
                },
            },
        ],
    }
    (root / "maintenance.json").write_text(json.dumps(report), encoding="utf-8")
    brief = {
        "case": "PRINT-01",
        "category": "locator-review",
        "history": ["failed", "passed"],
        "plan": {
            "id": "PRINT-01",
            "title": "Apply a studio discount",
            "steps": [{"id": "choose", "text": "Add one print"}],
        },
        "failures": [
            {
                "attempt": 1,
                "kind": "click",
                "label": "Add one print",
                "source": "test_offer.py:8",
                "status": "failed",
                "error": "TimeoutError",
                "error_category": "timeout",
                "after": "case-001/op-002-after.png",
            }
        ],
        "outline": [{"tag": "button", "testid": "buy-print"}],
        "sources": [
            {
                "file": "offers.md",
                "line": 12,
                "end": 16,
                "section": "Offer button",
                "text": "Use the buy-print test id.",
                "fingerprint": "abc123",
                "score": 1.2,
                "retrieval_route": "lexical",
                "metadata": {
                    "url": "http://example.invalid/secret",
                    "api_key": "should-not-leak",
                },
            }
        ],
        "diagnosis": {
            "category": "locator drift",
            "confidence": 0.9,
            "first_failure": "click · Add one print",
            "evidence": [],
            "repair_policy": "allow-locator-candidate",
        },
        "retrieval": {"mode": "lexical", "status": "ok", "routes": ["lexical"]},
    }
    (review / "brief.json").write_text(json.dumps(brief), encoding="utf-8")
    return root


def _payload(response):
    return json.loads(response["result"]["content"][0]["text"])


def test_mcp_protocol_summary_cases_and_evidence(tmp_path):
    root = _write_report(tmp_path)
    server = McpReportServer(report=root)

    init = handle_message(server, {"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert init["result"]["protocolVersion"] == "2024-11-05"
    assert init["result"]["serverInfo"]["name"] == "agent-e2e-readonly"
    assert init["result"]["capabilities"]["tools"]["listChanged"] is False
    assert handle_message(server, {"jsonrpc": "2.0", "method": "notifications/initialized"}) is None

    listed = handle_message(server, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    names = {tool["name"] for tool in listed["result"]["tools"]}
    assert names == {
        "get_run_summary",
        "list_unstable_cases",
        "get_case_evidence",
        "search_knowledge",
    }

    summary = _payload(
        handle_message(
            server,
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "get_run_summary", "arguments": {}},
            },
        )
    )
    assert summary["kind"] == "maintenance"
    assert summary["status"] == "blocked"
    assert summary["counts"] == {"passed": 0, "failed": 1, "blocked": 0, "unstable": 1}
    assert summary["unresolved"] == 2

    queue = _payload(
        handle_message(
            server,
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "list_unstable_cases", "arguments": {"limit": 1}},
            },
        )
    )
    assert queue["total"] == 2 and queue["returned"] == 1
    assert queue["cases"][0]["case"] == "PRINT-01"
    assert queue["cases"][0]["diagnosis"]["category"] == "locator drift"

    evidence = _payload(
        handle_message(
            server,
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {"name": "get_case_evidence", "arguments": {"case": "PRINT-01"}},
            },
        )
    )
    assert evidence["case"] == "PRINT-01"
    assert evidence["diagnosis"]["category"] == "locator drift"
    assert evidence["sources"][0]["file"] == "offers.md"
    assert evidence["sources"][0]["line"] == 12
    assert evidence["failures"][0]["error"] == "TimeoutError"
    assert evidence["plan"]["steps"][0]["id"] == "choose"
    assert "should-not-leak" not in json.dumps(evidence)
    assert "example.invalid" not in json.dumps(evidence)

    missing = handle_message(
        server,
        {
            "jsonrpc": "2.0",
            "id": 6,
            "method": "tools/call",
            "params": {"name": "get_case_evidence", "arguments": {"case": "NOPE"}},
        },
    )
    assert missing["result"]["isError"] is True

    unknown = handle_message(
        server,
        {
            "jsonrpc": "2.0",
            "id": 7,
            "method": "tools/call",
            "params": {"name": "write_test", "arguments": {}},
        },
    )
    assert unknown["error"]["code"] == -32602


def test_mcp_knowledge_search_and_blocked_provider(tmp_path):
    root = _write_report(tmp_path)
    notes = tmp_path / "notes"
    notes.mkdir()
    (notes / "cleanup.md").write_text(
        "# Cleanup\n\nBasket cleanup archives owned drafts before logout.\n",
        encoding="utf-8",
    )
    server = McpReportServer(report=root, knowledge_root=notes)
    response = handle_message(
        server,
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "search_knowledge",
                "arguments": {"query": "basket cleanup owned drafts", "limit": 3},
            },
        },
    )
    payload = _payload(response)
    assert payload["retrieval"]["status"] == "ok"
    assert payload["results"]
    hit = payload["results"][0]
    assert hit["file"] == "cleanup.md"
    assert hit["line"] >= 1 and hit["end"] >= hit["line"]
    assert hit["retrieval_route"] == "lexical"
    assert hit["fingerprint"]

    bad = handle_message(
        server,
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "search_knowledge",
                "arguments": {"query": "", "limit": 99},
            },
        },
    )
    assert bad["error"]["code"] == -32602

    blocked_server = McpReportServer(report=root, knowledge_mode="embedding")
    blocked = handle_message(
        blocked_server,
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "search_knowledge", "arguments": {"query": "cleanup"}},
        },
    )
    assert blocked["result"]["isError"] is True
    assert "Knowledge search unavailable" in blocked["result"]["content"][0]["text"]
    summary = handle_message(
        blocked_server,
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "get_run_summary", "arguments": {}},
        },
    )
    assert _payload(summary)["kind"] == "maintenance"


def test_mcp_stdio_smoke_and_cli_parse(tmp_path):
    root = _write_report(tmp_path)
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize"},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "get_run_summary", "arguments": {}},
        },
        "not-json",
    ]
    stdin = io.StringIO(
        "\n".join(item if isinstance(item, str) else json.dumps(item) for item in requests)
    )
    stdout = io.StringIO()
    assert run_stdio(report=root, stdin=stdin, stdout=stdout) == 0
    responses = [json.loads(line) for line in stdout.getvalue().splitlines()]
    assert [item["id"] for item in responses[:3]] == [1, 2, 3]
    assert responses[3]["error"]["code"] == -32700
    assert len(responses) == 4

    args = parse_args(["mcp-server", "--report", "artifacts/run", "--knowledge-mode", "lexical"])
    assert args.action == "mcp-server"
    assert args.report == Path("artifacts/run")
