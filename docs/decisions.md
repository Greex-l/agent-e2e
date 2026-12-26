# Architecture decisions

These short decision records explain the engineering boundaries behind Agent
E2E. They describe design reasoning without internal URLs, data or deployment
measurements.

## ADR-001: Cold ephemeral execution instead of a warm test runtime

**Context.** A persistent browser or application runtime can shorten long
authoring sessions, but it also carries cookies, storage, in-memory caches and
ordering effects between cases. Test results must stay reproducible when one
case fails or a shard runs concurrently.

**Decision.** Normal test execution uses fresh pytest runs and independent
Playwright browser contexts. A failure attempt is never reused as evidence for
another attempt, and every case owns its setup and verified cleanup. The
`explore-agent` command may keep a bounded state graph across discovery steps,
but discovery output is not execution evidence: authoring consumes it only after
handoff validation.

**Consequences.** Cases stay isolated, sharding is predictable, and cleanup
leaks are easier to detect. Long suites pay browser startup and fixture setup
costs. A warm enterprise runtime can be added behind an explicit adapter later,
but it is not required for deterministic verification and is not bundled here.

## ADR-002: Shared retrieval with deterministic rules over fine-tuning

**Context.** Test authoring and maintenance need stable knowledge citations:
button names, offer rules, fixture ordering and cleanup conventions change often.
A model also needs machine-checkable constraints around anything it proposes.

**Decision.** Retain one `KnowledgeProvider` contract over lexical, embedding,
live-page and optional rerank routes. Every hit keeps `file#line`, bounded
provenance, score, route and fingerprint; explicit remote-route failures block
or mark a fallback. AST, YAML, guard, cleanup and CI manifest checks stay
deterministic rules and remain the authority. The public core does not train or
ship fine-tuned weights.

**Consequences.** Citations are inspectable, knowledge updates do not require
retraining, and provider failures are visible instead of silently degraded.
Retrieval quality depends on corpus quality and is measured separately with
`retrieval-eval`; model weights and enterprise evaluation sets remain outside
the public boundary. Fine-tuning can be evaluated later for a fixed task where
metrics justify it, but it should not replace traceable retrieval.

## ADR-003: Locator-only automatic repair with immutable assertions

**Context.** An agent that can edit expected values or assertions can make a
failing test pass by hiding a real product regression. Repairing timing,
fixtures or product state automatically also needs more context than many CI
reports can prove.

**Decision.** Automatic proposals are restricted to locator expressions.
Business expected values, assertions, the app under test, fixtures and the guard
cannot be changed by a repair candidate. A locator candidate is checked in
isolation and must pass the negative control where the built-in exercise
provides one. `FlakyDiagnosis` assigns each failure a repair policy:
locator drift may produce a candidate; readiness, dropped request, API fixture,
outage, product regression and collection failure are suspended or blocked.

**Consequences.** The automated repair surface is intentionally narrow. Some
flaky cases still require human or agent review, but a passing result is much
harder to fake. Non-locator automation remains a review-only extension rather
than an undocumented promise.

## ADR-004: Deterministic offline default, env-configured models and read-only agent tools

**Context.** An open demonstration must be reproducible without an API key and
must not put credentials, raw model responses or arbitrary commands into
reports or agent context. At the same time, the workflow should show where
real models and tool protocols plug in.

**Decision.** Default commands use deterministic policies and reference rules.
Model-in-loop operation is optional and configured only through `AE_*`
environment variables for exploration, generation, embedding and reranking.
Responses are schema-validated, raw content and reasoning are discarded, and
failures produce a blocked trace. The MCP surface is a read-only stdio server
for summaries, unstable cases, evidence and knowledge search; it exposes no
file writes, shell, CI triggers or tracker writes. The local CI loop validates
artifact contracts and maintenance gates only; browser verification and repairs
stay in `run` and `maintain`.

**Consequences.** Offline tests prove wiring, guards and failure semantics, not
the quality of a specific model. Deployments bring their own endpoints and
keys, while write actions remain in explicit guarded commands. Extending the
MCP surface or adding write tools requires a separate threat review and new
tests.
