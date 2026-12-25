"""Deterministic offline model used by the loopback exploration demo."""

import re


class GoalModel:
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
