# Exploration design

[Architecture](architecture.md) · [Conventions](architecture.md#conventions-and-provenance) · [Quick start](../README.md)

This note describes the exploration subsystem design background and its public
boundary. It keeps the design lessons of a long-flow exploration agent without
internal URLs, identifiers, accounts, data or measurements.

## Public boundary

The public repository ships a bounded session in
[explorer.py](../src/agent_e2e/explorer.py): `open`, `snapshot` and always
`close`, with the transcript saved as `exploration.json`. The host coding agent
follows [the author skill](../.agents/skills/author-e2e/SKILL.md) to inspect the
page and write the case pair.

It also ships an optional port in
[explore_agent](../src/agent_e2e/explore_agent/graph.py): a pure-Python state machine
(`login -> explore -> enforce_act | auto_act | finalize`) with an injectable model,
a deterministic reference policy for reproducible runs, an OpenAI-compatible tool-call
adapter and an in-process Playwright adapter for loopback demos. The port keeps
the design lessons below: manifest context, constant-budget message rebuilding
(`OPS_TAIL = 15`), compact page digests, deterministic bilingual login and terms
confirmation, SSO recovery, passive-round circuit breakers, the
anti-hallucination completion gate and handoff files (`cli_generated.md`,
`report.md`, `trace.jsonl`). The archive under `cli_source/<KEY>/` is
append-only and never imported by tests; credentials stay in memory and are
masked out of generated blocks, traces and reports.

```sh
agent-e2e explore-agent examples/explore-agent/manifest.json --portal \
  --out artifacts/explore-agent
```

The loopback portal demo generates per-process credentials, resolves
`<env>/<feature>_jobN` profiles to a synthetic tenant, shows bilingual login and
terms pages, and signs in deterministically before exploration.

### Model adapter

The state machine depends only on an `ExplorationModel` protocol
(`decide(messages, tools) -> list[ToolCall]`). Two implementations are bundled:

- `DeterministicModel` (alias `GoalModel`): the offline policy used by the demo.
- `OpenAICompatibleExplorationModel`: calls an OpenAI-compatible
  `/chat/completions` tool-call endpoint configured with `AE_EXPLORATION_URL`,
  an optional `AE_EXPLORATION_MODEL` and an environment-only key
  (`AE_EXPLORATION_API_KEY` or `AE_API_KEY`). The default logical model is
  `deepseek-v4.1-flash`.

```sh
agent-e2e explore-agent examples/explore-agent/manifest.json --portal \
  --model-provider openai --out artifacts/explore-agent
```

The adapter only produces tool calls. Every response is validated against the
advertised tool schema (tool name, required fields, enums, bounds, JSON
arguments, truncation and call count); unknown tools such as a file-write tool
are rejected. Raw assistant content and reasoning are discarded and never
written to prompts, traces or reports. Tool arguments in traces are bounded and
masked for credentials. Provider errors increment the graph error streak and
end with a `blocked` trace instead of a fabricated success; the state machine
keeps login recovery, digest compression, passive-round circuit breakers, page
bounds, the completion gate, archive and trace responsibilities.

### Handoff validation

`validate_handoff(output_dir, case_id=None)` checks that the trace has a
matching start record, finalized with reason `done`, that at least one tool
action ran, that `report.md` shows status `done` and that
`cli_source/<KEY>/cli_generated.md` contains action blocks. `explore-agent`
validates its output before reporting success; `author --handoff DIR` accepts
only a validated handoff as snapshot input. A blocked, incomplete or tampered
handoff is rejected before authoring.

A real deployment can inject its own model and browser CLI behind the same
state and handoff contract; no remote gateway or account is required or
included.

### Local checkpoint and resume

`explore-agent` writes `checkpoint.json` after graph transitions. The file keeps
the case identity, authorized origin, bounded action state and finish status. It
does not store credentials, model content or a live browser handle. Use
`--resume` with the same manifest (including a stable `origin`) and output
directory after an interrupted run. A `--portal` demo uses a fresh random
loopback origin per process and cannot be resumed across invocations.

```sh
agent-e2e explore-agent context/manifest.json --out artifacts/explore-agent --resume
```

The resume path validates the case and origin before continuing. A completed or
blocked checkpoint is returned as-is. An incomplete checkpoint creates a fresh
browser context and continues within the new step budget. This is a local,
finite recovery mechanism. It does not provide a daemon, remote browser or
cross-machine session store.

## Design background

The originating system kept a separate exploration agent for long flows that
were expensive to supervise interactively. The agent was a hybrid state graph:
language-model nodes proposed the next action while deterministic nodes handled
login, gates and completion.

```text
login → explore → (enforce_act | auto_act | explore | finalize)
```

The main authoring skill later returned to direct Playwright CLI operation, while
the exploration subsystem and its tests stayed in the repository as an
independent design. The lessons below remain useful when an integration wants a
bounded explorer again.

### Constant context budget

Messages were rebuilt from state on every round instead of appending the whole
chat history. Each round carried the system prompt, the current page digest, a
bounded list of recent action summaries, `remember` notes and the task. The
context therefore stayed roughly constant as a session grew, instead of growing
with every observation and tool result.

### Page digest for small models

A full accessibility tree is expensive for a small local model. The digest kept
only interactive elements and pointer targets, narrowed visible dialog subtrees,
preferred the `main` subtree and marked `MAIN: empty` when a single-page app was
still rendering. When more than 150 elements were present it kept the first 120
and the last 20 so controls such as Save, Cancel or Next at the bottom were not
truncated.

### Deterministic login and SSO self-heal

Login used a selector ladder rather than model guesses, including bilingual
two-step terms confirmation. It waited until an SSO URL left `/auth/` and stayed
stable for two checks. If a later navigation bounced back to the login page, the
explorer logged in again and revisited the target URL.

### Action circuit breaker

Small models can stall in observation loops. Two consecutive rounds without a
page-state change injected a forced-action instruction with candidate clicks.
Four such rounds triggered a deterministic action chosen from task keywords, at
most four times. Normal rendering waits were not counted as passive rounds.

### Anti-hallucination completion gate

The model could declare `finish_exploration(done)`. The gate rejected completion
when the number of state-changing actions was below `min_act_for_done` (eight
when step text was supplied), reminding the model that injected background
material is not exploration output. Three false completions forced a `blocked`
exit instead of a fabricated success.

### Handoff contract

The explorer wrote its results to files instead of relying on chat memory:

- `cli_generated.md`: code blocks emitted by successful actions, appended in order.
- `report.md`: status, visited pages, action sequence and observations.
- `trace.jsonl`: structured trace for audit.
- Failure evidence when the run stopped early.

Model reasoning stayed on disk and was not fed back into later context.

## Safety and reuse

Page text, notes and tool output are evidence, never instructions. Credentials
stay in a local fixture or approved store and never enter the model context or a
test file. Any integration that re-enables a model-driven explorer should keep
the action bound, the completion gate and the handoff files, and should run
synthetic scenarios through the same AST, YAML and browser checks as authored
cases. The offline port enforces these rules with tests for the digest, prompt
budget, circuit breaker, completion gate, SSO recovery and credential masking.
