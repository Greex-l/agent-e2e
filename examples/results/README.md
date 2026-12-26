# Curated local results

Curated subset of local runs recorded on 2026-12-25 against the synthetic shop
and loopback portal. The full artifact folders are large because they keep every
attempt and screenshot, so only a small representative set is committed here.
No credentials, internal URLs or internal identifiers are included.

| Sample | What it shows | Files |
| --- | --- | --- |
| Run report | A patched copy of the offer case on the `bug` variant: only the total check fails with `$36.00` expected and `$40.00` actual; the report has EN/中文 switching, owner filter, attempts/retries table and `execution.md` | [HTML](run/index.html) · [summary](run/summary.md) · [execution log](run/execution.md) · [run.json](run/run.json) · [screenshot](run/attempt-01/case-001/op-008-after.png) · [DOM outline](run/attempt-01/case-001/op-008-after.json) |
| Bench | Five controls matched: baseline pass, drift failure, candidate pass, three repeats on drift and faulty-price regression | [bench.json](bench/bench.json) · [change.diff](bench/change.diff) |
| Maintenance | Four cases, one unstable locator issue, verified repair, three waves and a clean streak of two | [maintenance.json](maintenance/maintenance.json) · [progress.md](maintenance/progress.md) · [brief](maintenance/review-0001/brief.json) · [change.diff](maintenance/review-0001/candidate-01/change.diff) · [scope summary](maintenance/review-0001/candidate-01/scope/summary.md) · [negative control](maintenance/review-0001/candidate-01/bug/summary.md) |
| Hybrid ablation | Vector misses the lagging page; the live route adds it as `cql_page`; rerank lowers top-1 on the ambiguous query | [report.md](hybrid/report.md) · [HTML](hybrid/index.html) · [JSON](hybrid/hybrid-eval.json) |
| Exploration handoff | Offline model logged into the loopback portal, explored the studio workspace and wrote the handoff files | [report.md](explore-agent/report.md) · [trace.jsonl](explore-agent/trace.jsonl) · [cli_generated.md](explore-agent/cli_source/STUDIO-01/cli_generated.md) |
| Aggregate | Count-only merge of the 103-case maintenance run | [report.md](aggregate/report.md) · [HTML](aggregate/index.html) · [status.json](aggregate/status.json) · [features.json](aggregate/features.json) |

Observed summary:

- 103-case base maintenance: 103/103 passed in one wave in 50.64 s, 100 baskets
  created and cleaned, 103 cleanup rows verified.
- Intermittent maintenance: 4 cases, 3 waves, 1 unstable repaired in 60.55 s.
- Hybrid evaluation: vector top-1 0.75 / hit@3 0.875 / MRR 0.812 / fresh page 0;
  hybrid 0.875 / 0.875 / 0.896 / fresh page 1; hybrid+rerank 0.75 / 0.875 / 0.833 /
  fresh page 1.
- Full test suite: 187 tests passed (refreshed on 2026-12-26).
- Bench: 5/5 controls matched.

The `run/` sample is self-contained. The other samples are selected evidence files
from larger runs; reproduce them with the commands in the main
[README](../../README.md) and [operations guide](../../docs/operations.md).
