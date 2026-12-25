import json

import pytest

from agent_e2e.bench import matches
from agent_e2e.cli import parse_args
from agent_e2e.evidence import error_category, load_plan
from agent_e2e.report import render
from agent_e2e.runner import summarize
from agent_e2e.shards import classify


def attempt(state, n=1):
    return {
        "exit": 0 if state == "passed" else 1,
        "folder": f"attempt-{n:02}",
        "cases": [
            {"seq": 1, "test": "test_cart", "status": state, "ops": [], "plan": {"id": "CART-1"}}
        ],
    }


@pytest.mark.parametrize(
    ("states", "status"),
    [
        (["failed", "passed"], "unstable"),
        (["passed", "failed"], "unstable"),
        (["passed", "passed", "passed"], "passed"),
        (["blocked", "passed"], "blocked"),
        (["failed"], "failed"),
    ],
)
def test_attempt_policy(states, status):
    result = summarize([attempt(state, i) for i, state in enumerate(states)])
    assert result["ok"] is (status == "passed")
    assert result["cases"][0]["status"] == status


def test_missing_and_empty_are_not_green():
    empty = {"exit": 0, "cases": [], "folder": "attempt-02"}
    assert not summarize([empty])["ok"]
    result = summarize([attempt("passed"), empty])
    assert result["cases"][0]["status"] == "blocked"
    assert not result["ok"]


def test_infra_errors_do_not_satisfy_negative_control():
    a = attempt("failed")
    a["cases"][0]["phases"] = {"setup": "failed", "teardown": "passed"}
    for reason in ("regression", "drift"):
        assert not matches({"attempts": [a], **summarize([a])}, reason, 1)


@pytest.mark.parametrize(
    "yaml",
    [
        "id: 3",
        "id: A\ntitle: B\nsteps: []",
        "id: A\ntitle: B\nsteps: [{id: a, text: x}, {id: a, text: y}]",
        "id: A\ntitle: B\nsteps: [{id: ../../etc, text: x}]",
    ],
)
def test_invalid_plans(tmp_path, yaml):
    path = tmp_path / "case.yaml"
    path.write_text(yaml, encoding="utf-8")
    with pytest.raises(ValueError):
        load_plan(path)


def test_error_categories_and_failure_evidence_fields():
    class TimeoutError(Exception):
        pass

    assert error_category(TimeoutError("Locator.click: Timeout 1800ms exceeded")) == "timeout"
    assert (
        error_category(Exception("strict mode violation: resolved to 2 elements")) == "strict-mode"
    )
    assert error_category(Exception("subtree intercepts pointer events")) == "intercepted"
    assert error_category(Exception("Element is not visible")) == "not-actionable"
    assert error_category(AssertionError("mismatch")) == "assertion"
    assert error_category(Exception("private page text")) == "other"

    def record(kind="click", **op):
        return {
            "phases": {"setup": "passed", "teardown": "passed"},
            "ops": [{"id": "op-001", "step": "s", "kind": kind, "status": "failed", **op}],
        }

    assert classify(record(error="TimeoutError")) == "locator-review"
    assert classify(record(error="Error", error_category="strict-mode")) == "locator-review"
    assert (
        classify(record(error="TimeoutError", error_category="intercepted")) == "interaction-review"
    )
    assert classify(record(error="Error", error_category="detached")) == "interaction-review"
    assert classify(record(kind="check_text", error="AssertionError")) == "product-review"
    assert classify(record(error="Error", error_category="network")) == "execution"

    a = attempt("failed")
    a["cases"][0]["ops"] = [
        {
            "id": "op-001",
            "step": "receipt",
            "kind": "check_text",
            "label": "Total",
            "source": "test.py:5",
            "status": "failed",
            "error": "AssertionError",
            "error_category": "assertion",
            "expected": "$36.00",
            "actual": "$40.00",
            "after_dom": "case-001/op-001-after.json",
        }
    ]
    failure = summarize([a])["cases"][0]["failures"][0]
    assert failure["label"] == "Total" and failure["error"] == "AssertionError"
    assert failure["error_category"] == "assertion"
    assert failure["expected"] == "$36.00" and failure["actual"] == "$40.00"


def test_inert_html_data(tmp_path):
    payload = "</script><script>window.unwanted=true</script>"
    data = {"cases": [], "ok": False, "attempts": [], "exits": [2], "value": payload}
    render(tmp_path, data)
    assert payload not in (tmp_path / "index.html").read_text(encoding="utf-8")
    assert json.loads((tmp_path / "run.json").read_text(encoding="utf-8"))["value"] == payload


@pytest.mark.parametrize(
    "options",
    [
        ["--repeat", "0"],
        ["--timeout", "-1"],
        ["--base-url", "http://localhost"],
        ["test.py", "--base-url", "https://@example.test"],
        ["test.py", "--base-url", "https://example.test/?q=print"],
        ["test.py", "--base-url", "file:///example"],
    ],
)
def test_invalid_cli_arguments(options):
    with pytest.raises(SystemExit):
        parse_args(["run", *options])
