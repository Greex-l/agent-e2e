"""Evidence-based flaky root-cause diagnosis shared by maintenance and triage."""

from dataclasses import asdict, dataclass, field
from typing import Any

POLICIES = {
    "locator drift": "allow-locator-candidate",
    "readiness race": "readiness-only-review",
    "dropped request": "suspend-issue",
    "pagination state": "suspend-issue",
    "API fixture": "block-release-check-cleanup",
    "environment outage": "suspend-issue",
    "product regression": "keep-red-forbid-assertion-edit",
    "collection or infrastructure failure": "block-wave",
}


@dataclass(frozen=True)
class FlakyDiagnosis:
    category: str
    confidence: float
    first_failure: str
    evidence: list[dict[str, Any]] = field(default_factory=list)
    repair_policy: str = "suspend-issue"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _first_failure_text(event: dict[str, Any]) -> str:
    if not event:
        return "no failed operation recorded"
    parts = []
    for key in ("kind", "label", "source"):
        value = event.get(key)
        if value:
            parts.append(str(value)[:120])
    error = event.get("error")
    if error:
        parts.append(str(error)[:80])
    return " · ".join(parts) or "failed operation"


def diagnose_flaky(row: dict[str, Any], case) -> FlakyDiagnosis:
    """Classify one failed case from its first failed operation and browser signals."""
    failures = row.get("failures") or []
    first = failures[0] if failures else {}
    reason = str(row.get("reason") or "")
    status = str(row.get("status") or "")
    signals = row.get("signals") or {}
    evidence: list[dict[str, Any]] = []
    if first:
        evidence.append(
            {
                key: first.get(key)
                for key in (
                    "attempt",
                    "id",
                    "kind",
                    "label",
                    "source",
                    "error",
                    "error_category",
                    "step",
                )
                if first.get(key) is not None
            }
        )
    active_signals = {key: value for key, value in signals.items() if value}
    if active_signals:
        evidence.append({"signals": active_signals})
    if not evidence:
        evidence.append({"status": status, "reason": reason})
    first_failure = _first_failure_text(first)

    def make(category: str, confidence: float) -> FlakyDiagnosis:
        return FlakyDiagnosis(
            category=category,
            confidence=confidence,
            first_failure=first_failure,
            evidence=evidence,
            repair_policy=POLICIES[category],
        )

    if (
        reason == "fixture"
        or row.get("cleanup") == "failed"
        or (row.get("cleanup") == "unknown" and status == "blocked")
    ):
        return make("API fixture", 0.95)
    if status == "blocked" and (not first or reason in {"blocked", "unresolved"}):
        return make("collection or infrastructure failure", 0.95)
    kind = str(first.get("kind") or "")
    category = str(first.get("error_category") or "")
    error = str(first.get("error") or "")
    if category == "network" or active_signals.get("server_error"):
        return make("environment outage", 0.85 if category == "network" else 0.7)
    if kind.startswith("check_"):
        if active_signals.get("requestfailed") and not active_signals.get("server_error"):
            return make("dropped request", 0.7)
        return make("product regression", 0.8)
    if kind in {"click", "fill", "press", "select", "hover"}:
        if category in {"intercepted", "detached", "not-actionable"}:
            return make("readiness race", 0.8)
        if error == "TimeoutError" or category in {"timeout", "strict-mode"}:
            return make("locator drift", 0.9)
    if reason == "locator-review":
        return make("locator drift", 0.7)
    if reason == "interaction-review":
        return make("readiness race", 0.7)
    if reason == "product-review":
        return make("product regression", 0.7)
    if reason == "execution":
        return make("environment outage", 0.6)
    if not first and status == "blocked":
        return make("collection or infrastructure failure", 0.9)
    return make("environment outage", 0.4)
