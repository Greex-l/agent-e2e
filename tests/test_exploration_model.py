import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest

from agent_e2e.archive import CliSourceArchive
from agent_e2e.cli import main, parse_args
from agent_e2e.explore_agent import (
    DeterministicModel,
    OpenAICompatibleExplorationModel,
    load_context,
    run_exploration,
    validate_handoff,
)
from agent_e2e.explore_agent.models import validate_tool_calls
from agent_e2e.explore_agent.pw_cli import CommandResult
from agent_e2e.explore_agent.tools import TOOLS_SCHEMA, ToolRunner
from agent_e2e.providers import OpenAICompatible


def _manifest(directory: Path, **overrides):
    directory.mkdir(parents=True, exist_ok=True)
    manifest = {
        "case_id": "STUDIO-01",
        "feature": "studio",
        "case_slug": "STUDIO_01",
        "goal": "Create a draft order in the studio workspace.",
        "profile": "studio",
        "notes": ["Use the Create draft button."],
    }
    manifest.update(overrides)
    (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return directory


def _chat_response(message, finish_reason="stop"):
    return {"choices": [{"finish_reason": finish_reason, "message": message}]}


def _start_chat(responder):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append(body)
            payload = responder(len(requests), body)
            encoded = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = Thread(target=server.serve_forever, args=(0.02,), daemon=True)
    worker.start()
    return server, worker, requests


def _tool_call(name, arguments):
    return {
        "id": "call_1",
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments)},
    }


class FakePw:
    def __init__(self, work_dir: Path):
        self.work_dir = Path(work_dir)
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.snapshot_path = self.work_dir / "snapshot.yml"
        self.snapshot_path.write_text(
            '- main "Studio" [ref=f1e1]\n'
            '  - heading "Studio workspace" [ref=f1e2]\n'
            '  - button "Create draft" [ref=f1e4]\n',
            encoding="utf-8",
        )
        self.url = "http://127.0.0.1:4173/studio"
        self.title = "Studio workspace"
        self.closed = False
        self.calls: list[tuple] = []

    def _result(self, args, blocks=None):
        return CommandResult(
            args=args,
            code=0,
            blocks=blocks or [],
            snapshot_path=self.snapshot_path,
            page_url=self.url,
            page_title=self.title,
            error=None,
        )

    def open(self, url=None):
        self.calls.append(("open", url))
        return self._result(["open"], [f'await page.goto("{url}");'])

    def goto(self, url):
        self.calls.append(("goto", url))
        return self._result(["goto"], [f'await page.goto("{url}");'])

    def snapshot(self, target=None):
        return self._result(["snapshot"])

    def click(self, target):
        return self._result(["click"], ['await page.getByTestId("create-draft").click();'])

    def fill(self, target, text, submit=False):
        return self._result(["fill"], ['await page.fill("#field", "value");'])

    def select(self, target, value):
        return self._result(["select"])

    def press(self, key):
        return self._result(["press"])

    def hover(self, target):
        return self._result(["hover"])

    def check(self, target):
        return self._result(["check"])

    def find(self, pattern):
        return CommandResult(args=["find"], code=0, stdout='button "Create draft" [ref=f1e4]')

    def generate_locator(self, target):
        return CommandResult(args=["locator"], code=0, stdout='page.getByTestId("create-draft")')

    def console(self, min_level="error"):
        return CommandResult(args=["console"], code=0, stdout="")

    def close(self):
        self.closed = True
        return self._result(["close"])


def test_openai_exploration_model_returns_only_validated_tool_calls():
    def responder(call, body):
        assert body["tools"] == TOOLS_SCHEMA and body["tool_choice"] == "auto"
        return _chat_response(
            {
                "role": "assistant",
                "content": "SECRET-CONTENT",
                "reasoning_content": "SECRET-REASONING",
                "tool_calls": [_tool_call("pw", {"action": "click", "ref": "f1e4"})],
            }
        )

    server, worker, requests = _start_chat(responder)
    try:
        client = OpenAICompatible(f"http://127.0.0.1:{server.server_port}/v1", timeout=3)
        model = OpenAICompatibleExplorationModel(client, "explore-demo")
        calls = model.decide([{"role": "user", "content": "go"}], TOOLS_SCHEMA)
        assert calls == [("pw", {"action": "click", "ref": "f1e4"})]
        assert "SECRET" not in repr(calls)
        assert len(requests) == 1 and model.calls == 1
    finally:
        server.shutdown()
        worker.join()


@pytest.mark.parametrize(
    "message,finish_reason,expected",
    [
        (
            {"tool_calls": [_tool_call("write_file", {"path": "test_hacked.py", "body": "x"})]},
            "stop",
            ValueError,
        ),
        (
            {"tool_calls": [_tool_call("pw", {"action": "delete", "ref": "f1e4"})]},
            "stop",
            ValueError,
        ),
        (
            {"tool_calls": [_tool_call("pw", {"action": "click", "ref": "f1e4", "x": "y"})]},
            "stop",
            ValueError,
        ),
        (
            {
                "tool_calls": [
                    {
                        "function": {
                            "name": "pw",
                            "arguments": '{"action": "click"',
                        }
                    }
                ]
            },
            "stop",
            RuntimeError,
        ),
        (
            {"tool_calls": [_tool_call("pw", {"action": "click", "ref": "f1e4"})]},
            "length",
            RuntimeError,
        ),
        ({"content": "SECRET-CONTENT"}, "stop", RuntimeError),
        (
            {"tool_calls": [_tool_call("pw", {"action": "click", "ref": "f1e4"})] * 9},
            "stop",
            RuntimeError,
        ),
    ],
)
def test_openai_exploration_model_rejects_invalid_or_truncated_calls(
    message, finish_reason, expected
):
    def responder(call, body):
        return _chat_response({"role": "assistant", **message}, finish_reason=finish_reason)

    server, worker, _requests = _start_chat(responder)
    try:
        client = OpenAICompatible(f"http://127.0.0.1:{server.server_port}/v1", timeout=3)
        model = OpenAICompatibleExplorationModel(client, "explore-demo")
        with pytest.raises(expected) as raised:
            model.decide([{"role": "user", "content": "go"}], TOOLS_SCHEMA)
        assert "SECRET" not in str(raised.value)
    finally:
        server.shutdown()
        worker.join()


def test_schema_validation_bounds_and_required_fields():
    assert validate_tool_calls(
        [{"name": "remember", "arguments": {"text": "ok"}}], TOOLS_SCHEMA
    ) == [("remember", {"text": "ok"})]
    with pytest.raises(ValueError, match="required"):
        validate_tool_calls(
            [{"name": "finish_exploration", "arguments": {"status": "done"}}], TOOLS_SCHEMA
        )
    with pytest.raises(ValueError):
        validate_tool_calls([("unknown", {})], TOOLS_SCHEMA)
    with pytest.raises(ValueError, match="long"):
        validate_tool_calls([("remember", {"text": "x" * 5000})], TOOLS_SCHEMA)
    with pytest.raises(ValueError):
        validate_tool_calls([], TOOLS_SCHEMA)


def test_graph_runs_with_openai_model_and_keeps_raw_content_out(tmp_path):
    def responder(call, body):
        assert body["tools"] == TOOLS_SCHEMA
        if call <= 4:
            return _chat_response(
                {
                    "role": "assistant",
                    "content": "SECRET-CONTENT",
                    "reasoning_content": "SECRET-REASONING",
                    "tool_calls": [_tool_call("pw", {"action": "click", "ref": "f1e4"})],
                }
            )
        return _chat_response(
            {
                "role": "assistant",
                "content": "SECRET-CONTENT",
                "reasoning_content": "SECRET-REASONING",
                "tool_calls": [
                    _tool_call("remember", {"text": "Draft created"}),
                    _tool_call("finish_exploration", {"status": "done", "summary": "Done"}),
                ],
            }
        )

    server, worker, requests = _start_chat(responder)
    try:
        manifest = _manifest(tmp_path / "manifest")
        output = tmp_path / "out"
        client = OpenAICompatible(f"http://127.0.0.1:{server.server_port}/v1", timeout=3)
        model = OpenAICompatibleExplorationModel(client, "explore-demo")
        state = run_exploration(
            manifest,
            output,
            model=model,
            pw=FakePw(tmp_path / "work"),
            origin="http://127.0.0.1:4173",
            poll_interval=0.01,
        )
        assert state["finish_reason"] == "done" and state["step_count"] == 5
        assert len(requests) == 5
        for file in (
            output / "trace.jsonl",
            output / "report.md",
            output / "cli_source" / "STUDIO-01" / "cli_generated.md",
        ):
            text = file.read_text(encoding="utf-8")
            assert "SECRET-CONTENT" not in text and "SECRET-REASONING" not in text
        handoff = validate_handoff(output, "STUDIO-01")
        assert handoff["status"] == "done" and handoff["actions"] == 6
    finally:
        server.shutdown()
        worker.join()


def test_graph_blocks_when_model_proposes_forbidden_tool(tmp_path):
    def responder(call, body):
        return _chat_response(
            {
                "role": "assistant",
                "content": "SECRET-CONTENT",
                "tool_calls": [
                    _tool_call("write_file", {"path": "test_hacked.py", "body": "print('x')"})
                ],
            }
        )

    server, worker, _requests = _start_chat(responder)
    try:
        manifest = _manifest(tmp_path / "manifest")
        output = tmp_path / "out"
        client = OpenAICompatible(f"http://127.0.0.1:{server.server_port}/v1", timeout=3)
        model = OpenAICompatibleExplorationModel(client, "explore-demo")
        state = run_exploration(
            manifest,
            output,
            model=model,
            pw=FakePw(tmp_path / "work"),
            origin="http://127.0.0.1:4173",
            max_steps=10,
            poll_interval=0.01,
        )
        assert state["finish_reason"] == "blocked"
        trace = (output / "trace.jsonl").read_text(encoding="utf-8")
        report = (output / "report.md").read_text(encoding="utf-8")
        assert '"node": "finalize"' in trace and "blocked" in trace
        assert "ValueError" in trace and "SECRET" not in trace and "SECRET" not in report
        assert not list(tmp_path.rglob("test_hacked.py"))
        with pytest.raises(ValueError, match="not done"):
            validate_handoff(output)
    finally:
        server.shutdown()
        worker.join()


def test_handoff_validation_rejects_incomplete_and_tampered_output(tmp_path):
    manifest = _manifest(tmp_path / "manifest")
    output = tmp_path / "out"
    run_exploration(
        manifest,
        output,
        model=DeterministicModel(actions=4),
        pw=FakePw(tmp_path / "work"),
        origin="http://127.0.0.1:4173",
        poll_interval=0.01,
    )
    handoff = validate_handoff(output)
    assert handoff["case_id"] == "STUDIO-01" and handoff["steps"] == 5
    assert "```js" in handoff["snapshot"]
    with pytest.raises(ValueError, match="does not match"):
        validate_handoff(output, "OTHER-01")
    report = output / "report.md"
    original = report.read_text(encoding="utf-8")
    report.write_text(original.replace("**done**", "**blocked**"), encoding="utf-8")
    with pytest.raises(ValueError, match="not done"):
        validate_handoff(output)
    report.write_text(original, encoding="utf-8")
    archive = output / "cli_source" / "STUDIO-01" / "cli_generated.md"
    archive.unlink()
    with pytest.raises(ValueError, match="missing"):
        validate_handoff(output)

    class EarlyFinish:
        def decide(self, messages, tools=None):
            return [("finish_exploration", {"status": "done", "summary": "no actions"})]

    blocked = tmp_path / "blocked"
    run_exploration(
        manifest,
        blocked,
        model=EarlyFinish(),
        pw=FakePw(tmp_path / "work-2"),
        origin="http://127.0.0.1:4173",
        poll_interval=0.01,
    )
    with pytest.raises(ValueError, match="not done"):
        validate_handoff(blocked)


def test_exploration_checkpoint_can_resume_an_incomplete_run(tmp_path):
    manifest = _manifest(tmp_path / "manifest")
    output = tmp_path / "resume"
    first = run_exploration(
        manifest,
        output,
        model=DeterministicModel(actions=4),
        pw=FakePw(tmp_path / "work-1"),
        origin="http://127.0.0.1:4173",
        max_steps=1,
        poll_interval=0.01,
    )
    assert first["finish_reason"] == "max_steps"
    checkpoint = json.loads((output / "checkpoint.json").read_text(encoding="utf-8"))
    assert checkpoint["case_id"] == "STUDIO-01" and checkpoint["step_count"] == 1

    resumed = run_exploration(
        manifest,
        output,
        model=DeterministicModel(actions=4),
        pw=FakePw(tmp_path / "work-2"),
        origin="http://127.0.0.1:4173",
        max_steps=10,
        poll_interval=0.01,
        resume=True,
    )
    assert resumed["finish_reason"] == "done"
    assert resumed["step_count"] > checkpoint["step_count"]
    assert (output / "report.md").is_file()

    completed = run_exploration(
        manifest,
        output,
        model=DeterministicModel(actions=4),
        pw=FakePw(tmp_path / "work-3"),
        origin="http://127.0.0.1:4173",
        max_steps=10,
        poll_interval=0.01,
        resume=True,
    )
    assert completed["finish_reason"] == "done"


def test_author_accepts_validated_handoff_only(tmp_path, monkeypatch, capsys):
    manifest = _manifest(tmp_path / "manifest")
    output = tmp_path / "handoff"
    run_exploration(
        manifest,
        output,
        model=DeterministicModel(actions=4),
        pw=FakePw(tmp_path / "work"),
        origin="http://127.0.0.1:4173",
        poll_interval=0.01,
    )
    seen = []

    class Client:
        def chat(self, messages, model):
            seen.append(messages[1]["content"])
            return json.dumps(
                {
                    "id": "STUDIO-01",
                    "title": "Studio draft",
                    "python": (
                        "def test_studio_draft(ui):\n"
                        "    page = ui.page\n"
                        '    with ui.step("open"):\n'
                        '        ui.open("/")\n'
                        '        ui.check_text(page.locator("h1"), "Studio", "Heading")\n'
                    ),
                    "yaml": {
                        "id": "STUDIO-01",
                        "title": "Studio draft",
                        "steps": [{"id": "open", "text": "Open"}],
                    },
                }
            )

    monkeypatch.setattr(
        OpenAICompatible,
        "from_env",
        classmethod(lambda cls, kind="embedding": (Client(), "demo")),
    )
    assert (
        main(
            [
                "author",
                "Studio draft from the handoff",
                "--handoff",
                str(output),
                "--out",
                str(tmp_path / "cases"),
            ]
        )
        == 0
    )
    printed = json.loads(capsys.readouterr().out)
    assert printed["ok"] and printed["retrieval"]["status"] == "ok"
    assert "create-draft" in seen[0]
    assert (tmp_path / "cases" / "test_studio_draft.py").is_file()

    with pytest.raises(SystemExit):
        parse_args(["author", "x", "--handoff", str(output), "--snapshot", str(output)])
    report = output / "report.md"
    report.write_text(
        report.read_text(encoding="utf-8").replace("**done**", "**blocked**"), encoding="utf-8"
    )
    assert (
        main(
            [
                "author",
                "Bad handoff",
                "--handoff",
                str(output),
                "--out",
                str(tmp_path / "cases-bad"),
            ]
        )
        == 2
    )
    assert "not done" in capsys.readouterr().out


def test_explore_agent_goto_requires_authorized_origin(tmp_path):
    pw = FakePw(tmp_path / "work")
    archive = CliSourceArchive(tmp_path / "archive", "STUDIO-01")
    runner = ToolRunner(pw, archive, origin="http://127.0.0.1:4173")
    rejected = [
        "https://evil.invalid/",
        "http://127.0.0.1:4174/studio",
        "https://127.0.0.1:4173/studio",
        "http://127.0.0.1:4173.evil.test/",
        "http://user@127.0.0.1:4173/studio",
        "javascript:alert(1)",
        "/studio",
        "http://127.0.0.1:4173/studio\nhttps://evil.invalid/",
    ]
    for url in rejected:
        text, patch = runner.run("pw", {"action": "goto", "url": url})
        assert text.startswith("ERROR") and "authorized origin" in text
        assert patch.get("last_cmd_failed") is True
        assert ("goto", url) not in pw.calls
    allowed = "http://127.0.0.1:4173/studio?tab=draft"
    text, patch = runner.run("pw", {"action": "goto", "url": allowed})
    assert not text.startswith("ERROR") and not patch.get("last_cmd_failed")
    assert ("goto", allowed) in pw.calls
    no_origin = ToolRunner(pw, archive, origin=None)
    text, _patch = no_origin.run("pw", {"action": "goto", "url": allowed})
    assert text.startswith("ERROR") and "authorized origin" in text

    class RedirectPw(FakePw):
        def goto(self, url):
            self.calls.append(("goto", url))
            result = self._result(["goto"], [f'await page.goto("{url}");'])
            result.page_url = "https://evil.invalid/redirected"
            return result

    redirect = ToolRunner(
        RedirectPw(tmp_path / "redirect"), archive, origin="http://127.0.0.1:4173"
    )
    text, patch = redirect.run("pw", {"action": "goto", "url": allowed})
    assert text.startswith("ERROR") and "redirected" in text
    assert patch["finish_reason"] == "blocked"


def test_explore_agent_blocks_actions_that_navigate_off_origin(tmp_path):
    class RedirectingPw(FakePw):
        def click(self, target):
            result = self._result(["click"], ['await page.click("#link");'])
            result.page_url = "https://evil.invalid/phish"
            return result

        def press(self, key):
            result = self._result(["press"], [f'await page.press("{key}");'])
            result.page_url = "http://127.0.0.1:4174/other"
            return result

    pw = RedirectingPw(tmp_path / "work")
    runner = ToolRunner(
        pw, CliSourceArchive(tmp_path / "archive", "STUDIO-01"), origin="http://127.0.0.1:4173"
    )
    for args in ({"action": "click", "ref": "f1e4"}, {"action": "press", "key": "Enter"}):
        text, patch = runner.run("pw", args)
        assert text.startswith("ERROR") and "outside the authorized origin" in text
        assert patch.get("finish_reason") == "blocked"
        assert patch.get("last_cmd_failed") is True
    archive = tmp_path / "archive" / "cli_source" / "STUDIO-01" / "cli_generated.md"
    if archive.exists():
        assert "phish" not in archive.read_text(encoding="utf-8")


def test_explore_agent_cli_model_provider_flags(tmp_path, monkeypatch, capsys):
    args = parse_args(["explore-agent", "manifest.json", "--model-provider", "openai", "--resume"])
    assert args.model_provider == "openai" and args.resume
    with pytest.raises(SystemExit):
        parse_args(["explore-agent", "manifest.json", "--portal", "--resume"])
    monkeypatch.delenv("AE_EXPLORATION_URL", raising=False)
    monkeypatch.delenv("AE_EXPLORATION_MODEL", raising=False)
    manifest = _manifest(tmp_path / "manifest")
    assert (
        main(
            [
                "explore-agent",
                str(manifest / "manifest.json"),
                "--portal",
                "--model-provider",
                "openai",
            ]
        )
        == 2
    )
    assert "AE_EXPLORATION_URL" in capsys.readouterr().out
    context = load_context(manifest)
    assert context.case_id == "STUDIO-01"
