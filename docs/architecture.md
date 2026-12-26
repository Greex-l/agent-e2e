# Architecture

[Quick start](../README.md) · [Engineering](engineering.md) · [Exploration design](exploration.md) · [Retrieval design](retrieval.md)

Agent E2E is a self-contained public implementation of an Agent-driven E2E
workflow, inspired by a larger stateful enterprise system. The synthetic
environment preserves the problem structure: multi-tenant profiles and SSO,
legacy page-object debt, data ordering and cleanup, flaky root-cause triage and
distributed CI aggregation. The layers have narrow responsibilities so a model
can help with authoring and repair while normal execution stays deterministic.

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
| Playwright CLI exploration | `src/agent_e2e/explorer.py` and `explore_agent/` | Bounded `open`, `snapshot` and `close` session, plus an optional state-machine port with deterministic and OpenAI-compatible tool-call models, validated handoff files and `author --handoff` gating |
| Author orchestrator | `src/agent_e2e/author.py`, `requirements.py` and `archive.py` | Retrieval, generation, AST/YAML validation, per-step pair writing and append-only CLI archive |
| Python/YAML case layer | `src/agent_e2e/demo/`, `scenarios/` and `flaky/` | One ordered scenario per Python/YAML pair, including fault-injection examples |
| pytest execution and evidence | `runner.py`, `plugin.py`, `evidence.py` | Fresh processes, browser contexts, operation records and reports |
| RAG layer | `knowledge.py`, `retrieval.py`, `remote_index.py`, `hybrid.py` | Unified `KnowledgeProvider` over lexical/embedding/live/rerank routes with `SearchHit` provenance, explicit blocked/fallback semantics, resumable index manifests and a local hybrid demo |
| API fixture layer | `api.py`, `portal.py` and `scenarios/` | Synthetic setup, ownership, verified cleanup and a loopback portal demo |
| Repair and guard layer | `guard.py`, `bench.py`, `maintenance.py` | Locator-only changes, candidate isolation and regression-sensitive verification |
| Maintenance orchestration | `shards.py`, `summary.py`, `maintenance.py`, `aggregate.py` | LPT sharding, retries, review queue, cleanup status, clean streak and count-only aggregation |
| Local CI loop and agent tool boundary | `ci_loop.py`, `mcp_server.py` | Report-contract maintenance queue gate with zero-rerun resolutions, plus a read-only stdio MCP surface for summaries, evidence and knowledge search |
| Jenkins scheduling | `jenkins.py`, `Jenkinsfile`, `Jenkinsfile.parallel` | Count-only build polling, single-job maintenance and a reference parent fan-out example |

## Capability mapping and scope

The table maps capability classes from the originating enterprise context to
public abstractions. It records what is retained, simplified, abstracted or
intentionally out of scope, without internal URLs, identifiers, accounts,
providers, code or measurements.

| Capability / problem | Public abstraction | Status | Boundary |
| --- | --- | --- | --- |
| Requirement and test-step source | `RequirementProvider`, `FakeRequirementProvider` | Interface abstraction / 仅提供接口抽象 | The fake provider reads local Markdown or JSON. No Jira connection is included |
| Requirement to case archive and write-back | `CaseArchive`-shaped `archive.py`, per-step pairs and `LocalRequirementStatus` | Simplified / 公开版简化 | `author-local` (alias `author-fake`) writes one Python/YAML pair per test step (`KEY-01`, ...), preserves the requirement key, original wording and step index in the plan, archives raw exploration artifacts append-only under `cli_source/<KEY>/`, and records local `authored`/`automated`/`partial`/`failed` status with `automated_steps`/`manual_steps`. External tracker write-back is out of scope |
| Interactive Portal exploration | `explorer.py` and `explore_agent/` | Simplified / 公开版简化 | The public explorer performs bounded `open`, `snapshot` and `close` commands. `explore_agent/` is a focused public port of the state machine: manifest context, constant-budget prompts, compact digest, bilingual login/terms/SSO recovery, circuit breaker, completion gate and handoff files. It supports a deterministic offline policy and an OpenAI-compatible tool-call adapter configured only through environment variables; responses are schema-validated, raw content/reasoning is discarded, failures produce a blocked trace and `validate_handoff` gates `author --handoff`. Remote model endpoints are not bundled |
| Multiple feature authoring | `author.py` plus one case pair per test step | Simplified / 公开版简化 | Multi-step requirements produce independent scenario pairs in one invocation. Cross-feature orchestration and remote archive services are out of scope |
| Environment, profile, tenant and authentication isolation | Loopback shop, `portal.py` and `--base-url` validation | Out of scope / 有意不移植 | Real enterprise profiles, login systems and credentials are not shipped. The synthetic loopback portal demonstrates `<env>/<feature>_jobN` profile/tenant resolution, bilingual login and terms, SSO recovery, token fallback and owned drafts with per-process credentials that never enter prompts or reports. See [environment and data layer](#environment-and-data-layer) |
| API data preparation and ownership | `DataFactory`-shaped `api.seed_basket` and `portal.PortalDataFactory` | Simplified / 公开版简化 | Both examples own synthetic resources and verify a 404 after deletion |
| UI assertion and API setup separation | Scenario fixtures and browser assertions | Completely retained / 完整保留 | API responses cannot replace required UI checks |
| Knowledge retrieval | `knowledge.py` unified `KnowledgeProvider`, `retrieval.py`, `remote_index.py` and `hybrid.py` | Simplified / 公开版简化 | Author and maintenance share one provider with lexical, embedding, synthetic live and optional `/rerank` routes over stable `file#line` hits, `FakeKnowledgeProvider` test doubles, strict blocked or explicit fallback failure semantics and resumable/incremental index manifests. Corpora remain separate (`knowledge/` vs `hybrid_notes/`); remote services and real corpora stay optional and out of scope |
| RAG evaluation set and ranking studies | `hybrid-eval` synthetic ablation plus `retrieval-eval` golden-query gate | Simplified / 公开版简化 | The public ablation and provider-level golden-query evaluation are reproducible on local synthetic data. Enterprise evaluation data, FAISS/remote reranker and internal measurements are absent. See [retrieval design](retrieval.md) |
| Locator repair guard and negative controls | `guard.py` and `bench.py` | Completely retained / 完整保留 | Business expected values remain outside the edit whitelist |
| Flaky root-cause categories | `triage.py` `FlakyDiagnosis`, shard classification and blocked policy | Simplified / 公开版简化 | Evidence-based categories (locator drift, readiness race, dropped request, API fixture, environment outage, product regression, collection failure) map to explicit repair policies in review briefs, maintenance reports and suspension decisions; pagination stays conservatively `product-review` |
| Multi-worker suite execution | `shards.py` and LPT partitioning | Completely retained / 完整保留 | Workers run local browser processes and frozen suite copies |
| Parent and child Jenkins jobs with aggregation | `jenkins.py`, count-only `Jenkinsfile`, child manifests, `aggregate.py` and `Jenkinsfile.parallel` | Simplified / 公开版简化 | `maintain --child-manifest` writes commit, feature, counts, cleanup state and local relative report path; `aggregate --require-manifests --expected-commit` validates missing summaries, count/commit mismatches, cleanup state and blocked/unstable children, which never become `SUCCESS`. `Jenkinsfile.parallel` is a reference parent fan-out example that pins a commit and copies artifacts. No internal job names, agents or report services are included. See [CI and unattended maintenance](#ci-and-unattended-maintenance) |
| Hour-scale session resume | Maintenance checkpoint JSON and `explore-agent` `checkpoint.json` | Simplified / 公开版简化 | The public checkpoints are local and finite. Exploration validates case and origin, then opens a fresh browser context. No daemon or cross-machine session store is shipped |
| Bilingual report, backups and enterprise publishing | Offline HTML with EN/中文 toggle, `execution.md`, `latest/` redirect, `--keep` rotation and reserved `ReportPublisher` contract | Simplified / 公开版简化 | Run and maintenance reports include owner filtering, attempts/retries, pagination, `execution.md`, a local `latest/` pointer and rotation of older report folders. No video, remote report service, internal storage or external publisher is connected |

The status labels have explicit meanings. `Completely retained / 完整保留` names
a public mechanism. `Simplified / 公开版简化` names a smaller synthetic version.
`Interface abstraction / 仅提供接口抽象` names a contract without a bundled
implementation. `Out of scope / 有意不移植` names a capability that requires
authorized enterprise systems and is intentionally absent. None of these labels
claims that the public demo has the scale of an enterprise deployment.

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

`agent-e2e aggregate` merges child run or maintenance folders into one offline
count report. Missing or unreadable reports become `FAILURE` rows, mixed child
outcomes become `UNSTABLE`, and only a set where every child is `SUCCESS` becomes
`SUCCESS`. In manifest mode (`--require-manifests`, optional `--expected-commit`)
it additionally requires each child's `child-manifest.json`, validates count
sums and report agreement, commit consistency, cleanup state and a local
relative report path, and keeps blocked, unstable or cleanup-unknown children
out of `SUCCESS`. It never turns contradictory evidence green.

## Generation boundaries

Two authoring paths are public. In the skill-driven path a coding agent follows
`author-e2e`, drives Playwright CLI and writes the case pair. In the CLI path
`agent-e2e author` performs one bounded model call from criteria, cited passages
and an optional exploration snapshot, then validates AST/YAML contracts and can
verify in Chromium. With `--verify`, a failing run is summarized into bounded
failure evidence and fed back for a rewrite; `--verify-retries` defaults to 1 and
is capped at 2. The last failure is reported and the last generated pair stays on
disk for inspection. `author-local` (compatibility alias `author-fake`) swaps
only the requirement source, preserves requirement key/title/test steps in the
plan and can record local `authored`/`automated`/`failed` status with
`--writeback`; it still requires the configured generation endpoint.

The public flow also closes the multi-step loop: a requirement with several test
steps produces one scenario pair per step, and `--cli-source` appends raw
exploration artifacts under `cli_source/<KEY>/` without importing them from tests.
Author and maintenance retrieve evidence through the unified `KnowledgeProvider`
and keep bounded retrieval provenance in results and review briefs. The
exploration model adapter validates tool calls against the advertised schema and
`author --handoff` accepts only a `validate_handoff`-checked output. The
originating enterprise workflow additionally closed the loop with
requirement-tracker read and status write-back; that integration is outside the
public demo and not implied by the public commands.

## Environment and data layer

The enterprise environment layer is design-only in this repository:
organization-specific profiles, tenants, authentication and legacy framework
archaeology are not shipped. The public substitutes are a loopback shop with an explicit `--base-url`
option and one owned basket fixture, plus the synthetic `portal.py` demo with
runtime credentials, profile/tenant resolution, bilingual terms and token
fallback for the exploration agent.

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
- The originating infrastructure wrapped HTTP requests with a default timeout,
  fell back from a single token service to an identity-provider grant, and
  patched legacy polling without editing the submodule. The public `seed_basket` fixture shows
  the ownership and cleanup shape on loopback only. The synthetic `portal.py`
  demo adds `<env>/<feature>_jobN` profile and tenant resolution, bilingual
  username/password and terms labels, an SSO redirect chain, a primary/fallback
  token client, and `PortalDataFactory` owned draft setup with verified cleanup.
  Accounts and tokens are generated per process and never written to prompts,
  traces or reports.

## Conventions and provenance

Current requirement text and test steps are the sole authority; knowledge notes,
feature notes and design documents are cited evidence and never override the
requirement. In the originating enterprise workflow each requirement step row
mapped to one independent test method, original wording was preserved in YAML,
the feature directory followed the requirement component, and status was written
back only after a local pass.

The public flow keeps requirement identity and optional test steps in the plan,
validates their count against generated YAML steps, and records local
`authored`/`automated`/`failed` status with `author-local --writeback` (alias
`author-fake`). It uses one scenario per Python/YAML pair instead of one class
with step methods.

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
expected/actual for business checks. The originating system also used
class-level markers and diff-derived selection; those are intentionally out of
scope.

## CI and unattended maintenance

The public repository keeps the maintenance core locally: `maintain` freezes the
suite, partitions it, keeps every attempt, isolates candidates, suspends
product/interaction/environment/blocked issues and requires a clean streak; the
single-job Jenkinsfile runs prepare, index and maintain; `jenkins.py` validates a
count-only summary and never turns contradictory evidence green. The GitHub
workflow also runs bench, the flaky classification examples, hybrid evaluation,
the offline exploration demo and the 103-case base suite, then aggregates counts
and uploads artifacts. `Jenkinsfile.parallel` shows the reference parent fan-out
shape on a pinned commit without internal job names or agents. The public
`agent-e2e ci-loop` command replays the report-contract part locally: it validates
child manifests and counts, derives failed/blocked/unstable/retry-then-passed
queue entries, accepts only zero-rerun locator-scope resolutions and still
requires a clean post-maintenance parent regression before `verified`. It does
not run browser tests or edit files.

The enterprise CI added a parent job that split features across bounded child
jobs on pinned commit references, each with its own profile and shard marker,
and aggregated child reports. Child jobs derived markers from the git diff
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
(`knowledge.py` builds lexical/embedding/hybrid routes; legacy dict-shaped
providers are normalized) and records local status through
`LocalRequirementStatus` (`StatusWriter`). `CliSourceArchive` covers the append-only
provenance shape of `CaseArchive`; `PortalDataFactory` implements the
`DataFactory` create/cleanup contract; `ExplorationModel` is the exploration
adapter protocol. `ReportPublisher` remains a reserved contract for external
integrations: the public CLI writes the filesystem and offline reports directly.
Implementations should keep secrets in the environment or an approved secret
store. They should pass synthetic tests through the same AST, YAML, browser and
cleanup checks before any external publishing step.

## Further reading

- [Architecture decisions](decisions.md): cold runtime vs warm state, RAG vs fine-tuning, repair boundary and read-only tools.
- [Engineering notes](engineering.md): evidence, failure policy, failure taxonomy and privacy.
- [Exploration design](exploration.md): the exploration state machine and its public boundary.
- [Retrieval design](retrieval.md): hybrid retrieval, ranking studies and the public index.
- [Operations](operations.md): shards, repair loop, Jenkins and observed exercises.
- [Chinese README](../README.zh-CN.md) and [Chinese operations](operations.zh-CN.md).
