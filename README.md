# Agent E2E

[简体中文](README.zh-CN.md) · [Author a test](.agents/skills/author-e2e/SKILL.md) · [Repair a failure](.agents/skills/repair-e2e/SKILL.md) · [Engineering notes](docs/engineering.md)

**Can an agent fix a broken browser test and still catch a real pricing bug?**

Agent E2E pairs three coding-agent skills with a Python Playwright runner.
An agent explores a live page with Playwright CLI, writes a pytest test,
then diagnoses failures from per-operation evidence. The saved tests run
without a model. A small local print shop makes the entire exercise reproducible.

![The report highlights a $40 total where the test expected $36](docs/report.png)

*The offer was accepted. The discount line is correct. Only the final price is wrong.
A successful locator repair must leave this failure visible.*

## Quick start

Python 3.11+ and Chromium. From the repository root, create a virtual environment
with `python -m venv .venv`. Activate it with `.venv\Scripts\Activate.ps1`
in PowerShell or `source .venv/bin/activate` on macOS/Linux.

```sh
python -m pip install -e ".[dev]"
python -m playwright install chromium
agent-e2e run
agent-e2e bench
```

On a minimal Linux image use `python -m playwright install --with-deps chromium`.
The run and bench commands launch a loopback server on an available port and stop it on exit.
Open the printed `index.html` locally. No API key, remote test account or paid service
is needed for these runs. `python -m agent_e2e` also works as the command prefix.

### What the repair experiment measures

`agent-e2e bench` uses a **predefined one-line reference patch** by default.
It executes real browsers. Use `--candidate` to measure a coding agent's own edit.
The two red pytest runs below are expected. The outer command exits zero only
when every outcome and the guard check match.

| Trial | Expected observation |
| --- | --- |
| Original + base | One print costs $36 after a 10% offer |
| Original + changed button | The original click times out |
| Candidate + base | Original behavior is preserved |
| Candidate + changed button | Three separate processes all pass |
| Candidate + faulty price | The total check alone fails, expected $36 and received $40 |
| Deliberately altered expectation | Static review blocks the change before execution |

Inspect `bench.json`, `change.diff` and the linked timelines. This is a small,
controlled experiment. It gives no estimate of model success rates on other apps.

## From one failure to scheduled maintenance

```sh
agent-e2e index
agent-e2e search "Add print click timeout" --db .agent-e2e/knowledge.npz
agent-e2e maintain --variant intermittent --db .agent-e2e/knowledge.npz
```

The first click fails and the retry passes. Both observations enter the review queue.
The built-in example uses a deterministic locator rule. Add a [local model](docs/operations.md#local-model)
to choose a control from cited notes and DOM evidence. The runner verifies the change in a temporary
copy and requires three consecutive clean waves. The checkout stays untouched.

![One unstable case among 103, three clean waves and 500 verified API cleanups](docs/maintenance.png)

This run used a local GGUF model, 5 workers and 10 shards. It covered three authored
journeys and 100 quantity × offer combinations. The [operations guide](docs/operations.md)
reproduces the workload, parallel repairs, data setup and Jenkins job. Use the
[maintenance skill](.agents/skills/maintain-e2e/SKILL.md) for an agent-led run.

## Try it with your coding agent

Use a coding agent that can read repository instructions, run local commands
and edit files. Install the separate [Playwright CLI](https://github.com/microsoft/playwright-cli)
for interactive exploration, for example with `npm install -g @playwright/cli`.
Verify `playwright-cli --version`. The CLI may require a locally installed Chrome
browser. Use your agent's own authentication. Never paste a key into the repo.

Open this checkout in your agent. It can discover the skills under `.agents/skills/`
or you can point it at the linked files directly. Try one task at a time.

**Author a new case**

> Follow [.agents/skills/author-e2e/SKILL.md](.agents/skills/author-e2e/SKILL.md).
> Explore the local shop. Add one print, apply PAPER10 twice and check that
> the total stays $36.00. Write the YAML and Python files in cases/, run
> them three times and show the evidence.

**Repair an existing case**

> Follow [.agents/skills/repair-e2e/SKILL.md](.agents/skills/repair-e2e/SKILL.md).
> Use a fresh seeded copy to reproduce the drift variant. Investigate the
> renamed control using Playwright CLI. Keep the price checks intact.
> Run the candidate benchmark and explain which failures should remain.

To reproduce that workflow yourself:

```sh
agent-e2e seed .agent-e2e/round-1
agent-e2e run .agent-e2e/round-1/test_offer.py --variant drift
# Inspect the report. Edit only the copied Python locator.
agent-e2e guard src/agent_e2e/demo/test_offer.py .agent-e2e/round-1/test_offer.py
agent-e2e bench --candidate .agent-e2e/round-1/test_offer.py
```

The seeded folder must be new. Keep [the original](src/agent_e2e/demo/test_offer.py)
unchanged. `agent-e2e serve --variant drift` starts the corresponding app
for manual exploration on port 4173. Stop it with Ctrl+C.

**Maintain a suite**

> Follow [.agents/skills/maintain-e2e/SKILL.md](.agents/skills/maintain-e2e/SKILL.md).
> Run the intermittent shop with 3 workers and 6 shards. Explain the first failure
> using the retrieved notes, check data cleanup and show the candidate diff.
> Repeat on the faulty-price shop and explain the blocked result. Stay local.

## Use it on another application

Start with [a test](src/agent_e2e/demo/test_quantity.py) and its [plan](src/agent_e2e/demo/test_quantity.yaml).
Put an adjacent `test_name.yaml` beside each `test_name.py`. Use a separate
case ID per scenario. Supply your authorized origin explicitly.

```sh
agent-e2e run cases/test_search.py --base-url http://127.0.0.1:8080 --repeat 3
agent-e2e triage artifacts/run-YYYYMMDD-HHMMSS-xxxxxx
```

Use the real printed directory in the second command. Add `--headed` to watch
or `--timeout 8000` to change the Playwright timeout in milliseconds.
`run` and `triage` exit 1 for a review queue or failed session. A mixture of
passed and failed attempts is **unstable** even if the final attempt passed.
Skips, incomplete runs and missing tests cannot yield a clean result.

| File | Reader |
| --- | --- |
| `index.html` | Interactive timeline, screenshots, attempt and failure filters |
| `summary.md` | Short review queue with source locations |
| `run.json` | Test phases, browser signals, all attempts and operation-level checks |
| `attempt-*/events.jsonl` | Append-only operation stream for that attempt |

**Evidence is private by default in Git.** On a custom origin, image, DOM and
value capture are off unless you pass `--capture`. Even metadata, labels and
pytest output can be sensitive. Use synthetic data, keep evidence local and read
[the capture limits](docs/engineering.md#privacy). The guard is a narrow source
comparison. Only run trusted Python and review what a new locator really targets.

## Development

```sh
ruff check .
ruff format --check .
python -m pytest -q
agent-e2e bench
python -m build
```

The [CI workflow](.github/workflows/ci.yml) runs the checks on a fresh
environment. [Engineering notes](docs/engineering.md) cover the case contract,
failure policy, repair boundaries and release checks.
