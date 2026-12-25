"""Provider contracts for a local requirement-to-case workflow.

The public CLI wires RequirementProvider into the author flow, accepts a
KnowledgeProvider-shaped search object and records local requirement status.
The remaining protocols are reserved contracts for private integrations; the
public implementation uses the local filesystem, knowledge index and report
writer directly. Integrations such as Jira can implement the same interfaces in
a private environment without bringing their credentials or transport details
into this repository.
"""

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol


@dataclass(frozen=True)
class Requirement:
    """A normalized requirement that is safe to pass to the authoring flow."""

    key: str
    title: str
    acceptance_criteria: str
    component: str = ""
    priority: str = ""
    test_steps: tuple[str, ...] = ()


class RequirementProvider(Protocol):
    def get(self, key: str | None = None) -> Requirement:
        """Return one requirement by stable key."""


class CaseArchive(Protocol):
    def reserve(self, requirement: Requirement) -> Path:
        """Return a destination folder for the generated case pair."""


class KnowledgeProvider(Protocol):
    def search(self, query: str, limit: int = 3) -> list[dict[str, Any]]:
        """Return cited passages with file and line information."""


class DataFactory(Protocol):
    def create(self, **fields: Any) -> str:
        """Create synthetic prerequisite data and return its owned ID."""

    def cleanup(self, resource_id: str) -> bool:
        """Delete and verify one owned resource."""


class ReportPublisher(Protocol):
    def publish(self, payload: dict[str, Any]) -> Path:
        """Persist a report without sending it to an external service."""


class StatusWriter(Protocol):
    def record(self, requirement: Requirement, status: str, **details: Any) -> Path:
        """Record requirement status locally or in an external tracker."""


def _as_text(value: Any) -> str:
    if isinstance(value, list):
        return "\n".join(f"- {item}" for item in value)
    if isinstance(value, str):
        return value.strip()
    raise ValueError("Requirement acceptance criteria must be text or a list")


def _as_steps(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return tuple(cleaned for line in value.splitlines() if (cleaned := line.strip(" -*\t")))
    if isinstance(value, list):
        if any(not isinstance(item, str) or not item.strip() for item in value):
            raise ValueError("Requirement test steps must be non-empty strings")
        return tuple(item.strip() for item in value)
    raise ValueError("Requirement test steps must be a list or text")


def _normalize(item: dict[str, Any]) -> Requirement:
    key = item.get("id", item.get("key"))
    title = item.get("title", key)
    criteria = item.get("acceptance_criteria", item.get("criteria"))
    if not all(isinstance(value, str) and value.strip() for value in (key, title)):
        raise ValueError("Fake requirement needs a non-empty id/key and title")
    if criteria is None:
        criteria = item.get("description", item.get("text"))
    criteria = _as_text(criteria)
    if not criteria:
        raise ValueError("Fake requirement needs acceptance criteria")
    component = item.get("component", "")
    priority = item.get("priority", "")
    if not all(isinstance(value, str) for value in (component, priority)):
        raise ValueError("Requirement component and priority must be strings")
    steps = _as_steps(item.get("test_steps", item.get("steps")))
    return Requirement(
        key.strip(),
        title.strip(),
        criteria,
        component.strip(),
        priority.strip(),
        steps,
    )


class FakeRequirementProvider:
    """Read synthetic requirements from one local Markdown or JSON file."""

    def __init__(self, source: str | Path):
        self.source = Path(source)
        if not self.source.is_file():
            raise ValueError(f"Requirement source is missing: {self.source}")
        self._requirements = self._load()
        if not self._requirements:
            raise ValueError("Requirement source contains no requirements")

    def _load(self) -> list[Requirement]:
        if self.source.suffix.lower() == ".json":
            try:
                value = json.loads(self.source.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                raise ValueError("Requirement JSON is invalid") from exc
            items = value.get("requirements", value) if isinstance(value, dict) else value
            if isinstance(items, dict):
                items = [items]
            if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
                raise ValueError("Requirement JSON must be an object or a list of objects")
            return [_normalize(item) for item in items]

        text = self.source.read_text(encoding="utf-8-sig")
        heading = re.search(r"^#\s+([^\n]+)", text, re.MULTILINE)
        if not heading:
            raise ValueError("Requirement Markdown needs a top-level # KEY heading")
        key = heading.group(1).strip()
        title_match = re.search(r"^Title:\s*(.+)$", text, re.MULTILINE | re.IGNORECASE)
        title = title_match.group(1).strip() if title_match else key
        component_match = re.search(r"^Component:\s*(.+)$", text, re.MULTILINE | re.IGNORECASE)
        component = component_match.group(1).strip() if component_match else ""
        priority_match = re.search(r"^Priority:\s*(.+)$", text, re.MULTILINE | re.IGNORECASE)
        priority = priority_match.group(1).strip() if priority_match else ""
        criteria_match = re.search(
            r"^##\s+Acceptance criteria\s*$([\s\S]*?)(?=^##\s+|\Z)",
            text,
            re.MULTILINE | re.IGNORECASE,
        )
        criteria = criteria_match.group(1).strip() if criteria_match else ""
        if not criteria:
            raise ValueError("Requirement Markdown needs an Acceptance criteria section")
        steps_match = re.search(
            r"^##\s+Test steps\s*$([\s\S]*?)(?=^##\s+|\Z)",
            text,
            re.MULTILINE | re.IGNORECASE,
        )
        steps = ()
        if steps_match:
            rows = []
            for line in steps_match.group(1).splitlines():
                line = line.strip()
                if not line:
                    continue
                cleaned = re.sub(r"^(?:[-*]|\d+[.)])\s*", "", line).strip()
                if cleaned:
                    rows.append(cleaned)
            steps = tuple(rows)
        return [Requirement(key, title, criteria, component, priority, steps)]

    def get(self, key: str | None = None) -> Requirement:
        if key is None:
            if len(self._requirements) != 1:
                raise ValueError("Specify --key when the source contains multiple requirements")
            return self._requirements[0]
        for requirement in self._requirements:
            if requirement.key == key:
                return requirement
        raise KeyError(f"Unknown fake requirement: {key}")


class FilesystemCaseArchive:
    """Reserve a local folder while keeping generated files in the checkout."""

    def __init__(self, root: str | Path):
        self.root = Path(root)

    def reserve(self, requirement: Requirement) -> Path:
        slug = re.sub(r"[^a-z0-9]+", "_", requirement.title.lower()).strip("_")
        destination = self.root / (slug or requirement.key.lower())
        if destination.exists():
            raise ValueError(f"Case archive destination already exists: {destination}")
        destination.mkdir(parents=True)
        return destination


class LocalReportPublisher:
    """Small report sink useful for fake integrations and unit tests."""

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def publish(self, payload: dict[str, Any]) -> Path:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        return self.path


class LocalRequirementStatus:
    """Record local requirement status without contacting an external tracker."""

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def record(self, requirement: Requirement, status: str, **details: Any) -> Path:
        if not status.strip():
            raise ValueError("Requirement status must be non-empty")
        data = {}
        if self.path.is_file():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                raise ValueError("Requirement status file is invalid JSON") from exc
        if not isinstance(data, dict):
            raise ValueError("Requirement status file must contain an object")
        entries = data.setdefault("requirements", {})
        if not isinstance(entries, dict):
            raise ValueError("Requirement status entries must be an object")
        entry = {"key": requirement.key, "title": requirement.title, "status": status}
        if requirement.component:
            entry["component"] = requirement.component
        if requirement.priority:
            entry["priority"] = requirement.priority
        if requirement.test_steps:
            entry["test_steps"] = len(requirement.test_steps)
        entry.update(details)
        entries[requirement.key] = entry
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        return self.path
