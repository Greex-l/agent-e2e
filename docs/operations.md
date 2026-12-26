# Operating Agent E2E

[简体中文](operations.zh-CN.md) · [Quick start](../README.md#quick-start) · [Architecture](architecture.md) · [Maintenance skill](../.agents/skills/maintain-e2e/SKILL.md)

## Where decisions happen

```mermaid
flowchart TD
    A[Criteria and feature notes] --> B[Author skill + Playwright CLI]
    B --> C[Python tests and YAML plans]
    D[Jenkins timer or local CLI] --> E[Freeze suite and balance shards]
    C --> E
    E --> F[Parallel pytest and Chromium]
    G[Owned API fixture] --> F
    F --> H[All attempts and cleanup evidence]
    H --> I{Complete and clean?}
    I -- Yes --> J{Streak met?}
    J -- No --> E
    J -- Yes --> K[Verified report]
    I -- No --> L[Classify failure and retrieve notes]
    L -- Product or infrastructure --> M[Block and retain evidence]
    L -- Locator timeout --> N[Propose changes in isolated copies]
    N --> O{Guard and browser checks pass?}
    O -- No --> M
    O -- Yes --> P[Combine in temporary suite and reset streak]
    P --> E
```

### Reproduce a run

Run from a checkout after the [installation](../README.md#quick-start).

```sh
agent-e2e index
agent-e2e search "restored basket cleanup" --db .agent-e2e/knowledge.npz
agent-e2e run src/agent_e2e/scenarios/test_basket.py
agent-e2e maintain --variant intermittent --workers 5 --shards 10 --baskets 100 --probe 2 --streak 3 --db .agent-e2e/knowledge.npz
```

Each shard has a separate local server. In `intermittent` the first unseeded
visit sees the renamed control. A second process visiting the same server sees the
old label. The first failed click survives the retry. The reference proposer checks
for a unique matching DOM button and a known original click. It declines custom suites.
Use `--no-capture` to withhold DOM evidence, which also prevents that proposal.

Try `agent-e2e maintain --variant bug --baskets 2 --probe 1 --rounds 1`.
It should exit 1. The repaired locator exposes a wrong total. The scoped check fails,
the candidate is discarded and the other failed price checks remain in the queue.
Use `--rounds 0` for diagnosis alone. A clean initial wave counts once regardless
of the number of probe attempts.

The `slow`, `dropped`, `pagination` and `error500` variants exercise suspended
failure classes. The bundled `flaky/` suite passes on `base` and fails with the
expected reason on each fault variant: `slow` produces an intercepted click
(`interaction-review`), `dropped` and `pagination` fail a check (`product-review`)
and `error500` fails the page open (`execution`). Maintenance also records a
`FlakyDiagnosis`: `slow` is a readiness race, `dropped` is a dropped request
backed by `requestfailed` signals, `error500` is an environment outage, and
`pagination` stays conservatively `product regression`. Run the suite directly or
through `agent-e2e maintain --suite src/agent_e2e/flaky --variant slow --workers 1 --shards 1 --probe 1`
to see suspension without repair and the diagnosis in the review brief/report.

`agent-e2e aggregate --collect-root <parent> --out <dir>` merges child run or
maintenance folders into one offline count report (`status.json`, `features.json`,
`report.md`, `index.html`). Missing or unreadable children become `FAILURE`, mixed
outcomes become `UNSTABLE` and only all-success children become `SUCCESS`.

### Reading the results

Open the printed `index.html`. Select a wave and filter for `unstable`. Follow
the shard to its timeline, the brief to its sources and the patch to its scope
check. For the built-in offer, check the healthy baseline and the deliberately
faulty $40 receipt. Only the $36 total assertion may fail on the negative control.
Custom suites need independent negative controls of their own. Run and maintenance
reports switch between EN and 中文, filter by the optional YAML `owner` field, show
attempts/retries with pagination, and link `execution.md`. `--keep` controls how many
timestamped report folders stay under the output parent; `latest/` points to the
newest one.

Product, interaction, environment and blocked cases are recorded as `suspended`; verified locator
patches still advance to the combined recheck, and any suspended item prevents a
verified verdict. A later proposal round receives the previous candidate and its
failure evidence.

| Artifact | Purpose |
| --- | --- |
| `maintenance.json` and `progress.md` | Current local state, all issues and timings |
| `wave-*/wave.json` | Case coverage, timing, exit problems and fixture counts |
| `wave-*/shard-*/run.json` | Every attempt and operation |
| `attempt-*/events.jsonl`, `console.jsonl`, `network.jsonl` | Operation records and bounded browser signals |
| `execution.md` | Human-readable plan steps, operations, expected/actual values and evidence paths |
| `review-*/brief.json` | Failing action, plan, DOM outline and cited excerpts |
| `review-*/candidate-*/change.diff` | Scoped candidate that passed its checks |
| `--ci-summary ci-summary.json` | Counts, settings and verdict only |
| `<out>/latest/` | Redirect and `pointer.json` to the newest report; `--keep N` rotates older `run-*`, `bench-*` and `maintenance-*` folders |

`agent-e2e triage <folder>` accepts both kinds of run. Exit 0 requires verification,
1 means review, 2 indicates an input or execution problem. A successful proposal
alone never establishes full-suite success. Results are checkpointed after each wave
and decision. Restart interrupted runs from the original cases. `--history` reads
timings only. It never restores an old streak or applies a patch.

## Retrieval and local inference

See [retrieval design](retrieval.md) for the hybrid-retrieval design background,
ranking study and the boundary of the public index.

`agent-e2e index notes --output .agent-e2e/team.npz` indexes a trusted Markdown
folder. Use `--db .agent-e2e/team.npz` for search, author and maintenance.
Without a file, search builds the demo index in memory. Custom suites receive no
implicit demo knowledge. Index files contain raw notes; rebuild or check them
after edits.

```sh
agent-e2e index notes --output .agent-e2e/team.npz
agent-e2e index notes --output .agent-e2e/team.npz --check
agent-e2e search "cleanup basket" --db .agent-e2e/team.npz --knowledge-mode lexical
agent-e2e author "discount total" --db .agent-e2e/team.npz --knowledge-mode hybrid
agent-e2e maintain --db .agent-e2e/team.npz --knowledge-mode hybrid
```

[Knowledge](../src/agent_e2e/knowledge.py) exposes one `SearchHit` contract
(`file`, `line`, `end`, `fingerprint`, `source`, `score`, `retrieval_route`) to
author and maintenance. `lexical` is offline BM25 + TF-IDF/SVD + RRF; `embedding`
uses an embedding index and `/embeddings`; `hybrid` adds the synthetic live route
when the corpus has page metadata while keeping `knowledge/` and `hybrid_notes/`
separate; `--rerank` optionally calls `/rerank` (off by default). Explicitly
enabled embedding or rerank failures block (`KnowledgeUnavailable`) unless
`--knowledge-fallback` opts into a marked lexical fallback. Author results and
maintenance briefs keep the route, citations, scores and logical model name but
never URLs, keys or request headers.

[Retrieval](../src/agent_e2e/retrieval.py) splits on headings, tokenizes English
words and Chinese character pairs, combines BM25 and TF-IDF/SVD cosine rankings
with reciprocal rank fusion, and keeps line ranges and content fingerprints.
The dense implementation caps one index at 2,048 sections and 8,192 terms.
Indexes save a manifest (schema, kind, corpus fingerprint, model fingerprint and
embedding dimension) plus a `.manifest.json` sidecar. Embedding builds check
dimensions, reuse unchanged chunk vectors on rebuild, checkpoint each batch and
resume from the partial checkpoint; `index --check` reports stale indexes from
changes or a different embedding model. Inspect the original text before
accepting a suggestion.

## Local model

The optional [adapter](../tools/local_model.py) runs a GGUF chat model locally.
Supply your own trusted, compatible model and install a build of `llama-cpp-python`
that supports your CPU. The measured example used [Qwen2.5-Coder 0.5B Instruct Q4_K_M](https://huggingface.co/Qwen/Qwen2.5-Coder-0.5B-Instruct-GGUF)
and `llama-cpp-python` 0.3.2 on Windows. Weights and inference libraries are optional
and excluded from the repository. Set `AE_MODEL_FILE` to an absolute model path.

```powershell
$env:AE_MODEL_FILE = (Resolve-Path .agent-e2e/model.gguf).Path
agent-e2e index
agent-e2e maintain --variant intermittent --db .agent-e2e/knowledge.npz --proposer tools/local_model.py
python tools/parallel_demo.py .agent-e2e/retired
agent-e2e maintain --suite .agent-e2e/retired --variant drift --workers 3 --repair-workers 3 --db .agent-e2e/knowledge.npz --proposer tools/local_model.py
```

On POSIX set `export AE_MODEL_FILE=/absolute/path/to/model.gguf`. The demo generator
requires a fresh destination. It makes three distinct journeys share an obsolete control.
Each concurrent model check loads its own weights. Start with one on small machines.

The adapter receives the case, original source, failures, history, plan, current DOM,
retrieved notes and round number over stdin. Only the relevant locator, action, excerpts
and eligible controls enter its prompt. The model chooses a unique observed ID backed
by a note or returns `REVIEW`. The adapter edits that one call using source positions.
The parent compares syntax trees and verifies the result in Chromium.
There is no fallback to the reference rule when the model declines or fails.

Your own trusted Python adapter may return `{"decision":"review"}` or
`{"decision":"repair","candidate":"<complete Python source>"}` as the only stdout
JSON. It runs with your local privileges. The guard checks locator scope and cannot
sandbox Python. Keep trusted tests and adapters separate from untrusted page text.
Internal plans and source code remain sensitive even when capture is off.

## OpenAI-compatible provider

The optional HTTP adapter uses the OpenAI-compatible `/embeddings`, `/rerank`
and `/chat/completions` routes. Embedding, rerank, author generation, repair
generation and the exploration model are configured independently through
environment variables or Jenkins credential bindings. Never put a URL, key or
internal model name in a command, source file, plan, report or index.

| Purpose | Variables |
| --- | --- |
| Embedding | `AE_EMBEDDING_URL`, `AE_EMBEDDING_MODEL`, `AE_EMBEDDING_API_KEY` |
| Rerank | `AE_RERANK_URL`, `AE_RERANK_MODEL`, `AE_RERANK_API_KEY` |
| Author/repair generation | `AE_GENERATION_URL`, `AE_GENERATION_MODEL`, `AE_GENERATION_API_KEY` |
| Exploration model | `AE_EXPLORATION_URL`, `AE_EXPLORATION_MODEL`, `AE_EXPLORATION_API_KEY` |
| Shared fallback key | `AE_API_KEY` |

```powershell
$env:AE_EMBEDDING_URL = 'https://your-approved-gateway.example/v1'
$env:AE_EMBEDDING_MODEL = '<embedding-model-logical-name>'
$env:AE_EMBEDDING_API_KEY = $env:MY_APPROVED_EMBEDDING_KEY
$env:AE_RERANK_URL = 'https://your-approved-gateway.example/v1'
$env:AE_RERANK_MODEL = '<rerank-model-logical-name>'
$env:AE_RERANK_API_KEY = $env:MY_APPROVED_RERANK_KEY
$env:AE_GENERATION_URL = 'http://127.0.0.1:7864/v1'
$env:AE_GENERATION_MODEL = '<generation-model-logical-name>'
$env:AE_GENERATION_API_KEY = $env:MY_APPROVED_GENERATION_KEY
$env:AE_EXPLORATION_URL = 'https://your-approved-gateway.example/v1'
$env:AE_EXPLORATION_MODEL = '<exploration-model-logical-name>'
$env:AE_EXPLORATION_API_KEY = $env:MY_APPROVED_EXPLORATION_KEY
agent-e2e index --embedding --output .agent-e2e/knowledge.npz
agent-e2e index --check --output .agent-e2e/knowledge.npz --embedding-model "$env:AE_EMBEDDING_MODEL"
agent-e2e maintain --db .agent-e2e/knowledge.npz --proposer tools/openai_model.py
agent-e2e explore-agent examples/explore-agent/manifest.json --portal --model-provider openai
```

The client accepts HTTPS or loopback HTTP only, bounds request and response
size, validates embedding dimensions, rerank indices/scores, structured JSON
and tool-call schemas, and never stores raw model content or reasoning. It does
not send anything unless the optional endpoint is configured. Remote semantic
search requires the same embedding settings used to build the index. The
default offline index remains the reproducible choice for CI and public
examples. Explicit `--embedding-url`/`--embedding-model` flags remain available
for isolated tests; prefer environment variables elsewhere. Explicit
`--knowledge-mode`/`--rerank` failures block or mark a fallback as described in
[retrieval design](retrieval.md).

## Data and parallel execution

The [fixture](../src/agent_e2e/api.py) allocates a UUID before a local PUT.
The UI restores that basket and verifies both the subtotal and charge. A finalizer
deletes only the owned key and confirms a GET returns 404. A 409 leaves the existing
basket intact. For real services use a dedicated test tenant and a scoped fixture
with expiration or a cleanup job for interrupted runs. The demo API works on loopback only.
See [environment and data layer](architecture.md#environment-and-data-layer) for
the enterprise profile, timeout, fixture order and device-timezone conventions.

- `--workers` limits concurrent pytest processes to 1–16. `--shards` selects 1–512
  groups, bounded by case count. Each process has its own Chromium and each case
  its own context. A previous `maintenance.json` supplied with `--history` estimates
  load. Longer cases are assigned to the lightest group first.
- `--repair-workers` defaults to 1 and is bounded by workers and 8. Each candidate
  uses a separate copy of the same wave. The coordinator combines scoped changes
  only after every outstanding issue passes. Recheck the whole suite after combining.
- `--job-timeout` applies to each pytest attempt and proposer process, in seconds.
  `--rounds` caps repair cycles and proposals per case at 3. The default clean streak is 3.
- For another app run `agent-e2e maintain --suite cases --base-url http://127.0.0.1:8080 --rounds 0`
  against an authorized environment. Keep one test function per `test_*.py` with a matching
  YAML plan and a unique ID. Only Python and test YAML are copied. Install other dependencies
  separately. Load shared helpers from the suite root. Use independent resources per worker.
  A case that declares `fixture`/`basket`/`data_factory` in its plan or takes a fixture
  parameter besides `ui`/`page` must reconcile setup and cleanup signals; otherwise its
  cleanup is `unknown` and blocks the wave.

## Jenkins

Use a trusted Pipeline from SCM with [Jenkinsfile](../Jenkinsfile) on a prepared
Python 3.11+ node. Install the Chromium OS dependencies on Linux. Run once to register
parameters and the daily `H H * * *` timer. The job prevents overlap, times out after 90 minutes
and keeps 14 builds. It uses **one Jenkins node** with local parallel browser processes.
The [stage driver](../tools/ci.py) uses fixed commands on Windows and Unix. The
enterprise parent/child topology, verify-then-full loop and hour-scale session
constraints are described in [CI and unattended maintenance](architecture.md#ci-and-unattended-maintenance).
[Jenkinsfile.parallel](../Jenkinsfile.parallel) is a reference parent fan-out example:
it pins a commit, triggers child groups with `GIT_REF`/`FEATURE`, copies
`artifacts/**` and `child-manifest.json`, runs
`agent-e2e aggregate --require-manifests --expected-commit <pinned>` and publishes
the merged report. Child runs write `child-manifest.json` through
`maintain --child-manifest child-manifest.json --commit <sha> --feature <name>`
(CI drivers derive commit/feature from `AE_COMMIT`/`GIT_COMMIT` and
`AE_FEATURE`/`FEATURE`). The manifest carries commit, feature, total, passed,
failed, blocked, unstable, cleanup status and a local relative report path.
Parent aggregation fails on a missing manifest/report, count or commit mismatch
or cleanup failure, and keeps blocked, unstable or cleanup-unknown children from
becoming `SUCCESS`.

`PREPARE=true` creates a venv and installs the package and Chromium. With `PREPARE=false`
provide the current checkout installed in the node interpreter and a working browser.
Set `MODEL_PROVIDER=local` or `MODEL_PROVIDER=openai` only in this second mode with
the corresponding local model or endpoint binding installed.
The default schedule uses the reproducible reference rule. Parameters control `VARIANT`,
`WORKERS`, `SHARDS`, `REPAIR_WORKERS`, `BASKETS`, `GOAL` and `PROBE`.
Only `ci-summary.json` is archived. Restrict workspace access and expire local evidence
independently of build retention.

For an existing authorized service inject `AE_JENKINS_URL`, `AE_JENKINS_USER` and
`AE_JENKINS_TOKEN` through your credential manager. Use HTTPS except on loopback.
The [remote client](../src/agent_e2e/jenkins.py) follows the
[Jenkins remote API](https://www.jenkins.io/doc/book/using/remote-access-api/).

```sh
agent-e2e jenkins --job lab/shop --build 15
# The next command explicitly queues a new build
agent-e2e jenkins --job lab/shop --start --workers 5 --baskets 100
```

Add `--use-model` to `--start` on a preconfigured node. The client follows the queue
ID to a specific build, checks its result and validates the archived counts. A missing
summary, cancelled queue, timeout or inconsistent counts cannot pass. A polling timeout
leaves the remote build alone. Check the queue before sending another request.

## What was exercised

| Local experiment | Observation |
| --- | --- |
| Five workers, ten shards, local model, prior timings | 103 cases, one unstable click, three full clean waves after repair, 94.39 s |
| Three simultaneous local proposals for a shared retired control | Three scoped fixes, then three clean waves |
| Faulty-price app | Blocked with the total mismatch preserved |
| [Jenkinsfile Runner](https://github.com/jenkinsci/jenkinsfile-runner) on a prepared Windows node | 12 cases, 45 verified cleanups, archived summary |
| Base 103-case run, 4 workers, 8 shards, one wave | 103/103 passed, 50.64 s, 100 baskets created and cleaned, 103 verified cleanup rows |
| Intermittent run, 2 workers, 2 shards, 1 basket, streak 2 | 4 cases, 3 waves, 1 unstable repaired, 60.55 s, verified |
| Hybrid ablation on the synthetic corpus | vector top-1 0.75 / fresh page 0; hybrid 0.875 / fresh page 1; rerank 0.75 |
| Offline exploration agent against the loopback portal | done, login ok, 5 steps, handoff files written |

Curated outputs from these local runs are in
[examples/results](../examples/results/README.md). The 103 cases comprise three journeys
and 50 quantities × two offer states. Two initial samples plus three clean waves account
for 500 created and deleted API baskets in the older model exercise. The single eligible
button made the model choice narrow. This is an integration exercise. It does not
estimate a general repair rate. The remote API contract used a local HTTP fixture.
Hosted scheduling and multi-node execution were outside these runs.
