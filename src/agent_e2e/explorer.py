"""Run a bounded Playwright CLI exploration session and retain its transcript locally."""

import json
import os
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlsplit


def validate_origin(value: str):
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username:
        raise ValueError("Explore requires an HTTP(S) origin without credentials")
    if parsed.query or parsed.fragment:
        raise ValueError("Explore URL cannot contain a query or fragment")
    return value.rstrip("/")


def explore(origin: str, output: Path, session: str = "agent-e2e"):
    origin = validate_origin(origin)
    executable = shutil.which("playwright-cli")
    if not executable:
        raise ValueError("Install the separate playwright-cli package before exploring")
    if not session.replace("-", "").replace("_", "").isalnum():
        raise ValueError("Session name must contain only letters, numbers, - or _")
    output.mkdir(parents=True, exist_ok=True)
    transcript = output / "exploration.json"
    commands = [
        [executable, f"-s={session}", "open", origin],
        [executable, f"-s={session}", "snapshot"],
    ]
    records = []
    env = {**os.environ, "PYTHONUNBUFFERED": "1"}

    def run(command):
        result = subprocess.run(command, text=True, encoding="utf-8", capture_output=True, env=env)
        records.append(
            {
                "command": [Path(command[0]).name, *command[1:]],
                "exit": result.returncode,
                "stdout": result.stdout[-100_000:],
                "stderr": result.stderr[-20_000:],
            }
        )
        return result

    try:
        for command in commands:
            result = run(command)
            if result.returncode:
                raise RuntimeError(f"Playwright CLI failed during {command[2]}")
    finally:
        try:
            run([executable, f"-s={session}", "close"])
        except OSError:
            pass
        finally:
            transcript.write_text(
                json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8"
            )
    return transcript
