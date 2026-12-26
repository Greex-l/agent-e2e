"""Fixed commands only. Jenkins parameters are data, never shell fragments."""

import os
import subprocess
import sys
from pathlib import Path


def command(stage):
    target = Path(".agent-e2e/ci-venv")
    install = os.getenv("PREPARE", "true").lower() == "true"
    executable = (
        (target / ("Scripts/python.exe" if os.name == "nt" else "bin/python")).resolve()
        if install
        else sys.executable
    )
    if stage == "prepare":
        Path("ci-summary.json").unlink(missing_ok=True)
        Path("child-manifest.json").unlink(missing_ok=True)
        if install:
            subprocess.run([sys.executable, "-m", "venv", str(target)], check=True)
            subprocess.run([executable, "-m", "pip", "install", "."], check=True)
            subprocess.run([executable, "-m", "playwright", "install", "chromium"], check=True)
        return [executable, "-m", "agent_e2e", "--help"]
    runner = [executable, "-m", "agent_e2e"]
    if stage == "index":
        return [*runner, "index"]
    if stage != "maintain":
        raise ValueError("Unsupported CI stage")
    args = [
        *runner,
        "maintain",
        "--db",
        ".agent-e2e/knowledge.npz",
        "--ci-summary",
        "ci-summary.json",
        "--variant",
        os.getenv("VARIANT", "intermittent"),
    ]
    commit = os.getenv("AE_COMMIT") or os.getenv("GIT_COMMIT")
    if commit:
        args.extend(
            [
                "--child-manifest",
                "child-manifest.json",
                "--commit",
                commit,
                "--feature",
                os.getenv("AE_FEATURE") or os.getenv("FEATURE") or "shop",
            ]
        )
    provider = os.getenv("MODEL_PROVIDER", "reference").lower()
    if provider == "local":
        if install or not Path(os.getenv("AE_MODEL_FILE", "")).is_file():
            raise ValueError("Local inference needs PREPARE=false and a configured AE_MODEL_FILE")
        args.extend(["--proposer", "tools/local_model.py"])
    elif provider == "openai":
        if install or not os.getenv("AE_GENERATION_URL") or not os.getenv("AE_GENERATION_MODEL"):
            raise ValueError(
                "OpenAI-compatible inference needs PREPARE=false and generation settings"
            )
        args.extend(["--proposer", "tools/openai_model.py"])
    elif provider != "reference":
        raise ValueError("MODEL_PROVIDER must be reference, local or openai")
    for key, flag, default in (
        ("WORKERS", "workers", 3),
        ("REPAIR_WORKERS", "repair-workers", 1),
        ("SHARDS", "shards", 6),
        ("BASKETS", "baskets", 9),
        ("GOAL", "streak", 3),
        ("PROBE", "probe", 2),
    ):
        args.extend(["--" + flag, str(int(os.getenv(key, str(default))))])
    return args


if __name__ == "__main__":
    raise SystemExit(subprocess.run(command(sys.argv[1]), check=False).returncode)
