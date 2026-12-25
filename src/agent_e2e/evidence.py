"""Small pytest-facing API with ordered case steps and per-action evidence."""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from time import perf_counter

import yaml
from playwright.sync_api import Error, Locator, Page, expect


def load_plan(path: Path) -> dict:
    plan = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(plan, dict) or not all(
        isinstance(plan.get(k), str) and plan[k].strip() for k in ("id", "title")
    ):
        raise ValueError("Expected a case id and title")
    steps = plan.get("steps")
    if not isinstance(steps, list) or not steps:
        raise ValueError("Expected a nonempty list of steps")
    ids = set()
    for step in steps:
        if (
            not isinstance(step, dict)
            or not isinstance(step.get("text"), str)
            or not step["text"].strip()
            or not isinstance(step.get("id"), str)
            or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", step["id"])
            or step["id"] in ids
        ):
            raise ValueError("Steps must have text and unique simple string IDs")
        ids.add(step["id"])
    return plan


def error_category(exc: Exception) -> str:
    """Map a browser error to a small stable category without storing its message."""
    if isinstance(exc, AssertionError):
        return "assertion"
    text = str(exc).lower()
    if "strict mode violation" in text:
        return "strict-mode"
    if "intercepts pointer events" in text:
        return "intercepted"
    if "detached" in text:
        return "detached"
    if type(exc).__name__ == "TimeoutError" or "timeout" in text:
        return "timeout"
    if "not visible" in text or "not enabled" in text or "not attached" in text:
        return "not-actionable"
    if "net::err" in text or "err_" in text:
        return "network"
    return "other"


# A read-only outline, never raw HTML or input values. Text is still sensitive.
OUTLINE = """() => Array.from(document.querySelectorAll(
  'button,a,h1,h2,h3,input,select,textarea,[role],[data-testid]'
)).filter(n => n.getClientRects().length && !n.closest('[data-private],[contenteditable]') && !n.querySelector('[data-private],[contenteditable]'))
.slice(0, 120).map(n => ({
  tag: n.localName, role: n.getAttribute('role'), testid: n.getAttribute('data-testid'),
  label: n.getAttribute('aria-label') || n.getAttribute('placeholder'),
  text: n.matches('input,textarea,select,[contenteditable]') ? '' : n.innerText.slice(0,160)
}))"""


class Session:
    def __init__(self, page: Page, record: dict, root: Path, capture: bool, timeout: int):
        self.page = page
        self.record = record
        self.root = root
        self.capture = capture
        self.timeout = timeout
        self.index = 0
        self.current = None
        self.signal_counts = {"console": 0, "network": 0}
        for name in self.signal_counts:
            (self.root / f"{name}.jsonl").touch(exist_ok=True)
        page.set_default_timeout(timeout)
        page.on(
            "response",
            lambda response: self._note(
                "http",
                status=response.status,
                method=response.request.method,
                resource=response.request.resource_type,
            ),
        )
        page.on("requestfailed", lambda request: self._note("requestfailed", method=request.method))
        page.on("console", lambda message: self._note("console", level=message.type))
        page.on("pageerror", lambda error: self._note("pageerror"))

    def _note(self, kind: str, **metadata):
        event = {"kind": kind, "op": len(self.record["ops"]), **metadata}
        if len(self.record["signals"]) < 200:
            self.record["signals"].append(event)
        target = "console" if kind in {"console", "pageerror"} else "network"
        if self.signal_counts[target] < 200:
            self.signal_counts[target] += 1
            with (self.root / f"{target}.jsonl").open("a", encoding="utf-8") as stream:
                print(
                    json.dumps(
                        {"test": self.record.get("test", ""), **event},
                        ensure_ascii=False,
                    ),
                    file=stream,
                )

    @contextmanager
    def step(self, key: str) -> Iterator[None]:
        steps = self.record["plan"]["steps"]
        if self.current or self.index >= len(steps) or key != steps[self.index]["id"]:
            raise ValueError(f"Unexpected case step {key!r} at position {self.index + 1}")
        self.current = steps[self.index]
        start = len(self.record["ops"])
        try:
            yield
            if len(self.record["ops"]) == start:
                raise AssertionError(f"No recorded action in {key}")
            self.index += 1
        finally:
            self.current = None

    def finish(self):
        if self.index != len(self.record["plan"]["steps"]):
            raise AssertionError("Case ended before completing the declared steps")
        if not any(op["kind"].startswith("check_") for op in self.record["ops"]):
            raise AssertionError("Case did not perform a recorded check")
        failures = [op["id"] for op in self.record["ops"] if op["status"] == "failed"]
        if failures:
            raise AssertionError("Failed operations: " + ", ".join(failures))

    def _capture(self, event: dict, moment: str):
        if not self.capture:
            return
        base = f"case-{self.record['seq']:03}/{event['id']}-{moment}"
        (self.root / base).parent.mkdir(exist_ok=True)
        try:
            self.page.screenshot(
                path=self.root / (base + ".png"),
                mask=[self.page.locator("input, textarea, [data-private], [contenteditable]")],
                mask_color="#526171",
                timeout=3000,
            )
            event[moment] = base + ".png"
        except Error:
            event.setdefault("missing", []).append(moment)
        try:
            outline = self.page.evaluate(OUTLINE)
            (self.root / (base + ".json")).write_text(
                json.dumps(outline, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            event[moment + "_dom"] = base + ".json"
        except Error:
            event.setdefault("missing", []).append(moment + "_dom")

    def _run(
        self,
        kind: str,
        label: str,
        perform: Callable,
        loc: Locator | None = None,
        expected: str | None = None,
    ) -> bool:
        if self.current is None:
            raise RuntimeError("Wrap actions in ui.step()")
        frame = sys._getframe(2)
        event = {
            "id": f"op-{len(self.record['ops']) + 1:03}",
            "step": self.current["id"],
            "kind": kind,
            "label": label,
            "source": f"{Path(frame.f_code.co_filename).name}:{frame.f_lineno}",
            "status": "failed",
        }
        self.record["ops"].append(event)
        if expected is not None and self.capture:
            event["expected"] = expected
        if kind in {"click", "fill"}:
            self._capture(event, "before")
        start = perf_counter()
        try:
            perform()
            event["status"] = "passed"
            return True
        except Exception as exc:
            event["error"] = type(exc).__name__
            event["error_category"] = error_category(exc)
            if isinstance(exc, AssertionError) and kind.startswith("check_"):
                return False
            raise
        finally:
            event["ms"] = round((perf_counter() - start) * 1000)
            if loc is not None and self.capture and kind.startswith("check_"):
                try:
                    if loc.evaluate(
                        "el => !!(el.closest('[data-private],input,textarea,[contenteditable]') || el.querySelector('[data-private],[contenteditable]'))",
                        timeout=300,
                    ):
                        event["actual"] = "[masked]"
                    elif kind == "check_visible":
                        event["actual"] = "visible" if loc.is_visible() else "hidden"
                    else:
                        event["actual"] = loc.inner_text(timeout=300)[:256]
                except Error:
                    event["actual"] = "[unavailable]"
            if self.capture and loc is not None and kind.startswith("check_"):
                try:
                    box = loc.bounding_box(timeout=250)
                    size = self.page.viewport_size
                    if box and size:
                        event["highlight"] = [
                            round(100 * box[key] / size[axis], 3)
                            for key, axis in (
                                ("x", "width"),
                                ("y", "height"),
                                ("width", "width"),
                                ("height", "height"),
                            )
                        ]
                except Error:
                    pass
            self._capture(event, "after")
            with (self.root / "events.jsonl").open("a", encoding="utf-8") as stream:
                print(
                    json.dumps({"test": self.record["test"], **event}, ensure_ascii=False),
                    file=stream,
                )

    def open(self, path: str = "/"):
        return self._run("open", "Open page", lambda: self.page.goto(path))

    def click(self, locator: Locator, label: str):
        return self._run("click", label, locator.click, locator)

    def fill(self, locator: Locator, value: str, label: str):
        return self._run("fill", label, lambda: locator.fill(value), locator)

    def check_text(self, locator: Locator, expected: str, label: str) -> bool:
        return self._run(
            "check_text",
            label,
            lambda: expect(locator).to_have_text(expected, timeout=self.timeout),
            locator,
            expected,
        )

    def check_visible(self, locator: Locator, label: str) -> bool:
        return self._run(
            "check_visible",
            label,
            lambda: expect(locator).to_be_visible(timeout=self.timeout),
            locator,
            "visible",
        )
