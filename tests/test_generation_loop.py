import hashlib
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import yaml

from agent_e2e.archive import CliSourceArchive
from agent_e2e.author import author_requirement
from agent_e2e.cli import main
from agent_e2e.requirements import Requirement


def test_cli_source_archive_is_append_only_and_masks_blocks(tmp_path):
    archive = CliSourceArchive(tmp_path, "PRINT-04")
    first = archive.append_artifact("exploration.json", '{"raw":1}', source="exploration.json")
    second = archive.append_artifact("exploration.json", '{"raw":2}', source="exploration.json")
    assert first.name == "0001-exploration.json" and second.name == "0002-exploration.json"
    assert first.read_text(encoding="utf-8") == '{"raw":1}'
    assert second.read_text(encoding="utf-8") == '{"raw":2}'
    rows = [json.loads(line) for line in archive.index.read_text(encoding="utf-8").splitlines()]
    assert [row["sha256"] for row in rows] == [
        hashlib.sha256(b'{"raw":1}').hexdigest(),
        hashlib.sha256(b'{"raw":2}').hexdigest(),
    ]
    assert (
        archive.path.parent.name == "PRINT-04" and archive.path.parent.parent.name == "cli_source"
    )
    archive.append_section("Login")
    archive.append_blocks(
        ["await page.fill('#password', 'synthetic-value');"], secrets=["synthetic-value"]
    )
    text = archive.path.read_text(encoding="utf-8")
    assert "```js" in text and "[masked]" in text and "synthetic-value" not in text


def test_author_requirement_makes_one_pair_per_step(tmp_path):
    requirement = Requirement(
        "PRINT-04",
        "Stable total",
        "Keep $36.00",
        "catalog",
        "High",
        ("Add one print.", "Apply the offer."),
    )
    calls = []

    class Client:
        def chat(self, messages, model):
            payload = json.loads(messages[1]["content"])
            details = payload["requirement"]
            calls.append((details["case_id"], details["step_index"], details["step"]))
            assert details["test_steps"] == [details["step"]]
            step_id = f"step{details['step_index']}"
            return json.dumps(
                {
                    "id": details["case_id"],
                    "title": f"Stable total · step {details['step_index']}",
                    "python": (
                        f"def test_step_{details['step_index']}(ui):\n"
                        "    page = ui.page\n"
                        f'    with ui.step("{step_id}"):\n'
                        '        ui.open("/")\n'
                        '        ui.check_text(page.locator("h1"), "Dune Light", "Heading")\n'
                    ),
                    "yaml": {
                        "id": details["case_id"],
                        "title": f"Stable total · step {details['step_index']}",
                        "steps": [{"id": step_id, "text": details["step"]}],
                    },
                }
            )

    outcomes = iter([True, False])
    results = author_requirement(
        requirement,
        tmp_path,
        Client(),
        "demo",
        verify=lambda _path: {"ok": next(outcomes)},
        retries=0,
    )
    assert calls == [
        ("PRINT-04-01", 1, "Add one print."),
        ("PRINT-04-02", 2, "Apply the offer."),
    ]
    assert [item["verified"] for item in results] == [True, False]
    assert len({item["python"].name for item in results}) == 2
    for item in results:
        plan = yaml.safe_load(item["yaml"].read_text(encoding="utf-8"))
        assert plan["requirement"]["key"] == "PRINT-04"
        assert plan["requirement"]["step_index"] == item["step_index"]
        assert plan["requirement"]["step"] == item["step"]
        assert plan["requirement"]["test_steps"] == list(requirement.test_steps)
        assert len(plan["steps"]) == 1


def _start_fake_model():
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            payload = json.loads(body["messages"][1]["content"])
            details = payload["requirement"]
            calls.append((details["case_id"], details["step_index"], details["step"]))
            index = details["step_index"]
            step_id = "add" if index == 1 else "apply"
            if index == 1:
                python = (
                    "def test_add_print(ui):\n"
                    "    page = ui.page\n"
                    '    with ui.step("add"):\n'
                    '        ui.open("/")\n'
                    '        ui.click(page.get_by_role("button", name="Add to basket"), "Add one print")\n'
                    '        ui.check_text(page.get_by_test_id("subtotal"), "$40.00", "Subtotal")\n'
                )
            else:
                python = (
                    "def test_apply_offer(ui):\n"
                    "    page = ui.page\n"
                    '    with ui.step("apply"):\n'
                    '        ui.open("/")\n'
                    '        ui.click(page.get_by_role("button", name="Add to basket"), "Add one print")\n'
                    '        ui.fill(page.get_by_role("textbox", name="Offer code"), "PAPER10", "Offer")\n'
                    '        ui.click(page.get_by_role("button", name="Apply"), "Apply code")\n'
                    '        ui.check_text(page.get_by_test_id("total"), "$36.00", "Total")\n'
                )
            content = json.dumps(
                {
                    "id": details["case_id"],
                    "title": f"Studio discount steps · step {index}",
                    "python": python,
                    "yaml": {
                        "id": details["case_id"],
                        "title": f"Studio discount steps · step {index}",
                        "steps": [{"id": step_id, "text": details["step"]}],
                    },
                }
            )
            encoded = json.dumps(
                {"choices": [{"finish_reason": "stop", "message": {"content": content}}]}
            ).encode()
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
    return server, worker, calls


def _requirement_file(tmp_path):
    source = tmp_path / "requirement.md"
    source.write_text(
        "# PRINT-04\n"
        "Title: Studio discount steps\n"
        "Component: catalog\n"
        "Priority: High\n\n"
        "## Acceptance criteria\n\n"
        "- Add one print and apply PAPER10.\n\n"
        "## Test steps\n\n"
        "- Add one Dune Light print and see the $40.00 subtotal.\n"
        "- Apply PAPER10 and see the $36.00 total.\n",
        encoding="utf-8",
    )
    return source


def _fake_env(monkeypatch, port):
    monkeypatch.setenv("AE_GENERATION_URL", f"http://127.0.0.1:{port}/v1")
    monkeypatch.setenv("AE_GENERATION_MODEL", "fake-model")
    monkeypatch.delenv("AE_GENERATION_API_KEY", raising=False)
    monkeypatch.delenv("AE_API_KEY", raising=False)


def test_author_fake_multi_step_end_to_end(tmp_path, monkeypatch):
    server, worker, calls = _start_fake_model()
    try:
        _fake_env(monkeypatch, server.server_port)
        requirement = _requirement_file(tmp_path)
        snapshot = tmp_path / "exploration.json"
        snapshot.write_text('{"commands":[{"stdout":"snapshot"}]}', encoding="utf-8")
        cases = tmp_path / "cases"
        status = tmp_path / "status.json"
        archive = tmp_path / "archive"
        code = main(
            [
                "author-local",
                str(requirement),
                "--out",
                str(cases),
                "--verify",
                "--verify-retries",
                "0",
                "--writeback",
                str(status),
                "--cli-source",
                str(archive),
                "--snapshot",
                str(snapshot),
            ]
        )
        assert code == 0
        pairs = sorted(p for p in cases.glob("test_*.py"))
        assert len(pairs) == 2 and all(p.with_suffix(".yaml").is_file() for p in pairs)
        plans = [yaml.safe_load(p.with_suffix(".yaml").read_text(encoding="utf-8")) for p in pairs]
        assert [plan["id"] for plan in plans] == ["PRINT-04-01", "PRINT-04-02"]
        assert [plan["requirement"]["step_index"] for plan in plans] == [1, 2]
        entry = json.loads(status.read_text(encoding="utf-8"))["requirements"]["PRINT-04"]
        assert entry["status"] == "automated" and entry["verified"] is True
        assert entry["automated_steps"] == [
            "Add one Dune Light print and see the $40.00 subtotal.",
            "Apply PAPER10 and see the $36.00 total.",
        ]
        assert entry["manual_steps"] == [] and len(entry["cases"]) == 2
        raw = archive / "cli_source" / "PRINT-04" / "0001-exploration.json"
        assert raw.read_text(encoding="utf-8") == snapshot.read_text(encoding="utf-8")
        assert (raw.parent / "index.jsonl").is_file()
        assert calls == [
            ("PRINT-04-01", 1, "Add one Dune Light print and see the $40.00 subtotal."),
            ("PRINT-04-02", 2, "Apply PAPER10 and see the $36.00 total."),
        ]
    finally:
        server.shutdown()
        worker.join()


def test_author_fake_writeback_partial_keeps_manual_steps(tmp_path, monkeypatch):
    server, worker, _calls = _start_fake_model()
    try:
        _fake_env(monkeypatch, server.server_port)
        requirement = _requirement_file(tmp_path)
        status = tmp_path / "status.json"
        monkeypatch.setattr(
            "agent_e2e.cli.run_suite",
            lambda targets, out, **kwargs: {
                "ok": not str(targets[0]).endswith("step_2.py"),
            },
        )
        code = main(
            [
                "author-fake",
                str(requirement),
                "--out",
                str(tmp_path / "cases"),
                "--verify",
                "--verify-retries",
                "0",
                "--writeback",
                str(status),
            ]
        )
        assert code == 1
        entry = json.loads(status.read_text(encoding="utf-8"))["requirements"]["PRINT-04"]
        assert entry["status"] == "partial" and entry["verified"] is False
        assert entry["automated_steps"] == ["Add one Dune Light print and see the $40.00 subtotal."]
        assert entry["manual_steps"] == ["Apply PAPER10 and see the $36.00 total."]
    finally:
        server.shutdown()
        worker.join()
