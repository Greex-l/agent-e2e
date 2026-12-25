import json

import pytest

from agent_e2e.requirements import FakeRequirementProvider, LocalReportPublisher


def test_fake_markdown_requirement(tmp_path):
    source = tmp_path / "requirement.md"
    source.write_text(
        "# PRINT-04\nTitle: Stable total\n\n## Acceptance criteria\n\n- Keep $36.00.\n",
        encoding="utf-8",
    )
    requirement = FakeRequirementProvider(source).get()
    assert requirement.key == "PRINT-04"
    assert "Keep $36.00" in requirement.acceptance_criteria


def test_fake_json_requirement_selection_and_report(tmp_path):
    source = tmp_path / "requirements.json"
    source.write_text(
        json.dumps(
            {
                "requirements": [
                    {"id": "A-01", "title": "A", "criteria": ["Do A"]},
                    {"id": "B-01", "title": "B", "text": "Do B"},
                ]
            }
        ),
        encoding="utf-8",
    )
    provider = FakeRequirementProvider(source)
    assert provider.get("B-01").acceptance_criteria == "Do B"
    with pytest.raises(ValueError, match="Specify"):
        provider.get()
    path = LocalReportPublisher(tmp_path / "report.json").publish({"ok": True})
    assert json.loads(path.read_text(encoding="utf-8")) == {"ok": True}
