# Architecture

[Quick start](../README.md) · [Engineering](engineering.md) · [Exploration design](exploration.md) · [Retrieval design](retrieval.md)

Agent E2E is a public, synthetic implementation of an Agent-driven E2E workflow.
The layers have narrow responsibilities so a model can help with authoring and
repair while normal execution stays deterministic.

## Data flow

```text
RequirementProvider
        │ requirement text and acceptance criteria
        ▼
Playwright CLI exploration
        │ exploration.json with commands and snapshots
        ▼
author orchestrator
        │ retrieval citations + generated JSON
        ├── AST contract check
        ├── YAML plan check
        └── paired Python/YAML case archive
        ▼
pytest plugin and runner
        │ one browser context per case and independent attempts
        ├── step and operation records
        ├── screenshots and DOM outlines when capture is enabled
        └── offline HTML and JSON reports
        ▼
triage and RAG
        │ failure classification and file#line citations
        ▼
repair and guard
        │ locator-only candidate + negative control
        ▼
maintenance and Jenkins
        │ shards, isolated candidates, cleanup accounting and clean streak
```

## Layer responsibilities

| Layer | Public implementation | Responsibility |
| --- | --- | --- |
| Agent Skill layer | `.agents/skills/` | Human-readable rules for authoring, repair and maintenance |
| Playwright CLI exploration | `src/agent_e2e/explorer.py` | Bounded `open`, `snapshot` and `close` session with a local transcript |
| Author orchestrator | `src/agent_e2e/author.py` and `requirements.py` | Retrieval, generation, AST/YAML validation and pair writing |
| Python/YAML case layer | `src/agent_e2e/demo/` and `scenarios/` | One ordered scenario per Python/YAML pair |
| pytest execution and evidence | `runner.py`, `plugin.py`, `evidence.py` | Fresh processes, browser contexts, operation records and reports |
| RAG layer | `retrieval.py`, `remote_index.py` | Offline BM25, TF-IDF, deterministic SVD and RRF, plus optional embeddings |
| API fixture layer | `api.py` and `scenarios/` | Synthetic setup, ownership and verified cleanup |
| Repair and guard layer | `guard.py`, `bench.py`, `maintenance.py` | Locator-only changes, candidate isolation and regression-sensitive verification |
| Maintenance orchestration | `shards.py`, `summary.py`, `maintenance.py` | LPT sharding, retries, review queue, cleanup status and clean streak |
| Jenkins scheduling | `jenkins.py`, `Jenkinsfile` | Count-only build polling and strict summary evaluation |

## Private capability mapping

The table names capability classes without exposing private URLs, identifiers,
accounts, providers, code or measurements.

| Private capability | Public abstraction | Status | Boundary |
| --- | --- | --- | --- |
| Requirement and test-step source | `RequirementProvider`, `FakeRequirementProvider` | Interface abstraction / 仅提供接口抽象 | The fake provider reads local Markdown or JSON. No Jira connection is included |
| Requirement to case archive and write-back | Reserved `CaseArchive` contract, local pair output and `LocalRequirementStatus` | Simplified / 公开版简化 | `author-fake --writeback` records authored/automated/failed status in a local JSON file and preserves requirement key/title/test steps in the plan. External tracker write-back stays private |
| Interactive Portal exploration | `explorer.py` | Simplified / 公开版简化 | The public explorer performs bounded `open`, `snapshot` and `close` commands. The private exploration state machine is described in [exploration design](exploration.md) only |
| Multiple feature authoring | `author.py` plus one case per output folder | Simplified / 公开版简化 | The public command authors one case per invocation |
| Environment, profile, tenant and authentication isolation | Loopback shop and `--base-url` validation | Private environment / 私有环境不公开 | No enterprise profiles, login systems or credentials are shipped. See [environment and data layer](#environment-and-data-layer) |
| API data preparation and ownership | Reserved `DataFactory` contract and `api.seed_basket` | Simplified / 公开版简化 | The example owns a synthetic basket and verifies a 404 after deletion |
| UI assertion and API setup separation | Scenario fixtures and browser assertions | Completely retained / 完整保留 | API responses cannot replace required UI checks |
| Knowledge retrieval | `KnowledgeProvider`-shaped local index and optional embedding adapter | Simplified / 公开版简化 | The corpus is small and synthetic. Remote services are optional interfaces |
| RAG evaluation set and ranking studies | Retrieval scores and cited `file#line` results | Private environment / 私有环境不公开 | No evaluation set, ranking study or private measurements are included. See [retrieval design](retrieval.md) |
| Locator repair guard and negative controls | `guard.py` and `bench.py` | Completely retained / 完整保留 | Business expected values remain outside the edit whitelist |
| Flaky root-cause categories | Shard classification and blocked policy | Simplified / 公开版简化 | Locator, product, interaction, execution and fixture categories are synthetic examples |
| Multi-worker suite execution | `shards.py` and LPT partitioning | Completely retained / 完整保留 | Workers run local browser processes and frozen suite copies |
| Parent and child Jenkins jobs with aggregation | `jenkins.py` and count-only `Jenkinsfile` | Simplified / 公开版简化 | No private job names, agents or report services are included. See [CI and unattended maintenance](#ci-and-unattended-maintenance) |
| Hour-scale session resume | Maintenance checkpoint JSON | Simplified / 公开版简化 | The public checkpoint is local and finite. No daemon or cross-session resume is shipped |
| Bilingual report, backups and enterprise publishing | Offline HTML plus reserved `ReportPublisher` contract | Simplified / 公开版简化 | No external report publisher or private storage is connected |

The status labels have explicit meanings. `Completely retained / 完整保留` names
a public mechanism. `Simplified / 公开版简化` names a smaller synthetic version.
`Interface abstraction / 仅提供接口抽象` names a contract without a private
implementation. `Private environment / 私有环境不公开` names a capability that
requires authorized enterprise systems and is intentionally absent. None of
these labels claims that the public demo has the scale of a private deployment.

## Architectural rules

Generated cases are deliberately direct. They use `ui.page` and the small set of
operations enforced by the author validator. Page Objects, arbitrary imports,
sleeps, subprocesses and network calls are outside that contract. A YAML step and
its Python `with ui.step(...)` block must correspond in order.

Hand-written suites follow the same architecture brakes: no Page Objects or UI
Flow classes, no cross-feature imports, and the two-open rule. From any UI
operation in a case, opening at most two files must reach a raw Playwright
locator (case → helper → raw locator).

The repair boundary is narrower than the author boundary. `guard.py` compares an
original and candidate AST and rejects business assertion changes. The built-in
bench runs the candidate against a changed control and a faulty-price control.
A locator repair is useful only when the test still fails for the faulty price.

Custom suite maintenance has a separate cleanup state. A row is `verified` only
when setup and cleanup signals reconcile. A row with no fixture signals is
`unknown`, and a mismatch is `failed`. Both states block a clean wave. A custom
case expects owned cleanup when it declares `fixture`/`basket`/`data_factory` in
its plan or its test function receives any fixture parameter besides `ui` or
`page`; parametrized arguments are excluded from that check.

Maintenance separates repairable locator issues from suspended product,
environment or blocked issues. Each later proposal receives the previous
candidate and its failure evidence. Verified locator patches advance to the
combined recheck while suspended items remain visible and prevent a verified
verdict; when only suspended items remain, the run stops and reports them.

## Generation boundaries

Two authoring paths are public. In the skill-driven path a coding agent follows
`author-e2e`, drives Playwright CLI and writes the case pair. In the CLI path
`agent-e2e author` performs one bounded model call from criteria, cited passages
and an optional exploration snapshot, then validates AST/YAML contracts and can
verify in Chromium. With `--verify`, a failing run is summarized into bounded
failure evidence and fed back for a rewrite; `--verify-retries` defaults to 1 and
is capped at 2. The last failure is reported and the last generated pair stays on
disk for inspection. `author-fake` swaps only the requirement source, preserves
requirement key/title/test steps in the plan and can record local
`authored`/`automated`/`failed` status with `--writeback`; it still requires the
configured generation endpoint.

The private system closed the loop with requirement-tracker read and status
write-back, archived raw CLI source for provenance, multi-step exploration and
multi-case authoring. Those capabilities stay private and are not implied by the
public commands.

## Environment and data layer

The private enterprise layer is design-only in this repository: profiles,
tenants, authentication and legacy framework archaeology are not shipped. The
public substitute is a loopback shop with an explicit `--base-url` option and one
owned basket fixture.

- Profiles live with the main repository, API code in a separate checkout. In
  `<env>/<feature>_jobN`, `_jobN` is a CI shard marker, not a local profile
  switch. The profile variable is set before API modules are imported; one
  process serves one profile, and parallel authors use separate named CLI
  sessions.
- API flows own setup and cleanup; UI assertions own observable outcomes. Create
  synthetic data with a unique ID, register cleanup immediately, verify it, and
  order API setup before browser login. Use environment-appropriate timeouts and
  compute planned times in the device timezone. Feature notes can require
  fault-tolerance branches that one exploration session may not see.
- Legacy suites are inspected only for setup and teardown API calls; their UI
  steps, Page Objects and UI Flow classes are not copied.
- Private infrastructure wrapped HTTP requests with a default timeout, fell back
  from a single token service to an identity-provider grant, and patched legacy
  polling without editing the submodule. The public `seed_basket` fixture shows
  the ownership and cleanup shape on loopback only.

## Conventions and provenance

Current requirement text and test steps are the sole authority; knowledge notes,
feature notes and design documents are cited evidence and never override the
requirement. In the private workflow each requirement step row mapped to one
independent test method, original wording was preserved in YAML, the feature
directory followed the requirement component, and status was written back only
after a local pass.

The public flow keeps requirement identity and optional test steps in the plan,
validates their count against generated YAML steps, and records local
`authored`/`automated`/`failed` status with `author-fake --writeback`. It uses one
scenario per Python/YAML pair instead of one class with step methods.

Raw CLI recordings were archived append-only in `cli_source/<CASE-SLUG>/`, never
modified or imported, so a wrong case could be compared against the original
recording to separate a translation error from a requirement misunderstanding.
The public `explore` command writes `exploration.json` and closes its session;
the author skill asks agents to keep transcripts in a separate archive and never
import them from tests.

Hand-written suites follow the architecture brakes in the previous section plus
no Page Objects or UI Flow classes, no cross-feature imports, helper extraction
only on a second real use, one allowed `<feature>_ui.py → api_setup.py` edge,
aligned requirement-key/slug naming and soft assertions with explicit
expected/actual for business checks. The private system also used class-level
markers and diff-derived selection; those stay private.

## CI and unattended maintenance

The public repository keeps the maintenance core locally: `maintain` freezes the
suite, partitions it, keeps every attempt, isolates candidates, suspends
product/interaction/environment/blocked issues and requires a clean streak; the
single-job Jenkinsfile runs prepare, index and maintain; `jenkins.py` validates a
count-only summary and never turns contradictory evidence green.

The private CI added a parent job that split features across bounded child jobs
on pinned commit references, each with its own profile and shard marker, and
aggregated child reports. Child jobs derived markers from the git diff
(`AUTO_FROM_DIFF`) and shard markers (`<feature>_jobN`). Parallel authoring used
one named CLI session per case and per-feature profile isolation; shared helper
edits stayed serial.

The unattended loop pulled failed and retry-then-passed cases from the full
parent report, reproduced locally with zero reruns, fixed one case at a time
with evidence before code, pushed only touched files to a maintenance branch,
verified with reruns disabled, then required three consecutive full parent runs
where every case passed on its first attempt. Non-script blockers were suspended
and reported honestly. Hour-scale sessions had to block-poll within one turn,
keep `progress.md` for context compaction, protect unrelated workspace changes
and keep credentials out of commands, reports and model context.

## Extension points

The public author flow accepts a `RequirementProvider` (`FakeRequirementProvider`
is the bundled local implementation), an optional `KnowledgeProvider`
(defaulting to the local index) and records local status through
`LocalRequirementStatus` (`StatusWriter`). The other protocols in
`requirements.py` (`CaseArchive`, `DataFactory`, `ReportPublisher`) are reserved
contracts for private integrations: the public CLI writes the filesystem and
offline reports directly. Implementations should keep secrets in the environment
or an approved secret store. They should pass synthetic tests through the same
AST, YAML, browser and cleanup checks before any external publishing step.

## Further reading

- [Engineering notes](engineering.md): evidence, failure policy, failure taxonomy and privacy.
- [Exploration design](exploration.md): the private exploration state machine and its public boundary.
- [Retrieval design](retrieval.md): hybrid retrieval, ranking studies and the public index.
- [Operations](operations.md): shards, repair loop, Jenkins and observed exercises.
- [Chinese README](../README.zh-CN.md) and [Chinese operations](operations.zh-CN.md).
