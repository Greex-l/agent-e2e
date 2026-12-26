"""Tool schemas and dispatcher for the offline exploration agent."""

import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .digest import build_digest, digest_and_archive
from .login import is_login_page, recover_sso

PW_ACTIONS = [
    "goto",
    "snapshot",
    "click",
    "fill",
    "select",
    "press",
    "hover",
    "find",
    "locator",
    "wait",
    "tag",
]
ACT_ACTIONS = {"goto", "click", "fill", "select", "press", "hover"}

TOOLS_SCHEMA: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "pw",
            "description": (
                "Operate the browser. One action per call. Refs come from the latest digest. "
                "Successful actions auto-archive their generated code."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": PW_ACTIONS},
                    "ref": {"type": "string", "description": "element ref from the latest digest"},
                    "value": {
                        "type": "string",
                        "description": "text to fill/select, find pattern, wait seconds or tag title",
                    },
                    "url": {"type": "string", "description": "absolute URL for goto"},
                    "key": {"type": "string", "description": "key name for press, e.g. Enter"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remember",
            "description": "Persist an important observation so it survives log truncation.",
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "finish_exploration",
            "description": "End exploration when the goal is fully explored or permanently blocked.",
            "parameters": {
                "type": "object",
                "properties": {
                    "status": {"type": "string", "enum": ["done", "blocked"]},
                    "summary": {"type": "string"},
                },
                "required": ["status", "summary"],
            },
        },
    },
]


def _truncate(text: str, limit: int = 2000) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n...[truncated {len(text) - limit} chars]"


STALL_HINT = (
    "\nHINT: the page URL has not changed for several steps. "
    "Use the current digest refs for an action, or report blocked if the page is unusable."
)
SSO_RECOVER_NOTE = (
    "\n(System note: goto landed on the SSO login page; deterministic login was retried and "
    "the target URL was reopened.)"
)


def origin_key(value: str | None):
    """Return a normalized (scheme, host, port) tuple, or None for unsafe URLs."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if (
        not text
        or len(text) > 2048
        or any(ch.isspace() or ord(ch) < 32 or ch == "\\" for ch in text)
    ):
        return None
    try:
        parsed = urlsplit(text)
        port = parsed.port
    except ValueError:
        return None
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        return None
    if port is None:
        port = 443 if parsed.scheme == "https" else 80
    return (parsed.scheme, parsed.hostname.lower(), port)


class ToolRunner:
    """Execute one batch of tool calls and return result text plus a state patch."""

    def __init__(
        self,
        pw,
        archive,
        username: str = "",
        password: str = "",
        min_act_for_done: int = 8,
        evidence_dir: Any = None,
        on_trace: Callable[[str, dict], None] | None = None,
        origin: str | None = None,
    ) -> None:
        self.pw = pw
        self.archive = archive
        self.username = username
        self.password = password
        self.allowed_origin = origin_key(origin)
        self.min_act_for_done = min_act_for_done
        self.evidence_dir = Path(evidence_dir) if evidence_dir else None
        self.artifacts: list[str] = []
        self.fail_count = 0
        self.on_trace = on_trace
        self.op_index = 0
        self.act_count = 0
        self.finish_rejects = 0
        self._last_sig: tuple | None = None
        self._repeat_count = 0
        self._last_seen_url: str | None = None
        self._stall_count = 0

    def _result_on_authorized_origin(self, result) -> bool:
        page_url = getattr(result, "page_url", None)
        return self.allowed_origin is not None and origin_key(page_url) == self.allowed_origin

    def _capture_failure(self, op: int, digest_text: str) -> None:
        if self.evidence_dir is None or self.fail_count >= 10:
            return
        self.fail_count += 1
        try:
            self.evidence_dir.mkdir(parents=True, exist_ok=True)
            console_text = ""
            try:
                result = self.pw.console("error")
                if result.ok:
                    console_text = result.stdout.strip()[:2000]
            except Exception:
                pass
            body = (
                f"op: {op}\nconsole(error):\n{console_text or '(none)'}\n\ndigest:\n{digest_text}\n"
            )
            path = self.evidence_dir / f"fail-{op:03d}.txt"
            path.write_text(body, encoding="utf-8")
            self.artifacts.append(f"fail {path.name}")
        except Exception:
            pass

    def _trace_args(self, arguments: Any) -> dict[str, Any]:
        if not isinstance(arguments, dict):
            return {}
        clean: dict[str, Any] = {}
        sensitive = {"password", "token", "secret", "authorization", "api_key", "key"}
        for key, value in arguments.items():
            if str(key).lower() in sensitive:
                continue
            if isinstance(value, str):
                text = value
                for secret in (self.password, self.username):
                    if secret and secret in text:
                        text = text.replace(secret, "[masked]")
                clean[key] = text[:200]
            elif isinstance(value, (int, float, bool)) or value is None:
                clean[key] = value
            else:
                clean[key] = type(value).__name__
        return clean

    def run(self, name: str, arguments: dict[str, Any]) -> tuple[str, dict]:
        self.op_index += 1
        if self.on_trace:
            self.on_trace(
                "tool",
                {"op": self.op_index, "tool": name, "args": self._trace_args(arguments)},
            )
        try:
            if name == "pw":
                text, patch = self._pw(arguments)
                action = str(arguments.get("action"))
                signature = (
                    action,
                    str(arguments.get("ref")),
                    str(arguments.get("value")),
                    str(arguments.get("url")),
                    str(arguments.get("key")),
                )
                if signature == self._last_sig and action in ("snapshot", "find", "goto"):
                    self._repeat_count += 1
                else:
                    self._repeat_count = 0
                self._last_sig = signature
                if self._repeat_count >= 2:
                    text += (
                        "\nHINT: the same action repeated. Existing digest refs stay valid until "
                        "navigation; use them instead of repeated snapshot/find."
                    )
                url_now = self.pw_last_url(text)
                if url_now and url_now != self._last_seen_url:
                    self._stall_count = 0
                    self._last_seen_url = url_now
                if action in ("wait", "snapshot", "find") and "MAIN: empty" not in text:
                    self._stall_count += 1
                    if self._stall_count >= 4:
                        text += STALL_HINT
                        self._stall_count = 0
                try:
                    if text.startswith("ERROR") or patch.get("last_cmd_failed"):
                        self._capture_failure(self.op_index, text)
                except Exception:
                    pass
                return text, patch
            if name == "remember":
                return "ok", {"scratchpad_append": str(arguments.get("text", ""))}
            if name == "finish_exploration":
                status = str(arguments.get("status", "done"))
                summary = str(arguments.get("summary", ""))
                if status not in {"done", "blocked"}:
                    return "ERROR: status must be done or blocked", {}
                if status == "done" and self.act_count < self.min_act_for_done:
                    self.finish_rejects += 1
                    if self.finish_rejects >= 3:
                        return (
                            "ok (system note: repeated completion claims failed validation; "
                            "forced blocked exit)",
                            {
                                "finish_reason": "blocked",
                                "finish_summary": (
                                    f"Completion claims failed action validation (only "
                                    f"{self.act_count} actions, need >= {self.min_act_for_done}). "
                                    f"Original claim: {summary[:300]}"
                                ),
                            },
                        )
                    return (
                        f"REJECTED: completion does not match action history — only "
                        f"{self.act_count} state-changing actions (need >= "
                        f"{self.min_act_for_done}). Continue exploring the page with pw; report "
                        "blocked only if it is truly impossible.",
                        {
                            "force_directive": (
                                "REJECTED: completion does not match action history. "
                                "Do not finish or repeat background material. Continue exploring."
                            ),
                            "last_cmd_failed": True,
                        },
                    )
                return "ok", {"finish_reason": status, "finish_summary": summary}
            return f"ERROR: unknown tool {name}", {}
        except Exception as exc:
            return f"ERROR: {type(exc).__name__}", {"last_cmd_failed": True}

    def _pw(self, args: dict[str, Any]) -> tuple[str, dict]:
        action = str(args.get("action", ""))
        if action in ACT_ACTIONS:
            self.act_count += 1
        ref = args.get("ref") or None
        value = args.get("value") or None
        url = args.get("url") or None
        key = args.get("key") or None
        patch: dict[str, Any] = {}
        text: str
        if action == "tag":
            title = str(value or "").strip()
            if not title:
                return "ERROR: tag needs value", {}
            self.archive.append_section(title)
            patch["step_tag"] = title
            text = f"ok: section header written: {title}"
        elif action == "goto":
            if not url:
                return "ERROR: goto needs url", {}
            target = origin_key(url)
            if target is None or target != self.allowed_origin:
                return "ERROR: goto target is outside the authorized origin", {
                    "last_cmd_failed": True
                }
            result = self.pw.goto(url)
            if result.ok and not self._result_on_authorized_origin(result):
                return "ERROR: navigation redirected outside the authorized origin", {
                    "last_cmd_failed": True,
                    "finish_reason": "blocked",
                    "finish_summary": "Navigation left the authorized origin.",
                }
            text = digest_and_archive(result, self.archive)
            patch["last_cmd_failed"] = not result.ok
            for _ in range(2):
                if "(none)" in text or "unreadable" in text:
                    time.sleep(0.2)
                    result = self.pw.snapshot()
                    text = digest_and_archive(result, self.archive)
                else:
                    break
            if result.ok and self.username:
                snapshot = result.snapshot_path
                page_text = ""
                if snapshot is not None and snapshot.exists():
                    try:
                        page_text = snapshot.read_text(encoding="utf-8", errors="replace")
                    except OSError:
                        page_text = ""
                bounced = (result.page_url and "/auth/" in result.page_url) or is_login_page(
                    page_text
                )
                if bounced:
                    ok = recover_sso(
                        self.pw,
                        self.username,
                        self.password,
                        self.archive,
                        intended_url=url,
                    )
                    again = self.pw.snapshot()
                    text = digest_and_archive(again, self.archive) + SSO_RECOVER_NOTE
                    if not ok:
                        text += "\n(System note: automatic recovery did not fully succeed.)"
                    patch["last_cmd_failed"] = False
        elif action == "snapshot":
            result = self.pw.snapshot(target=ref)
            text = build_digest(result)
            patch["last_cmd_failed"] = not result.ok
        elif action == "find":
            if not value:
                return "ERROR: find needs value (text or /regex/)", {}
            result = self.pw.find(value)
            text = _truncate(result.stdout) if result.ok else f"ERROR: {result.error}"
            patch["last_cmd_failed"] = not result.ok
        elif action == "locator":
            if not ref:
                return "ERROR: locator needs ref", {}
            result = self.pw.generate_locator(ref)
            text = _truncate(result.stdout) if result.ok else f"ERROR: {result.error}"
            if result.ok and result.stdout.strip():
                self.archive.append_note(f"locator for {ref}: {result.stdout.strip()}")
            patch["last_cmd_failed"] = not result.ok
        elif action == "wait":
            try:
                seconds = min(10.0, max(0.2, float(value if value is not None else 0.5)))
            except (TypeError, ValueError):
                seconds = 0.5
            time.sleep(seconds)
            result = self.pw.snapshot()
            text = build_digest(result)
            if "MAIN: empty" in text:
                patch["wait_loading"] = True
        elif action in ("click", "fill", "select", "press", "hover"):
            if action == "press":
                if not key:
                    return "ERROR: press needs key", {}
                result = self.pw.press(key)
            elif action == "fill":
                if not ref or value is None:
                    return "ERROR: fill needs ref and value", {}
                result = self.pw.fill(ref, str(value))
            elif action == "select":
                if not ref or value is None:
                    return "ERROR: select needs ref and value", {}
                result = self.pw.select(ref, str(value))
            elif action == "hover":
                if not ref:
                    return "ERROR: hover needs ref", {}
                result = self.pw.hover(ref)
            else:
                if not ref:
                    return "ERROR: click needs ref", {}
                result = self.pw.click(ref)
            if (
                self.allowed_origin is not None
                and result.ok
                and getattr(result, "page_url", None)
                and not self._result_on_authorized_origin(result)
            ):
                return "ERROR: action navigated outside the authorized origin", {
                    "last_cmd_failed": True,
                    "finish_reason": "blocked",
                    "finish_summary": "Navigation left the authorized origin.",
                }
            text = digest_and_archive(result, self.archive)
            patch["last_cmd_failed"] = not result.ok
        else:
            return f"ERROR: unknown action {action}", {}
        patch["ops_entry"] = {
            "op": self.op_index,
            "action": action,
            "target": ref or url or key or (str(value)[:40] if value else ""),
            "ok": not text.startswith("ERROR"),
            "url": self.pw_last_url(text),
        }
        if action not in ("find", "locator", "tag"):
            patch["current_digest"] = text
        return text, patch

    @staticmethod
    def pw_last_url(digest_text: str) -> str | None:
        for line in digest_text.splitlines():
            if line.startswith("URL: "):
                return line[5:].split(" | ")[0]
        return None


def tool_call_from_response(call: Any) -> tuple[str, dict[str, Any]]:
    """Normalize tuple, dict or OpenAI-style tool calls into (name, arguments)."""
    if isinstance(call, (tuple, list)) and len(call) == 2:
        name, args = call
        return str(name), args if isinstance(args, dict) else {}
    if isinstance(call, dict):
        if "function" in call and isinstance(call["function"], dict):
            name = call["function"].get("name", "")
            args = call["function"].get("arguments", {})
        else:
            name = call.get("name", "")
            args = call.get("arguments", {})
    else:
        function = getattr(call, "function", None)
        name = getattr(function, "name", "") if function is not None else ""
        args = getattr(function, "arguments", {}) if function is not None else {}
    if isinstance(args, str):
        try:
            args = json.loads(args or "{}")
        except json.JSONDecodeError:
            args = {}
    if not isinstance(args, dict):
        args = {}
    return str(name), args
