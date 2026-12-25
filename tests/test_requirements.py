import json

import pytest

from agent_e2e.requirements import (
    FakeRequirementProvider,
    LocalReportPublisher,
    LocalRequirementStatus,
    Requirement,
)


def test_fake_markdown_requirement(tmp_path):
    source = tmp_path / "requirement.md"
    source.write_text(
        "# PRINT-04\n"
        "Title: Stable total\n"
        "Component: catalog\n"
        "Priority: High\n\n"
        "## Acceptance criteria\n\n"
        "- Keep $36.00.\n\n"
        "## Test steps\n\n"
        "- Add one print.\n"
        "- Apply the offer twice.\n",
        encoding="utf-8",
    )
    requirement = FakeRequirementProvider(source).get()
    assert requirement.key == "PRINT-04"
    assert "Keep $36.00" in requirement.acceptance_criteria
    assert requirement.component == "catalog" and requirement.priority == "High"
    assert requirement.test_steps == ("Add one print.", "Apply the offer twice.")


def test_fake_json_requirement_selection_and_report(tmp_path):
    source = tmp_path / "requirements.json"
    source.write_text(
        json.dumps(
            {
                "requirements": [
                    {"id": "A-01", "title": "A", "criteria": ["Do A"]},
                    {"id": "B-01", "title": "B", "text": "Do B", "test_steps": ["Step B"]},
                ]
            }
        ),
        encoding="utf-8",
    )
    provider = FakeRequirementProvider(source)
    assert provider.get("B-01").acceptance_criteria == "Do B"
    assert provider.get("B-01").test_steps == ("Step B",)
    with pytest.raises(ValueError, match="Specify"):
        provider.get()
    path = LocalReportPublisher(tmp_path / "report.json").publish({"ok": True})
    assert json.loads(path.read_text(encoding="utf-8")) == {"ok": True}


def test_local_requirement_status_writeback(tmp_path):
    path = tmp_path / "status.json"
    store = LocalRequirementStatus(path)
    requirement = Requirement(
        "PRINT-04", "Stable total", "Keep $36.00", "catalog", "High", ("A", "B")
    )
    store.record(requirement, "authored")
    store.record(requirement, "automated", verified=True)
    data = json.loads(path.read_text(encoding="utf-8"))
    entry = data["requirements"]["PRINT-04"]
    assert entry["status"] == "automated" and entry["verified"] is True
    assert entry["component"] == "catalog" and entry["test_steps"] == 2
    path.write_text("{broken", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid JSON"):
        store.record(requirement, "automated")
