# Agent E2E

[简体中文](README.zh-CN.md) · [Architecture](docs/architecture.md) · [Engineering](docs/engineering.md) · [Exploration](docs/exploration.md) · [Retrieval](docs/retrieval.md) · [Operations](docs/operations.md)

Skills: [author-e2e](.agents/skills/author-e2e/SKILL.md) · [repair-e2e](.agents/skills/repair-e2e/SKILL.md) · [maintain-e2e](.agents/skills/maintain-e2e/SKILL.md) · [Contributing](CONTRIBUTING.md)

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

## Three workflows and two guarantees

| Workflow | What happens |
| --- | --- |
| Author | Requirement and exploration become a Python/YAML pair checked by AST and YAML contracts; `--verify` feeds bounded failure evidence back. |
| Repair | Failure evidence becomes a diagnosis and a guarded locator candidate checked against a negative control. |
| Maintain | Sharded waves, isolated candidates, suspension of non-script issues and a clean streak before a verified verdict. |

Two guarantees: business assertions are never weakened, and skipped, missing,
mixed, suspended or cleanup-unknown results never become green.

## Contents

- [Three workflows and two guarantees](#three-workflows-and-two-guarantees)
- [Concepts and terms](#concepts-and-terms)
- [The complete flow](#the-complete-flow)
- [Quick start](#quick-start)
- [Repository layout](#repository-layout)
- [Explore and author](#explore-and-author)
- [Run, triage, repair and maintain](#run-triage-repair-and-maintain)
- [What you will see](#what-you-will-see)
- [Evidence and boundaries](#evidence-and-boundaries)
- [Design notes and further reading](#design-notes-and-further-reading)
- [Development checks](#development-checks)

## Concepts and terms

- **Case pair**: a same-stem Python test and YAML plan describing one scenario.
  YAML step IDs and `with ui.step(...)` blocks must match in order.
- **Snapshot**: a bounded Playwright CLI observation of the page during
  exploration. Temporary refs and browser state are not copied into tests.
- **AST and YAML contract**: the author validator checks one test function,
  allowed operations, no imports, classes or sleeps, and aligned step IDs.
- **Guard**: an AST diff check that permits only literal locator edits in known
  UI calls. Expected values, control flow and helpers stay outside the whitelist.
- **Negative control**: a candidate repair is also run against a deliberately
  faulty app version and must still fail the expected business check.
- **Knowledge index (RAG)**: cited notes retrieved with BM25, TF-IDF/SVD and RRF,
  optionally fused with an embedding index.
- **Triage**: turning run evidence into a review queue. A fail-then-pass history
  is `unstable`, never green.
- **Wave and clean streak**: one full-suite run is a wave. Maintenance requires
  consecutive clean waves; suspended issues prevent a verified verdict.
- **Variant, drift, bug and intermittent**: synthetic shop modes used to
  reproduce UI drift, a faulty total and retry-then-pass. `bench` runs the
  original and candidate cases against these controls.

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

## Repository layout

```text
.agents/skills/      author-e2e, repair-e2e and maintain-e2e rules
src/agent_e2e/       CLI, author/explore, runner/plugin/evidence, guard/bench,
                     maintenance/shards, retrieval, report, demo, scenarios, web
docs/                architecture, engineering, exploration, retrieval, operations
                     (English and zh-CN)
examples/            local fake requirement for author-fake
tests/               unit, browser and integration tests
tools/               local and OpenAI-compatible adapters, CI driver, release check
Jenkinsfile          single-job scheduled maintenance pipeline
pyproject.toml       package metadata and tool configuration
```

## Explore and author

Install the separate [Playwright CLI](https://github.com/microsoft/playwright-cli)
for interactive exploration. Use a synthetic or explicitly authorized origin.

```sh
agent-e2e serve --port 4173
agent-e2e explore http://127.0.0.1:4173 --session offer --out artifacts/explore
```

The exploration command creates an isolated session, opens the origin, takes a
snapshot, closes its session and saves `exploration.json`. It does not copy
browser state into a test. The [exploration design](docs/exploration.md)
describes the private state machine (constant context budget, digest compression,
action circuit breaker and completion gate) that sits beyond this bounded session.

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
a local Markdown or JSON file (key, title, component, priority and optional test
steps), preserves requirement identity and test steps in the plan, and records
local `authored`/`automated`/`failed` status with `--writeback`. Real tracker
write-back stays private.

```sh
agent-e2e author-fake examples/fake-requirement.md --out cases --verify \
  --writeback .agent-e2e/requirement-status.json
```

With `--verify`, a failing run is summarized into bounded failure evidence and
fed back for a rewrite; `--verify-retries` defaults to 1 and is capped at 2.
Requirement-tracker read/write, archived raw CLI source and multi-case authoring
stay private; see [generation boundaries](docs/architecture.md#generation-boundaries).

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
by default. Product, environment and blocked cases are recorded as `suspended`;
verified locator patches still advance while suspended items prevent a verified
verdict. The [failure taxonomy](docs/engineering.md#failure-taxonomy) lists what
is classified and what is intentionally left for review.

For an authorized Jenkins connection, follow an existing build or explicitly
start one with the [operations guide](docs/operations.md). The client validates
the returned count-only summary and never turns contradictory test evidence
into green.

## What you will see

A successful run prints the report path and writes `summary.md`:

```text
# Passed

Attempts: 1

- PRINT-01 · passed · passed

pytest exits: [0]
```

A failing attempt keeps every operation and the expected/actual values:

```text
# Review required

Attempts: 1

- PRINT-01 · failed · failed
  - receipt / op-008 · check_text at test_offer.py:16 · assertion · evidence: attempt-01/case-001/op-008-after.json

pytest exits: [1]
```

The offline report opens without a server. The first image is the review report
for the deliberate faulty-price control; the second is a converged maintenance
report.

![Offline run report showing a failed total check](docs/report.png)

![Maintenance report with a clean streak and review queue](docs/maintenance.png)

## Evidence and boundaries

Each operation can include before and after screenshots, a DOM outline, source
location, timing and an append-only event record. Capture is disabled by default
for custom origins. Synthetic input and local artifacts should be used for
experiments. Per-attempt `console.jsonl` and `network.jsonl` keep only levels,
status codes, methods and resource types, never URLs, headers, bodies or console
text. The public report is single-language offline HTML plus JSON, without video,
bilingual switching, backup rotation or cross-job aggregation; see
[reporting boundaries](docs/engineering.md#reporting-boundaries).

The public project keeps these rules executable.

- Page Objects are not part of generated cases; a UI operation reaches a raw
  Playwright locator within at most two file hops (the two-open rule).
- YAML steps and Python steps must stay aligned.
- Business expected values are outside the repair edit whitelist.
- API fixtures own setup and verified cleanup. UI assertions remain browser assertions.
- Every case gets an independent browser context.
- Sleeps cannot be used to mask readiness problems.
- Product, interaction, environment, missing, skipped and cleanup-unknown states block release.
- Locator proposals require a negative control where the built-in exercise provides one.

See [architecture](docs/architecture.md) for the layer model and the mapping from
private capabilities to public abstractions, [engineering notes](docs/engineering.md)
for evidence and privacy details, [retrieval design](docs/retrieval.md) for the
hybrid-retrieval background, and [operations](docs/operations.md) for parallel runs
and Jenkins. The repository is MIT licensed and includes
[security guidance](SECURITY.md) and [contributing guidance](CONTRIBUTING.md).

## Design notes and further reading

| Topic | English | 中文 |
| --- | --- | --- |
| Architecture and capability mapping | [architecture](docs/architecture.md) | [架构说明](docs/architecture.zh-CN.md) |
| Evidence, failure taxonomy and privacy | [engineering](docs/engineering.md) | [工程设计](docs/engineering.zh-CN.md) |
| Exploration state machine design | [exploration](docs/exploration.md) | [探索设计](docs/exploration.zh-CN.md) |
| Hybrid retrieval and ranking study | [retrieval](docs/retrieval.md) | [检索设计](docs/retrieval.zh-CN.md) |
| Environment and data layer design | [environment](docs/environment.md) | [环境与数据层](docs/environment.zh-CN.md) |
| Conventions and provenance | [conventions](docs/conventions.md) | [工程约定与溯源](docs/conventions.zh-CN.md) |
| CI and unattended maintenance | [ci](docs/ci.md) | [CI 与无人值守](docs/ci.zh-CN.md) |
| Shards, repair loop and Jenkins | [operations](docs/operations.md) | [运行手册](docs/operations.zh-CN.md) |

The exploration, retrieval, environment, conventions and CI notes describe
private designs without private URLs, data or measurements. Public measurements
from a private deployment are intentionally not published.

## Development checks

```sh
ruff check .
ruff format --check .
python -m pytest -q
agent-e2e bench
python tools/release.py
```

Do not publish run artifacts or modify an external issue from a local workflow.
