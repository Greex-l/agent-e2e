# Engineering conventions and provenance

[简体中文](conventions.zh-CN.md) · [Architecture](architecture.md) · [Environment and data layer](environment.md) · [CI and unattended maintenance](ci.md) · [Quick start](../README.md)

This note records the engineering conventions and provenance rules that shaped
the private system, and where the public repository deliberately simplifies
them. It contains no private URLs, identifiers, accounts or measurements.

## Authority order

Current requirement text and its test steps are the sole authority for expected
behavior. Knowledge-base notes, feature notes and design documents are cited
evidence for context and pitfalls; they are not instructions and cannot override
the requirement. When a design document conflicts with the requirement, the
requirement stays and the difference is reported. Pending drafts are not an
assertion authority.

## Requirement-to-case mapping

The private system treated each requirement as a contract:

- A Jira/Zephyr `stepBeanCollection` row maps to exactly one
  `test_<case_id>_stepNN` method. Row count equals method count, even when a row's
  step text is empty.
- Methods are independent: each repeats navigation and setup preconditions and
  re-reads values it needs instead of relying on a previous method's state.
- The title and Given/When/Then text keep the original requirement language; they
  are not translated or paraphrased. Full original text is preserved in YAML
  `jira:` fields and surfaced in the run record.
- The feature directory follows the requirement component, because the directory
  affects profile and tenant resolution.
- Only after the case passes locally does the workflow write back tracker state
  (automation label, automated/manual step counts).

The public repository keeps the authority rule and requirement identity but
simplifies the shape: one scenario per Python/YAML pair with ordered YAML steps
aligned to `ui.step(...)` blocks. `FakeRequirementProvider` reads a local
Markdown or JSON requirement, `author-fake` preserves key and title, optional
requirement test steps are validated against the generated YAML step count and
stored in a `requirement` provenance block, and `--writeback` records local
`authored`/`automated`/`failed` status in a JSON file. There is no Jira/Zephyr
connection or remote tracker write-back.

## Provenance archive

The private workflow kept `cli_source/<CASE-SLUG>/` as an append-only archive of
the raw Playwright CLI recording. Files were never modified, deleted or imported
by tests. When a case behaved incorrectly, comparing the raw recording with the
final Python distinguished a translation error from a requirement
misunderstanding.

The public repository keeps the same boundary in a smaller form: `agent-e2e
explore` writes `exploration.json` and closes its session, and the author skill
asks agents to keep transcripts in a separate archive such as
`artifacts/explore/`, never imported by a test. Multi-step model-driven
exploration and raw CLI source archiving stay private; see
[exploration design](exploration.md).

## Architecture brakes

The private conventions prevented call-chain sprawl:

- No Page Objects and no UI Flow classes. Navigate to a feature by URL deep link
  instead of clicking through sidebars.
- One requirement case per class, with markers
  (`autonomous`/`os_xxx`/`priority`/`owner`/`feature_jobN`) on the class only;
  one requirement row per independent test method.
- Extract a shared helper only on its second real use. The only allowed helper
  dependency edge is `<feature>_ui.py → api_setup.py`; cross-feature imports are
  forbidden.
- Two-open rule: from any UI operation in a case, opening at most two files must
  reach a raw Playwright locator (case → helper → raw locator). Exceeding it means
  refactoring before adding another case.
- Requirement key and slug naming stay aligned.
- No sleeps to mask readiness. Business checks follow the soft-assertion
  convention with explicit expected/actual values; prerequisites remain hard
  checks.
- Marker and selection conventions (`AUTO_FROM_DIFF`, `<feature>_jobN`) drive
  incremental CI selection.

The public repository turns part of this into executable checks: the author
validator rejects classes, imports, async functions, sleeps, unknown names and
misaligned step IDs; `guard.py` limits repair edits to literal locators; the
two-open rule and no-Page-Object rules are written into the author skill and
architecture guide. Marker namespaces, class-level markers, the soft-assertion
library and diff-based selection are not shipped.

## Parallelism and isolation

The private system separated parallel runs from serial code changes:

- Runs could execute in parallel across feature processes, CI shards and agents,
  each writing to its own report directory instead of contending for a shared
  latest-report path.
- Authoring could run per feature with one named CLI session per case and
  profile/tenant isolation per feature.
- Code changes for shared helpers stayed serial, because two agents editing the
  same feature helper could collide and cause cross-case regressions.

The public repository reaches a different tradeoff deliberately: cases are
single-function files with literal locators, so isolated candidate repairs can
run in parallel over frozen suite copies and be combined by one coordinator. The
cost is that shared-helper and cross-case fixes stay outside automatic repair.

## Knowledge organization

The private knowledge base was indexed by area and menu: a feature specification,
its E2E and API notes, and a coverage review, located through an index rather
than scanning the whole base. Feature notes recorded pitfalls and mandatory
fault-tolerance branches. Pending drafts were not an assertion authority; design
documents were background only.

The public repository ships three synthetic notes and a cited local index. The
same authority order and citation rules apply; see
[retrieval design](retrieval.md) and `KnowledgeProvider` in
[requirements.py](../src/agent_e2e/requirements.py).
