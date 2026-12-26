"""Pure state machine: login -> explore loop with circuit breakers -> finalize."""

import json
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

from ..archive import CliSourceArchive
from .browser import BrowserCli
from .context import load_context
from .digest import digest_and_archive
from .login import deterministic_login
from .models import GoalModel
from .prompts import OPS_TAIL, build_case_steps_text, build_messages
from .report import Trace, write_report
from .tools import ACT_ACTIONS, TOOLS_SCHEMA, ToolRunner, origin_key, tool_call_from_response

MAX_GATEWAY_ERROR_STREAK = 3
ENFORCE_AFTER_PASSIVE = 2
AUTO_ACT_AFTER_PASSIVE = 4
MAX_AUTO_ACT = 4


def goal_keywords(goal: str, notes: list[str] | None = None) -> list[str]:
    text = goal + "\n" + "\n".join(notes or [])
    phrases: set[str] = set()
    for match in re.finditer(r'[A-Za-z][A-Za-z0-9 _\-/()".]{3,40}', text):
        phrase = re.sub(r"\s+", " ", match.group(0))
        phrase = re.sub(r'^[\s"().\-/]+|[\s"().\-/]+$', "", phrase)
        if len(phrase) >= 4:
            phrases.add(phrase)
        for word in re.split(r"[\s_\-/()\".]+", phrase):
            if len(word) >= 4:
                phrases.add(word)
    return sorted(phrases, key=len, reverse=True)[:16]


def digest_elements(digest: str) -> list[tuple[str, str, str]]:
    elements: list[tuple[str, str, str]] = []
    for line in digest.splitlines():
        match = re.match(r'^  (\w+) "(.*?)" \[ref=([^\]]+)\]$', line) or re.match(
            r"^  (\w+) \[ref=([^\]]+)\]$", line
        )
        if not match:
            continue
        if match.lastindex == 3:
            elements.append((match.group(1), match.group(2), match.group(3)))
        else:
            elements.append((match.group(1), "", match.group(2)))
    return elements


def suggest_click(digest: str, keywords: list[str]) -> tuple[str, str] | None:
    elements = digest_elements(digest)
    for keyword in keywords:
        lowered = keyword.lower()
        for role, name, ref in elements:
            if name and lowered in name.lower():
                return ref, f'{role} "{name}"'
    return None


def track_pages(state: dict[str, Any], url: str | None, title: str | None):
    pages = list(state.get("pages_visited") or [])
    if url and not any(page.get("url") == url for page in pages):
        pages.append({"url": url, "title": title})
    return pages


def make_login_node(pw, origin, username, password, archive, trace, poll_interval):
    def login_node(state):
        trace.log("login", action="start", origin=origin or "")
        if origin and username and password:
            result = deterministic_login(
                pw,
                origin,
                username,
                password,
                archive,
                poll_interval=poll_interval,
            )
            trace.log(
                "login",
                ok=result.ok,
                fallback=result.fallback_needed,
                note=result.note,
                events=result.events,
            )
            note = result.note + ("; events: " + "; ".join(result.events) if result.events else "")
            ok = result.ok
            fallback = result.fallback_needed
        elif origin:
            opened = pw.open(origin)
            if archive is not None and opened.ok:
                archive.append_blocks(opened.blocks)
            trace.log("login", action="open", ok=opened.ok)
            note = "opened origin without login" if opened.ok else f"open failed: {opened.error}"
            ok = opened.ok
            fallback = False
        else:
            trace.log("login", action="skip", reason="no-origin")
            note = "no origin configured"
            ok = False
            fallback = False
        digest = ""
        current = None
        outside_origin = False
        if origin:
            current = pw.snapshot()
            for _ in range(5):
                digest = digest_and_archive(current, archive)
                if "(none)" not in digest and "unreadable" not in digest:
                    break
                time.sleep(poll_interval)
                current = pw.snapshot()
            outside_origin = bool(
                current.page_url and origin_key(current.page_url) != origin_key(origin)
            )
            if outside_origin:
                ok = False
                fallback = True
                note = "navigation left the authorized origin"
        ops = list(state.get("ops_log") or [])
        ops.append(
            {
                "op": 0,
                "action": "login",
                "target": origin or "none",
                "ok": ok,
                "url": current.page_url if current else None,
            }
        )
        return {
            "ops_log": ops,
            "login_note": note,
            "current_digest": digest,
            "last_page_url": current.page_url if current else None,
            "pages_visited": track_pages(
                state,
                current.page_url if current else None,
                current.page_title if current else None,
            ),
            "login_ok": ok,
            "login_fallback_needed": fallback,
            **(
                {
                    "finish_reason": "blocked",
                    "finish_summary": "Login navigation left the authorized origin.",
                }
                if outside_origin
                else {}
            ),
        }

    return login_node


def make_explore_node(model, trace, runner):
    def explore_node(state):
        messages = build_messages(state)
        trace.log(
            "explore",
            step=(state.get("step_count") or 0) + 1,
            msg_chars=sum(len(message["content"]) for message in messages),
        )
        try:
            if hasattr(model, "decide"):
                calls = model.decide(messages, TOOLS_SCHEMA)
            else:
                calls = model(messages, TOOLS_SCHEMA)
        except Exception as exc:
            streak = (state.get("error_streak") or 0) + 1
            trace.log("explore", error=type(exc).__name__, streak=streak)
            return {"error_streak": streak, "last_cmd_failed": True}
        calls = list(calls or [])
        trace.log("explore", tool_calls=len(calls))
        patch: dict[str, Any] = {
            "step_count": (state.get("step_count") or 0) + 1,
            "error_streak": 0,
            "ops_log": list(state.get("ops_log") or []),
            "scratchpad": list(state.get("scratchpad") or []),
            "steps_done": list(state.get("steps_done") or []),
            "pages_visited": list(state.get("pages_visited") or []),
        }
        for call in calls:
            name, arguments = tool_call_from_response(call)
            _text, tool_patch = runner.run(name, arguments)
            for key, value in tool_patch.items():
                if key == "ops_entry":
                    patch["ops_log"].append(value)
                elif key == "scratchpad_append":
                    patch["scratchpad"].append(value)
                elif key == "steps_done_append":
                    patch["steps_done"].append(value)
                elif key == "wait_loading":
                    if value:
                        patch["round_waited_loading"] = True
                else:
                    patch[key] = value
            if patch.get("finish_reason"):
                break
        last = patch.get("current_digest")
        if last and "URL: " in last:
            url = last.split("URL: ", 1)[1].split(" | ")[0]
            title = last.split("TITLE: ", 1)[1].split("\n")[0] if "TITLE: " in last else None
            patch["pages_visited"] = track_pages(patch, url, title)
            patch["last_page_url"] = url
        acted = any(
            entry.get("action") in ACT_ACTIONS
            for entry in patch["ops_log"][len(state.get("ops_log") or []) :]
        )
        waited_loading = bool(patch.pop("round_waited_loading", False))
        if acted:
            patch["passive_rounds"] = 0
        elif waited_loading:
            patch["passive_rounds"] = state.get("passive_rounds") or 0
        else:
            patch["passive_rounds"] = (state.get("passive_rounds") or 0) + 1
        patch["force_directive"] = ""
        return patch

    return explore_node


def make_enforce_node(trace):
    def enforce_act(state):
        digest = state.get("current_digest") or ""
        suggestion = suggest_click(digest, state.get("goal_keywords") or [])
        directive = (
            "System directive: several rounds produced no page action (observation stall). "
            "This round allows at most one observation (a scoped snapshot or one find), then "
            'immediately issue a pw(action="click"/"fill") action. No consecutive observations.'
        )
        if suggestion:
            directive += f" Best next step: click {suggestion[1]} [ref={suggestion[0]}]."
        trace.log("enforce", passive=state.get("passive_rounds"), suggested=suggestion)
        return {"force_directive": directive, "suggested_action": suggestion}

    return enforce_act


def make_auto_act_node(trace, runner):
    def auto_act(state):
        suggestion = state.get("suggested_action") or suggest_click(
            state.get("current_digest") or "", state.get("goal_keywords") or []
        )
        count = (state.get("auto_act_count") or 0) + 1
        patch: dict[str, Any] = {
            "auto_act_count": count,
            "passive_rounds": 0,
            "ops_log": list(state.get("ops_log") or []),
            "scratchpad": list(state.get("scratchpad") or []),
            "pages_visited": list(state.get("pages_visited") or []),
            "force_directive": "",
        }
        if suggestion and count <= MAX_AUTO_ACT:
            ref = suggestion[0]
            trace.log("auto_act", click=ref, desc=suggestion[1], count=count)
            _text, tool_patch = runner.run("pw", {"action": "click", "ref": ref})
            for key, value in tool_patch.items():
                if key == "ops_entry":
                    patch["ops_log"].append(value)
                elif key == "scratchpad_append":
                    patch["scratchpad"].append(value)
                else:
                    patch[key] = value
            last = patch.get("current_digest")
            if last and "URL: " in last:
                url = last.split("URL: ", 1)[1].split(" | ")[0]
                patch["pages_visited"] = track_pages(patch, url, None)
                patch["last_page_url"] = url
        else:
            trace.log(
                "auto_act",
                skipped=True,
                count=count,
                reason="no-suggestion" if not suggestion else "exhausted",
            )
        return patch

    return auto_act


def make_finalize_node(pw, trace, report_path):
    def finalize(state):
        reason = state.get("finish_reason")
        if not reason:
            if (state.get("error_streak") or 0) > MAX_GATEWAY_ERROR_STREAK:
                reason = "blocked"
            else:
                reason = "max_steps"
        trace.log("finalize", reason=reason)
        closed = pw.close()
        trace.log("finalize", closed=closed.ok)
        path = write_report({**state, "finish_reason": reason}, report_path)
        trace.log("finalize", report=Path(path).name)
        return {"finish_reason": reason}

    return finalize


def route_after_explore(state: dict[str, Any]) -> str:
    if state.get("finish_reason"):
        return "finalize"
    if (state.get("error_streak") or 0) > MAX_GATEWAY_ERROR_STREAK:
        return "finalize"
    if (state.get("step_count") or 0) >= (state.get("max_steps") or 30):
        return "finalize"
    passive = state.get("passive_rounds") or 0
    if passive >= AUTO_ACT_AFTER_PASSIVE:
        if (state.get("auto_act_count") or 0) >= MAX_AUTO_ACT:
            return "finalize"
        return "auto_act"
    if passive >= ENFORCE_AFTER_PASSIVE:
        return "enforce_act"
    return "explore"


def run_graph(
    initial_state: dict[str, Any],
    *,
    model,
    pw,
    runner,
    trace,
    origin: str | None,
    username: str,
    password: str,
    report_path: Path,
    poll_interval: float = 0.15,
    checkpoint: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    login_node = make_login_node(
        pw, origin, username, password, runner.archive, trace, poll_interval
    )
    explore_node = make_explore_node(model, trace, runner)
    enforce_node = make_enforce_node(trace)
    auto_act_node = make_auto_act_node(trace, runner)
    finalize_node = make_finalize_node(pw, trace, report_path)
    state = dict(initial_state)
    node = "login"
    if checkpoint:
        checkpoint(state)
    limit = (state.get("max_steps") or 30) * 4 + 50
    for _ in range(limit):
        if node == "login":
            state = {**state, **login_node(state)}
            node = "finalize" if state.get("finish_reason") else "explore"
        elif node == "explore":
            state = {**state, **explore_node(state)}
            node = route_after_explore(state)
        elif node == "enforce_act":
            state = {**state, **enforce_node(state)}
            node = "explore"
        elif node == "auto_act":
            state = {**state, **auto_act_node(state)}
            node = "explore"
        elif node == "finalize":
            break
        else:
            raise ValueError(f"Unknown graph node: {node}")
        if checkpoint:
            checkpoint(state)
    else:
        raise RuntimeError("Exploration graph exceeded its recursion limit")
    state = {**state, **finalize_node(state)}
    return state


def run_exploration(
    context_dir: Path,
    output_dir: Path,
    *,
    model=None,
    pw=None,
    origin: str | None = None,
    credentials: tuple[str, str] | None = None,
    headless: bool = True,
    max_steps: int = 30,
    archive_root: Path | None = None,
    poll_interval: float = 0.15,
    resume: bool = False,
) -> dict[str, Any]:
    """Run the offline exploration graph and write handoff files."""
    ctx = load_context(context_dir)
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    docs = []
    for name in ("kb-digest.md", "feature-notes.md", "api-setup-summary.md"):
        path = ctx.doc_paths.get(name)
        if path is not None:
            try:
                docs.append(
                    f"## {name}\n" + path.read_text(encoding="utf-8", errors="replace")[:4000]
                )
            except OSError:
                pass
    docs_text = "\n\n".join(docs)[:12000]
    case_yaml = None
    if ctx.case_yaml_path is not None:
        try:
            case_yaml = yaml.safe_load(ctx.case_yaml_path.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError):
            case_yaml = None
    steps_text = build_case_steps_text(case_yaml if isinstance(case_yaml, dict) else None)
    archive = CliSourceArchive(archive_root or output, ctx.case_id)
    trace = Trace(output / "trace.jsonl")
    browser = pw or BrowserCli(session=ctx.case_slug, work_dir=output / "work", headless=headless)
    username, password = credentials if credentials else ("", "")
    target_origin = origin if origin is not None else ctx.origin

    checkpoint_path = output / "checkpoint.json"

    def save_checkpoint(state):
        safe = {}
        for key, value in state.items():
            if key in {"runner", "suggested_action"}:
                continue
            try:
                json.dumps(value, ensure_ascii=False)
            except (TypeError, ValueError):
                continue
            safe[key] = value
        temp = checkpoint_path.with_suffix(".json.tmp")
        temp.write_text(json.dumps(safe, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temp.replace(checkpoint_path)

    resumed = {}
    if resume and checkpoint_path.is_file():
        try:
            resumed = json.loads(checkpoint_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError("Exploration checkpoint is unreadable") from exc
        if not isinstance(resumed, dict):
            raise ValueError("Exploration checkpoint must contain an object")
        if resumed.get("case_id") != ctx.case_id:
            raise ValueError("Exploration checkpoint case does not match manifest")
        if resumed.get("origin", "") != (target_origin or ""):
            raise ValueError("Exploration checkpoint origin does not match manifest")
        if resumed.get("finish_reason") in {"done", "blocked"}:
            browser.close()
            return resumed
    runner = ToolRunner(
        browser,
        archive,
        username=username,
        password=password,
        min_act_for_done=8 if steps_text else 4,
        evidence_dir=output / "evidence",
        on_trace=lambda node, detail: trace.log(node, **detail),
        origin=target_origin,
    )
    policy = model or GoalModel(actions=8 if steps_text else 4)
    initial_state: dict[str, Any] = {
        "case_id": ctx.case_id,
        "case_slug": ctx.case_slug,
        "feature": ctx.feature,
        "goal": ctx.goal,
        "notes": list(ctx.notes),
        "docs_text": docs_text,
        "steps_text": steps_text,
        "max_steps": max_steps,
        "origin": target_origin or "",
        "ops_log": [],
        "scratchpad": [],
        "current_digest": "",
        "step_tag": "",
        "steps_done": [],
        "passive_rounds": 0,
        "force_directive": "",
        "suggested_action": None,
        "auto_act_count": 0,
        "goal_keywords": goal_keywords(ctx.goal, ctx.notes),
        "error_streak": 0,
        "step_count": 0,
        "pages_visited": [],
        "finish_reason": None,
        "finish_summary": "",
        "runner": runner,
    }
    if resumed:
        initial_state.update(resumed)
        initial_state["runner"] = runner
        initial_state["max_steps"] = max_steps
        initial_state["finish_reason"] = None
        initial_state["finish_summary"] = ""
        initial_state["last_cmd_failed"] = False
    trace.log("start", case=ctx.case_id, feature=ctx.feature, headless=headless)
    try:
        return run_graph(
            initial_state,
            model=policy,
            pw=browser,
            runner=runner,
            trace=trace,
            origin=target_origin,
            username=username,
            password=password,
            report_path=output / "report.md",
            poll_interval=poll_interval,
            checkpoint=save_checkpoint,
        )
    finally:
        if not getattr(browser, "closed", False):
            try:
                browser.close()
            except Exception:
                pass


__all__ = [
    "OPS_TAIL",
    "GoalModel",
    "digest_elements",
    "goal_keywords",
    "run_exploration",
    "run_graph",
    "suggest_click",
]
