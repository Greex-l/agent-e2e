import json
from pathlib import Path

import pytest

from agent_e2e.archive import CliSourceArchive
from agent_e2e.cli import parse_args
from agent_e2e.explore_agent import BrowserCli, GoalModel, load_context, run_exploration
from agent_e2e.explore_agent.digest import build_digest_from_yaml
from agent_e2e.explore_agent.login import recover_sso
from agent_e2e.explore_agent.prompts import OPS_TAIL, build_messages
from agent_e2e.explore_agent.pw_cli import CommandResult
from agent_e2e.portal import portal


def write_manifest(directory: Path, **overrides):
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


def test_context_validation_and_docs(tmp_path):
    directory = write_manifest(
        tmp_path / "context",
        profile="qa/studio_job2",
        origin="http://127.0.0.1:4173/",
    )
    (directory / "kb-digest.md").write_text("background", encoding="utf-8")
    (directory / "case.yaml").write_text(
        "steps:\n  - id: create\n    given: A studio user\n    when: Create draft\n    then: Draft appears\n",
        encoding="utf-8",
    )
    ctx = load_context(directory)
    assert ctx.case_id == "STUDIO-01" and ctx.case_slug == "STUDIO_01"
    assert ctx.profile == "qa/studio_job2" and ctx.origin == "http://127.0.0.1:4173"
    assert set(ctx.doc_paths) == {"kb-digest.md"} and ctx.case_yaml_path is not None
    with pytest.raises(FileNotFoundError):
        load_context(tmp_path / "missing")
    with pytest.raises(ValueError, match="case_slug"):
        load_context(write_manifest(tmp_path / "bad-slug", case_slug="OTHER"))
    with pytest.raises(ValueError, match="origin"):
        load_context(write_manifest(tmp_path / "bad-origin", origin="http://user@example.test"))


def test_digest_dialog_main_loading_and_truncation():
    dialog_yaml = """- main "Workspace" [ref=f1e1]
  - heading "Studio" [ref=f1e2]
  - button "Create draft" [ref=f1e3]
  - dialog "Terms" [ref=f1e4]
    - checkbox "Accept" [ref=f1e5]
    - button "Continue" [ref=f1e6]
  - dialog "Hidden" [ref=f1e7] aria-hidden
    - button "Ignore" [ref=f1e8]
"""
    digest = build_digest_from_yaml(dialog_yaml, "http://127.0.0.1/studio", "Studio")
    assert "DIALOG: Terms" in digest and "ELEMENTS (2):" in digest
    assert "Create draft" not in digest and "Ignore" not in digest
    assert "Continue" in digest and "MAIN: empty" not in digest
    loading = build_digest_from_yaml(
        '- main [ref=f1e0]\n  - text "Loading progress"\n  - button "One" [ref=f1e2]',
        "http://127.0.0.1/",
        "Loading",
    )
    assert "LOADING: true" in loading and "MAIN: empty" in loading
    many = ['- main "Many" [ref=f1e0]']
    many += [f'  - button "B{index:03d}" [ref=f1e{index + 1}]' for index in range(160)]
    digest = build_digest_from_yaml("\n".join(many), "http://127.0.0.1/", "Many")
    assert "ELEMENTS (160):" in digest and "+20 more (middle omitted)" in digest
    assert "B000" in digest and "B159" in digest and "B130" not in digest


def test_prompts_constant_budget_and_no_credentials():
    state = {
        "goal": "Create a draft order",
        "notes": ["Use Create draft."],
        "docs_text": "Background evidence.",
        "steps_text": "### step-1\nCreate draft",
        "ops_log": [
            {"op": index, "action": "click", "target": f"f1e{index}", "ok": True}
            for index in range(1, 41)
        ],
        "scratchpad": ["Draft #1 created"],
        "current_digest": 'URL: http://127.0.0.1/studio | TITLE: Studio\nELEMENTS (1):\n  button "Create draft" [ref=f1e41]',
        "step_tag": "step-1",
        "force_directive": "Click the button now.",
        "credentials": {"username": "someone", "password": "hidden-value"},
    }
    messages = build_messages(state)
    assert OPS_TAIL == 15 and len(messages) == 2
    text = messages[1]["content"]
    assert "#40 click" in text and "#26 click" in text and "#25 click" not in text
    assert "#1 click" not in text
    assert "hidden-value" not in text and "someone" not in text
    assert "Click the button now." in text and "Draft #1 created" in text
    assert sum(len(message["content"]) for message in messages) < 10_000


class FakePw:
    def __init__(self, work_dir: Path, snapshot_text: str | None = None):
        self.work_dir = Path(work_dir)
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.snapshot_path = self.work_dir / "snapshot.yml"
        self.snapshot_path.write_text(
            snapshot_text
            or (
                '- main "Studio" [ref=f1e1]\n'
                '  - heading "Studio workspace" [ref=f1e2]\n'
                '  - paragraph "Tenant: studio" [ref=f1e3]\n'
                '  - button "Create draft" [ref=f1e4]\n'
            ),
            encoding="utf-8",
        )
        self.url = "http://127.0.0.1:4173/studio"
        self.title = "Studio workspace"
        self.calls: list[tuple] = []
        self.closed = False

    def _result(self, args, blocks=None, ok=True, error=None):
        return CommandResult(
            args=args,
            code=0 if ok else 1,
            blocks=blocks or [],
            snapshot_path=self.snapshot_path,
            page_url=self.url,
            page_title=self.title,
            error=error,
        )

    def open(self, url=None):
        self.calls.append(("open", url))
        return self._result(["open"], [f'await page.goto("{url}");'])

    def goto(self, url):
        self.calls.append(("goto", url))
        return self._result(["goto"], [f'await page.goto("{url}");'])

    def snapshot(self, target=None):
        self.calls.append(("snapshot", target))
        return self._result(["snapshot"])

    def find(self, pattern):
        self.calls.append(("find", pattern))
        return CommandResult(args=["find"], code=0, stdout='button "Create draft" [ref=f1e4]')

    def click(self, target):
        self.calls.append(("click", target))
        return self._result(["click"], ['await page.getByTestId("create-draft").click();'])

    def fill(self, target, text, submit=False):
        self.calls.append(("fill", target))
        return self._result(["fill"], ['await page.fill("#field", "value");'])

    def select(self, target, value):
        return self._result(["select"])

    def press(self, key):
        return self._result(["press"])

    def hover(self, target):
        return self._result(["hover"])

    def check(self, target):
        return self._result(["check"])

    def generate_locator(self, target):
        return CommandResult(args=["locator"], code=0, stdout='page.getByTestId("create-draft")')

    def console(self, min_level="error"):
        return CommandResult(args=["console"], code=0, stdout="")

    def close(self):
        self.closed = True
        self.calls.append(("close",))
        return self._result(["close"])


def test_graph_finish_gate_and_handoff(tmp_path):
    class EarlyFinish:
        def decide(self, messages, tools=None):
            return [("finish_exploration", {"status": "done", "summary": "no actions yet"})]

    manifest = write_manifest(tmp_path / "manifest")
    output = tmp_path / "out"
    state = run_exploration(
        manifest,
        output,
        model=EarlyFinish(),
        pw=FakePw(tmp_path / "work"),
        origin="http://127.0.0.1:4173",
        poll_interval=0.01,
    )
    assert state["finish_reason"] == "blocked"
    assert "action validation" in state["finish_summary"]
    assert state["login_ok"] is True
    assert (output / "report.md").is_file() and (output / "trace.jsonl").is_file()
    archive = output / "cli_source" / "STUDIO-01" / "cli_generated.md"
    assert archive.is_file() and "```js" in archive.read_text(encoding="utf-8")


def test_graph_completes_after_real_actions(tmp_path):
    manifest = write_manifest(tmp_path / "manifest")
    output = tmp_path / "out"
    state = run_exploration(
        manifest,
        output,
        model=GoalModel(actions=4),
        pw=FakePw(tmp_path / "work"),
        origin="http://127.0.0.1:4173",
        poll_interval=0.01,
    )
    assert state["finish_reason"] == "done" and state["step_count"] == 5
    assert "Offline exploration completed" in state["scratchpad"][0]
    archive = output / "cli_source" / "STUDIO-01" / "cli_generated.md"
    text = archive.read_text(encoding="utf-8")
    assert text.count('getByTestId("create-draft")') == 4
    assert "done" in (output / "report.md").read_text(encoding="utf-8")


def test_graph_enforce_auto_act_and_gateway_errors(tmp_path):
    class Observing:
        def decide(self, messages, tools=None):
            return [("pw", {"action": "snapshot"})]

    manifest = write_manifest(tmp_path / "manifest", goal="Create draft in studio")
    output = tmp_path / "out"
    state = run_exploration(
        manifest,
        output,
        model=Observing(),
        pw=FakePw(tmp_path / "work"),
        origin="http://127.0.0.1:4173",
        poll_interval=0.01,
    )
    assert state["finish_reason"] == "max_steps"
    assert state["auto_act_count"] == 4
    trace = (output / "trace.jsonl").read_text(encoding="utf-8")
    assert '"node": "enforce"' in trace and '"node": "auto_act"' in trace
    assert trace.count('"click": "f1e4"') == 4

    class Broken:
        def decide(self, messages, tools=None):
            raise RuntimeError("gateway token=hidden")

    output = tmp_path / "broken"
    state = run_exploration(
        manifest,
        output,
        model=Broken(),
        pw=FakePw(tmp_path / "work-2"),
        origin="http://127.0.0.1:4173",
        poll_interval=0.01,
    )
    assert state["finish_reason"] == "blocked"
    trace = (output / "trace.jsonl").read_text(encoding="utf-8")
    assert "RuntimeError" in trace and "hidden" not in trace


def test_real_portal_login_exploration_and_handoff(tmp_path):
    with portal("studio") as site:
        username, secret = site.account
        manifest = write_manifest(tmp_path / "manifest")
        output = tmp_path / "out"
        state = run_exploration(
            manifest,
            output,
            model=GoalModel(actions=4),
            origin=site.origin,
            credentials=site.account,
            headless=True,
            poll_interval=0.05,
        )
        assert state["finish_reason"] == "done" and state["login_ok"] is True
        assert state["login_fallback_needed"] is False
        archive = output / "cli_source" / "STUDIO-01" / "cli_generated.md"
        report = output / "report.md"
        trace = output / "trace.jsonl"
        archive_text = archive.read_text(encoding="utf-8")
        report_text = report.read_text(encoding="utf-8")
        trace_text = trace.read_text(encoding="utf-8")
        assert "create-draft" in archive_text and "登录" in archive_text
        assert "Studio workspace" in report_text and "done" in report_text
        assert '"node": "login"' in trace_text and '"node": "finalize"' in trace_text
        for text in (archive_text, report_text, trace_text):
            assert secret not in text and username not in text


def test_recover_sso_after_direct_navigation_bounce(tmp_path):
    with portal("studio") as site:
        browser = BrowserCli("STUDIO-01", tmp_path / "work", headless=True)
        try:
            opened = browser.open(site.origin + "/")
            assert opened.ok and "/auth/login" in (opened.page_url or "")
            archive = CliSourceArchive(tmp_path / "archive", "STUDIO-01")
            ok = recover_sso(
                browser,
                site.account[0],
                site.account[1],
                archive,
                intended_url=f"{site.origin}/portal/{site.tenant}/studio",
                poll_interval=0.05,
            )
            assert ok
            snapshot = browser.snapshot()
            assert f"/portal/{site.tenant}/studio" in (snapshot.page_url or "")
            text = archive.path.read_text(encoding="utf-8")
            assert "登录" in text and f"/portal/{site.tenant}/studio" in text
            assert site.account[1] not in text
        finally:
            browser.close()


def test_explore_agent_cli_arguments():
    args = parse_args(["explore-agent", "manifest.json", "--portal", "--max-steps", "12"])
    assert args.action == "explore-agent" and args.portal and args.max_steps == 12
    with pytest.raises(SystemExit):
        parse_args(["explore-agent", "manifest.json", "--max-steps", "0"])
