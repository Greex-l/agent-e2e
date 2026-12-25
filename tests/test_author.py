import json

import pytest

from agent_e2e.author import author, validate_case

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
    assert args.verify and args.variant == "base"


@pytest.mark.parametrize(
    "change", [{"id": "bad id"}, {"python": "import os\ndef test_x(ui): pass"}, {"yaml": {}}]
)
def test_author_rejects_unsafe_payload(change):
    with pytest.raises(ValueError):
        validate_case({**GOOD, **change})


def test_author_requires_ordered_yaml_steps_and_bounded_opens():
    mismatch = {
        **GOOD,
        "python": GOOD["python"].replace('ui.step("open")', 'ui.step("wrong")'),
    }
    with pytest.raises(ValueError, match="IDs"):
        validate_case(mismatch)
    too_many = {
        **GOOD,
        "python": GOOD["python"].replace(
            'ui.check_text(page.get_by_test_id("total"), "$36.00", "Total")',
            'ui.open("/a")\n        ui.open("/b")\n        ui.open("/c")',
        ),
    }
    with pytest.raises(ValueError, match="two pages"):
        validate_case(too_many)
