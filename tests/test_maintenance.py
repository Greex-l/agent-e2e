import json
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from agent_e2e.cli import main, parse_args
from agent_e2e.guard import verdict
from agent_e2e.maintenance import check_edit, suggest
from agent_e2e.runner import DEMO
from agent_e2e.shards import Case, _expects_fixture, inspect_group, partition, prepare
from tools.local_model import propose


def test_balance_and_case_identity(tmp_path):
    cases = prepare(None, tmp_path, 100)
    assert len(cases) == 103
    group = partition(cases, 10, {cases[0].key: 20000})
    assert len(group) == 10 and len(group[0]) == 1
    assert {case for shard in group for case in shard} == set(cases)
    assert max(map(len, group)) <= 12
    copy = tmp_path / "test_duplicate.py"
    copy.write_text("pass", encoding="utf-8")
    copy.with_suffix(".yaml").write_bytes(cases[0].file.with_suffix(".yaml").read_bytes())
    with pytest.raises(ValueError, match="Duplicate"):
        prepare(tmp_path, tmp_path.parent / (tmp_path.name + "-duplicate"), 0)


@pytest.mark.parametrize(
    "exit_code,count,status",
    [(0, 0, "passed"), (0, 2, "passed"), (124, 1, "passed"), (0, 1, "blocked"), (0, 1, "skipped")],
)
def test_incomplete_group(tmp_path, exit_code, count, status):
    case = prepare(None, tmp_path, 0)[0]
    record = {"status": status, "plan": {"id": case.key}, "ops": [], "signals": []}
    data = {"attempts": [{"cases": [record] * count}], "exits": [exit_code]}
    assert inspect_group([case], data, "group")[0]["status"] == "blocked"


def test_fixture_detection_uses_parameters_and_yaml_declaration(tmp_path):
    test = tmp_path / "test_order.py"
    test.with_suffix(".yaml").write_text(
        "id: FIX-01\ntitle: Fixture use\nsteps: [{id: check, text: Check}]\n",
        encoding="utf-8",
    )
    test.write_text(
        "import pytest\n\n"
        "@pytest.mark.parametrize('qty', [1])\n"
        "def test_plain(ui, qty):\n"
        "    pass\n",
        encoding="utf-8",
    )
    plain = Case(test, "FIX-01", "Fixture use", "checkout")
    assert not _expects_fixture(plain)
    test.write_text("def test_order(ui, make_order):\n    pass\n", encoding="utf-8")
    assert _expects_fixture(plain)


def test_custom_cleanup_without_fixture_signals_is_unknown_and_blocked(tmp_path):
    case = prepare(None, tmp_path, 0)[0]
    plan_path = case.file.with_suffix(".yaml")
    plan = plan_path.read_text(encoding="utf-8")
    plan_path.write_text(plan + "fixture: synthetic\n", encoding="utf-8")
    record = {
        "status": "passed",
        "plan": {"id": case.key},
        "ops": [],
        "signals": [],
        "phases": {"setup": "passed", "teardown": "passed"},
    }
    row = inspect_group(
        [case],
        {"attempts": [{"cases": [record]}], "exits": [0]},
        "custom",
        require_cleanup=True,
    )[0]
    assert row["cleanup"] == "unknown" and row["status"] == "blocked"


def test_proposal_and_guard(tmp_path):
    case = next(c for c in prepare(None, tmp_path, 0) if c.key == "PRINT-01")
    code = case.file.read_text(encoding="utf-8")
    line = next(i for i, text in enumerate(code.splitlines(), 1) if "Add to basket" in text)
    packet = {
        "category": "locator-review",
        "source": code,
        "failures": [
            {
                "source": f"test_offer.py:{line}",
                "error": "TimeoutError",
                "kind": "click",
                "label": "Add one print",
                "step": "choose",
            }
        ],
        "sources": [{"file": "docs.md", "line": 5, "text": "Confirm the unique buy-print button."}],
        "outline": [{"tag": "button", "testid": "buy-print", "text": "Add print"}],
    }

    def select(prompt, choices):
        assert "docs.md#L5" in prompt and "Add to basket" in prompt
        assert choices == ["buy-print", "REVIEW"]
        return "buy-print"

    patch = propose(packet, select)
    assert patch["decision"] == "repair" and verdict(code, patch["candidate"])["allowed"]
    assert propose(packet, lambda *args: "REVIEW") == {"decision": "review"}
    assert propose({**packet, "outline": packet["outline"] * 2}, select) == {"decision": "review"}
    assert propose({**packet, "sources": []}, select) == {"decision": "review"}
    adapter = tmp_path / "propose.py"
    adapter.write_text(
        "import json,sys\np=json.load(sys.stdin)\nassert p['sources'] and p['round']==1\nprint(json.dumps({'decision':'repair','candidate':p['source'].replace('$36.00','$40.00')}))",
        encoding="utf-8",
    )
    options = parse_args(["maintain", "--proposer", str(adapter)])
    candidate = suggest(options, packet, code, 1)
    assert (
        check_edit(options, tmp_path, "patch", case, candidate, code, tmp_path)[0]
        == "guard-blocked"
    )
    assert case.file.read_text(encoding="utf-8") == code


def test_complete_loop(tmp_path, capsys):
    before = (DEMO / "test_offer.py").read_bytes()
    counts = tmp_path / "summary.json"
    # Two copies of the basket test share a function name inside one shard.
    assert (
        main(
            [
                "maintain",
                "--variant",
                "intermittent",
                "--workers",
                "2",
                "--shards",
                "2",
                "--baskets",
                "3",
                "--streak",
                "2",
                "--out",
                str(tmp_path),
                "--ci-summary",
                str(counts),
            ]
        )
        == 0
    )
    root = next(tmp_path.glob("maintenance-*"))
    summary = json.loads(counts.read_text())
    assert summary["total"] == 6 and summary["final"] == {"passed": 6}
    assert summary["waves"] == 3 and summary["unstable"] == summary["repaired"] == 1
    assert summary["created"] == summary["cleaned"] == 12
    assert "PRINT-01" not in counts.read_text()
    assert (DEMO / "test_offer.py").read_bytes() == before
    capsys.readouterr()
    assert main(["triage", str(root)]) == 0
    queue = json.loads(capsys.readouterr().out)
    assert not queue["review"] and queue["resolved"][0]["references"][0].startswith("catalog.md")
    assert next(root.rglob("change.diff")).is_file()
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.goto((root / "index.html").as_uri())
        page.locator("#filter").select_option("unstable")
        assert "PRINT-01" in page.locator("#rows").inner_text()
        page.locator("#rail button").last.click()
        assert "No matching cases" in page.locator("#rows").inner_text()
        for href in page.locator("a").evaluate_all("items=>items.map(a=>a.getAttribute('href'))"):
            assert (root / Path(href)).is_file()
        browser.close()


def test_suspended_issue_keeps_verified_patch_and_retry_feedback(tmp_path, monkeypatch):
    suite = tmp_path / "suite"
    suite.mkdir()
    for name in ("test_offer.py", "test_offer.yaml"):
        (suite / name).write_bytes((DEMO / name).read_bytes())
    (suite / "test_product.py").write_text(
        "def test_wrong_total(ui):\n"
        "    page = ui.page\n"
        '    with ui.step("verify"):\n'
        '        ui.open("/")\n'
        '        ui.check_text(page.get_by_test_id("total"), "$999.00", "Total")\n',
        encoding="utf-8",
    )
    (suite / "test_product.yaml").write_text(
        "id: PRINT-99\n"
        "title: Product failure control\n"
        "steps:\n"
        "  - id: verify\n"
        "    text: Check a deliberately wrong total.\n",
        encoding="utf-8",
    )
    log = tmp_path / "adapter.jsonl"
    adapter = tmp_path / "adapter.py"
    adapter.write_text(
        """import json, os, sys

packet = json.load(sys.stdin)
with open(os.environ["AE_TEST_ADAPTER_LOG"], "a", encoding="utf-8") as handle:
    handle.write(json.dumps({
        "round": packet["round"],
        "previous_candidate": packet.get("previous_candidate"),
        "previous_failures": packet.get("previous_failures"),
    }) + "\\n")
old = 'page.get_by_role("button", name="Add to basket")'
if packet["round"] == 1:
    candidate = packet["source"].replace(old, 'page.get_by_test_id("missing-control")')
else:
    assert "missing-control" in (packet.get("previous_candidate") or "")
    failures = packet.get("previous_failures") or []
    assert failures and failures[0]["kind"] == "click"
    candidate = packet["source"].replace(old, 'page.get_by_test_id("buy-print")')
print(json.dumps({"decision": "repair", "candidate": candidate}))
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("AE_TEST_ADAPTER_LOG", str(log))
    code = main(
        [
            "maintain",
            "--suite",
            str(suite),
            "--variant",
            "drift",
            "--workers",
            "1",
            "--shards",
            "1",
            "--rounds",
            "2",
            "--probe",
            "1",
            "--out",
            str(tmp_path / "out"),
            "--proposer",
            str(adapter),
        ]
    )
    assert code == 1
    root = next((tmp_path / "out").glob("maintenance-*"))
    state = json.loads((root / "maintenance.json").read_text(encoding="utf-8"))
    assert state["status"] == "blocked"
    assert state["summary"]["repaired"] == 1
    assert state["summary"]["suspended"] >= 1
    final = {row["id"]: row for row in state["waves"][-1]["cases"]}
    assert final["PRINT-01"]["status"] == "passed"
    assert final["PRINT-99"]["status"] == "failed"
    rounds = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert [item["round"] for item in rounds] == [1, 2]
    assert "missing-control" in rounds[1]["previous_candidate"]
    assert rounds[1]["previous_failures"][0]["kind"] == "click"
    assert rounds[1]["previous_failures"][0]["error_category"] == "timeout"
    assert next(root.rglob("change.diff")).is_file()
