# Agent E2E

[简体中文](README.zh-CN.md) · [Architecture](docs/architecture.md) · [Operations](docs/operations.md) · [Author skill](.agents/skills/author-e2e/SKILL.md) · [Repair skill](.agents/skills/repair-e2e/SKILL.md) · [Maintain skill](.agents/skills/maintain-e2e/SKILL.md)

**Agent-driven E2E testing framework for authoring, repairing and unattended maintenance.**

Agent E2E turns an acceptance criterion and a browser exploration into a paired
Python and YAML case. The case runs deterministically in pytest and records
operation evidence. A bounded repair flow can change a locator while preserving
business assertions. Maintenance triages unstable cases, isolates candidate
patches and requires a clean streak before reporting success.

The repository uses a synthetic print shop and loopback services so the complete
workflow is reproducible without an account, a remote test system or a model
key. The public implementation is an intentional abstraction of a larger
enterprise system. The [architecture guide](docs/architecture.md) describes
what is retained, simplified, or private.

## The complete flow

```text
requirement provider
        ↓
Playwright CLI explore → snapshot and exploration evidence
        ↓
author orchestrator → Python/YAML pair → AST and YAML contracts
        ↓
pytest runner → screenshots, DOM outlines, events and offline report
        ↓
triage and RAG → diagnosis → guarded locator candidate
        ↓
repair verification → negative control → clean maintenance streak
        ↓
Jenkins scheduling and count-only summary
```

The browser runner does not call a model during normal execution. A generation
provider is optional and must be configured through environment variables. URLs
and keys are never stored in source, test data, reports or command examples.

## Quick start

Use Python 3.11 or newer and Chromium.

```sh
python -m venv .venv
python -m pip install -e ".[dev]"
python -m playwright install chromium
agent-e2e run
```

On Linux, add `--with-deps` to the Playwright install command when the image
needs browser packages. The run starts the local shop on a loopback port and
writes an offline `index.html` report.

## Explore and author

Install the separate [Playwright CLI](https://github.com/microsoft/playwright-cli)
for interactive exploration. Use a synthetic or explicitly authorized origin.

```sh
agent-e2e serve --port 4173
agent-e2e explore http://127.0.0.1:4173 --session offer --out artifacts/explore
```

The exploration command creates an isolated session, opens the origin, takes a
snapshot, closes its session and saves `exploration.json`. It does not copy
browser state into a test.

With an OpenAI-compatible generation endpoint configured through `AE_GENERATION_URL`,
`AE_GENERATION_MODEL` and an environment-only key, generate and verify a case.

```sh
agent-e2e author "Reapplying PAPER10 keeps the discount at $4.00 and total at $36.00" \
  --snapshot artifacts/explore/exploration.json \
  --db .agent-e2e/knowledge.npz --out cases --verify
```

The author flow retrieves cited passages, asks for one JSON envelope, checks its
AST and YAML contract, writes the pair, and optionally runs Chromium. `author-fake`
uses the same generation endpoint and swaps only the requirement source: it reads
a local Markdown or JSON file instead of Jira and keeps the requirement key and
title in the generated plan.

```sh
agent-e2e author-fake examples/fake-requirement.md --out cases --verify
```

## Run, triage, repair and maintain

```sh
agent-e2e run cases/test_offer.py --repeat 3
agent-e2e triage artifacts/run-YYYYMMDD-HHMMSS-xxxxxx
agent-e2e seed .agent-e2e/round-1
agent-e2e run .agent-e2e/round-1/test_offer.py --variant drift
agent-e2e guard src/agent_e2e/demo/test_offer.py .agent-e2e/round-1/test_offer.py
agent-e2e bench --candidate .agent-e2e/round-1/test_offer.py
agent-e2e maintain --variant intermittent --db .agent-e2e/knowledge.npz
```

The seed command is for a disposable copy. The original demo case remains
unchanged. Guard permits locator-only edits. The bench includes a changed-button
control and a faulty-price control. A candidate that hides the expected price
failure is rejected. `maintain` keeps every attempt, treats missing or skipped
cases as blocked, checks custom cleanup evidence, and requires three clean waves
by default.

For an authorized Jenkins connection, follow an existing build or explicitly
start one with the [operations guide](docs/operations.md). The client validates
the returned count-only summary and never turns contradictory test evidence
into green.

## Evidence and boundaries

Each operation can include before and after screenshots, a DOM outline, source
location, timing and an append-only event record. Capture is disabled by default
for custom origins. Synthetic input and local artifacts should be used for
experiments.

The public project keeps these rules executable.

- Page Objects are not part of generated cases; a UI operation reaches a raw
  Playwright locator within at most two file hops (the two-open rule).
- YAML steps and Python steps must stay aligned.
- Business expected values are outside the repair edit whitelist.
- API fixtures own setup and verified cleanup. UI assertions remain browser assertions.
- Every case gets an independent browser context.
- Sleeps cannot be used to mask readiness problems.
- Product, environment, missing, skipped and cleanup-unknown states block release.
- Locator proposals require a negative control where the built-in exercise provides one.

See [architecture](docs/architecture.md) for the layer model and the mapping from
private capabilities to public abstractions. See [engineering notes](docs/engineering.md)
for evidence and privacy details. See [operations](docs/operations.md) for
parallel runs and Jenkins. The repository is MIT licensed and includes
[security guidance](SECURITY.md).

## Development checks

```sh
ruff check .
ruff format --check .
python -m pytest -q
agent-e2e bench
python tools/release.py
```

Do not publish run artifacts or modify an external issue from a local workflow.
