"""Read-only MCP stdio server exposing report and knowledge queries to agents."""

import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any, TextIO

from .knowledge import (
    KnowledgeUnavailable,
    build_knowledge_provider,
    clean_metadata,
    normalize_hit,
    retrieval_report,
)

SERVER_NAME = "agent-e2e-readonly"
SERVER_VERSION = "0.1.0"
DEFAULT_PROTOCOL = "2024-11-05"
TEXT_LIMIT = 600


class ToolInputError(ValueError):
    """Invalid tool arguments or protocol parameters."""


class ToolRuntimeError(RuntimeError):
    """A tool failed while reading local report or knowledge data."""


def _bounded(value: Any, *, depth: int = 0, limit: int = TEXT_LIMIT) -> Any:
    value = clean_metadata(value)
    if depth > 4:
        return None
    if isinstance(value, str):
        return value[:limit]
    if isinstance(value, dict):
        return {
            str(key): _bounded(item, depth=depth + 1, limit=limit)
            for key, item in list(value.items())[:30]
        }
    if isinstance(value, (list, tuple)):
        return [_bounded(item, depth=depth + 1, limit=limit) for item in value[:30]]
    return value


def _safe_child(root: Path, relative: Any, filename: str) -> Path | None:
    if not isinstance(relative, str) or not relative.strip():
        return None
    if "\\" in relative or ":" in relative or relative.startswith("/"):
        return None
    candidate = (root / relative / filename).resolve()
    try:
        if not candidate.is_relative_to(root.resolve()):
            return None
    except OSError:
        return None
    return candidate if candidate.is_file() else None


def _non_empty_string(value: Any, name: str, *, limit: int = 200) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ToolInputError(f"{name} must be a non-empty string up to {limit} characters")
    return value.strip()


def _limit(value: Any, *, default: int, maximum: int) -> int:
    if value is None:
        return default
    if type(value) is not int or not 1 <= value <= maximum:
        raise ToolInputError(f"limit must be an integer between 1 and {maximum}")
    return value


def _report_kind(data: dict[str, Any]) -> str:
    if "waves" in data and "issues" in data:
        return "maintenance"
    if "cases" in data and "attempts" in data:
        return "run"
    raise ValueError("Expected a run.json or maintenance.json report with schema 1")


class ReadOnlyReport:
    """Read and query one local run or maintenance report without mutating it."""

    def __init__(self, report_path: Path):
        path = Path(report_path)
        if path.is_dir():
            if (path / "maintenance.json").is_file():
                file = path / "maintenance.json"
            elif (path / "run.json").is_file():
                file = path / "run.json"
            else:
                raise ValueError("Report directory has no run.json or maintenance.json")
        else:
            file = path
        if not file.is_file():
            raise ValueError("Report file is missing")
        data = json.loads(file.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("schema") != 1:
            raise ValueError("Expected report JSON schema 1")
        self.path = file
        self.root = file.parent
        self.data = data
        self.kind = _report_kind(data)

    def summary(self) -> dict[str, Any]:
        summary = self.data.get("summary") or {}
        if self.kind == "maintenance":
            waves = self.data.get("waves") or []
            last = waves[-1].get("cases", []) if waves else []
            counts = Counter(case.get("status", "blocked") for case in last)
            issues = self.data.get("issues") or []
            return {
                "report": self.path.name,
                "kind": "maintenance",
                "status": self.data.get("status"),
                "goal": self.data.get("goal"),
                "streak": self.data.get("streak"),
                "waves": len(waves),
                "total": len(last),
                "counts": {
                    key: counts.get(key, 0) for key in ("passed", "failed", "blocked", "unstable")
                },
                "issues": len(issues),
                "unresolved": sum(1 for issue in issues if issue.get("result") != "verified"),
                "repaired": int(summary.get("repaired") or 0),
                "suspended": int(summary.get("suspended") or 0),
                "cleanup": {
                    key: int(summary.get(key) or 0)
                    for key in ("cleanup_verified", "cleanup_unknown", "cleanup_failed")
                },
            }
        cases = self.data.get("cases") or []
        counts = Counter(case.get("status", "blocked") for case in cases)
        exits = [item for item in (self.data.get("exits") or []) if type(item) is int]
        return {
            "report": self.path.name,
            "kind": "run",
            "ok": bool(self.data.get("ok")),
            "exits": exits,
            "attempts": len(self.data.get("attempts") or []),
            "total": len(cases),
            "counts": {
                key: counts.get(key, 0) for key in ("passed", "failed", "blocked", "unstable")
            },
            "queue": len(self._run_queue()),
        }

    def _wave_case(self, case_id: str) -> dict[str, Any]:
        waves = self.data.get("waves") or []
        if not waves:
            return {}
        for case in waves[-1].get("cases", []):
            if case.get("id") == case_id or case.get("case") == case_id:
                return case
        return {}

    def _maintenance_queue(self) -> list[dict[str, Any]]:
        waves = self.data.get("waves") or []
        last = waves[-1].get("cases", []) if waves else []
        by_id = {
            str(case.get("id") or case.get("case")): case for case in last if isinstance(case, dict)
        }
        issues = self.data.get("issues") or []
        queue: list[dict[str, Any]] = []
        for issue in issues:
            if not isinstance(issue, dict) or issue.get("result") == "verified":
                continue
            case_id = str(issue.get("id") or issue.get("case") or "")
            if not case_id:
                continue
            row = by_id.get(case_id, {})
            queue.append(
                {
                    "case": case_id,
                    "title": row.get("title"),
                    "feature": issue.get("feature") or row.get("feature"),
                    "status": issue.get("status") or row.get("status") or "blocked",
                    "reason": issue.get("reason") or row.get("reason") or "unknown",
                    "result": issue.get("result") or "review",
                    "history": row.get("history") or [],
                    "diagnosis": issue.get("diagnosis"),
                    "references": issue.get("references") or [],
                    "retrieval": issue.get("retrieval"),
                }
            )
        if not queue:
            for case in last:
                if case.get("status") == "passed":
                    continue
                case_id = str(case.get("id") or case.get("case") or "")
                if not case_id:
                    continue
                queue.append(
                    {
                        "case": case_id,
                        "title": case.get("title"),
                        "feature": case.get("feature"),
                        "status": case.get("status") or "blocked",
                        "reason": case.get("reason") or "unknown",
                        "result": "wave-review",
                        "history": case.get("history") or [],
                        "diagnosis": None,
                        "references": [],
                        "retrieval": None,
                    }
                )
        return queue

    def _run_queue(self) -> list[dict[str, Any]]:
        queue: list[dict[str, Any]] = []
        for case in self.data.get("cases") or []:
            if not isinstance(case, dict):
                continue
            status = str(case.get("status") or "blocked")
            history = case.get("history") or []
            retry_then_passed = "failed" in history and bool(history) and history[-1] == "passed"
            if status == "passed" and not retry_then_passed:
                continue
            queue.append(
                {
                    "case": str(case.get("case") or case.get("id") or ""),
                    "title": case.get("title"),
                    "feature": case.get("feature"),
                    "status": status,
                    "reason": case.get("reason") or status,
                    "history": history,
                    "retry_then_passed": retry_then_passed,
                }
            )
        return [item for item in queue if item["case"]]

    def unstable_cases(self, limit: int) -> dict[str, Any]:
        queue = self._maintenance_queue() if self.kind == "maintenance" else self._run_queue()
        items = [_bounded(item, limit=TEXT_LIMIT) for item in queue[:limit]]
        return {
            "report": {"kind": self.kind, "source": self.path.name},
            "total": len(queue),
            "returned": len(items),
            "cases": items,
        }

    def _case_evidence(self, case_id: str) -> dict[str, Any]:
        if self.kind == "maintenance":
            issues = self.data.get("issues") or []
            issue = next(
                (
                    item
                    for item in issues
                    if isinstance(item, dict)
                    and str(item.get("id") or item.get("case") or "") == case_id
                ),
                None,
            )
            wave_case = self._wave_case(case_id)
            if issue is None and not wave_case:
                raise ToolRuntimeError("Unknown case")
            evidence: dict[str, Any] = {
                "report": {"kind": self.kind, "source": self.path.name},
                "case": case_id,
            }
            if issue is not None:
                for key in (
                    "feature",
                    "wave",
                    "status",
                    "reason",
                    "result",
                    "references",
                    "diagnosis",
                    "retrieval",
                ):
                    if key in issue:
                        evidence[key] = _bounded(issue[key])
                attempts = issue.get("attempts")
                if isinstance(attempts, list):
                    evidence["attempts"] = len(attempts)
            if wave_case:
                for key in ("title", "feature", "status", "reason", "history", "cleanup"):
                    if key in wave_case:
                        evidence.setdefault(key, _bounded(wave_case[key]))
                if wave_case.get("failures"):
                    evidence.setdefault("failures", _bounded(wave_case["failures"][:10]))
            folder = issue.get("folder") if issue is not None else None
            brief_path = _safe_child(self.root, folder, "brief.json")
            if brief_path is not None:
                try:
                    brief = json.loads(brief_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError, UnicodeDecodeError):
                    brief = None
                if isinstance(brief, dict):
                    for key in ("history", "failures", "sources", "diagnosis", "retrieval"):
                        if key in brief and key not in evidence:
                            evidence[key] = _bounded(brief[key])
                        elif key in {"failures", "sources"} and key in brief:
                            evidence[key] = _bounded(brief[key][:10])
                    plan = brief.get("plan")
                    if isinstance(plan, dict):
                        steps = plan.get("steps") if isinstance(plan.get("steps"), list) else []
                        evidence["plan"] = {
                            "id": plan.get("id"),
                            "title": plan.get("title"),
                            "steps": _bounded(steps[:30]),
                        }
                    outline = brief.get("outline")
                    if isinstance(outline, list):
                        evidence["outline_entries"] = len(outline)
            return evidence

        case = next(
            (
                item
                for item in self.data.get("cases") or []
                if isinstance(item, dict)
                and str(item.get("case") or item.get("id") or "") == case_id
            ),
            None,
        )
        if case is None:
            raise ToolRuntimeError("Unknown case")
        evidence = {
            "report": {"kind": self.kind, "source": self.path.name},
            "case": case_id,
        }
        for key in ("title", "feature", "status", "reason", "history"):
            if key in case:
                evidence[key] = _bounded(case[key])
        failures = case.get("failures")
        if isinstance(failures, list):
            evidence["failures"] = _bounded(failures[:10])
        return evidence

    def case_evidence(self, case_id: str) -> dict[str, Any]:
        return self._case_evidence(case_id)


class McpReportServer:
    def __init__(
        self,
        *,
        report: Path,
        db: Path | None = None,
        knowledge_root: Path | None = None,
        knowledge_mode: str = "lexical",
        rerank: bool = False,
        allow_fallback: bool = False,
    ):
        self.report = ReadOnlyReport(report)
        self.knowledge = None
        self.knowledge_error = ""
        try:
            self.knowledge = build_knowledge_provider(
                mode=knowledge_mode,
                db=db,
                root=knowledge_root,
                rerank=rerank,
                allow_fallback=allow_fallback,
            )
        except (KnowledgeUnavailable, ValueError, OSError) as exc:
            self.knowledge_error = str(exc)[:160] or type(exc).__name__

    def summary(self) -> dict[str, Any]:
        return _bounded(self.report.summary())

    def unstable_cases(self, arguments: dict[str, Any]) -> dict[str, Any]:
        limit = _limit(arguments.get("limit"), default=20, maximum=50)
        return self.report.unstable_cases(limit)

    def case_evidence(self, arguments: dict[str, Any]) -> dict[str, Any]:
        case_id = _non_empty_string(arguments.get("case"), "case", limit=200)
        return _bounded(self.report.case_evidence(case_id))

    def search_knowledge(self, arguments: dict[str, Any]) -> dict[str, Any]:
        query = _non_empty_string(arguments.get("query"), "query", limit=1000)
        limit = _limit(arguments.get("limit"), default=5, maximum=10)
        if self.knowledge is None:
            raise ToolRuntimeError(f"Knowledge search unavailable: {self.knowledge_error}")
        try:
            raw = self.knowledge.search(query, limit)
            hits = [normalize_hit(item) for item in raw]
            retrieval = retrieval_report(self.knowledge, hits)
        except KnowledgeUnavailable as exc:
            raise ToolRuntimeError(f"Knowledge search blocked: {str(exc)[:160]}") from exc
        except Exception as exc:
            raise ToolRuntimeError(f"Knowledge search failed: {type(exc).__name__}") from exc
        return {
            "query": query,
            "retrieval": _bounded(retrieval),
            "results": [_bounded(hit.to_dict(text_limit=TEXT_LIMIT)) for hit in hits],
        }


TOOLS = [
    {
        "name": "get_run_summary",
        "description": (
            "Return counts, status and queue size for the configured local run or "
            "maintenance report. Read-only."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "list_unstable_cases",
        "description": (
            "List failed, blocked, unstable and retry-then-passed cases with their "
            "diagnosis and retrieval references. Read-only."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 50,
                    "default": 20,
                }
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "get_case_evidence",
        "description": (
            "Return bounded failure evidence, diagnosis, plan and cited sources for "
            "one case in the configured report. Read-only."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "case": {"type": "string", "minLength": 1, "maxLength": 200},
            },
            "required": ["case"],
            "additionalProperties": False,
        },
    },
    {
        "name": "search_knowledge",
        "description": (
            "Search the configured local knowledge corpus and return stable file#line "
            "citations plus route provenance. Read-only."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1, "maxLength": 1000},
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 10,
                    "default": 5,
                },
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
]


def _error(rid: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}


def _result(rid: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": rid, "result": result}


def _tool_content(payload: Any) -> dict[str, Any]:
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    return {"content": [{"type": "text", "text": text}], "isError": False}


def _tool_error(message: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": message}], "isError": True}


def _call_tool(server: McpReportServer, name: Any, arguments: Any) -> dict[str, Any]:
    if not isinstance(name, str) or name not in {tool["name"] for tool in TOOLS}:
        raise ToolInputError("Unknown tool")
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise ToolInputError("Tool arguments must be an object")
    try:
        if name == "get_run_summary":
            if arguments:
                raise ToolInputError("get_run_summary takes no arguments")
            payload = server.summary()
        elif name == "list_unstable_cases":
            payload = server.unstable_cases(arguments)
        elif name == "get_case_evidence":
            payload = server.case_evidence(arguments)
        else:
            payload = server.search_knowledge(arguments)
    except ToolInputError:
        raise
    except ToolRuntimeError as exc:
        return _tool_error(str(exc))
    except (KeyError, TypeError, ValueError) as exc:
        return _tool_error(f"Invalid tool call: {exc}")
    return _tool_content(payload)


def handle_message(server: McpReportServer, message: Any) -> dict[str, Any] | None:
    if not isinstance(message, dict):
        return _error(None, -32600, "Invalid Request")
    method = message.get("method")
    has_id = "id" in message
    rid = message.get("id")
    if not isinstance(method, str) or not method:
        return _error(rid if has_id else None, -32600, "Invalid Request")
    if method.startswith("notifications/"):
        if not has_id:
            return None
        return _result(rid, {})
    if not has_id:
        return None
    params = message.get("params")
    if params is None:
        params = {}
    if not isinstance(params, dict):
        return _error(rid, -32602, "Params must be an object")
    if method == "initialize":
        requested = params.get("protocolVersion")
        protocol = (
            requested
            if isinstance(requested, str) and requested and len(requested) <= 32
            else DEFAULT_PROTOCOL
        )
        return _result(
            rid,
            {
                "protocolVersion": protocol,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            },
        )
    if method == "ping":
        return _result(rid, {})
    if method == "tools/list":
        return _result(rid, {"tools": TOOLS})
    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments")
        try:
            result = _call_tool(server, name, arguments)
        except ToolInputError as exc:
            return _error(rid, -32602, str(exc))
        return _result(rid, result)
    return _error(rid, -32601, f"Method not found: {method}")


def run_stdio(
    *,
    report: Path,
    db: Path | None = None,
    knowledge_root: Path | None = None,
    knowledge_mode: str = "lexical",
    rerank: bool = False,
    allow_fallback: bool = False,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
) -> int:
    server = McpReportServer(
        report=report,
        db=db,
        knowledge_root=knowledge_root,
        knowledge_mode=knowledge_mode,
        rerank=rerank,
        allow_fallback=allow_fallback,
    )
    if stdin is None:
        stdin = sys.stdin
        if hasattr(stdin, "reconfigure"):
            try:
                stdin.reconfigure(encoding="utf-8")
            except OSError:
                pass
    if stdout is None:
        stdout = sys.stdout
        if hasattr(stdout, "reconfigure"):
            try:
                stdout.reconfigure(encoding="utf-8")
            except OSError:
                pass
    for line in stdin:
        text = line.strip()
        if not text:
            continue
        try:
            message = json.loads(text)
        except json.JSONDecodeError:
            response: dict[str, Any] | None = _error(None, -32700, "Parse error")
        else:
            response = handle_message(server, message)
        if response is None:
            continue
        stdout.write(json.dumps(response, ensure_ascii=True, separators=(",", ":")) + "\n")
        stdout.flush()
    return 0
