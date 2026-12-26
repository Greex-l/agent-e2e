"""Exploration model protocol, deterministic policy and OpenAI-compatible adapter."""

import re
from typing import Any, Protocol

from ..providers import OpenAICompatible

ToolCall = tuple[str, dict[str, Any]]
MAX_TOOL_CALLS = 8
MAX_ARGUMENT_CHARS = 4000


class ExplorationModel(Protocol):
    def decide(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None
    ) -> list[ToolCall]:
        """Return validated tool calls for one exploration round."""


class DeterministicModel:
    """Click the first matching control, then remember and finish."""

    def __init__(self, actions: int = 4):
        self.actions = max(1, int(actions))
        self.calls = 0

    def decide(self, messages, tools=None):
        self.calls += 1
        if self.calls <= self.actions:
            digest = messages[-1]["content"].split("## Current page digest", 1)[-1]
            match = re.search(r'^  (button|link) "(.*?)" \[ref=([^\]]+)\]', digest, re.M)
            if match:
                return [("pw", {"action": "click", "ref": match.group(3)})]
            match = re.search(r"^  (button|link) \[ref=([^\]]+)\]", digest, re.M)
            if match:
                return [("pw", {"action": "click", "ref": match.group(2)})]
            return [("pw", {"action": "snapshot"})]
        return [
            ("remember", {"text": "Offline exploration completed the requested actions."}),
            ("finish_exploration", {"status": "done", "summary": "Offline demo completed."}),
        ]


GoalModel = DeterministicModel


def _schema_properties(tools: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    allowed: dict[str, dict[str, Any]] = {}
    if not isinstance(tools, list) or not tools:
        raise ValueError("Tool schemas are required")
    for item in tools:
        function = item.get("function") if isinstance(item, dict) else None
        if not isinstance(function, dict):
            raise ValueError("Tool schema is invalid")
        name = function.get("name")
        parameters = function.get("parameters")
        if not isinstance(name, str) or not name or not isinstance(parameters, dict):
            raise ValueError("Tool schema is invalid")
        properties = parameters.get("properties")
        if not isinstance(properties, dict):
            raise ValueError("Tool schema is invalid")
        allowed[name] = parameters
    return allowed


def validate_tool_calls(raw_calls, tools: list[dict[str, Any]]) -> list[ToolCall]:
    """Validate model tool calls against the advertised tool schemas."""
    allowed = _schema_properties(tools)
    if not isinstance(raw_calls, list) or not 1 <= len(raw_calls) <= MAX_TOOL_CALLS:
        raise ValueError("Model returned an invalid number of tool calls")
    validated: list[ToolCall] = []
    for call in raw_calls:
        if isinstance(call, (tuple, list)) and len(call) == 2:
            name, arguments = call
        elif isinstance(call, dict):
            if isinstance(call.get("function"), dict):
                name = call["function"].get("name")
                arguments = call["function"].get("arguments")
            else:
                name = call.get("name")
                arguments = call.get("arguments")
        else:
            raise ValueError("Model returned an invalid tool call")
        if not isinstance(name, str) or name not in allowed or not isinstance(arguments, dict):
            raise ValueError("Model returned an invalid tool call")
        parameters = allowed[name]
        properties = parameters.get("properties") or {}
        required = parameters.get("required") or []
        for field in required:
            if field not in arguments:
                raise ValueError(f"Tool call for {name} is missing a required field")
        for field, value in arguments.items():
            if field not in properties:
                raise ValueError(f"Tool call for {name} has an unknown field")
            spec = properties[field] if isinstance(properties[field], dict) else {}
            expected = spec.get("type")
            if expected == "string" and not isinstance(value, str):
                raise ValueError(f"Tool call field {field} must be a string")
            if expected == "string" and len(value) > MAX_ARGUMENT_CHARS:
                raise ValueError(f"Tool call field {field} is too long")
            choices = spec.get("enum")
            if isinstance(choices, list) and value not in choices:
                raise ValueError(f"Tool call field {field} is outside its enum")
            if expected not in (None, "string") and not isinstance(value, (int, float, bool)):
                raise ValueError(f"Tool call field {field} has an invalid type")
        validated.append((name, dict(arguments)))
    return validated


class OpenAICompatibleExplorationModel:
    """Adapter that only produces schema-validated tool calls; content is discarded."""

    def __init__(self, client: OpenAICompatible, model: str):
        if not isinstance(model, str) or not model.strip():
            raise ValueError("Exploration model name must be non-empty")
        self.client = client
        self.model = model
        self.calls = 0

    @classmethod
    def from_env(cls):
        client, model = OpenAICompatible.from_env("exploration")
        return cls(client, model)

    def decide(self, messages, tools=None):
        if not tools:
            raise ValueError("Tool schemas are required")
        self.calls += 1
        raw = self.client.chat_tool_calls(messages, self.model, tools)
        return validate_tool_calls(raw, tools)
