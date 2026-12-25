import json

import pytest

from agent_e2e.author import (
    author,
    author_from_requirement,
    author_with_verification,
    validate_case,
)
from agent_e2e.requirements import Requirement

GOOD = {
    "id": "PRINT-04",
    "title": "Check the print total",
    "python": """def test_print_total(ui):
    page = ui.page
    with ui.step("open"):
        ui.open("/")
        ui.check_text(page.get_by_test_id("total"), "$36.00", "Total")
""",
    "yaml": {
        "id": "PRINT-04",
        "title": "Check the print total",
        "steps": [{"id": "open", "text": "Open and check"}],
    },
}


def test_author_writes_pair_and_uses_sources(tmp_path):
    class Client:
        def chat(self, messages, model):
            assert "criteria" in messages[1]["content"] and "sources" in messages[1]["content"]
            return json.dumps(GOOD)

    py, yaml, sources = author("discount total", tmp_path, Client(), "demo", "button snapshot")
    assert py.is_file() and yaml.is_file() and sources
    assert py.name == "test_check_the_print_total.py"


def test_author_cli_help_mentions_verification():
    from agent_e2e.cli import parse_args

    args = parse_args(["author", "criteria", "--verify"])
    assert args.verify and args.variant == "base" and args.verify_retries == 1
    with pytest.raises(SystemExit):
        parse_args(["author", "criteria", "--verify-retries", "3"])


def test_author_feeds_verification_failure_back_into_bounded_retry(tmp_path):
    calls = []

    class Client:
        def chat(self, messages, model):
            payload = json.loads(messages[1]["content"])
            calls.append(payload)
            return json.dumps(GOOD)

    def verify(py):
        if len(calls) == 1:
            return {
                "ok": False,
                "attempts": [
                    {
                        "cases": [
                            {
                                "ops": [
                                    {
                                        "id": "op-001",
                                        "step": "open",
                                        "kind": "check_text",
                                        "label": "Total",
                                        "source": "test.py:5",
                                        "status": "failed",
                                        "error": "AssertionError",
                                        "error_category": "assertion",
                                        "expected": "$36.00",
                                        "actual": "$40.00",
                                    }
                                ]
                            }
                        ]
                    }
                ],
            }
        return {"ok": True}

    py, yaml, _, result, attempts = author_with_verification(
        "discount total", tmp_path, Client(), "demo", verify=verify, retries=1
    )
    assert result["ok"] and attempts == 2 and py.is_file() and yaml.is_file()
    assert len(calls) == 2
    assert "verification_failures" not in calls[0]
    failure = calls[1]["verification_failures"][0]
    assert failure["kind"] == "check_text" and failure["expected"] == "$36.00"
    with pytest.raises(ValueError, match="retries"):
        author_with_verification("discount total", tmp_path, Client(), "demo", retries=3)


@pytest.mark.parametrize(
    "change", [{"id": "bad id"}, {"python": "import os\ndef test_x(ui): pass"}, {"yaml": {}}]
)
def test_author_rejects_unsafe_payload(change):
    with pytest.raises(ValueError):
        validate_case({**GOOD, **change})


def test_author_requires_ordered_yaml_steps_and_rejects_page_objects():
    mismatch = {
        **GOOD,
        "python": GOOD["python"].replace('ui.step("open")', 'ui.step("wrong")'),
    }
    with pytest.raises(ValueError, match="IDs"):
        validate_case(mismatch)
    page_object = {
        **GOOD,
        "python": "class OfferPage:\n    pass\n\ndef test_print_total(ui):\n    pass\n",
    }
    with pytest.raises(ValueError, match="forbidden declaration"):
        validate_case(page_object)


def test_author_from_requirement_keeps_key_and_title(tmp_path):
    requirement = Requirement(
        "PRINT-04",
        "Check the print total",
        "discount total",
        "catalog",
        "High",
        ("Open and check",),
    )

    class Provider:
        def get(self, key=None):
            assert key is None
            return requirement

    class Client:
        def chat(self, messages, model):
            payload = messages[1]["content"]
            assert "PRINT-04" in payload and "Check the print total" in payload
            assert "test_steps" in payload
            return json.dumps(GOOD)

    py, yaml, _ = author_from_requirement(Provider(), None, tmp_path, Client(), "demo")
    assert py.is_file() and yaml.is_file()
    saved = yaml.read_text(encoding="utf-8")
    assert "requirement:" in saved and "test_steps:" in saved and "catalog" in saved

    class WrongClient:
        def chat(self, messages, model):
            return json.dumps({**GOOD, "title": "Rewritten title"})

    with pytest.raises(ValueError, match="requirement"):
        author_from_requirement(Provider(), None, tmp_path / "other", WrongClient(), "demo")

    class StepMismatchProvider:
        def get(self, key=None):
            return Requirement(
                "PRINT-04",
                "Check the print total",
                "discount total",
                test_steps=("One", "Two"),
            )

    with pytest.raises(ValueError, match="test steps"):
        author_from_requirement(
            StepMismatchProvider(), None, tmp_path / "mismatch", Client(), "demo"
        )


def test_author_uses_injected_knowledge_provider(tmp_path):
    seen = []

    class Knowledge:
        def search(self, query, limit=3):
            seen.append((query, limit))
            return [{"file": "note.md", "line": 1, "text": "Keep the total at $36.00."}]

    class Client:
        def chat(self, messages, model):
            assert "note.md#L1" in messages[1]["content"]
            return json.dumps(GOOD)

    author("discount total", tmp_path, Client(), "demo", knowledge=Knowledge())
    assert seen == [("discount total", 5)]
