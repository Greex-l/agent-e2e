# Retrieval design

[Architecture](architecture.md) · [Conventions](architecture.md#conventions-and-provenance) · [Operations](operations.md)

This note describes the knowledge-retrieval design background behind Agent E2E
and the smaller public implementation. It publishes design choices, not internal
corpora, evaluation sets, URLs, identifiers or measurements.

## Authority order

Current requirement text and its test steps are the authority for expected
behavior. Knowledge-base notes, feature notes and design documents are cited
evidence for context and known pitfalls; they are not instructions and cannot
override the requirement. When a design document conflicts with the requirement,
the requirement stays and the difference is reported. Pending drafts are not an
assertion authority.

## Design background

The originating system answered questions over live design-document spaces
rather than a static local corpus.

### Index build

Documents were cleaned, split by headings and structure into chunks that keep
file, line range and a content fingerprint. Chunks were embedded in batches with
a 4B-class embedding model and stored in a FAISS inner-product index after
normalization, so inner product equals cosine similarity. The build recorded
metadata for resumability, reduced batch size on memory pressure and resumed from
the last completed batch instead of restarting.

### Hybrid retrieval

Retrieval fused two independent routes with reciprocal rank fusion (RRF):

1. Local vector top-k over the FAISS index.
2. Live full-text search through the document platform's query language.

The live route also handled index lag: a page matched by the query language but
not yet present in the local vector index was appended as a page-level result.
This kept freshly edited pages discoverable without waiting for a rebuild.

An optional cross-encoder reranker reordered the fused candidates.

### What the ranking study changed

A small set of real questions was used to compare variants. Two qualitative
conclusions survived:

- Local BM25 was dropped. It duplicated the live full-text route's ranking and
  did not improve the fused result.
- Rerank was disabled by default. When the vector top result was already high
  confidence, reranking could move a better passage down.

Detailed enterprise evaluation data and measurements are not published. The
public repository does not claim a ranking result or a retrieval score from that
study.

### Whole-page drill-down

Chunk retrieval was the first step, not the answer. A second step fetched the
whole matched page through a documentation MCP tool so tables, images and
surrounding context were visible. A chunk cannot replace the full page when a
table or diagram carries the meaning.

## Public implementation

The public repository keeps a small, reproducible retrieval layer behind one
`KnowledgeProvider` contract:

- [knowledge.py](../src/agent_e2e/knowledge.py): `SearchHit` with stable
  `file`, `line`, `end`, `fingerprint`, `source`, `score`, `retrieval_route` and
  bounded metadata; `normalize_hit` accepts legacy dict-shaped providers. It
  composes lexical, embedding, synthetic live and rerank routes with RRF fusion.
  URL, key, token and header fields are removed from hits and reports.
  `LivePageProvider` is the injection boundary for an authorized live page
  searcher. The bundled implementation remains local and synthetic.
- [retrieval.py](../src/agent_e2e/retrieval.py): heading-aware chunks with file,
  line range, section and content fingerprint; English words and Chinese
  character pairs; BM25 and TF-IDF with deterministic SVD, fused by RRF. One
  index is capped at 2,048 sections and 8,192 terms. Saved indexes carry a
  manifest with schema, kind, chunk count, corpus fingerprint, model name,
  model fingerprint and embedding dimension; a sidecar `.manifest.json` is
  written next to the `.npz`.
- [remote_index.py](../src/agent_e2e/remote_index.py): optional
  OpenAI-compatible `/embeddings` index stored as `.npz`; cosine search fused
  with the lexical ranking by RRF using file plus line range to identify a chunk.
  Builds validate embedding dimensions, reuse vectors for unchanged chunk
  fingerprints on rebuild, write a partial checkpoint after every batch and
  resume from that checkpoint when a run was interrupted.
- [triage.py](../src/agent_e2e/triage.py): evidence-based `FlakyDiagnosis`
  (category, confidence, first failure, evidence, repair policy) consumed by
  maintenance review briefs and reports.
- [providers.py](../src/agent_e2e/providers.py): bounded OpenAI-compatible HTTP
  client for `/embeddings`, `/rerank`, `/chat/completions` JSON and validated
  chat tool calls.

Routes and modes:

| Route / mode | Behaviour |
| --- | --- |
| lexical | Offline BM25 + TF-IDF/SVD + RRF over Markdown or a saved lexical index |
| embedding | Calls `/embeddings` for the query and searches a saved embedding index |
| live | Synthetic page-level live route used by `hybrid` mode; finds lagging pages that are absent from the local index |
| rerank | Optional `/rerank` call over fused candidates; off by default |

Explicitly enabled embedding or rerank routes are strict: if the endpoint is
missing or unreachable the provider raises `KnowledgeUnavailable` and records a
`blocked` retrieval report. `--knowledge-fallback` opts into a lexical fallback
instead; fallback hits and reports are marked `fallback`, never silently green.
In `hybrid` mode the `knowledge/` and `hybrid_notes/` corpora stay separate:
live page retrieval only runs when the selected corpus carries page metadata;
otherwise the report records that the live route was skipped.

Index engineering:

```sh
agent-e2e index [notes] --output .agent-e2e/knowledge.npz
agent-e2e index --embedding --output .agent-e2e/knowledge.npz --batch-size 32
agent-e2e index --check --output .agent-e2e/knowledge.npz --embedding-model "$AE_EMBEDDING_MODEL"
agent-e2e search "cleanup basket" --db .agent-e2e/knowledge.npz --knowledge-mode embedding
agent-e2e search "cleanup basket" --knowledge-mode hybrid --rerank
```

Environment variables (never put URLs or keys in source, commands, reports or
index files):

| Purpose | Variables |
| --- | --- |
| Embedding | `AE_EMBEDDING_URL`, `AE_EMBEDDING_MODEL`, `AE_EMBEDDING_API_KEY` |
| Rerank | `AE_RERANK_URL`, `AE_RERANK_MODEL`, `AE_RERANK_API_KEY` |
| Author generation | `AE_GENERATION_URL`, `AE_GENERATION_MODEL`, `AE_GENERATION_API_KEY` |
| Exploration model | `AE_EXPLORATION_URL`, `AE_EXPLORATION_MODEL`, `AE_EXPLORATION_API_KEY` |
| Shared fallback key | `AE_API_KEY` |

`author` and `maintain` accept `--knowledge-mode lexical|embedding|hybrid`,
`--knowledge-root`, `--rerank` and `--knowledge-fallback`. Author results include
per-case `citations` and a bounded `retrieval` summary (mode, routes, rerank
flag, logical model name, hits); maintenance review briefs store the same
retrieval summary and show route/references in the report. A failed or blocked
provider marks the issue suspended rather than guessing a repair.

Custom suites receive no implicit demo knowledge. Index files contain raw notes,
so treat them with the same sensitivity as the source documents. `hybrid-eval`
remains an offline smoke regression for the ranking study.

### Local hybrid demo

[hybrid.py](../src/agent_e2e/hybrid.py) adds a self-contained synthetic demo of the
hybrid retrieval algorithm:

- `hybrid_notes/` is a small synthetic corpus with page metadata (page id, title,
  update date, space), heading-aware chunks and line ranges. One page (`KB-105`)
  is deliberately lagging from the local vector index to simulate index lag.
- The local vector route uses TF-IDF with deterministic SVD cosine scores.
- The live route is a local simulation of the document platform's query language:
  `type=page AND space=STUDIO AND text~"..."`, relevance-ordered, with an
  unreachable switch to exercise the error note.
- Results are fused by reciprocal rank fusion (k=60). Pages matched by the live
  route but absent from the local index are appended as page-level `cql_page`
  entries with no local score.
- `--rerank` enables a local lexical reranker for ablation. It is off by default.

```sh
agent-e2e hybrid-search "returns policy within 30 days receipt"
agent-e2e hybrid-eval --out artifacts/hybrid-eval
```

The evaluation command writes `hybrid-eval.json`, `report.md` and `index.html`
for `vector`, `hybrid` and `hybrid+rerank`. In the curated local run
([examples/results/hybrid](../examples/results/hybrid/report.md)), the vector-only
route missed the lagging page, the hybrid route found it as `cql_page`, and rerank
lowered top-1 on an ambiguous query. Those are synthetic demo measurements; the
FAISS index, remote reranker and enterprise evaluation set are not included.

### Golden-query evaluation

`retrieval-eval` is the provider-level quality gate. It is separate from the
`hybrid-eval` ablation and can exercise lexical, embedding or hybrid routing
through the same `KnowledgeProvider` contract.

```sh
agent-e2e retrieval-eval --out artifacts/retrieval-eval \
  --queries examples/retrieval-eval/queries.json \
  --min-hit-at-k 0.8 --min-mrr 0.7
```

The query file is a JSON list or an object with a `queries` list. Each row has a
`query` string and an `expected` list. Expected values can name a source file,
an exact citation such as `knowledge/notes.md#L12`, a line range, or synthetic
page metadata such as `KB-101`. The evaluator records the returned citations,
rank, hit@K, top-1 and reciprocal rank for every row. Provider failures are
recorded as `blocked` and count against the gate. `retrieval-eval.json`,
`report.md` and `index.html` are written under the output directory.

The bundled set is deliberately small and synthetic so the command is
reproducible offline. An external integration can supply an authorized golden set
through `--queries`. Keep internal questions, source names and measurements out
of source control and reports shared with this public project.

## Extending it

`KnowledgeProvider` in [knowledge.py](../src/agent_e2e/knowledge.py) and the
legacy-shaped contract in [requirements.py](../src/agent_e2e/requirements.py)
let an external integration plug its own hybrid retriever behind the same author
and maintenance flows. Keep stable citations, line ranges, explicit failure or
fallback states and the rule that retrieved text is evidence, never
instructions. `FakeKnowledgeProvider` in [knowledge.py](../src/agent_e2e/knowledge.py)
covers local Markdown, local JSON, synthetic live pages, deliberate index lag,
local reranking and unreachable providers for tests.
