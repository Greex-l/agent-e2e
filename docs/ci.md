# CI and unattended maintenance

[简体中文](ci.zh-CN.md) · [Architecture](architecture.md) · [Operations](operations.md) · [Environment and data layer](environment.md) · [Quick start](../README.md)

This note describes the private CI topology and unattended maintenance loop
behind Agent E2E, and what the public repository keeps. It contains no private
job names, agents, URLs, credentials or measurements.

## Public boundary

The public repository keeps the maintenance core as a local, reproducible loop:

- `agent-e2e maintain` freezes the suite, partitions it by historical timings,
  runs independent pytest/Chromium processes, keeps every attempt, triages
  failures, isolates candidate repairs, suspends product/environment/blocked
  issues, and requires a clean streak before a verified verdict.
- `agent-e2e jenkins` follows an existing build or explicitly queues one, checks
  the build result and validates a count-only `ci-summary.json`; contradictory
  counts never become green.
- The public [Jenkinsfile](../Jenkinsfile) is a single job that runs prepare,
  index and maintain on one node.
- `agent-e2e triage` reads only local `run.json` and `maintenance.json`.

It does not include parent/child job orchestration, remote report aggregation,
git commit/push steps, verify-job triggering, or an LLM session that survives
hours of polling.

## Private CI topology

The private CI had two levels of parallelism:

- **Parent job**: split by feature or feature group into child jobs, bounded by
  maximum concurrency, placed on different agents or pods, and pinned to the same
  commit reference. Each child received its own profile and shard marker and
  published its report. The parent pulled child reports and aggregated them into
  one report.
- **Child job**: derived markers from the git diff (`AUTO_FROM_DIFF`), supported
  `<feature>_jobN` shard markers and per-feature pytest processes, and wrote
  each parallel run to a unique report directory instead of contending for a
  shared latest-report path.

Parallel authoring used one named Playwright CLI session per case
(`-s=<CASE-SLUG>`) with profile and tenant isolation per feature; global
`close-all`/`kill-all` commands were forbidden because they could kill another
author's session. Code changes stayed serial when they touched shared feature
helpers, while runs could proceed in parallel.

## Unattended maintenance loop

1. Pull the full parent report and put failed cases and retry-then-passed cases
   into the defect list. Retry-passed is a defect, not a pass.
2. Reproduce locally with zero reruns. For retry-passed cases, compare the failed
   and passed attempts directly. Fix one case at a time; gather error, DOM,
   screenshot, network status, console level and timing evidence and write a
   root cause before changing code.
3. Commit and push only the touched files to the maintenance branch. Before any
   build trigger, verify `git log origin/$MAINTENANCE_BRANCH..HEAD` is empty.
   Never revert, stash or `git add -A` unrelated workspace changes.
4. Trigger the verify job with reruns disabled; a case passes only when its first
   attempt passes. While waiting, continue with the next feature within the
   allowed concurrency. A verify failure sends the case back for another round.
5. After all features pass verification, trigger the full parent job with the
   maintenance branch passed explicitly. Require three consecutive full runs
   where every case passes on its first attempt.
6. Suspend product, environment, hardware or other non-script blockers, continue
   repairing the remaining cases, and report suspended items honestly. A run with
   suspended items cannot claim convergence. Loop ceilings are fixed in advance
   (three rounds per case, one retry after a parent infrastructure failure, a
   parent timeout).

## Hour-scale session constraints

The private workflow was driven by a coding-agent session, not a plain process:

- Do not end the turn and wait for a background completion notice; the agent
  cannot wake itself. Long builds must be polled inside the same turn with
  bounded commands.
- Keep `progress.md` and a task list current so context compaction can resume
  from disk.
- Protect unrelated uncommitted workspace changes: never revert, stash or stage
  them.
- Keep credentials in environment variables or credential bindings; never put
  them in commands, reports or model context.

## Public mapping

| Private capability | Public implementation | Status |
| --- | --- | --- |
| Sharding, attempts, triage, isolated candidates, suspension and streak | `maintain` and `shards.py` | Retained / simplified locally |
| Count-only summary validation and Jenkins build polling | `jenkins.py` and `ci-summary.json` | Simplified |
| Parent/child jobs, agent placement and report aggregation | None | Private design only |
| `AUTO_FROM_DIFF` and `<feature>_jobN` selection | None | Private design only |
| Git push guard and verify/full job triggering | None; `maintain` never commits or pushes | Private design only |
| Hour-scale session polling and resume | Local checkpoint only | Private design only |

A private CI integration can run `agent-e2e maintain` per shard or use the
`jenkins` client for a dedicated pipeline. Keep the count-only summary strict:
missing, skipped, mixed, suspended or cleanup-unknown results must never become
green.
