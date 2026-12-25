"""Launch real subprocesses so pytest outcome handling is exercised end to end."""

import json

from playwright.sync_api import sync_playwright

from agent_e2e.app import storefront
from agent_e2e.runner import DEMO, run_suite


def test_report_and_images(tmp_path):
    data = run_suite([], tmp_path)
    assert data["ok"] and len(data["cases"]) == 3
    directory = tmp_path / "attempt-01"
    events = [
        json.loads(line)
        for line in (directory / "events.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert all((directory / e["after"]).is_file() for e in events)
    assert all((directory / e["after_dom"]).is_file() for e in events)
    assert all(e["source"].startswith("test_") for e in events)
    assert not any(
        "PAPER10" in (directory / e["after_dom"]).read_text(encoding="utf-8") for e in events
    )
    for name in ("console.jsonl", "network.jsonl"):
        assert (directory / name).is_file()
    network = (directory / "network.jsonl").read_text(encoding="utf-8")
    assert "127.0.0.1" not in network and "http://" not in network
    network_rows = [json.loads(line) for line in network.splitlines()]
    assert network_rows and all(row["kind"] in {"http", "requestfailed"} for row in network_rows)
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto((tmp_path / "index.html").as_uri())
        assert page.locator("#case option").count() == 3
        assert page.locator("img").evaluate("n => n.naturalWidth > 0")
        page.get_by_role("button", name="Failures only").click()
        assert page.locator(".op").count() == 0
        page.get_by_role("button", name="Failures only").click()
        page.locator(".op").nth(1).click()
        page.get_by_role("button", name="Before", exact=True).click()
        assert page.locator("img").get_attribute("src").endswith("-before.png")
        page.set_viewport_size({"width": 390, "height": 840})
        assert page.evaluate("document.documentElement.scrollWidth") <= 390
        assert not errors
        browser.close()


def test_external_target_defaults_to_metadata(tmp_path):
    with storefront() as url:
        data = run_suite([str(DEMO / "test_offer.py")], tmp_path, base_url=url)
    assert data["ok"] and not data["capture"]
    assert not list(tmp_path.rglob("*.png"))
    assert not list(tmp_path.rglob("*-after.json"))
    assert url not in (tmp_path / "run.json").read_text(encoding="utf-8")
    for op in data["attempts"][0]["cases"][0]["ops"]:
        assert "expected" not in op and "actual" not in op


def test_mixed_attempts_never_go_green(tmp_path):
    # A one-shot fault local to this test. The second process sees the marker.
    test = tmp_path / "test_transient.py"
    test.write_text(
        """
from pathlib import Path

def test_transient(ui):
    marker=Path(__file__).with_suffix(".seen")
    with ui.step("load"):
        ui.open()
        expected="Dune Light" if marker.exists() else "First attempt fault"
        marker.touch()
        ui.check_text(ui.page.locator("h1"),expected,"Heading")
        ui.check_text(ui.page.locator("h2"),"Your basket","Independent second check")
""",
        encoding="utf-8",
    )
    test.with_suffix(".yaml").write_text(
        "id: T1\ntitle: Temporary\nsteps: [{id: load, text: Open}]", encoding="utf-8"
    )
    data = run_suite([str(test)], tmp_path / "runs", repeat=2, timeout=800, capture=False)
    assert not data["ok"]
    assert data["exits"] == [1, 0]
    assert data["cases"][0]["status"] == "unstable"
    assert data["attempts"][0]["cases"][0]["ops"][-1]["status"] == "passed"
