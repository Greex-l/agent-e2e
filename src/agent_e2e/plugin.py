"""Explicit pytest plugin, loaded by the runner only."""

import json
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from .api import seed_basket
from .evidence import Session, load_plan

RECORDS = pytest.StashKey[dict]()
ACTIVE = pytest.StashKey[Session]()


def pytest_addoption(parser):
    group = parser.getgroup("agent-e2e")
    group.addoption("--ae-output", required=True)
    group.addoption("--ae-url", required=True)
    group.addoption("--ae-shop", action="store_true")
    group.addoption("--ae-capture", action="store_true")
    group.addoption("--ae-headed", action="store_true")
    group.addoption("--ae-timeout", type=int, default=5000)


def pytest_configure(config):
    config.stash[RECORDS] = {}


def _record(item):
    records = item.config.stash[RECORDS]
    # Keep parametrization values and paths out of the serialized test identifier.
    return records.setdefault(
        item,
        {
            "seq": len(records) + 1,
            "test": item.path.name + "::" + item.name.split("[")[0],
            "status": "blocked",
            "ops": [],
            "signals": [],
            "phases": {},
        },
    )


@pytest.fixture(scope="session")
def ae_browser(pytestconfig):
    with sync_playwright() as toolkit:
        browser = toolkit.chromium.launch(headless=not pytestconfig.getoption("ae_headed"))
        try:
            yield browser
        finally:
            browser.close()


@pytest.fixture
def ui(request, ae_browser):
    config = request.config
    record = _record(request.node)
    record["plan"] = load_plan(request.node.path.with_suffix(".yaml"))
    context = ae_browser.new_context(
        base_url=config.getoption("ae_url"), viewport={"width": 1280, "height": 800}
    )
    try:
        session = Session(
            context.new_page(),
            record,
            Path(config.getoption("ae_output")),
            config.getoption("ae_capture"),
            config.getoption("ae_timeout"),
        )
        request.node.stash[ACTIVE] = session
        yield session
    finally:
        context.close()


@pytest.fixture
def saved_basket(ui, pytestconfig):
    if not pytestconfig.getoption("ae_shop"):
        raise pytest.UsageError("saved_basket requires the built-in shop")
    with seed_basket(
        pytestconfig.getoption("ae_url"),
        ui.record["plan"]["basket"]["quantity"],
        ui.record["signals"].append,
    ) as url:
        yield url


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item):
    result = yield
    if ACTIVE in item.stash:
        item.stash[ACTIVE].finish()
    return result


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    report = yield
    data = _record(item)
    data["phases"][report.when] = report.outcome
    if hasattr(report, "wasxfail"):
        data["expected_failure"] = True
    if report.failed:
        data["exception"] = call.excinfo.typename if call.excinfo else "Failed"
    states = list(data["phases"].values())
    if "failed" in states:
        data["status"] = "failed"
    elif states == ["passed"] * 3 and data["ops"] and not data.get("expected_failure"):
        data["status"] = "passed"
    else:
        data["status"] = "blocked"
    return report


def pytest_sessionfinish(session, exitstatus):
    path = Path(session.config.getoption("ae_output")) / "results.json"
    payload = list(session.config.stash[RECORDS].values())
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
