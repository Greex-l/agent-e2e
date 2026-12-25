import json

import pytest
from playwright.sync_api import sync_playwright

from agent_e2e.cli import parse_args
from agent_e2e.report import publish_latest, render
from agent_e2e.runner import summarize
from agent_e2e.shards import prepare
from agent_e2e.summary import checkpoint


def sample_run():
    plan = {
        "id": "PRINT-01",
        "title": "Apply a studio discount",
        "owner": "studio",
        "steps": [
            {"id": "choose", "text": "Add one print"},
            {"id": "receipt", "text": "Check the total"},
        ],
    }
    other_plan = {
        "id": "PRINT-03",
        "title": "Apply the offer to two prints",
        "owner": "catalog",
        "steps": [{"id": "verify", "text": "Check two prints"}],
    }
    return {
        "schema": 1,
        "environment": "bug",
        "capture": False,
        "ok": False,
        "exits": [1, 0],
        "attempts": [
            {
                "folder": "attempt-01",
                "exit": 1,
                "seconds": 2.0,
                "cases": [
                    {
                        "seq": 1,
                        "test": "test_offer.py::test_studio_discount",
                        "status": "failed",
                        "plan": plan,
                        "ops": [
                            {
                                "id": "op-001",
                                "step": "choose",
                                "kind": "click",
                                "label": "Add one print",
                                "source": "test_offer.py:8",
                                "status": "passed",
                                "ms": 10,
                            },
                            {
                                "id": "op-002",
                                "step": "receipt",
                                "kind": "check_text",
                                "label": "Total",
                                "source": "test_offer.py:16",
                                "status": "failed",
                                "error": "AssertionError",
                                "error_category": "assertion",
                                "expected": "$36.00",
                                "actual": "$40.00",
                                "ms": 1800,
                                "after": "case-001/op-002-after.png",
                                "after_dom": "case-001/op-002-after.json",
                            },
                        ],
                        "signals": [{"kind": "http", "op": 1, "status": 200}],
                    },
                    {
                        "seq": 2,
                        "test": "test_quantity.py::test_two_prints",
                        "status": "passed",
                        "plan": other_plan,
                        "ops": [
                            {
                                "id": "op-001",
                                "step": "verify",
                                "kind": "check_text",
                                "label": "Total",
                                "source": "test_quantity.py:12",
                                "status": "passed",
                                "ms": 8,
                            }
                        ],
                        "signals": [],
                    },
                ],
            },
            {
                "folder": "attempt-02",
                "exit": 0,
                "seconds": 1.5,
                "cases": [
                    {
                        "seq": 1,
                        "test": "test_offer.py::test_studio_discount",
                        "status": "passed",
                        "plan": plan,
                        "ops": [
                            {
                                "id": "op-001",
                                "step": "choose",
                                "kind": "click",
                                "label": "Add one print",
                                "source": "test_offer.py:8",
                                "status": "passed",
                                "ms": 9,
                            }
                        ],
                        "signals": [],
                    },
                    {
                        "seq": 2,
                        "test": "test_quantity.py::test_two_prints",
                        "status": "passed",
                        "plan": other_plan,
                        "ops": [],
                        "signals": [],
                    },
                ],
            },
        ],
        "cases": [
            {
                "test": "test_offer.py::test_studio_discount",
                "case": "PRINT-01",
                "title": "Apply a studio discount",
                "owner": "studio",
                "history": ["failed", "passed"],
                "status": "unstable",
                "failures": [
                    {
                        "attempt": "attempt-01",
                        "operation": "op-002",
                        "step": "receipt",
                        "kind": "check_text",
                        "label": "Total",
                        "source": "test_offer.py:16",
                        "error": "AssertionError",
                        "evidence": "attempt-01/case-001/op-002-after.json",
                        "error_category": "assertion",
                        "expected": "$36.00",
                        "actual": "$40.00",
                    }
                ],
            },
            {
                "test": "test_quantity.py::test_two_prints",
                "case": "PRINT-03",
                "title": "Apply the offer to two prints",
                "owner": "catalog",
                "history": ["passed", "passed"],
                "status": "passed",
                "failures": [],
            },
        ],
    }


def test_execution_log_and_owner_propagation(tmp_path):
    cases = prepare(None, tmp_path / "suite", 1)
    owners = {case.key: case.owner for case in cases}
    assert owners["PRINT-01"] == "studio" and owners["PRINT-03"] == "catalog"
    assert owners["BASKET-001"] == "studio"
    data = summarize(
        [
            {
                "folder": "attempt-01",
                "exit": 0,
                "cases": [
                    {
                        "test": "t.py::test_x",
                        "seq": 1,
                        "status": "passed",
                        "ops": [],
                        "plan": {"id": "X-01", "title": "Owner check", "owner": "studio"},
                    }
                ],
            }
        ]
    )
    assert data["cases"][0]["owner"] == "studio"

    out = tmp_path / "report"
    out.mkdir()
    payload = sample_run()
    render(out, payload)
    log = (out / "execution.md").read_text(encoding="utf-8")
    assert "Owner: studio" in log and "#### receipt" in log
    assert "expected `$36.00`" in log and "actual `$40.00`" in log
    assert "attempt-01/case-001/op-002-after.json" in log
    assert "PRINT-01 · unstable · failed → passed · owner studio" in log


def test_run_report_owner_filter_bilingual_and_retries(tmp_path):
    out = tmp_path / "run"
    out.mkdir()
    render(out, sample_run())
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto((out / "index.html").as_uri())
        assert page.locator("#case option").count() == 2
        assert page.locator("#retry-body tr").count() == 2
        assert "failed" in page.locator("#retry-body").inner_text()
        page.locator("#owner").select_option("studio")
        assert page.locator("#case option").count() == 1
        assert page.locator("#retry-body tr").count() == 1
        assert "PRINT-01" in page.locator("#retry-body").inner_text()
        page.locator("#owner").select_option("")
        page.locator("#filter").click()
        assert page.locator(".op").count() == 1
        page.locator("#lang-zh").click()
        assert "需要复核" in page.locator("#title").inner_text()
        assert "仅看失败" in page.locator("#filter").inner_text()
        assert "尝试与重试" in page.locator("#retries-title").inner_text()
        page.locator("#lang-en").click()
        assert page.locator("#title").inner_text() == "Review required"
        page.set_viewport_size({"width": 390, "height": 840})
        assert page.evaluate("document.documentElement.scrollWidth") <= 390
        assert not errors
        browser.close()


def test_run_report_retry_pagination(tmp_path):
    out = tmp_path / "paged"
    out.mkdir()
    payload = sample_run()
    payload["attempts"] = []
    payload["exits"] = []
    payload["ok"] = True
    payload["cases"] = [
        {
            "test": f"t.py::test_{index}",
            "case": f"CASE-{index:02d}",
            "title": f"Case {index}",
            "owner": "studio" if index % 2 else "catalog",
            "history": ["passed"],
            "status": "passed",
            "failures": [],
        }
        for index in range(10)
    ]
    render(out, payload)
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.goto((out / "index.html").as_uri())
        assert page.locator("#retry-body tr").count() == 8
        assert page.locator("#retry-info").inner_text() == "Page 1 / 2"
        page.locator("#retry-next").click()
        assert page.locator("#retry-body tr").count() == 2
        assert page.locator("#retry-info").inner_text() == "Page 2 / 2"
        page.locator("#owner").select_option("studio")
        assert page.locator("#retry-body tr").count() == 5
        assert page.locator("#retry-info").inner_text() == "Page 1 / 1"
        browser.close()


def test_maintenance_report_owner_filter_pagination_and_language(tmp_path):
    rows = [
        {
            "id": f"CASE-{index:02d}",
            "title": f"Case {index}",
            "feature": "checkout",
            "owner": "studio" if index % 2 else "catalog",
            "status": "passed",
            "history": ["passed"],
            "reason": "passed",
            "folder": "wave-01/shard-001",
            "failures": [],
            "ms": 10,
            "created": 0,
            "cleaned": 0,
            "cleanup": "verified",
        }
        for index in range(25)
    ]
    state = {
        "schema": 1,
        "status": "verified",
        "goal": 2,
        "streak": 2,
        "workers": 2,
        "repair_workers": 1,
        "variant": "base",
        "proposer": "reference",
        "seconds": 1.2,
        "total": 25,
        "waves": [
            {
                "name": "wave-01",
                "seconds": 1.0,
                "groups": 1,
                "problems": [],
                "ok": True,
                "cases": rows,
            }
        ],
        "issues": [],
    }
    checkpoint(tmp_path, state, None)
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto((tmp_path / "index.html").as_uri())
        assert page.locator("#rows tr").count() == 20
        assert "Page 1 / 2" in page.locator("#page-info").inner_text()
        page.locator("#page-next").click()
        assert page.locator("#rows tr").count() == 5
        page.locator("#owner").select_option("studio")
        assert page.locator("#rows tr").count() == 12
        assert "Page 1 / 1" in page.locator("#page-info").inner_text()
        assert page.locator("#th-owner").text_content() == "Owner"
        page.locator("#lang-zh").click()
        assert page.locator("#report-title").inner_text() == "维护报告"
        assert page.locator("#th-owner").text_content() == "负责人"
        page.locator("#lang-en").click()
        assert page.locator("#report-title").inner_text() == "Maintenance report"
        page.set_viewport_size({"width": 390, "height": 840})
        assert page.evaluate("document.documentElement.scrollWidth") <= 390
        assert not errors
        browser.close()


def test_publish_latest_rotates_and_keeps_pointer(tmp_path):
    names = [f"run-2026122{index}-000000-abcdef" for index in (1, 2, 3)]
    for name in names:
        folder = tmp_path / name
        folder.mkdir()
        (folder / "index.html").write_text(name, encoding="utf-8")
        (folder / "summary.md").write_text("summary " + name, encoding="utf-8")
        (folder / "execution.md").write_text("log " + name, encoding="utf-8")
    unrelated = tmp_path / "unrelated"
    unrelated.mkdir()
    (unrelated / "keep.txt").write_text("keep", encoding="utf-8")
    publish_latest(tmp_path / names[-1], "run", keep=2)
    latest = tmp_path / "latest"
    pointer = json.loads((latest / "pointer.json").read_text(encoding="utf-8"))
    assert pointer["kind"] == "run" and pointer["report"] == names[-1]
    assert names[-1] in (latest / "index.html").read_text(encoding="utf-8")
    assert (latest / "execution.md").read_text(encoding="utf-8") == "log " + names[-1]
    assert not (tmp_path / names[0]).exists()
    assert (tmp_path / names[1]).is_dir() and (tmp_path / names[2]).is_dir()
    assert (unrelated / "keep.txt").is_file()
    with pytest.raises(ValueError):
        publish_latest(tmp_path / names[-1], "run", keep=0)
    with pytest.raises(ValueError):
        publish_latest(tmp_path / names[-1], "Bad-Kind", keep=1)
    with pytest.raises(SystemExit):
        parse_args(["run", "--keep", "0"])
