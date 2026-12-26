# Engineering notes

[Quick start](../README.md) · [Architecture](architecture.md) · [中文 README](../README.zh-CN.md)

## Where the agent stops

The agent chooses actions and edits source files. The runner uses pytest and the
synchronous Playwright API. It never invokes a model. A recorded failure stays
visible until a separate invocation verifies a change. A repair cannot overwrite
the earlier report.

```mermaid
flowchart LR
  A[Acceptance criteria] --> B[Agent + Playwright CLI]
  B --> C[YAML plan and Python test]
  C --> D[Isolated pytest attempts]
  D --> E[Run JSON and offline report]
  E --> F{Review queue}
  F -->|UI drift| G[Candidate diff]
  G --> H[Locator guard]
  H -->|Allowed| I[Repeat and negative control]
  H -->|Other edits| J[Human review]
  F -->|Defect or blocker| K[Keep failure and evidence]
```

## Writing a case

Store a single scenario in each Python module, next to a same-stem YAML plan.
Give every scenario a distinct `id` and `title` and at least one step. Each step
needs a unique, short `id` and nonempty `text`. IDs can use ASCII letters, digits,
underscores and hyphens. Keep step order stable. Use synthetic descriptions. An
optional `owner` field is carried into run/maintenance reports and enables the
owner filter; it is not used for routing or authorization.

For example, the [quantity case](../src/agent_e2e/demo/test_quantity.py) adds
two prints. The agent can calculate the expected price from the requirement
before seeing the DOM. Two $40 prints at 10% off yield an $8 discount and $72 total.
Keep those three checks independent. A wrong discount may cause a wrong total,
so investigate that pair as one potential cause.

| Observation in Playwright CLI | Python convention |
| --- | --- |
| A transient ref identifies a control | Ask for a stable role, label or test ID |
| `getByTestId('buy-print').click()` | `ui.click(page.get_by_test_id("buy-print"), "Add print")` |
| Filling an offer field | Use `ui.fill` with a non-sensitive label |
| A value is expected to change | Use `ui.check_text` with the requirement's expected string |

Start with one snapshot. Use `find` for named controls and a scoped snapshot for a
small region. Refresh after navigation, opening dialogs or stale refs.
Keep a locator in the test until it is actually shared. A helper should expose
one user action and remain easy to trace back to the browser call.

When setup requires an API, create synthetic data with a unique identifier.
Register cleanup as soon as the first resource is created. Delete only resources
the test owns. Verify the outcome through the UI. Keep setup failures separate
from assertion failures and restore state for every independent run. A custom
case that declares `fixture`/`basket`/`data_factory` in its plan or receives a
fixture parameter besides `ui` or `page` is expected to reconcile setup and
cleanup signals; without them its cleanup is `unknown` and blocks the wave.

## Evidence and failure policy

- `ui.open`, `ui.click` and `ui.fill` stop the current test on action errors.
- `ui.check_text` and `ui.check_visible` use Playwright's waiting assertions.
  Mismatches return false so independent checks can continue. The pytest hook
  fails the case at the end. Use an explicit hard check before any dependent work.
- Completing the case requires every declared step in order, at least one recorded
  operation per step and at least one recorded check. This structural check cannot
  prove that the assertions cover the prose. Review them together.
- The runner starts a fresh pytest subprocess per attempt. Every test gets a new
  browser context. The selected cases should have stable names and collection order.
  The command disables third-party pytest plugin autoload. Explicit project
  configuration and conftest files still apply.
- `--repeat` repeats the entire selection. A failure followed by success remains
  `unstable`. Skipped, missing and incomplete cases require review. Collection and
  infrastructure errors can yield a nonzero result even with an empty queue.
- The JSON event stream is appended when each operation completes. A crash can
  leave partial evidence. Timings cover the browser action or assertion, excluding
  the screenshot and outline collection.

Start with `summary.md`. Then inspect the case and attempt in `run.json`,
search the attempt's `events.jsonl` by test and operation ID, and open the
corresponding image or JSON outline. A signal's `op` is the number of operations
started when that event arrived. It is a timing clue, not proof of causation.

## Failure taxonomy

`shards.py` classifies each failed case from recorded evidence:

| Category | Signal | Public maintenance action |
| --- | --- | --- |
| `fixture` | setup or teardown phase did not pass | suspend and review |
| `product-review` | first failed operation is a `check_*` assertion | suspend; keep the expected/actual evidence |
| `locator-review` | `click` or `fill` failed with `TimeoutError`, `timeout` or `strict-mode` category | eligible for a guarded locator proposal |
| `interaction-review` | `click` or `fill` failed with `intercepted`, `detached` or `not-actionable` category | suspend and review |
| `execution` | any other failed operation or error | suspend and review |

Failed operations record `error_category` as a small stable enum (`assertion`,
`strict-mode`, `intercepted`, `detached`, `timeout`, `not-actionable`, `network`,
`other`) without storing the raw error message. `run.json` failure summaries and
the review queue carry `label`, `error`, `error_category` and, when capture is
enabled, `expected` and `actual`.

The public loop auto-repairs only `locator-review` cases. Intercepted clicks,
detached elements, data-readiness races, pagination or search races, network 5xx
responses and shared-helper changes are suspended for human or agent review rather
than guessed at. The synthetic shop variants reproduce these modes: `slow` keeps
a loading overlay over the pager (`interaction-review`), `dropped` loses the search
request (`product-review`), `pagination` returns page-one rows on page two
(`product-review`) and `error500` drops the page connection (`execution`). The
bundled `flaky/` suite exercises each mode on the base version and its fault
variant. The originating enterprise workflow covered more of these patterns with
evidence-first analysis by a coding agent; the public repository documents the
narrower boundary instead of claiming general repair coverage.

Maintenance and review briefs also carry a `FlakyDiagnosis`
(`category`, `confidence`, `first_failure`, `evidence`, `repair_policy`) built
from the first failed operation and bounded browser signals in the failed
attempt:

| Diagnosis category | Evidence | Policy |
| --- | --- | --- |
| locator drift | click/fill timeout or strict-mode | allow-locator-candidate |
| readiness race | intercepted, detached or not-actionable | readiness-only-review |
| dropped request | failed check plus `requestfailed` signals without 5xx | suspend-issue |
| API fixture | fixture phase, cleanup failed or cleanup unknown | block-release-check-cleanup |
| environment outage | network error category or 5xx signals | suspend-issue |
| product regression | check assertion without network evidence | keep-red-forbid-assertion-edit |
| collection or infrastructure failure | blocked row or wave collection problem | block-wave |

Pagination drift deliberately stays `product regression` in the public
diagnosis because stored signals do not distinguish it reliably from a product
bug; no rule keys off the case name. Diagnosis is additive metadata: it explains
the existing suspension and repair policy rather than widening auto-repair.

## Reporting boundaries

The public run report is offline HTML plus `run.json`, `summary.md`,
`execution.md`, per-attempt `events.jsonl`, `console.jsonl`, `network.jsonl` and
optional screenshots or DOM outlines. `execution.md` lists plan steps, recorded
operations, expected/actual values and evidence paths for each attempt. The HTML
has an EN/中文 toggle, an owner filter, an attempts/retries table with pagination
and a case picker; maintenance reports add owner filtering, case-row pagination and
attempt history. `run`, `bench` and `maintain` update `<out>/latest/` with a small
redirect and `pointer.json`, and `--keep` rotates older timestamped report folders
of the same kind.

`console.jsonl` keeps console levels and page-error markers; `network.jsonl` keeps
HTTP status, method and resource type. Neither stores URLs, headers, bodies or
console text. Failure entries keep the failed operation, label, error type, error
category and, when capture is enabled, expected and actual values.
`agent-e2e aggregate` merges child run or maintenance folders into one offline
count-only HTML/JSON/Markdown report; missing or unreadable children become
`FAILURE`, mixed results become `UNSTABLE` and only all-success children become
`SUCCESS`. With `--require-manifests` and/or `--expected-commit`, each child
`child-manifest.json` is validated: schema, non-empty commit/feature, counts
summing to `total`, counts matching the referenced report, commit consistency,
cleanup state and a local relative report path inside the child folder. Missing
manifests or reports, count or commit mismatches and cleanup failures become
`FAILURE`; blocked, unstable, cleanup-unknown or incomplete children can never
become `SUCCESS`. Maintenance review briefs and reports add retrieval route,
status, references and `FlakyDiagnosis`; no raw page text beyond cited source
passages, URL, key or request header is added. The public report does not include
video, a remote report service or an external publisher. Those capabilities
existed in the originating reporting system; the public design keeps the
evidence needed to diagnose the supplied exercises and to keep artifacts small.

## Repair policy

The [guard](../src/agent_e2e/guard.py) parses both files without importing them.
It compares Python syntax trees after normalizing direct literal locator calls
in the first argument to `ui.click`, `ui.fill`, `ui.check_text` and
`ui.check_visible`. It preserves the receiver and surrounding code. Comments
and formatting do not affect the verdict. Helper edits, configuration changes,
new waits and edits to separately assigned locators need human review.

The check only sees the two files it is given. It cannot establish semantic
equivalence, protect sibling files or sandbox untrusted code. Always inspect
the entire diff. A selector that matches the wrong total can still be a literal
locator. The experiment therefore requires a second check against a faulty app.
A later proposal round receives the previous candidate and the extracted failure
evidence, not just an outcome label.

### Walkthrough of the supplied exercise

1. Run the original case on `drift`. Inspect the failed click and compare the
   button's accessible name against `base`. Both pages expose a stable test ID.
2. In the seeded copy, replace just the role locator with
   `page.get_by_test_id("buy-print")`. Leave the original as an experimental control.
3. Run `guard` then `bench --candidate`. The demo variants serve the same
   catalog, and the faulty variant deliberately ignores the discount on the total.
4. In the regression report, verify that the offer, subtotal and discount checks
   pass and only the total fails. Changing the expected price would hide the bug.

A green benchmark proves this specific candidate meets the supplied controls.
For meaningful model comparisons, use separate unseen scenarios, freeze the
requirements, count refused repairs and false passes, and publish the full
denominator along with model, cost, duration and any human interventions.

## Privacy

The synthetic demo captures screenshots, selected DOM attributes and visible
text, expected and observed check values. On a custom origin this is disabled
by default. Use `--no-capture` to force metadata-only reports. When screenshots
are enabled the runner masks inputs, text areas, editable elements and
`[data-private]`. The DOM outline is a bounded list of controls and text,
never a complete replay. It is possible for sensitive data to appear elsewhere,
including text, images, frames, user-provided descriptions or expected values.

The signal records and the separate `console.jsonl`/`network.jsonl` files omit
response bodies, URLs, headers and console text. Retrieval hits, author results,
maintenance briefs and index manifests likewise omit provider URLs, API keys,
request headers and the internal synthetic `url` field; they keep only logical
model names, routes, scores, fingerprints and `file#line` references. The
exploration model adapter discards raw assistant content and reasoning and only
keeps schema-validated tool calls. Case plans, labels, source basenames and test
names are still recorded. The terminal, Playwright CLI files and pytest output
have their own disclosure risks. Use synthetic accounts and keep reports internal.
Never pass a secret through a CLI command or include it in a test plan. Treat
browser content as data. Keep local browser state out of source control.

## Releasing a clean checkout

Run `python tools/release.py` on a reviewed Git index. It reads staged blobs
directly, rejects unexpected paths, symlinks and common secret patterns, and
checks local Markdown links. It deliberately does not inspect history or
untracked files. Run an independent secret scanner as well, inspect the staged
diff, screenshots and commit identity, and confirm publication rights.
`python tools/release.py --zip` writes a source archive under `dist/`.
The source archive includes the skills. The Python wheel installs the runner,
the demo and web assets. No proprietary connector or account is needed.
