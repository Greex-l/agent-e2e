"""Each attempt gets a fresh Python process, browser and report directory."""

import json
import os
import subprocess
import sys
import time
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from .app import storefront
from .report import render

DEMO = Path(__file__).with_name("demo")


def child_env():
    return {k: v for k, v in os.environ.items() if not k.upper().startswith("AE_JENKINS_")}


def directory(parent: Path, name: str) -> Path:
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    dest = parent / f"{name}-{stamp}-{uuid4().hex[:6]}"
    dest.mkdir(parents=True)
    return dest.resolve()


def summarize(attempts: list[dict]) -> dict:
    """Never report green on missing cases, collection errors, skips or flaky retries."""
    histories = {}
    for index, attempt in enumerate(attempts):
        folder = attempt["folder"]
        for record in attempt["cases"]:
            plan = record.get("plan", {})
            key = (record["test"], plan.get("id"), record["seq"])
            if key not in histories:
                histories[key] = {
                    "test": record["test"],
                    "case": plan.get("id", "—"),
                    "title": plan.get("title", record["test"]),
                    "owner": plan.get("owner", ""),
                    "history": ["missing"] * len(attempts),
                    "failures": [],
                }
            item = histories[key]
            item["history"][index] = record["status"]
            for op in record["ops"]:
                if op["status"] == "failed":
                    failure = {
                        "attempt": folder,
                        "operation": op["id"],
                        "step": op["step"],
                        "kind": op["kind"],
                        "label": op.get("label"),
                        "source": op["source"],
                        "error": op.get("error"),
                        "evidence": f"{folder}/" + op.get("after_dom", "events.jsonl"),
                    }
                    for key in ("error_category", "expected", "actual"):
                        if key in op:
                            failure[key] = op[key]
                    item["failures"].append(failure)
    cases = list(histories.values())
    for item in cases:
        states = set(item["history"])
        if "blocked" in states or "missing" in states:
            item["status"] = "blocked"
        elif states == {"passed", "failed"}:
            item["status"] = "unstable"
        elif states == {"passed"}:
            item["status"] = "passed"
        else:
            item["status"] = "failed"
    clean = bool(cases) and all(t["status"] == "passed" for t in cases)
    ok = clean and all(a["exit"] == 0 for a in attempts)
    return {"ok": ok, "cases": cases, "exits": [a["exit"] for a in attempts]}


def failure_evidence(data: dict, limit: int = 10) -> list[dict]:
    """Return bounded, normalized failure facts for feedback or diagnosis."""
    details = []
    for attempt in data.get("attempts", []):
        for record in attempt.get("cases", []):
            for op in record.get("ops", []):
                if op.get("status") != "failed":
                    continue
                item = {
                    "operation": op.get("id"),
                    "step": op.get("step"),
                    "kind": op.get("kind"),
                    "label": op.get("label"),
                    "source": op.get("source"),
                    "error": op.get("error"),
                }
                for key in ("error_category", "expected", "actual"):
                    if key in op:
                        item[key] = op[key]
                details.append(item)
    return details[:limit]


def run_suite(
    targets: list[str],
    out: Path,
    *,
    variant="base",
    base_url=None,
    repeat=1,
    capture=None,
    headed=False,
    timeout=None,
    brief=False,
    job_timeout=None,
    quiet=False,
    suite_root: Path | None = None,
) -> dict:
    attempts = []
    if not targets:
        targets = [str(DEMO)]
    rich = base_url is None if capture is None else capture
    service = nullcontext(base_url) if base_url else storefront(variant)
    with service as url:
        for n in range(1, repeat + 1):
            attempt = out / f"attempt-{n:02}"
            attempt.mkdir(parents=True)
            cmd = [
                sys.executable,
                "-B",
                "-m",
                "pytest",
                "-p",
                "agent_e2e.plugin",
                "-q",
                "--tb=no" if brief else "--tb=short",
                "-p",
                "no:cacheprovider",
                "--import-mode=importlib",
                "--ae-output",
                str(attempt),
                "--ae-url",
                url,
                "--ae-timeout",
                str(timeout or (5000 if base_url else 1800)),
            ]
            if suite_root:
                cmd.extend([f"--rootdir={suite_root}", f"--confcutdir={suite_root}"])
            if not base_url:
                cmd.append("--ae-shop")
            if rich:
                cmd.append("--ae-capture")
            if headed:
                cmd.append("--ae-headed")
            # Prevent nested pytest invocations from inheriting unrelated plugins/options.
            env = {
                **child_env(),
                "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
                "PYTEST_ADDOPTS": "",
                "PYTEST_PLUGINS": "",
            }
            if suite_root:
                previous = env.get("PYTHONPATH")
                env["PYTHONPATH"] = str(suite_root) + (os.pathsep + previous if previous else "")
            started = time.monotonic()
            try:
                output = subprocess.DEVNULL if quiet else None
                result = subprocess.run(
                    [*cmd, "--", *targets],
                    env=env,
                    check=False,
                    timeout=job_timeout,
                    stdout=output,
                    stderr=output,
                )
                code = result.returncode
            except subprocess.TimeoutExpired:
                code = 124
            file = attempt / "results.json"
            attempts.append(
                {
                    "folder": attempt.name,
                    "exit": code,
                    "seconds": round(time.monotonic() - started, 2),
                    "cases": json.loads(file.read_text(encoding="utf-8")) if file.exists() else [],
                }
            )
            if code not in (0, 1):
                break
    data = {
        "schema": 1,
        "environment": "custom" if base_url else variant,
        "capture": rich,
        "attempts": attempts,
        **summarize(attempts),
    }
    render(out, data)
    return data
